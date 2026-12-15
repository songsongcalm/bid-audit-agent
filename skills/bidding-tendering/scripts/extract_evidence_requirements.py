#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""
extract_evidence_requirements.py · 举证要求清单提取（通读式，不靠关键词瞎搜）

为什么要有这个脚本
    2026-11-04 用户连续三次否定「技术响应完整性」的判断：
      · 第一次：我说「9 条星号条款没配图」，其实技术需求书没要求举证 —— 多报
      · 第二次：我说「要按四块判」，仍是拿文件去「找有没有要求」—— 顺序还是倒的
      · 第三次：用户原话「有的她也会在招标文件和其他地方写需要提供截图，
        这个项目是只说了应答，所以不给图片也行，你去读一读文件，再判断，
        要求提供没提供的肯定算问题」
    根因：我用 grep 命中若干词就下结论，既漏（要求写在别的章节）又错
    （拿通用句外推）。正确顺序是**先按章节通读建清单，再拿清单核投标文件**。

判定口径（这是本脚本的核心，也是判据 6 的实现）
    对每一条「涉及举证」的条款，判它属于哪一种要求形式：
      material   —— 明确要求提供证明材料/截图/复印件/扫描件/加盖公章，且未给替代方案
      text-ok    —— 明确允许文字应答（「文字说明亦可」「应答即可」「可不提供」等）
      either     —— 既写了要证明材料，也写了可以文字应答（用户 11-04 提到的情形）
      conditional—— 条件触发（如「报价过低时须提供成本说明」）
    只有 material 且投标文件没提供，才算问题；either/text-ok 提供与否都不算缺证。

用法
    PY=~/.workbuddy/binaries/python/envs/default/bin/python
    $PY extract_evidence_requirements.py 招标文件.docx [--client 客户名] [--json]
    $PY extract_evidence_requirements.py 招标文件.docx --against 投标文件.docx
        --against 会把清单与投标文件对照，给出「要求提供 / 是否提供 / 判定」

退出码
    0 = 清单已生成；1 = 有 material 类要求未在投标文件中找到（--against 时）
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# ── 举证形式判定规则码（判例「已固化」写 extract_evidence_requirements.py#T1 才升规则级）──
RULES = {
    "T1": "条款按编号栈合并主/从属条款再判形式，输出四类（必须提供材料/材料或文字皆可/文字应答即可/条件触发）；只有「材料未提供」才算缺证（判例 C-20261104-08）",
}

try:
    import docx
except ImportError:
    sys.stderr.write("需要 python-docx：用 ~/.workbuddy/binaries/python/envs/default/bin/python 运行\n")
    sys.exit(2)

# 判定「要求提供材料」的动词 + 名词组合
REQ_VERB = r"(提供|提交|附|出具|随附|附上|附有|加盖|上传)"
REQ_NOUN = r"(证明材料|证明文件|佐证材料|响应文件|截图|复印件|扫描件|原件|证书|票据|报告|清单|台账|加盖公章)"
REQ_PAT = re.compile(REQ_VERB + r"[^。；\n]{0,40}" + REQ_NOUN)
BARE_NOUN = re.compile(REQ_NOUN)

# 允许用文字应答替代的表述（用户明确点过这一类）
ALT_PAT = re.compile(
    r"(文字(说明|描述|应答|响应|资料)?(亦可|也可|即可|均可)"
    r"|(亦可|也可|即可|均可|可)(以)?(是|为|用|采用)?\s*文字"
    r"|可以(是|为)?文字"
    r"|应答即(可|满足)"
    r"|(无需|不需|不必|可不)(提供|附|提交)"
    r"|(可|允许)(不提供|免于提供)"
    r"|视情况(提供)?"
    r"|如有(请|可)提供"
    r"|选(填|报|附))"
)
# 动作型「报告」不算举证要求（评标报告由评委形成，不是投标人要交的材料）
EXCLUDE_PAT = re.compile(r"(评标报告|评审报告|评价报告|分析报告|容量报告|巡检报告|验证报告|评估报告)")

# 条件触发
COND_PAT = re.compile(r"(如|若|当|一旦|必要时|视.{0,6}情况)[^。；\n]{0,30}(须|应|需|要求)")

# 章节标题：只认「第X章/节/部分」与「附件N」。
# ⚠️ 不把「15. xxxx」当章节：那是条款编号，15.1/15.2 是它的从属条款，
#    当章节处理会让子条款失去归属，15.1「要提交证明文件」+15.2「可是文字」就合不起来。
HEAD_PAT = re.compile(r"^(第[一二三四五六七八九十百]+[章节部分]|[一二三四五六七八九十]+[、.]|附件\s*\d+)")

# ── 条款编号（用于把「主条款 + 从属条款」合并成一条要求）──
# 2026-11-04 用户给的中信条款是典型反例：
#   15.  证明货物或服务符合招标文件要求的文件
#   15.1 投标人应…提交证明…的响应文件
#   15.2 上述文件可以是文字资料也可以是图样、图片等资料
# 只看 15.1 →「必须提供材料」；只看 15.2 →「允许文字」。合起来才是完整要求。
# 不合并就会把 either 判成 material，逼人去补根本不缺的图。
CLAUSE_PAT = re.compile(r"^\s*(?:[（(]?(\d+)(?:\.(\d+))*(?:[）)]|\s|\.|、))")
ITEM_PAT = re.compile(r"^\s*[（(]\s*[0-9一二三四五六七八九十]+\s*[）)]")

# 与评判无关的举证（投标人自身资格类，属必交材料，单独归类）
SELF_KW = ("营业执照", "审计报告", "纳税", "社保", "信用中国", "开户许可证",
           "身份证", "学历", "资质证书", "法定代表人", "授权代表")


def read_doc(path: Path) -> list[tuple[str, str]]:
    """按 body 顺序返回 [(kind, text)]，kind ∈ {head, para, table}。

    必须保留顺序：章节归属靠它，段落切片会丢掉表格里的要求。

    ⚠️ 2026-11-06 朗维修复：原先只认 docx，招标文件是 `.txt`（由 .doc 转出的正文）
    时直接抛 `PackageNotFoundError`，S3.5 对采购文件那一侧**等于整步没跑**——
    而「营业执照 / 审计报告 / 社保 / 业绩合同 / 授权书」这些真正的举证要求都在
    采购文件里，技术需求书只有产品功能描述。表现就是清单只剩 3 条产品条款、
    缺证 0 条，看着"全过"其实最重要的一册根本没读。
    """
    if path.suffix.lower() in (".txt", ".md"):
        out: list[tuple[str, str]] = []
        for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            t = raw.strip().lstrip("\ufeff")
            if not t:
                continue
            is_head = (bool(HEAD_PAT.match(t)) and len(t) <= 40
                       and not t.endswith(("\u3002", "\uff1b", "\uff0c")))
            out.append(("head" if is_head else "para", t))
        return out

    from docx.oxml.ns import qn
    d = docx.Document(str(path))
    out: list[tuple[str, str]] = []
    for el in d.element.body.iterchildren():
        tag = el.tag.split("}")[1]
        if tag == "p":
            t = "".join(x.text or "" for x in el.iter(qn("w:t"))).strip()
            if not t:
                continue
            style = ""
            ppr = el.find(qn("w:pPr"))
            if ppr is not None:
                ps = ppr.find(qn("w:pStyle"))
                if ps is not None:
                    style = ps.get(qn("w:val")) or ""
            # 标题必须是短行：长句即使以数字开头也是正文（避免章节归属错乱）
            is_head = ("eading" in style or "标题" in style
                       or (HEAD_PAT.match(t) and len(t) <= 40 and not t.endswith(("。", "；", "，"))))
            kind = "head" if is_head else "para"
            out.append((kind, t))
        elif tag == "tbl":
            for row in el.iter(qn("w:tr")):
                cells = []
                for c in row.iter(qn("w:tc")):
                    cells.append("".join(x.text or "" for x in c.iter(qn("w:t"))).strip())
                line = " | ".join(x for x in cells if x)
                if line.strip():
                    out.append(("table", line))
    return out


def classify(line: str) -> tuple[str, str]:
    """返回 (要求形式, 理由)。

    ⚠️ 单名词不算要求：技术方案里「证书、报表、清单」是产品能力描述，不是举证要求
    （2026-11-04 实测：中信技术方案 3.6 万字，若按裸名词判会误报 38 条）。
    裸名词只在「短行 + 清单式」时才算（如「营业执照复印件；」这种资格材料清单项）。
    """
    # 先把动作型报告词剥掉，避免「形成评标报告」被判成要求提交报告
    probe_line = EXCLUDE_PAT.sub("", line)
    alt = ALT_PAT.search(probe_line)
    verb_req = bool(REQ_PAT.search(probe_line))
    bare = BARE_NOUN.search(probe_line)
    bare_req = bool(bare) and len(probe_line) <= 120   # 清单项通常很短
    need = verb_req or bare_req
    cond = COND_PAT.search(probe_line)

    if not need:
        return "no-requirement", "未提出举证要求"
    if alt and verb_req:
        return "either", "既要求证明材料，也允许以文字应答替代：%s" % alt.group(0)
    if alt:
        return "text-ok", "允许文字应答替代：%s" % alt.group(0)
    if cond:
        return "conditional", "条件触发：%s" % cond.group(0)
    return "material", "明确要求提供材料，未给替代方案"


def clause_key(line: str) -> tuple[int, ...] | None:
    """取行首条款编号，如 15. → (15,)；15.1 → (15,1)；(1) → ('item')。"""
    if ITEM_PAT.match(line):
        return (-1,)                      # 子项，跟随上一个主条款
    # 多级编号（5.4详细评审）：后面可直接接中文；单级（15.）/纯数字（2024年度）需分隔符，
    # 否则「2024年度」会被当成第 2024 条。
    m = (re.match(r"^\s*(\d+(?:\.\d+)+)[.、\s\u4e00-\u9fff]", line)
         or re.match(r"^\s*(\d+)[.、\s]", line))
    if m:
        return tuple(int(x) for x in m.group(1).split("."))
    return None


def blockify(rows: list[tuple[str, str]]) -> list[dict]:
    """把「主条款 + 其从属条款/子项」合成一个 block，供整体判定。

    2026-11-04 用户给的中信条款是反例：
        15.  证明货物或服务符合招标文件要求的文件
        15.1 投标人应…提交证明…的响应文件
        15.2 上述文件可以是文字资料也可以是图样、图片等资料
    只看 15.1 =「必须提供材料」，只看 15.2 =「允许文字」。必须合成一块才判得对。
    用编号栈实现：比栈顶更长 → 并入当前 block；同级或更短 → 出栈后开新 block。
    """
    blocks: list[dict] = []
    stack: list[tuple[int, ...]] = []
    chapter = "（文首）"
    for kind, text in rows:
        if kind == "head":
            chapter = text[:60]
            blocks.append({"kind": "chapter", "chapter": chapter})
            stack = []
            continue
        key = clause_key(text)
        if key is None or key == (-1,):
            # 清单项（短行、以；结尾）要独立成条，才能逐项核「要求提供 → 是否提供」；
            # 并进上一段会把「资格证明文件包括但不限于：营业执照…审计报告…」揉成一条，
            # 粒度粗到无法核对（2026-11-04 实测：会从 25 条掉到 8 条）。
            is_item = len(text) <= 120 and re.search(r"[；;]$", text)
            if is_item or not blocks or blocks[-1]["kind"] != "body":
                blocks.append({"kind": "body", "key": None, "chapter": chapter,
                               "lines": [text]})
            else:
                blocks[-1]["lines"].append(text)      # 真续行才并入
            continue
        while stack and not (len(stack[-1]) < len(key)):
            stack.pop()
        if stack:                                      # 有更短的父级 → 并入父 block
            blocks[-1]["lines"].append(text)
        else:
            blocks.append({"kind": "body", "key": key, "chapter": chapter, "lines": [text]})
        stack.append(key)
    return blocks


def extract(path: Path) -> dict:
    rows = read_doc(path)
    items = []
    for b in blockify(rows):
        if b.get("kind") != "body":      # chapter 块只提供上下文，不参与判定
            continue
        text = " ".join(b["lines"]).strip()
        if not (REQ_PAT.search(text) or (BARE_NOUN.search(text) and len(text) <= 120)):
            continue
        form, why = classify(text)
        items.append({
            "chapter": b.get("chapter", "（文首）"),
            "text": text if len(text) <= 400 else text[:400] + "…",
            "form": form,
            "why": why,
            "self": any(k in text for k in SELF_KW),
        })

    # 同一要求常重复出现在正文与附件，按归一化前缀去重
    seen = set()
    uniq = []
    for it in items:
        key = re.sub(r"\s+", "", it["text"])[:44]
        if key in seen:
            continue
        seen.add(key)
        uniq.append(it)
    return {"source": str(path), "total": len(uniq), "items": uniq}


FORM_LABEL = {
    "material": "必须提供材料",
    "either": "材料或文字应答皆可",
    "text-ok": "文字应答即可",
    "conditional": "条件触发",
    "no-requirement": "无要求",
}
FORM_MARK = {"material": "🔴", "either": "🟡", "text-ok": "🟢",
             "conditional": "⚪", "no-requirement": "·"}


# 「形式词」不是材料对象：拿它当探测词会得出「投标未见扫描件」这种废话
FORMAT_WORDS = {"复印件", "扫描件", "原件", "加盖公章", "证明材料", "证明文件",
                "佐证材料", "响应文件", "报告", "清单", "台账", "证书", "票据"}

# 具体材料对象（优先用它做探测）
MATERIAL_KW = ["营业执照", "审计报告", "资信证明", "纳税", "社保", "信用中国", "失信被执行人",
               "重大税收违法", "开户许可证", "基本存款账户", "身份证", "学历", "学位",
               "资质证书", "劳动合同", "授权书", "承诺函", "业绩", "合同", "检测报告",
               "认证证书", "ISO", "截图", "服务承诺", "维保方案"]


def material_probe(text: str) -> str:
    """从要求里挑一个「能拿去投标文件里搜」的具体材料词。

    不能用形式词（复印件/扫描件/原件），否则会报「投标未见扫描件」这类废话——
    2026-11-04 实测：3 条 fail 全是这么来的。
    """
    for kw in MATERIAL_KW:
        if kw in text:
            return kw
    for n in BARE_NOUN.findall(text):
        if n not in FORMAT_WORDS:
            return n
    return ""


def check_against(items: list[dict], bids: list[Path]) -> tuple[list[dict], int]:
    """拿清单核投标文件：只在 material 类上判缺失。

    ⚠️ 支持多册合并：分册投标时技术册常只留标题位，材料在商务册
    （判据「分册复核纪律」第 1 条）。只核一册必然报假缺失——2026-11-04 实测踩过。
    """
    from docx.oxml.ns import qn
    bt = ""
    for bid in bids:
        # 2026-11-06：投标侧同样允许纯文本（PDF 全文本 / 转写稿），否则分册核对时
        # 只要有一册是 .txt 就整步崩，缺证数直接失真。
        if bid.suffix.lower() in (".txt", ".md"):
            bt += "\n" + bid.read_text(encoding="utf-8", errors="ignore")
            continue
        b = docx.Document(str(bid))
        bt += "\n".join(p.text for p in b.paragraphs)
        for tb in b.tables:
            for r in tb.rows:
                bt += "\n" + " | ".join(c.text for c in r.cells)
    bid_norm = re.sub(r"\s+", "", bt)

    missing = 0
    for it in items:
        if it["form"] != "material":
            it["provided"] = "n/a"
            continue
        probe = material_probe(it["text"])
        # 「或」连接的等价材料（如《开户许可证》…或《银发2019(41)号》规定的
        # 《基本存款账户信息》）任一提供即合规。2026-11-04 中债竞品实测：
        # 只搜第一个词会报「未见开户许可证」，但投标人按规定交的是等价材料。
        alts = [kw for kw in MATERIAL_KW if kw in it["text"]]
        if "或" in it["text"] and len(alts) > 1:
            hit = next((kw for kw in alts if kw in bid_norm), "")
            ok = bool(hit)
            it["equivalents"] = alts
            if hit:
                probe = hit
        else:
            ok = probe in bid_norm if probe else False
        it["provided"] = "yes" if ok else "no"
        it["probe"] = probe
        if not probe:
            it["provided"] = "unknown"
        if not ok and probe:
            missing += 1
    return items, missing


def main() -> int:
    ap = argparse.ArgumentParser(description="举证要求清单提取（通读式）")
    ap.add_argument("rfp", help="招标文件 docx")
    ap.add_argument("--against", nargs="*", default=[],
                    help="投标文件 docx（可多册，分册时把两册都传进来合并核对）")
    ap.add_argument("--only-material", action="store_true", help="只输出必须提供材料类")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    rfp = Path(a.rfp)
    if not rfp.exists():
        sys.stderr.write("找不到招标文件：%s\n" % rfp)
        return 2

    data = extract(rfp)
    items = data["items"]

    missing = 0
    if a.against:
        paths = [Path(x) for x in a.against]
        for p in paths:
            if not p.exists():
                sys.stderr.write("找不到投标文件：%s\n" % p)
                return 2
        items, missing = check_against(items, paths)

    if a.json:
        print(json.dumps({"source": data["source"], "missing": missing, "items": items},
                         ensure_ascii=False, indent=1))
        return 1 if missing else 0

    by_form: dict[str, int] = {}
    for it in items:
        by_form[it["form"]] = by_form.get(it["form"], 0) + 1

    print("=" * 72)
    print("举证要求清单 · %s" % rfp.name)
    print("=" * 72)
    print("共 %d 条（%s）" % (
        len(items), "／".join("%s %d" % (FORM_LABEL.get(k, k), v) for k, v in
                             sorted(by_form.items(), key=lambda x: -x[1]))))
    print("\n口径：只有「必须提供材料」类且投标文件未提供，才算问题；")
    print("      「材料或文字应答皆可」「文字应答即可」两类，提供与否都不判缺证。\n")

    cur = None
    for it in items:
        if a.only_material and it["form"] != "material":
            continue
        if it["chapter"] != cur:
            cur = it["chapter"]
            print("\n【%s】" % cur)
        mark = FORM_MARK.get(it["form"], "·")
        tail = ""
        if it.get("provided") == "yes":
            tail = "  → 投标已提供（%s）" % it.get("probe", "")
            if it.get("equivalents"):
                tail += "　〔等价材料二选一：%s〕" % " / ".join(it["equivalents"])
        elif it.get("provided") == "no":
            tail = "  → ❌ 投标未见「%s」" % it.get("probe", "")
        print("  %s [%s] %s" % (mark, FORM_LABEL.get(it["form"], it["form"]), it["text"][:150]))
        if it["form"] in ("either", "text-ok", "conditional"):
            print("      ↳ %s" % it["why"][:120])
        if tail:
            print("      %s" % tail)

    print("\n" + "-" * 72)
    if a.against:
        print("对照结论：必须提供材料类中，投标文件未找到 %d 条" % missing)
        print("（未找到 ≠ 一定缺，需回原文看图/附件；但必须先逐条核，不许跳过）")
    else:
        print("提示：加 --against 投标文件 可直接对照是否提供")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
