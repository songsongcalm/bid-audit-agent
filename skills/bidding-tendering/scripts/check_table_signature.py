#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""
check_table_signature.py · 成品表 ↔ 源模板表「格式签名」逐项比对

为什么需要它（2026-11-27 中行维保简历表连否四轮，根因只有一个）
    用户原话（按时间）：
      「简历那里问题还是很多啊，你直接用中行的逻辑排版不行吗，怎么还加粗加了底纹这些」
      「表格应该文字居中，无缩进，1.25 倍行距啊」「表格不要超过页面选择根据窗口自动调整」
      「人员的简历表格你是不是不是直接复制过来的，内部的线不能自由调整了呢，导致很丑，
        下面的一调整上面的也跟着动」
      「记住这个原则，有可以复用的直接复用就行了，不要自己画，不准确还容易出问题」
    四轮否决的共同根因 = **表格是自建的，不是从源模板复制 XML 来的**。
    自建表在 Word 里的症状可以机械识别：`tblGrid` 列宽序列 / `tblBorders` 线型 /
    每格 `tcW` 与 `gridSpan` 分布 / `shd`·`b` 出现位置 与源表对不上。

    ⛔ 本脚本**不做绝对规格判定**（不要求 tblLayout=fixed、不要求 tcW 等于 gridCol 之和）：
       2026-12-04 实测把「tblLayout 缺失」「tcW≠gridCol 之和」当判据，在用户已认可的
       工银瑞信定稿上误报 678 处 —— 那是自创标准。**判据只能是「与源表逐项相等」。**

三步口径（与 `references/bid-framework-from-tender.md` §八② 同源）
    S1 结构层（必等）：列数 / tblGrid 列宽序列 / tblW(type,w) / tblBorders 各边(val,sz) /
                      jc / tblLayout 类型 / 首行 tblHeader
    S2 版式层（必等）：逐格 (gridSpan, tcW(type,w), vAlign, 有无底纹 shd, 有无加粗 b)
                      —— 比对到两侧行数的较小值，**丢一行不会漏检版式**
    S3 行数（仅提示）：行数不等不算错（内容多少本就不同），但会列出来，防止拿错源表

用法
    PY=~/.workbuddy/binaries/python/envs/default/bin/python
    S=~/.workbuddy/skills/bidding-tendering/scripts

    # ① 全量：成品里每张表按序号对源模板同序号表
    $PY $S/check_table_signature.py 成品.docx --ref 源模板.docx

    # ② 只查人员简历那一张（成品第 3 张 ↔ 源第 2 张）
    $PY $S/check_table_signature.py 成品.docx --ref 源模板.docx --map 3=2

    # ③ 列宽按占比容忍（Word 重存会微调 twip；默认 ±6 twip，相对差 >0.5% 才报）
    $PY $S/check_table_signature.py 成品.docx --ref 源模板.docx --tol 12

    # ④ 机器可读
    $PY $S/check_table_signature.py 成品.docx --ref 源.docx --json

退出码：0 全等 ｜ 1 有 S1/S2 不等 ｜ 2 参数/文件错误
"""
import argparse
import json
import os
import sys

try:
    from docx import Document
    from docx.oxml.ns import qn
except ImportError:
    sys.stderr.write("需要 python-docx：用 ~/.workbuddy/binaries/python/envs/default/bin/python 运行\n")
    raise

EDGES = ("top", "left", "bottom", "right", "insideH", "insideV")


def _int(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def table_sig(tbl):
    """返回一张表的格式签名 dict。"""
    tblPr = tbl.find(qn("w:tblPr"))

    def pr_child(tag):
        return tblPr.find(qn("w:" + tag)) if tblPr is not None else None

    w = pr_child("tblW")
    lay = pr_child("tblLayout")
    jc = pr_child("jc")
    bd = pr_child("tblBorders")
    borders = {}
    for e in EDGES:
        el = bd.find(qn("w:" + e)) if bd is not None else None
        borders[e] = None if el is None else (el.get(qn("w:val")), _int(el.get(qn("w:sz"))))

    grid = []
    tg = tbl.find(qn("w:tblGrid"))
    if tg is not None:
        grid = [_int(g.get(qn("w:w"))) for g in tg.findall(qn("w:gridCol"))]

    rows = tbl.findall(qn("w:tr"))
    first_tr = rows[0] if rows else None
    header = False
    if first_tr is not None:
        trPr = first_tr.find(qn("w:trPr"))
        header = trPr is not None and trPr.find(qn("w:tblHeader")) is not None

    cells = []
    for tr in rows:
        row = []
        for tc in tr.findall(qn("w:tc")):
            tcPr = tc.find(qn("w:tcPr"))
            span = 1
            tcw = None
            valign = None
            shd = None
            if tcPr is not None:
                gs = tcPr.find(qn("w:gridSpan"))
                if gs is not None:
                    span = _int(gs.get(qn("w:val")), 1)
                we = tcPr.find(qn("w:tcW"))
                if we is not None:
                    tcw = (we.get(qn("w:type")), _int(we.get(qn("w:w"))))
                va = tcPr.find(qn("w:vAlign"))
                if va is not None:
                    valign = va.get(qn("w:val"))
                sh = tcPr.find(qn("w:shd"))
                if sh is not None and sh.get(qn("w:fill")) not in (None, "auto", "FFFFFF"):
                    shd = sh.get(qn("w:fill"))
            bold = any(r.find(".//" + qn("w:b")) is not None for r in tc.findall(".//" + qn("w:r")))
            row.append({"span": span, "tcw": tcw, "valign": valign, "shd": shd, "bold": bold})
        cells.append(row)

    return {
        "rows": len(rows),
        "cols": max([sum(c["span"] for c in row) for row in cells], default=0),
        "tbl_w": (w.get(qn("w:type")), _int(w.get(qn("w:w")))) if w is not None else None,
        "tbl_layout": lay.get(qn("w:type")) if lay is not None else None,
        "jc": jc.get(qn("w:val")) if jc is not None else None,
        "borders": borders,
        "grid": grid,
        "header": header,
        "cells": cells,
    }


def _twip_eq(a, b, tol):
    return a is not None and b is not None and abs(a - b) <= tol


def cmp_table(i, ref_i, got, exp, tol):
    """比对两张表，返回 (S1 差异列表, S2 差异列表, 行数提示)。"""
    s1, s2 = [], []

    if got["cols"] != exp["cols"]:
        s1.append("列数 %s→%s" % (exp["cols"], got["cols"]))
    if got["rows"] != exp["rows"]:
        s2.append("行数 %s→%s（不算错，确认源表选对没）" % (exp["rows"], got["rows"]))

    # tblGrid：长度 + 逐列
    if len(got["grid"]) != len(exp["grid"]):
        s1.append("tblGrid 列数 %d→%d" % (len(exp["grid"]), len(got["grid"])))
    else:
        bad = [(k + 1, exp["grid"][k], got["grid"][k])
               for k in range(len(exp["grid"])) if not _twip_eq(got["grid"][k], exp["grid"][k], tol)]
        if bad:
            s1.append("tblGrid 列宽不符 %s" % bad[:4])

    if got["tbl_w"] != exp["tbl_w"] and not (
            got["tbl_w"] and exp["tbl_w"] and got["tbl_w"][0] == exp["tbl_w"][0]
            and _twip_eq(got["tbl_w"][1], exp["tbl_w"][1], tol)):
        s1.append("tblW %s→%s" % (exp["tbl_w"], got["tbl_w"]))
    if got["tbl_layout"] != exp["tbl_layout"]:
        s1.append("tblLayout %s→%s" % (exp["tbl_layout"], got["tbl_layout"]))
    if got["jc"] != exp["jc"]:
        s1.append("表 jc %s→%s" % (exp["jc"], got["jc"]))
    if got["header"] != exp["header"]:
        s1.append("首行 tblHeader %s→%s" % (exp["header"], got["header"]))
    for e in EDGES:
        g, x = got["borders"][e], exp["borders"][e]
        same = (g is None and x is None) or (
            g and x and g[0] == x[0] and abs(g[1] - x[1]) == 0)
        if not same:
            s1.append("边框 %s %s→%s" % (e, x, g))

    # 版式层：逐格
    n = min(got["rows"], exp["rows"])
    for r in range(n):
        gc, ec = got["cells"][r], exp["cells"][r]
        if len(gc) != len(ec):
            s2.append("第%d行 单元格数 %d→%d" % (r + 1, len(ec), len(gc)))
            continue
        for c in range(len(ec)):
            g, x = gc[c], ec[c]
            if g["span"] != x["span"]:
                s2.append("第%d行第%d格 gridSpan %s→%s" % (r + 1, c + 1, x["span"], g["span"]))
            gt, xt = g["tcw"], x["tcw"]
            if (gt is None) != (xt is None) or (
                    gt and xt and (gt[0] != xt[0] or not _twip_eq(gt[1], xt[1], tol))):
                s2.append("第%d行第%d格 tcW %s→%s" % (r + 1, c + 1, xt, gt))
            if g["valign"] != x["valign"]:
                s2.append("第%d行第%d格 vAlign %s→%s" % (r + 1, c + 1, x["valign"], g["valign"]))
            if (g["shd"] is None) != (x["shd"] is None):
                s2.append("第%d行第%d格 底纹 %s→%s（源表%s底纹，成品%s）" % (
                    r + 1, c + 1, x["shd"], g["shd"],
                    "有" if x["shd"] else "无", "多加了" if g["shd"] else "丢了"))
            if g["bold"] != x["bold"]:
                s2.append("第%d行第%d格 加粗 %s→%s" % (r + 1, c + 1, x["bold"], g["bold"]))
    return s1, s2


def main():
    ap = argparse.ArgumentParser(description="成品表 ↔ 源模板表 格式签名比对")
    ap.add_argument("docx", help="成品 .docx")
    ap.add_argument("--ref", required=True, help="源模板 .docx（格式唯一真源）")
    ap.add_argument("--map", default="", help="表序号映射 成品=源，逗号分隔，如 3=2,4=3；默认按序号 1:1")
    ap.add_argument("--tol", type=int, default=6, help="列宽/表宽容忍 twip（默认 6）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--max-report", type=int, default=6, help="每张表最多列几条差异")
    args = ap.parse_args()

    for p in (args.docx, args.ref):
        if not os.path.isfile(p):
            sys.stderr.write("文件不存在：%s\n" % p)
            return 2

    got_doc, ref_doc = Document(args.docx), Document(args.ref)
    got_tbls = [table_sig(t._tbl) for t in got_doc.tables]
    ref_tbls = [table_sig(t._tbl) for t in ref_doc.tables]

    mapping = []
    if args.map:
        for item in args.map.split(","):
            item = item.strip()
            if not item:
                continue
            a, _, b = item.partition("=")
            mapping.append((_int(a), _int(b)))
    else:
        mapping = [(i + 1, i + 1) for i in range(min(len(got_tbls), len(ref_tbls)))]

    results, n_fail = [], 0
    for gi, ri in mapping:
        if not (1 <= gi <= len(got_tbls) and 1 <= ri <= len(ref_tbls)):
            results.append({"out": gi, "ref": ri, "error": "序号越界（成品 %d 张 / 源 %d 张）"
                            % (len(got_tbls), len(ref_tbls))})
            n_fail += 1
            continue
        s1, s2 = cmp_table(gi, ri, got_tbls[gi - 1], ref_tbls[ri - 1], args.tol)
        hard = [x for x in s2 if "行数" not in x]     # 行数只提示，不算硬伤
        ok = not s1 and not hard
        n_fail += 0 if ok else 1
        results.append({"out": gi, "ref": ri, "ok": ok, "s1": s1, "s2": s2,
                        "rows": (ref_tbls[ri - 1]["rows"], got_tbls[gi - 1]["rows"]),
                        "cols": got_tbls[gi - 1]["cols"]})

    if args.json:
        print(json.dumps({"docx": args.docx, "ref": args.ref, "ok": n_fail == 0,
                          "fail": n_fail, "tables": results}, ensure_ascii=False, indent=1))
        return 0 if n_fail == 0 else 1

    print("表格签名比对 · 成品 ↔ 源模板")
    print("成品：%s（%d 张表）" % (os.path.basename(args.docx), len(got_tbls)))
    print("源表：%s（%d 张表）" % (os.path.basename(args.ref), len(ref_tbls)))
    print("─" * 78)
    for r in results:
        if r.get("error"):
            print("❌ 成品表%-3d ↔ 源表%-3d  %s" % (r["out"], r["ref"], r["error"]))
            continue
        mark = "✅" if r["ok"] else "❌"
        print("%s 成品表%-3d ↔ 源表%-3d  %d 行 × %d 列  行数 %d→%d"
              % (mark, r["out"], r["ref"], r["rows"][1], r["cols"], r["rows"][0], r["rows"][1]))
        for x in r["s1"][:args.max_report]:
            print("     S1 %s" % x)
        for x in [y for y in r["s2"] if "行数" not in y][:args.max_report]:
            print("     S2 %s" % x)
        for x in [y for y in r["s2"] if "行数" in y]:
            print("     ·  %s" % x)
    print("─" * 78)
    if n_fail:
        print("\n❌ %d 张表格式签名与源模板不等 —— 这张表不是复制源 XML 来的（自建表）。" % n_fail)
        print("   正解：删掉自建表，从源模板整表复制 XML 后再逐格填内容；")
        print("   ⛔ 不要靠调边框/字号去「凑」，用户看的是拖线的行为，调不出来。")
        print("   口径见 references/bid-framework-from-tender.md §八② 与 §八·表格复制")
    else:
        print("\n✅ 已比对 %d 张表，格式签名与源模板全等。" % len(results))
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
