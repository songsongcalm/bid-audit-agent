#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""
check_capability_naming.py · 正文点名能力项 ↔ 对比表 逐字对账器

为什么需要它（2026-11-20 京管泰富单一来源论证，用户连否两次）
    第一次：正文写「缺失项集中于资产可见性、Linux 补丁管理、自定义检测规则、**高级取证**」
            → 「高级取证」是自造的归类词，表 2-2 里根本没有这一项。
    第二次：改成括注点名具体项后，用户仍说「有的我在表内还是没看到」
            → 4 个短语是归并简写：「自定义进程与脚本」「加壳与隐藏文件」「引擎控制」「样本处置」，
              表内原文分别是「可疑/加壳/隐藏文件检测」「查杀引擎独立开关」…
              更严重的是「自定义进程与脚本」写成并列会**放大差距**——只有奇安信不具备，
              长亭/亚信都支持，并列写等于把两家也冤枉了。

    共同根因：**正文里的能力项名称是从脑子里归并出来的，不是从表里抄的。**
    所以判据只能是机器的：写完逐字回表，匹配不上就是自造，回读该行取值就知道有没有冤枉厂商。

判定四态（只有 OK / STRIPPED 允许交付）
    OK        正文名称 = 表内能力项原文
    STRIPPED  正文名称 = 表内原文去掉括号限定（如「多协议暴力破解检测」↔「…（含 RADMIN）」）
              —— 合规（2026-11-19 定稿口径：维度粒度与判定粒度不匹配时必须去限定），
                 但会提示，因为去掉限定后该行不能再出现「部分满足（缺 RADMIN）」
    MERGED    ⛔ 归并词：表内没有这个名称，但它的词片段散落在 ≥2 行
              —— 必须拆开逐项点名，或改用表内原文
    MISSING   ⛔ 表内完全没有 → 自造词，禁止出现在正文

用法
    PY=~/.workbuddy/binaries/python/envs/default/bin/python

    # ① 显式名单（最常用，交付前把正文点名的项一次列全）
    $PY check_capability_naming.py --table 对比表.docx \
        --names "容器资产发现,API 资产清点,违规外连资产查询,YARA 规则检测"

    # ② 名单放文件（一行一个，或逗号/顿号分隔）
    $PY check_capability_naming.py --table 对比表.docx --names-file names.txt

    # ③ 直接从正文段落里切（按顿号/逗号切，长度 4–30 的当候选）
    $PY check_capability_naming.py --table 对比表.docx --text 正文.txt

    # ④ 连带校验"几家不支持"的声称与表内取值是否一致
    $PY check_capability_naming.py --table 对比表.docx --names "..." \
        --claim "YARA 规则检测=3"          # 声称 3 家不支持

    # ⑤ 看表里到底有哪些能力项（对账前先看一眼真实名称）
    $PY check_capability_naming.py --table 对比表.docx --list

    # ⑥ 自测（不需要任何输入文件）
    $PY check_capability_naming.py --selftest

退出码：0 = 全部 OK/STRIPPED 且声称一致；1 = 有 MERGED/MISSING/声称不符。

表结构约定（--col 指定能力项列，默认第 0 列）
    能力项 | 万相 | 长亭 | 亚信 | 奇安信        ← 支持/部分满足/不支持，或 √/×/部分
    两列式（模块 | 能力项 | 厂商…）用 --col 1。
"""
import argparse
import json
import re
import sys
from pathlib import Path

# ── 判定码（判例「已固化」要写 check_capability_naming.py#N1 才升规则级）──
RULES = {
    "N1": "正文点名的能力项必须逐字回表匹配：MERGED（归并简写）/MISSING（自造词）一律不许出现，"
          "归并写会放大或缩小厂商差距（判例 C-20261120-01、C-20261120-02）",
    "N2": "概括性归类词（如「高级取证」）必须能在表内逐项落地；落地不了就点名具体能力项，不造概念",
    "N3": "去掉括号限定属合规（维度粒度需与判定粒度一致），但该行不得再出现「部分满足（缺 XX）」",
}

# 表内取值归一：判断「几家不支持」用
NEG = {"不支持", "×", "x", "X", "✗", "✘", "no", "否", "N", "0", "-", "—", "无"}
PARTIAL_PREFIX = ("部分", "△", "◐", "部分支持", "部分满足")


# --------------------------------------------------------------- 归一化
_PUNCT_MAP = str.maketrans({
    "（": "(", "）": ")", "，": ",", "、": ",", "；": ";", "：": ":",
    "　": "", "／": "/", "－": "-", "—": "-", "～": "~",
})


def norm(s: str) -> str:
    """归一化：去全部空白、全角标点转半角、小写。只用于比对，不改原文展示。"""
    if s is None:
        return ""
    s = str(s).translate(_PUNCT_MAP)
    s = re.sub(r"\s+", "", s)
    return s.lower()


def strip_paren(s: str) -> str:
    """去掉字符串里的括号及其内容（半角/全角都算），返回去限定后的形式。"""
    s = str(s)
    s = re.sub(r"（[^）]*）", "", s)
    s = re.sub(r"\([^)]*\)", "", s)
    return s.strip()


# --------------------------------------------------------------- 读表
def read_table(path: str, col: int):
    """返回 (rows, header)。rows 为 [(能力项原文, [各厂商取值...]), ...]"""
    p = Path(path)
    if not p.exists():
        sys.exit(f"❌ 找不到表格文件：{path}")
    ext = p.suffix.lower()
    grid = []
    if ext == ".docx":
        try:
            from docx import Document
        except ImportError:
            sys.exit("❌ 缺 python-docx：用 ~/.workbuddy/binaries/python/envs/default/bin/python 跑")
        doc = Document(str(p))
        # 取行数最多的那张表当对比表（对比表一定是最大的）
        best = None
        for t in doc.tables:
            cells = [[c.text.strip() for c in r.cells] for r in t.rows]
            if best is None or len(cells) > len(best):
                best = cells
        grid = best or []
    elif ext in (".md", ".markdown", ".txt", ".csv"):
        text = p.read_text(encoding="utf-8", errors="ignore")
        if ext == ".csv":
            import csv
            grid = [[c.strip() for c in row] for row in csv.reader(text.splitlines())]
        else:
            cur, tables = [], []
            for line in text.split("\n"):
                s = line.strip()
                if s.startswith("|") and s.endswith("|") and s.count("|") >= 3:
                    cells = [c.strip() for c in s.strip("|").split("|")]
                    if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                        continue  # |---| 分隔行
                    cur.append(cells)
                else:
                    if len(cur) >= 2:
                        tables.append(cur)
                    cur = []
            if len(cur) >= 2:
                tables.append(cur)
            grid = max(tables, key=len) if tables else []
    else:
        sys.exit(f"❌ 不支持的表格格式：{ext}（要 .docx / .md / .csv）")

    if not grid:
        sys.exit(f"❌ 表格里没读到任何行：{path}")
    header = grid[0]
    body = [r for r in grid[1:] if any(c.strip() for c in r)]
    rows = []
    for r in body:
        if col >= len(r):
            continue
        name = r[col].strip()
        if not name:
            continue
        vals = [c for i, c in enumerate(r) if i != col]
        rows.append((name, vals))
    return rows, header


# --------------------------------------------------------------- 匹配
def match_name(name: str, rows):
    """
    返回 (state, hit_row_or_None, detail)
    state ∈ OK / STRIPPED / MERGED / MISSING
    """
    n = norm(name)
    if not n:
        return "MISSING", None, "空名称"

    # 1. 完全一致
    for raw, vals in rows:
        if norm(raw) == n:
            return "OK", (raw, vals), ""

    # 2. 去括号限定后一致
    n_strip = norm(strip_paren(name))
    if n_strip and n_strip != n:
        for raw, vals in rows:
            if norm(strip_paren(raw)) == n_strip:
                return "STRIPPED", (raw, vals), f"正文去限定后命中表内「{raw}」"
    else:
        # 正文不带括号，表内带括号 → 也算去限定命中
        for raw, vals in rows:
            if norm(strip_paren(raw)) == n:
                return "STRIPPED", (raw, vals), f"表内原文带限定「{raw}」"

    # 3. 归并词检测：把名称切成 2–6 字的片段，看散落在几行
    frags = _fragments(name)
    hit_rows = {}
    for frag in frags:
        f = norm(frag)
        if len(f) < 2:
            continue
        for raw, vals in rows:
            if f in norm(raw):
                hit_rows.setdefault(raw, set()).add(frag)
    if len(hit_rows) >= 2:
        cand = "；".join(f"「{k}」" for k in list(hit_rows)[:6])
        return "MERGED", None, f"表内无此名称，片段散落在 {len(hit_rows)} 行：{cand}"
    if len(hit_rows) == 1:
        only = next(iter(hit_rows))
        only_vals = next(v for r, v in rows if r == only)
        return "MERGED", (only, only_vals), f"表内近似原文为「{only}」，正文应改用原文"
    return "MISSING", None, "表内完全无对应项（含片段）→ 自造词"


# 2 字泛词停用：这些词几乎每行都有，用来找「近似原文」只会制造噪音
_STOP2 = {
    "能力", "支持", "功能", "安全", "系统", "管理", "信息", "检测", "查杀", "主机",
    "服务", "配置", "策略", "数据", "日志", "分析", "识别", "监控", "审计", "资产",
    "风险", "基线", "合规", "漏洞", "补丁", "账号", "进程", "端口", "文件", "规则",
}


def _fragments(name: str):
    """
    把名称切成候选片段，用于找「表内近似原文」。
    先按标点/连接词切词，再对每个词做 4/3/2 字滑窗（不足 2 字的保留整词）。
    目的不是精确匹配，而是回答「用户写的这个词，表里最可能是哪一行」。
    """
    parts = [p for p in re.split(r"[\s,，、/和与及]+", str(name)) if p]
    out = list(parts)
    for p in parts:
        if len(p) <= 2:
            continue
        for size in (4, 3, 2):
            if size > len(p):
                continue
            for i in range(0, len(p) - size + 1):
                frag = p[i:i + size]
                if size == 2 and frag in _STOP2:
                    continue
                out.append(frag)
    return out


def is_neg(val: str) -> bool:
    v = norm(strip_paren(str(val)))
    if not v:
        return False
    for n in NEG:
        if v == norm(n):
            return True
    return False


def is_partial(val: str) -> bool:
    v = str(val)
    return any(v.startswith(p) or p in v[:6] for p in PARTIAL_PREFIX)


def count_neg(vals):
    return sum(1 for v in vals if is_neg(v))


# --------------------------------------------------------------- 主流程
def run(args):
    rows, header = read_table(args.table, args.col)

    if args.list:
        print(f"表：{Path(args.table).name} ｜ 能力项列 col={args.col} ｜ {len(rows)} 行")
        print(f"表头：{' | '.join(header)}")
        print("-" * 70)
        for i, (raw, vals) in enumerate(rows, 1):
            print(f"{i:>3}. {raw}   ← {' / '.join(v.ljust(6) for v in vals)}")
        return 0

    names = []
    if args.names:
        names = [x.strip() for x in re.split(r"[,，、;；\n]+", args.names) if x.strip()]
    elif args.names_file:
        txt = Path(args.names_file).read_text(encoding="utf-8", errors="ignore")
        names = [x.strip() for x in re.split(r"[,，、;；\n]+", txt) if x.strip()]
    elif args.text:
        txt = Path(args.text).read_text(encoding="utf-8", errors="ignore")
        names = [x.strip() for x in re.split(r"[,，、;；。\n]+", txt)
                 if 4 <= len(x.strip()) <= 30]
    else:
        sys.exit("❌ 要给 --names / --names-file / --text 之一（或 --list 只看表）")

    claims = {}
    if args.claim:
        for item in re.split(r"[;；\n]+", args.claim):
            if "=" in item:
                k, v = item.rsplit("=", 1)
                try:
                    claims[k.strip()] = int(v.strip())
                except ValueError:
                    pass

    bad = 0
    results = []
    print(f"════ 能力项名称对账 · 表 {Path(args.table).name}（{len(rows)} 行能力项）════")
    print(f"待核名称 {len(names)} 个\n")

    for name in names:
        state, hit, detail = match_name(name, rows)
        icon = {"OK": "✅", "STRIPPED": "🟡", "MERGED": "🔴", "MISSING": "🔴"}[state]
        line = f"{icon} [{state:<8}] {name}"
        if detail:
            line += f"\n              {detail}"
        if hit:
            raw, vals = hit
            negs = count_neg(vals)
            parts = [v for v in vals if is_partial(v)]
            summary = " / ".join(f"{v or '空'}" for v in vals)
            line += f"\n              表内取值：{summary}  → 不支持 {negs} 家"
            if parts and state == "STRIPPED":
                line += "\n              ⚠️ 该行含「部分满足」，正文若去掉了括号限定，这一行就不能再写『部分满足（缺 XX）』（N3）"
            if name in claims:
                if claims[name] != negs:
                    line += f"\n              ❌ 声称「{claims[name]} 家不支持」，表内实为 {negs} 家"
                    bad += 1
        elif name in claims:
            line += f"\n              ❌ 无法回读取值，声称「{claims[name]} 家不支持」无从核验"
            bad += 1
        print(line)
        results.append({"name": name, "state": state, "detail": detail})

    n_bad_state = sum(1 for r in results if r["state"] in ("MERGED", "MISSING"))
    print("\n" + "-" * 70)
    print(f"合计 {len(names)} 个｜OK {sum(1 for r in results if r['state']=='OK')}"
          f"｜去限定命中 {sum(1 for r in results if r['state']=='STRIPPED')}"
          f"｜归并词 {sum(1 for r in results if r['state']=='MERGED')}"
          f"｜自造词 {sum(1 for r in results if r['state']=='MISSING')}")

    if args.json:
        print(json.dumps({"rows": len(rows), "results": results,
                          "bad": n_bad_state, "claims": claims}, ensure_ascii=False, indent=2))

    if n_bad_state or bad:
        print(f"\n❌ 不通过：{n_bad_state} 个名称对不上表（MERGED 要拆开逐项点名，MISSING 要改用表内原文）")
        return 1
    print("\n✅ 全部命中表内能力项，且声称的厂商取值一致")
    return 0


# --------------------------------------------------------------- 自测
SELFTEST_ROWS = [
    ("容器资产发现", ["支持", "不支持", "不支持", "不支持"]),
    ("API 资产清点", ["支持", "不支持", "不支持", "不支持"]),
    ("多协议暴力破解检测（含 RADMIN）", ["支持", "部分满足（缺 RADMIN）", "支持", "支持"]),
    ("自定义 YARA 规则检测", ["支持", "不支持", "不支持", "不支持"]),
    ("可疑/加壳/隐藏文件检测", ["支持", "不支持", "不支持", "不支持"]),
    ("查杀引擎独立开关", ["支持", "支持", "支持", "不支持"]),
    ("病毒样本下载分析", ["支持", "不支持", "不支持", "不支持"]),
    ("隔离/删除/还原处置", ["支持", "支持", "支持", "部分满足"]),
    ("自定义进程与脚本检测", ["支持", "支持", "支持", "不支持"]),
]


def selftest():
    cases = [
        # (名称, 期望状态)
        ("容器资产发现", "OK"),
        ("API 资产清点", "OK"),
        ("多协议暴力破解检测", "STRIPPED"),      # 正文去掉了「（含 RADMIN）」
        ("高级取证", "MISSING"),                  # 11-20 10:47 的自造归类词
        ("样本处置", "MERGED"),                   # 11-20 10:51 的归并简写
        ("引擎控制", "MERGED"),                   # 同上
        ("自定义 YARA 规则检测", "OK"),
    ]
    fails = 0
    for name, want in cases:
        state, hit, detail = match_name(name, SELFTEST_ROWS)
        ok = state == want
        if not ok:
            fails += 1
        print(f"{'✅' if ok else '❌'} {name:<20} 期望 {want:<8} 实得 {state:<8} {detail[:50]}")

    # 归并词放大差距的检测：只写在一条厂商列上不同，脚本要能回读出「仅 1 家不支持」
    state, hit, _ = match_name("自定义进程与脚本检测", SELFTEST_ROWS)
    if hit:
        negs = count_neg(hit[1])
        ok = (state == "OK" and negs == 1)
        print(f"{'✅' if ok else '❌'} 回读取值 · 自定义进程与脚本检测 → 不支持 {negs} 家（期望 1）")
        fails += 0 if ok else 1

    print("-" * 60)
    print("自测通过" if not fails else f"自测失败 {fails} 项")
    return 0 if not fails else 1


def main():
    ap = argparse.ArgumentParser(
        description="正文点名的能力项 ↔ 对比表 逐字对账（MERGED=归并简写 / MISSING=自造词）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument("--table", help="对比表：.docx / .md / .csv")
    ap.add_argument("--col", type=int, default=0, help="能力项所在列号（0 起，默认 0；两列式用 1）")
    ap.add_argument("--names", help="待核名称，逗号/顿号分隔")
    ap.add_argument("--names-file", help="待核名称文件（一行一个或逗号分隔）")
    ap.add_argument("--text", help="正文文件，按顿号/逗号/句号切候选（长度 4–30）")
    ap.add_argument("--claim", help='声称值校验，如 "YARA 规则检测=3"（3 家不支持），分号分隔多条')
    ap.add_argument("--list", action="store_true", help="只列出表内全部能力项与取值")
    ap.add_argument("--json", action="store_true", help="附 JSON 结果")
    ap.add_argument("--selftest", action="store_true", help="跑内置自测，不需要输入文件")
    args = ap.parse_args()

    if args.selftest:
        return selftest()
    if not args.table:
        ap.print_help()
        return 2
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
