#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
"""PDF 投标书 → 「审标中间稿 docx」，让 review_bid.py 的全量链路能审 PDF 来稿。

为什么需要（2026-11-04 用户铁律：「只要我让你审的，都需要全量跑审查」）
------------------------------------------------------------------
下游检查器（bid_checklist / audit_bid_template / check_response_tone /
check_personnel / person_cert_matrix / check_screenshot_evidence /
scan_reuse_contamination / crosscheck_enum / check_response_mapping /
extract_evidence_requirements）全部只吃 python-docx 对象。以前遇到 PDF 来稿就
绕开唯一入口、改做几个定点脚本 —— 结果没有执行台账、没有覆盖表、人工专项
一条没写，用户当场指出「感觉你又没有跑全量的审查」。

⛔ 边界（必须在报告里写明，不许含糊）
------------------------------------------------------------------
· 中间稿只含**文字层 + 由编号还原的标题层级**，不含 PDF 内嵌图片；
· 依赖图片/对象层的检查（图内 OCR、人员五件套数图、截图举证、docx 结构）
  在中间稿上会得到「0 图」类假缺陷，**结论不得采信**；
  这些项必须由 `--pdf-native` 提供的 PDF 原生核查结果覆盖（见 review_bid.py）；
· 文本层检查（废标条款、评分对照、材料混用、文字硬伤、深度一致性、口吻、
  跨材料复用、漏项差集、点对点应答）在中间稿上的结论有效。

用法
----
  $PY scripts/pdf_to_review_proxy.py 投标.pdf -o /tmp/审标中间稿.docx
  $PY scripts/pdf_to_review_proxy.py 投标.pdf --json /tmp/proxy_meta.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

DOC_HEADER = re.compile(r"^\s*(\d{1,3}(?:\.\d{1,3}){0,2})[\.、]?\s+(\S.{0,50})$")
CERT_WORDS = ("身份证", "学历证", "学位证", "从业资质证书", "社保证明材料",
              "经验证明材料", "主要人员简历表")

# ⛔ 标题误判是下游一切假缺陷的源头（2026-11-05 中债三份实测）
# 旧正则 `^\s*(\d+(?:\.\d+)*)\s+(\S.{0,50})$` 会把「3 年」「1000 万元」
# 「2026 年11 月6 日」「201 室_（投标人名称、地址）提交投标文件…」全判成
# Heading 1，后果连锁三处：
#   ① person_cert_matrix 把「2023 年」当人名 → 人员五件套矩阵整块失效、假缺件；
#   ② check_personnel 报「未识别到人员简历表」假 P0；
#   ③ audit_bid_template 的批注 leaks 全是「H3 法人身份证：」这类解析残留。
# 两道闸：量词/单位黑名单（编号后紧跟这些的必是正文）+ 字号复核（见 build）。
UNIT_START = re.compile(
    r"^(年|月|日|号|元|万元|亿|万|千|百|个|人|台|套|件|次|天|日|小时|分钟|分|秒|"
    r"%|％|室|层|楼|栋|亩|吨|公斤|岁|倍|余|多|以上|以下|以内|之前|之后|前|后|个|"
    r"工作日|月|年)")
# 整行就是日期的（封面/落款），即使字号很大也不是章节标题
DATE_ONLY = re.compile(
    r"^[\d\s]{4}\s*年\s*[\d]{1,2}\s*月(\s*[\d]{1,2}\s*日)?$|^[\d]{4}[\.\-/][\d]{1,2}([\.\-/][\d]{1,2})?$")
# 正文句尾标点：标题不会以句号/分号收尾
SENT_END = re.compile(r"[。；;：:]\s*$")
# 标题候选最小字号倍率（正文字号众数 × 此系数以下一律当正文）
TITLE_SIZE_RATIO = 1.10


def pdf_pages(path: Path):
    """逐页抽文字，返回 ([(页码, [(行文本, 字号), ...]), ...], meta)。

    优先 pymupdf（能拿字号，标题判定靠它）；回落 pypdf（字号记 0，退回纯正则判定）。
    """
    try:
        import pymupdf
        doc = pymupdf.open(str(path))
        out = []
        for i, pg in enumerate(doc):
            rows = []
            try:
                d = pg.get_text("dict")
            except Exception:
                d = {"blocks": []}
            for blk in d.get("blocks", []):
                if blk.get("type") != 0:          # 0=文本块，1=图片块
                    continue
                for ln in blk.get("lines", []):
                    spans = ln.get("spans", [])
                    txt = "".join(sp.get("text", "") for sp in spans)
                    if not txt.strip():
                        continue
                    sz = max((sp.get("size", 0) for sp in spans), default=0)
                    rows.append((txt, round(float(sz), 1)))
            if not rows:                          # dict 抽不到时退回纯文本
                rows = [(x, 0.0) for x in (pg.get_text("text") or "").split("\n")]
            out.append((i + 1, rows))
        meta = {"pages": doc.page_count, "encrypted": bool(doc.is_encrypted),
                "engine": "pymupdf"}
        doc.close()
        return out, meta
    except ImportError:
        pass
    import pypdf
    r = pypdf.PdfReader(str(path))
    out = [(i + 1, [(x, 0.0) for x in (pg.extract_text() or "").split("\n")])
           for i, pg in enumerate(r.pages)]
    return out, {"pages": len(r.pages), "encrypted": bool(r.is_encrypted), "engine": "pypdf"}


def body_size(pages) -> float:
    """全文字号众数 = 正文字号基准（按行数加权，四舍五入到 0.5pt）。"""
    from collections import Counter
    c = Counter()
    for _, rows in pages:
        for _, sz in rows:
            if sz:
                c[round(sz * 2) / 2] += 1
    return c.most_common(1)[0][0] if c else 0.0


def build(pdf: Path, out: Path, json_out: str = "",
          visual_manifest: str = "") -> dict:
    pages, meta = pdf_pages(pdf)
    try:
        import docx
    except ImportError as e:
        raise SystemExit("❌ 需要 python-docx（用 venv 解释器）：%s" % e)

    d = docx.Document()
    d.core_properties.title = "%s · PDF 文字层审标中间稿（非交付稿）" % pdf.name
    n_para = n_head = n_reject = 0
    base = body_size(pages)
    min_title_sz = base * TITLE_SIZE_RATIO if base else 0.0
    for pno, rows in pages:
        for raw, sz in rows:
            body = raw.strip()
            if not body:
                continue
            is_toc = "...." in body or "…" in body
            lvl = 0
            if not is_toc:
                is_cert = any(w in body for w in CERT_WORDS) and len(body) <= 20
                m = DOC_HEADER.match(body)
                by_no = bool(m) and len(body) <= 60 \
                    and not UNIT_START.match(m.group(2).strip()) \
                    and not DATE_ONLY.match(body) \
                    and not SENT_END.search(body)
                if by_no or is_cert:
                    # 字号复核：明显小于正文的行必是正文（「3 年」=10.6pt vs 正文 10.6pt）
                    big_enough = (not min_title_sz) or (not sz) or sz >= min_title_sz
                    if big_enough:
                        if by_no:
                            lvl = min(len(m.group(1).split(".")), 3)
                        elif is_cert:
                            lvl = 3
                    else:
                        n_reject += 1
            if lvl:
                d.add_heading(body, level=lvl)
                n_head += 1
            else:
                d.add_paragraph(body)
                n_para += 1
    # 视觉确认材料以图片形式存在，PDF 文字层搜不到；把逐张看图的确认结果
    # 作为「审标附注」登记进文字层，供文本检查器回指。明确标注不是投标原文。
    if visual_manifest and Path(visual_manifest).exists():
        lines = [x.strip() for x in Path(visual_manifest).read_text(
            encoding="utf-8").split("\n") if x.strip()]
        if lines:
            d.add_heading("【审标附注】PDF 视觉确认材料清单（非投标文字层，勿当作原文引用）", 1)
            for line in lines:
                d.add_paragraph(line)
            meta["visual_manifest_items"] = len(lines)
    out.parent.mkdir(parents=True, exist_ok=True)
    d.save(str(out))
    meta.update({"proxy": str(out), "bytes": out.stat().st_size,
                 "headings": n_head, "paragraphs": n_para,
                 "titles_rejected_by_size": n_reject,
                 "body_size": base,
                 "text_pages": sum(1 for _, ls in pages if any(x[0].strip() for x in ls))})
    if json_out:
        Path(json_out).write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta


def main() -> int:
    ap = argparse.ArgumentParser(description="PDF 投标书 → 审标中间稿 docx")
    ap.add_argument("pdf", help="PDF 投标/响应文件")
    ap.add_argument("-o", "--out", default="", help="中间稿输出路径（默认与 PDF 同目录）")
    ap.add_argument("--json", default="", help="元数据 JSON 输出路径")
    ap.add_argument("--visual-manifest", default="",
                    help="逐张看图确认的材料清单 txt（每行一条），作为审标附注写入中间稿")
    a = ap.parse_args()
    pdf = Path(a.pdf).expanduser().resolve()
    if not pdf.exists():
        print("❌ 找不到 PDF：%s" % pdf, file=sys.stderr)
        return 2
    out = (Path(a.out).expanduser().resolve() if a.out else
           pdf.with_name(pdf.stem + "-审标中间稿.docx"))
    meta = build(pdf, out, a.json, a.visual_manifest)
    print("✅ 中间稿：%s" % out)
    if meta.get("visual_manifest_items"):
        print("   审标附注（视觉确认材料）%d 条" % meta["visual_manifest_items"])
    print("   %d 页 / %d 页有文字 / %d 标题段 / %d 正文段 / %s 字节" %
          (meta["pages"], meta["text_pages"], meta["headings"],
           meta["paragraphs"], format(meta["bytes"], ",")))
    if meta.get("body_size"):
        print("   正文字号 %.1fpt，标题阈值 %.1fpt；按字号/量词驳回的伪标题 %d 行" %
              (meta["body_size"], meta["body_size"] * TITLE_SIZE_RATIO,
               meta.get("titles_rejected_by_size", 0)))
    print("   ⚠️ 仅文字层，图片/对象层结论须由 --pdf-native 覆盖")
    return 0


if __name__ == "__main__":
    sys.exit(main())
