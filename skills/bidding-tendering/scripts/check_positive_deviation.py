#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""正偏离举证待核清单（审标 S7 的文本层补充，2026-11-09 按用户口径重写）。

⛔ 判断口径（用户 2026-11-09 明确纠正，别再改回措辞猜测）：
  「招标文件要求了 3 个参数，我应答了 4 个，**同时我写了正偏离这条**才适用于
   正偏离的判断，那对应的证明材料内就应该有这 4 个参数的能力，
   **不要以你的判断说他是否正偏离**。」
所以本脚本：
  1. **不判定是否正偏离** —— 只取偏离表里「偏离说明」列明确写了「正偏离」的行；
  2. 从该行拆出招标要求参数（N 个）与应答参数（M 个，M ≥ N 是常见情形）；
  3. 输出待核清单：证明材料里是否覆盖了**应答的这 M 个参数**；
  4. 只定位材料线索（截图 / 附件 / 检测报告等字样），**不读图不做 OCR**，
     覆盖与否须人回材料逐项核。
判据一律以招标原文与偏离表为准：招标没要求的材料不算缺件；
本项管的是投标人自己加码的承诺需自证。

用法：
  check_positive_deviation.py <投标.docx|全文.txt> [--rfp 需求书.docx|txt] [--json 输出.json]
退出码：0=无正偏离行 / 1=有待核行（是「查出待核」不是脚本失败）/ 2=输入错误。
"""
import argparse
import json
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

PAGE_MARK = re.compile(r"={3,}\s*PDF_PAGE\s*(\d+)\s*={3,}")
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
# 只认偏离说明这一列的值，不是正文里随便一句「优于招标要求」
POS_MARK = re.compile(r"正偏离|正\s*偏\s*离")
NEG_MARK = re.compile(r"负偏离|不响应|不满足|无偏离|无\s*偏\s*离")
PROOF_PAT = re.compile(
    r"截图|检测报告|测试报告|检验报告|证书|见附件|附件\s*\d|附图|"
    r"白皮书|产品手册|规格书|权威机构|报告编号|图\s*\d|证明材料[:：]")
SPLIT = re.compile(r"[、，,；;]|(?:\s{2,})")
NOISE = re.compile(r"^(?:支持|具备|提供|实现|满足|符合|兼容|可|能|包括|包含|采用|拥有)")


def read_paragraphs(path: Path) -> list[tuple[int, str]]:
    """[(页码或 0, 段落/表格行文本)]；docx 含表格单元格，PDF 全文带页码标记。"""
    if path.suffix.lower() in (".docx", ".docm"):
        with zipfile.ZipFile(path) as z:
            root = ET.fromstring(z.read("word/document.xml"))
        out = []
        for el in root.iter():
            if el.tag == W + "p":
                txt = "".join(n.text or "" for n in el.iter(W + "t")).strip()
                if txt:
                    out.append((0, txt))
        return out
    if path.suffix.lower() == ".doc":
        print("⚠️ .doc 老格式请先 textutil -convert html 转换", file=sys.stderr)
        return []
    out, page = [], 0
    for line in path.read_text(encoding="utf-8", errors="ignore").split("\n"):
        m = PAGE_MARK.search(line)
        if m:
            page = int(m.group(1))
            continue
        line = re.sub(r"^\[表\]\s*", "", line.strip())
        if line:
            out.append((page, line))
    return out


def to_params(text: str) -> list[str]:
    """从「招标要求 / 投标响应」单元格里拆参数清单，不猜语义。"""
    t = re.sub(r"\([^)]*\)|（[^）]*）", " ", text)
    parts = [NOISE.sub("", p.strip(" 。.：:／/|")) for p in SPLIT.split(t) if p.strip()]
    return [p for p in parts if 1 < len(p) <= 40]


def deviation_rows(paragraphs: list[tuple[int, str]]) -> list[dict]:
    """只取偏离表里「偏离说明」列写了正偏离的行。"""
    rows = []
    for i, (page, para) in enumerate(paragraphs):
        if "|" not in para or not POS_MARK.search(para):
            continue
        cells = [c.strip() for c in para.split("|")]
        mark_idx = [j for j, c in enumerate(cells)
                    if POS_MARK.search(c) and not NEG_MARK.search(c)]
        if not mark_idx or len(cells) < 4:
            continue
        if cells[0] in ("序号", "条款", "编号", "序号 ") or "招标要求" in cells[1]:
            continue  # 表头
        req, resp = cells[1], cells[2]
        req_p, resp_p = to_params(req), to_params(resp)
        tail = " ".join(t for _p, t in paragraphs[i + 1:i + 4])
        rows.append({
            "idx": len(rows) + 1, "page": page or None, "para": i + 1,
            "clause": cells[0][:40],
            "rfp_params": req_p, "bid_params": resp_p,
            "rfp_n": len(req_p), "bid_n": len(resp_p),
            "extra_params": [p for p in resp_p if p not in req_p],
            "proof_clue": bool(PROOF_PAT.search(para + " " + tail)),
            "check": "回证明材料逐项核：应答的 %d 个参数是否都能在材料里找到对应能力"
                     % len(resp_p),
            "judgement": "不判定是否正偏离（以偏离表标注为准）；覆盖与否须人回图/附件定性",
        })
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description="正偏离举证待核清单（只认偏离表标注，不猜措辞）")
    ap.add_argument("bid", help="投标 docx/docm 或带 ===== PDF_PAGE n ===== 标记的全文 txt/md")
    ap.add_argument("--rfp", default="", help="招标/需求书（可选；只作人工核对出处，不自动比参数）")
    ap.add_argument("--json", default="", help="待核清单 JSON 输出路径")
    a = ap.parse_args()
    p = Path(a.bid).expanduser()
    if not p.exists():
        print("❌ 找不到文件：%s" % p, file=sys.stderr)
        return 2
    paras = read_paragraphs(p)
    if not paras:
        print("❌ 没读到任何段落（加密 / .doc 未转换 / 空文件）", file=sys.stderr)
        return 2
    rows = deviation_rows(paras)
    payload = {
        "source": str(p), "rfp_source": a.rfp or None,
        "paragraphs": len(paras), "count": len(rows),
        "judgement": "只认偏离表明确标注「正偏离」的行，不判定是否正偏离；"
                     "证明材料须覆盖该行应答的全部参数，覆盖与否人回图/附件定性",
        "rows": rows,
    }
    if a.json:
        Path(a.json).expanduser().write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print("正偏离举证待核：%d 行 / %d 段（只认偏离表标注）" % (len(rows), len(paras)))
    for r in rows[:20]:
        loc = ("P%s " % r["page"]) if r["page"] else ""
        print("  %2d. %s段%-5d 条款%-10s 招标%d项 / 应答%d项｜加码：%s"
              % (r["idx"], loc, r["para"], r["clause"][:10],
                 r["rfp_n"], r["bid_n"], "、".join(r["extra_params"][:6]) or "—"))
        print("      → %s｜材料线索：%s" % (r["check"], "有" if r["proof_clue"] else "无"))
    if len(rows) > 20:
        print("  … 其余 %d 行见 JSON" % (len(rows) - 20))
    print("⛔ 不判定是否正偏离；材料是否覆盖应答参数须人回图/附件逐项核")
    return 1 if rows else 0


if __name__ == "__main__":
    sys.exit(main())
