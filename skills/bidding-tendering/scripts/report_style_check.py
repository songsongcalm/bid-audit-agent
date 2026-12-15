#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""
report_style_check.py · 检查报告样式一致性闸门

用途
    校验一份「投标/审标检查报告 HTML」是否源自唯一模板
    （bidding-tendering/assets/review-report-template.html），
    防止每次现写 CSS 导致「格式和样式每次都不一样」。

判据（P0 = 必须修，P1 = 建议修）
    P0-1 样式块与模板不同源（哈希不符）—— 逐行指出差异规则
    P0-2 出现模板未定义的 class（多半是自造类名）
    P0-3 出现模板未定义的 CSS 变量（多半是自配色板）
    P0-4 残留未替换占位符 {{...}}
    P0-5 必需结构缺失（报告头 / KPI 行 / 结论块 / 页脚）
    P0-6 标签不配平
    P0-7 整改清单序号重复或正文「见清单X」指向不存在的条目
         （序号必须唯一递增；禁止拿定级图标①必须②建议当条目编号用，
           否则正文交叉引用指错条，读者无法逐行自查）
    P1-1 内联 style 里上色（应改用 class）
    P1-2 正文出现模板色板之外的硬编码色值
    P1-3 使用 <i>/<em> 斜体（投标报告体系不用斜体）
    P1-4 整改清单序号未用连续圈码

用法
    python3 report_style_check.py <报告.html> [更多.html ...]
    python3 report_style_check.py <报告.html> --json
    python3 report_style_check.py <报告.html> --template /path/to/template.html

退出码：有 P0 → 1；仅 P1 或无问题 → 0
"""
import argparse
import difflib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_TPL = os.path.normpath(
    os.path.join(HERE, "..", "assets", "review-report-template.html")
)

REQUIRED_CLASSES = {
    "rpt-head": "报告头",
    "kpi-row": "KPI 总览行",
    "verdict": "一句话结论",
    "foot": "页脚",
}

STYLE_RE = re.compile(r"<style[^>]*>(.*?)</style>", re.S | re.I)
COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
CLASS_ATTR_RE = re.compile(r'class\s*=\s*"([^"]*)"', re.I)
VAR_DEF_RE = re.compile(r"(--[A-Za-z0-9_-]+)\s*:")
VAR_USE_RE = re.compile(r"var\(\s*(--[A-Za-z0-9_-]+)")
STYLE_ATTR_RE = re.compile(r'style\s*=\s*"([^"]*)"', re.I)
HEX_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b")
# P1-2 专用：只认「上色语境」里的色值（HTML 颜色属性 / 行内色属性）。
# 为什么不能裸扫 #xxx：正文里「#」+数字是**编号类引用**的常见写法
# （「段 #140–#143」「# 主要指标」「偏离表 R53 #」），裸扫会把段落序号
# 当成十六进制色值 → 2026-10-10 国开证券第三轮报告实测 6 处全为误报。
# 内联 style 上色由 P1-1 单独负责，这里不再重复扫。
STRAY_COLOR_RE = re.compile(
    r'(?:^|[\s"\';(])(?:color|bgcolor|fill|stroke|background)'
    r'\s*[=:]\s*["\']?\s*(#[0-9a-fA-F]{3,8})\b',
    re.I,
)
PLACEHOLDER_RE = re.compile(r"\{\{\s*[A-Za-z0-9_]+\s*\}\}")
COLOR_PROP_RE = re.compile(r"(color|background|border|box-shadow|fill|stroke)", re.I)


def read(path):
    with open(path, encoding="utf-8", errors="ignore") as f:
        return f.read()


def norm_css(css: str) -> str:
    """归一化 CSS：去注释、压缩空白，用于同源比对。"""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    css = re.sub(r"\s+", " ", css)
    css = re.sub(r"\s*([{}:;,>])\s*", r"\1", css)
    return css.strip()


def split_rules(css: str):
    """把归一化后的 CSS 拆成 规则块 列表，便于逐条 diff。"""
    out = []
    for m in re.finditer(r"(?:@media[^{]*\{|)([^{}@]+)\{([^{}]*)\}", css):
        sel = m.group(1).strip()
        body = m.group(2).strip()
        if not sel:
            continue
        for decl in body.split(";"):
            decl = decl.strip()
            if decl:
                out.append(f"{sel} {{ {decl} }}")
    return out


def collect_classes(html: str):
    s = set()
    for m in CLASS_ATTR_RE.finditer(html):
        for t in m.group(1).split():
            s.add(t)
    return s


def check_one(path, tpl_css_norm, tpl_classes, tpl_vars, tpl_hex, is_template=False):
    res = {"file": path, "p0": [], "p1": [], "ok": []}
    if not os.path.exists(path):
        res["p0"].append(f"文件不存在：{path}")
        return res
    html = read(path)
    # 结构化检查一律基于「去 HTML 注释」的版本：
    # 模板注释里含有组件示例标签，会干扰标签配平、内联色值与样式块截取。
    # 而 class 白名单收集仍用原文件 —— 注释里的示例写法正是规范写法，应纳入白名单。
    clean = COMMENT_RE.sub("", html)

    # ---- P0-1 样式块同源 ----
    m = STYLE_RE.search(clean)
    if not m:
        res["p0"].append("P0-1 产物没有 <style> 块 —— 未从模板复制，样式必定漂移")
        prod_css = ""
        prod_norm = ""
    else:
        prod_css = m.group(1)
        prod_norm = norm_css(prod_css)
        if prod_norm == tpl_css_norm:
            res["ok"].append("样式块与模板同源（哈希一致）✅")
        else:
            diff = list(
                difflib.unified_diff(
                    split_rules(tpl_css_norm),
                    split_rules(prod_norm),
                    lineterm="",
                    n=0,
                )
            )
            detail = [d for d in diff if d.startswith(("+", "-")) and not d.startswith(("+++", "---"))]
            head = detail[:8]
            res["p0"].append(
                "P0-1 样式块与模板**不同源**，共 %d 处规则差异；请从模板重新复制，"
                "不要单点改色。差异示例：\n      %s"
                % (len(detail), "\n      ".join(head) if head else "(仅空白/顺序差异)")
            )

    # ---- P0-2 自造 class ----
    prod_classes = collect_classes(html)
    # 模板注释里出现的示例类名也算合法（模板即规范），此处 tpl_classes 已含全部
    extra = sorted(c for c in prod_classes if c not in tpl_classes)
    if extra:
        res["p0"].append(
            "P0-2 出现模板未定义的 class（%d 个）：%s" % (len(extra), ", ".join(extra))
        )
    else:
        res["ok"].append("类名全部在模板白名单内（%d 个）✅" % len(prod_classes))

    # ---- P0-3 自配 CSS 变量 ----
    prod_vars = set(VAR_USE_RE.findall(prod_css)) | set(VAR_DEF_RE.findall(prod_css))
    if prod_norm and prod_norm != tpl_css_norm:
        bad_vars = sorted(v for v in prod_vars if v not in tpl_vars)
        if bad_vars:
            res["p0"].append(
                "P0-3 出现模板未定义的 CSS 变量：%s" % ", ".join(bad_vars)
            )

    # ---- P0-4 占位符残留 ----
    if is_template:
        res["ok"].append("占位符检查已跳过（本文件即模板）")
    else:
        ph = sorted(set(PLACEHOLDER_RE.findall(html)))
        if ph:
            res["p0"].append(
                "P0-4 残留未替换占位符 %d 处：%s" % (len(ph), ", ".join(ph[:10]))
            )
        else:
            res["ok"].append("占位符已全部替换 ✅")

    # ---- P0-5 必需结构 ----
    missing = [f"{k}（{v}）" for k, v in REQUIRED_CLASSES.items() if k not in prod_classes]
    if missing:
        res["p0"].append("P0-5 必需结构缺失：" + "；".join(missing))
    else:
        res["ok"].append("必需结构齐备（报告头/KPI/结论/页脚）✅")

    # ---- P0-6 标签配平 ----
    body = clean
    bad = []
    for tg in ("div", "table", "tr", "td", "th", "ol", "ul", "li", "span", "p",
               "thead", "tbody", "h1", "h2", "h3", "code", "b", "small"):
        o = len(re.findall(r"<%s[ >]" % tg, body, re.I))
        c = len(re.findall(r"</%s>" % tg, body, re.I))
        if o != c:
            bad.append(f"<{tg}> 开{o}/闭{c}")
    if bad:
        res["p0"].append("P0-6 标签不配平：" + "；".join(bad))
    else:
        res["ok"].append("HTML 标签配平 ✅")

    # ---- P0-7 整改清单序号唯一 + 交叉引用可解析 ----
    # 禁止把「定级图标」当条目编号用：两条都写②时读者找不到「见清单④」。
    # 序号必须唯一且递增，正文所有「见清单X」都必须能在清单里找到对应条目。
    todo_nos = None
    for tb in re.findall(r"<table\b.*?</table>", clean, re.S | re.I):
        heads = [re.sub(r"<[^>]+>", "", x).strip()
                 for x in re.findall(r"<th[^>]*>(.*?)</th>", tb, re.S | re.I)]
        if not heads or "定级" not in heads or "事项" not in heads:
            continue
        if heads[0] not in ("序号", "优先级"):
            continue
        nos = []
        for r in re.findall(r"<tr[^>]*>(.*?)</tr>", tb, re.S | re.I):
            tds = re.findall(r"<td[^>]*>(.*?)</td>", r, re.S | re.I)
            if tds:
                nos.append(re.sub(r"<[^>]+>", "", tds[0]).strip())
        todo_nos = nos
        break
    if todo_nos is None:
        # 模板本身不含整改清单，自检时不该报噪声
        if not is_template:
            res["p1"].append("P1-4 未识别到整改清单表（表头应为 序号/定级/事项/位置/处理），序号校验跳过")
    else:
        dup = sorted({x for x in todo_nos if todo_nos.count(x) > 1})
        if dup:
            res["p0"].append("P0-7 整改清单序号重复：%s（正文「见清单X」会指错条目，读者无法逐行自查）"
                             % "、".join(dup))
        plain = re.sub(r"<[^>]+>", "", clean)
        refs = set(re.findall(r"见清单\s*([\u2460-\u2473\u3251-\u325f\u32b1-\u32bf])", plain))
        miss = sorted(x for x in refs if x not in set(todo_nos))
        if miss:
            res["p0"].append("P0-7 正文引用「见清单%s」，但清单中不存在该序号" % "、".join(miss))
        CIRCLED_RE = re.compile(r"^[\u2460-\u2473\u3251-\u325f\u32b1-\u32bf]$")
        non_seq = [x for x in todo_nos if not CIRCLED_RE.match(x)]
        if non_seq:
            res["p1"].append("P1-4 序号未用连续圈码：%s" % "、".join(non_seq[:6]))
        if not dup and not miss and not non_seq:
            res["ok"].append("整改清单序号唯一递增、交叉引用可解析 ✅")

    # ---- P1-1 内联上色 ----
    inline_color = []
    for m2 in STYLE_ATTR_RE.finditer(clean):
        v = m2.group(1)
        if COLOR_PROP_RE.search(v):
            inline_color.append(v.strip()[:60])
    if inline_color:
        res["p1"].append(
            "P1-1 存在 %d 处内联 style 上色（应改用 class）：%s"
            % (len(inline_color), " | ".join(inline_color[:3]))
        )

    # ---- P1-2 正文硬编码色值 ----
    body_only = STYLE_RE.sub("", clean)
    body_only = STYLE_ATTR_RE.sub("", body_only)
    stray = sorted({m.group(1).lower() for m in STRAY_COLOR_RE.finditer(body_only)} - tpl_hex)
    if stray:
        res["p1"].append(
            "P1-2 正文出现色板之外的硬编码色值：%s（应改用设计令牌）" % ", ".join(stray)
        )

    # ---- P1-3 斜体 ----
    if re.search(r"<(i|em)[ >]", body_only, re.I):
        res["p1"].append("P1-3 使用了 <i>/<em> 斜体（投标报告体系不用斜体）")

    return res


def main():
    ap = argparse.ArgumentParser(description="检查报告样式一致性闸门")
    ap.add_argument("files", nargs="+", help="待检报告 HTML")
    ap.add_argument("--template", default=DEFAULT_TPL, help="模板路径")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()

    if not os.path.exists(args.template):
        print(f"❌ 模板不存在：{args.template}")
        return 2
    tpl = read(args.template)
    tpl_clean = COMMENT_RE.sub("", tpl)
    tm = STYLE_RE.search(tpl_clean)
    if not tm:
        print(f"❌ 模板缺少 <style> 块：{args.template}")
        return 2
    tpl_css = tm.group(1)
    tpl_css_norm = norm_css(tpl_css)
    tpl_classes = collect_classes(tpl)
    tpl_vars = set(VAR_USE_RE.findall(tpl_css)) | set(VAR_DEF_RE.findall(tpl_css))
    tpl_hex = {h.lower() for h in HEX_RE.findall(tpl_css)}

    tpl_abs = os.path.abspath(args.template)
    results = [
        check_one(
            p, tpl_css_norm, tpl_classes, tpl_vars, tpl_hex,
            is_template=(os.path.abspath(p) == tpl_abs),
        )
        for p in args.files
    ]

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        print("=" * 66)
        print("报告样式一致性检查 · 模板：%s" % os.path.basename(args.template))
        print("=" * 66)
        has_p0 = False
        for r in results:
            print("\n▸ %s" % os.path.basename(r["file"]))
            for x in r["ok"]:
                print("   ✅ %s" % x)
            for x in r["p1"]:
                print("   🟡 %s" % x)
            for x in r["p0"]:
                has_p0 = True
                print("   🔴 %s" % x)
            if not (r["p0"] or r["p1"]):
                print("   — 无问题")
        n_p0 = sum(len(r["p0"]) for r in results)
        n_p1 = sum(len(r["p1"]) for r in results)
        print("\n" + "-" * 66)
        print("P0 = %d · P1 = %d · 结论：%s" % (n_p0, n_p1, "❌ 存在样式漂移" if has_p0 else "✅ 通过"))
        return 1 if has_p0 else 0

    return 1 if any(r["p0"] for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
