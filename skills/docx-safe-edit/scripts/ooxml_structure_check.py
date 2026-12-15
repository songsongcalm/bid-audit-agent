#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:docx-safe-edit
# ⛔ 归属 skill：`docx-safe-edit`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(docx-safe-edit)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""
ooxml_structure_check.py — docx 结构合法性预检（防「Word 拒绝打开 / 提示修复」）

为什么需要它：
  `docx-toolkit/scripts/docx_audit.py` 查的是「排版质量」（标题样式 / 编号 / 表格线 / 空白页），
  **查不出 OOXML 元素顺序违规与重复元素**——这类问题体检全绿，但 Word 会弹「无法读取的内容」
  或直接进入修复流程。本脚本补这个盲区：用 schema 规定的子元素顺序逐段核对。

覆盖检查：
  E1  w:pPr   子元素顺序违规
  E2  w:pPr   重复子元素（两个 numPr / 两个 pBdr …）
  E3  w:rPr   子元素顺序违规
  E4  w:tblPr 子元素顺序违规
  E5  w:tblPr 重复子元素（★ python-docx 手插 tblW 最常踩：自带一个又插一个）
  E6  w:tcPr  子元素顺序 / 重复
  E7  numbering.xml：abstractNum 必须全部排在 num 之前
  E8  numbering.xml：lvlText 占位符最大序号 ≠ ilvl+1（编号错位）
  E9  numbering.xml：num 引用的 abstractNumId 不存在（悬空引用）
  E10 document.xml 用的 numId 在 numbering.xml 中未定义（编号不显示）
  E11 图片引用完整性（★ 2026-09-17 实战：页眉图片红叉「无法显示该图片」——
      重打包时漏了 header1.xml.rels 且 blip 的 r:embed 被剥掉。检查：
      ① 各部件(document/header/footer/footnotes/endnotes)的 r:embed/r:id 引用
        必须能在自己的 word/_rels/<部件>.rels 中找到；
      ② <a:blip> 内没有 r:embed = 红叉图（Word 显示「无法显示该图片」）；
      ③ 引用的 media 目标文件必须存在于包内。

用法：
  PY=/Users/liqiang/.workbuddy/binaries/python/envs/default/bin/python
  $PY ooxml_structure_check.py <文件.docx> [--json]

退出码：0 = 无 E 级问题；1 = 有问题（可作交付前闸门）。
零第三方依赖，系统 python3 亦可运行。

现象 → 根因 → 解法（实战来源 2026-09-16 生成 POC 文档）：
  现象：体检报告全绿，但手工插入的 pBdr / tblW 让 Word 报「无法读取的内容」。
  根因：用 lxml 直接 append/addnext 塞元素，绕过了 python-docx 的顺序感知插入；
        且 python-docx 建表时已写入一个 w:tblW，再插一个 → 两个 tblW → schema 违规。
  解法：① 插入前先删同名元素；② 按本脚本内置的顺序表插入（见 ORDER 常量）。
"""
import json
import sys
import zipfile
from xml.etree import ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

# ── 各属性元素在 schema（ECMA-376）中的规定子元素顺序 ──
ORDER = {
    "pPr": ["pStyle", "keepNext", "keepLines", "pageBreakBefore", "framePr",
            "widowControl", "numPr", "suppressLineNumbers", "pBdr", "shd", "tabs",
            "suppressAutoHyphens", "kinsoku", "wordWrap", "overflowPunct", "topLinePunct",
            "autoSpaceDE", "autoSpaceDN", "bidi", "adjustRightInd", "snapToGrid",
            "spacing", "ind", "contextualSpacing", "mirrorIndents", "suppressOverlap",
            "jc", "textDirection", "textAlignment", "textboxTightWrap", "outlineLvl",
            "divId", "cnfStyle", "rPr", "sectPr", "pPrChange"],
    "rPr": ["rStyle", "rFonts", "b", "bCs", "i", "iCs", "caps", "smallCaps", "strike",
            "dstrike", "outline", "shadow", "emboss", "imprint", "noProof", "snapToGrid",
            "vanish", "webHidden", "color", "spacing", "w", "kern", "position", "sz",
            "szCs", "highlight", "u", "effect", "bdr", "shd", "fitText", "vertAlign",
            "rtl", "cs", "em", "lang", "eastAsianLayout", "specVanish", "oMath",
            "rPrChange"],
    "tblPr": ["tblStyle", "tblpPr", "tblOverlap", "bidiVisual", "tblStyleRowBandSize",
              "tblStyleColBandSize", "tblW", "jc", "tblCellSpacing", "tblInd",
              "tblBorders", "shd", "tblLayout", "tblCellMar", "tblLook", "tblCaption",
              "tblDescription", "tblPrChange"],
    "tcPr": ["cnfStyle", "tcW", "gridSpan", "hMerge", "vMerge", "tcBorders", "shd",
             "noWrap", "tcMar", "textDirection", "tcFitText", "vAlign", "hideMark",
             "cellIns", "cellDel", "cellMerge", "tcPrChange"],
    "trPr": ["cnfStyle", "divId", "gridBefore", "gridAfter", "wBefore", "wAfter",
             "cantSplit", "trHeight", "tblHeader", "tblCellSpacing", "jc", "hidden",
             "ins", "del", "trPrChange"],
}
# 检查深度：只查这些属性元素（避免把样式表里的继承属性误报）
CHECK_TAGS = list(ORDER.keys())


def tag(el):
    t = el.tag
    return t.split("}")[-1] if "}" in t else t


def check_container(el, path, issues, tag_name):
    """核对一个属性容器的子元素顺序与重复"""
    order = ORDER[tag_name]
    kids = [tag(c) for c in el]
    known = [k for k in kids if k in order]
    idx = [order.index(k) for k in known]
    if idx != sorted(idx):
        # 找出倒序处的具体元素
        bad = []
        for i in range(1, len(idx)):
            if idx[i] < idx[i - 1]:
                bad.append(f"{known[i - 1]}→{known[i]}")
        issues.append(("E" + ("1" if tag_name == "pPr" else
                              "3" if tag_name == "rPr" else
                              "4" if tag_name == "tblPr" else "6"),
                       f"{path} <w:{tag_name}> 子元素顺序违规：{'、'.join(bad)}  （实际序列：{kids}）"))
    dup = sorted({k for k in kids if kids.count(k) > 1})
    if dup:
        code = "E2" if tag_name == "pPr" else ("E5" if tag_name == "tblPr" else "E6")
        issues.append((code, f"{path} <w:{tag_name}> 出现重复子元素：{'、'.join(dup)}  （实际序列：{kids}）"))


def walk(el, path, issues):
    for child in el:
        t = tag(child)
        cpath = f"{path}/{t}" if t in ("body", "p", "tbl", "tr", "tc") else path
        if t in CHECK_TAGS:
            check_container(child, path, issues, t)
        walk(child, cpath, issues)


def check_file(fp):
    issues = []
    try:
        z = zipfile.ZipFile(fp)
    except Exception as e:
        return [("E0", f"不是合法的 zip/docx：{e}")], {}
    names = z.namelist()
    if "word/document.xml" not in names:
        return [("E0", "缺少 word/document.xml（不是 docx）")], {}

    stats = {"paragraphs": 0, "tables": 0, "numIds": 0}

    # ── document.xml ──
    doc = ET.fromstring(z.read("word/document.xml"))
    body = doc.find(W + "body")
    stats["paragraphs"] = len(list(body.iter(W + "p")))
    stats["tables"] = len(list(body.iter(W + "tbl")))
    walk(body, "document", issues)

    # ── numbering.xml ──
    abs_ids, num_map, lvl_map = set(), {}, {}
    if "word/numbering.xml" in names:
        nb = ET.fromstring(z.read("word/numbering.xml"))
        seen_num = False
        for ch in nb:
            t = tag(ch)
            if t == "abstractNum":
                if seen_num:
                    issues.append(("E7", "numbering.xml：abstractNum 出现在 num 之后 —— schema 要求所有 "
                                         "abstractNum 必须排在全部 num 之前（新增编号时易踩）"))
                aid = ch.get(W + "abstractNumId")
                abs_ids.add(aid)
                lvls = {}
                for lvl in ch.findall(W + "lvl"):
                    il = int(lvl.get(W + "ilvl") or 0)
                    lt = lvl.find(W + "lvlText")
                    nf = lvl.find(W + "numFmt")
                    lvls[il] = (nf.get(W + "val") if nf is not None else "decimal",
                                lt.get(W + "val") if lt is not None else None)
                lvl_map[aid] = lvls
            elif t == "num":
                seen_num = True
                nid = ch.get(W + "numId")
                ref = ch.find(W + "abstractNumId")
                num_map[nid] = ref.get(W + "val") if ref is not None else None
        for nid, aid in num_map.items():
            if aid not in abs_ids:
                issues.append(("E9", f"numbering.xml：numId={nid} 引用的 abstractNumId={aid} 不存在（悬空引用）"))
        for aid, lvls in lvl_map.items():
            for il, (nf, lt) in lvls.items():
                # 项目符号 / 无编号级别不适用占位符规则（bullet 的 lvlText 是字形字符，如 \uf0b7）
                if nf in ("bullet", "none") or not lt:
                    continue
                nums = [int(x) for x in __import__("re").findall(r"%(\d+)", lt)]
                mx = max(nums) if nums else 0
                if mx != il + 1:
                    issues.append(("E8", f"numbering.xml：abstractNumId={aid} ilvl={il} "
                                         f"numFmt={nf} lvlText={lt!r} 占位符最大={mx}，应为 {il + 1} → 编号错位"))

    # ── 引用完整性：document.xml 段落 + styles.xml 样式 引用的 numId 必须已定义 ──
    used = set()
    for el in body.iter(W + "numId"):
        v = el.get(W + "val")
        if v and v != "0":
            used.add(v)
    if "word/styles.xml" in names:
        stx = ET.fromstring(z.read("word/styles.xml"))
        for st in stx.findall(W + "style"):
            for el in st.iter(W + "numId"):
                v = el.get(W + "val")
                if v and v != "0":
                    used.add(v)
    stats["numIds"] = len(used)
    for v in sorted(used):
        if v not in num_map:
            issues.append(("E10", f"引用了 numId={v}（段落或标题样式），但 numbering.xml 中未定义 "
                                  f"→ 编号不会显示"))
    # ── E11 图片引用完整性（document/header/footer/footnotes/endnotes 全查）──
    check_image_refs(z, names, issues)
    return issues, stats


def check_image_refs(z, names, issues):
    """E11 图片引用完整性：各部件的 r:embed/r:id 必须在自身 rels 中可解析；
    <a:blip> 无 r:embed = Word 红叉「无法显示该图片」。"""
    import re as _re
    parts = [n for n in names if _re.match(
        r"word/(document|header\d*|footer\d*|footnotes|endnotes)\.xml$", n)]
    for part in parts:
        xml = z.read(part).decode("utf-8", "ignore")
        rels_name = f"word/_rels/{part.split('/')[-1]}.rels"
        rels_xml = z.read(rels_name).decode("utf-8", "ignore") if rels_name in names else None
        targets = dict(_re.findall(r'Id="(rId\d+)"[^>]*Target="([^"]+)"', rels_xml or "")) \
            if rels_xml else {}
        refs = set(_re.findall(r'r:(?:embed|id|link)="(rId\d+)"', xml))
        where = part.split("/")[-1]
        for rid in sorted(refs):
            if rid not in targets:
                issues.append(("E11", f"{where}：引用 {rid} 但 {rels_name} 中未定义"
                                      f"（rels 文件{'整个缺失' if rels_xml is None else '缺条目'}）"
                                      f" → 图片/对象红叉"))
            else:
                tgt = targets[rid]
                if tgt.startswith("media/") and f"word/{tgt}" not in names:
                    issues.append(("E11", f"{where}：{rid} → {tgt} 在包内不存在 → 图片红叉"))
        # blip 缺 r:embed：drawing 还在但图片关系被剥掉 = 每处都显示「无法显示该图片」
        n_blip = xml.count("<a:blip")
        n_embed = len(_re.findall(r"<a:blip[^>]*r:embed", xml))
        if n_blip > n_embed:
            issues.append(("E11", f"{where}：{n_blip - n_embed} 个 <a:blip> 没有 r:embed 属性"
                                  f"（drawing 还在、图片关系被剥掉）→ Word 显示红叉"
                                  f"「无法显示该图片」，典型于重打包时漏建该部件的 .rels"))


DESC = {
    "E0": "文件不可读",
    "E1": "w:pPr 顺序违规",
    "E2": "w:pPr 重复子元素",
    "E3": "w:rPr 顺序违规",
    "E4": "w:tblPr 顺序违规",
    "E5": "w:tblPr 重复子元素",
    "E6": "w:tcPr 顺序/重复",
    "E7": "abstractNum 顺序违规",
    "E8": "编号占位符错位",
    "E9": "编号悬空引用",
    "E10": "numId 未定义",
}


def main():
    import argparse
    ap = argparse.ArgumentParser(
        description="DOCX OOXML 结构合法性预检（元素顺序/重复元素/编号引用）",
        epilog="退出码：0 = 合法；1 = 有问题（可作交付前闸门）")
    ap.add_argument("docx", help="待检查的 .docx 文件")
    ap.add_argument("--json", action="store_true", help="机器可读 JSON 输出")
    _a = ap.parse_args()
    fp, as_json = _a.docx, _a.json
    issues, stats = check_file(fp)

    if as_json:
        print(json.dumps({"file": fp,
                          "issues": [{"code": c, "desc": DESC.get(c, ""), "detail": d} for c, d in issues],
                          "stats": stats}, ensure_ascii=False, indent=2))
        return 1 if issues else 0

    print("=" * 70)
    print(f"OOXML 结构合法性预检  ·  {fp.split('/')[-1]}")
    if stats:
        print(f"统计: 段落={stats['paragraphs']}  表格={stats['tables']}  引用numId={stats['numIds']}")
    print("=" * 70)
    if not issues:
        print("\n✅ 未发现结构问题（元素顺序 / 重复元素 / 编号完整性均合法）")
        print("   注意：本脚本只查「Word 能否正常打开」；排版质量请另跑 docx_audit.py")
        return 0
    by = {}
    for c, d in issues:
        by.setdefault(c, []).append(d)
    for c in sorted(by):
        print(f"\n[{c} {DESC.get(c, '')}] {len(by[c])} 项")
        for d in by[c][:30]:
            print("   ·", d)
        if len(by[c]) > 30:
            print(f"   …另有 {len(by[c]) - 30} 项")
    print("\n" + "=" * 70)
    print(f"结论: 发现 {len(issues)} 项结构问题 —— 交付前必须修（Word 可能报「无法读取的内容」）")
    print("修法：用 lxml 插元素时 ①先删同名元素 ②按 schema 顺序插入（见本脚本 ORDER 常量）")
    print("=" * 70)
    return 1


if __name__ == "__main__":
    sys.exit(main())
