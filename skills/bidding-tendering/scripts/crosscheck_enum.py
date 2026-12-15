#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""
crosscheck_enum.py — 枚举型清单「双向差集」核对器

用途：核对「交付文档」相对「来源文档」是否漏项 / 多写。
      专治"人肉核对每轮都冒新漏项"——把口径固化成代码，跑出确定的差集。

为什么需要它（方法缺陷，不是粗心）：
  单向核对（拿交付的行去源里找依据）只能证明「我写的源里有」，
  永远无法证明「源有的我都写了」→ 换个维度就冒一批"新"漏项。
  本脚本做**双向**差集：源−交付 = 漏写；交付−源 = 多写（剔除已声明补充项）。

两种模式：
  port  端口清单（默认）：从"表头含 端口/port"的表格端口列 + 命令行证据（ip:port、nc、port=）抽取
  terms 关键字清单：给定一组实体词，检查交付文档是否覆盖

用法：
  python3 crosscheck_enum.py 源.md 交付.docx --allow "9000,4444"     # 端口闭合核对
  python3 crosscheck_enum.py 源.md 交付.docx --mode terms --terms "靶机A,攻击机,内核,AVX2"
退出码：0 = 无漏写（闭合）；1 = 有漏写（需处置）。
"""
import re, sys, argparse
from pathlib import Path
from collections import OrderedDict

# ── 枚举核对规则码（判例「已固化」写 crosscheck_enum.py#C1 才升规则级）──
RULES = {
    "C1": "枚举型清单只认双向差集：源−交付=漏写、交付−源−已声明补充=多写，结论只看「闭合判定」一行，不凭感觉（判例 C-20261014-03）",
}


# ----------------------------------------------------------------- 读文档
def parse_md_tables(text):
    """解析 md 的 |...| 表格 → [[cells,...], ...]（自动剔除 |---| 分隔行）"""
    tables, cur = [], []
    for l in text.split("\n"):
        s = l.strip()
        if s.startswith("|") and s.endswith("|") and s.count("|") >= 3:
            cur.append([c.strip() for c in s.strip("|").split("|")])
        else:
            if len(cur) >= 2:
                tables.append(cur)
            cur = []
    if len(cur) >= 2:
        tables.append(cur)
    out = []
    for t in tables:
        t2 = [r for r in t if not all(re.fullmatch(r":?-{2,}:?", c) for c in r)]
        if len(t2) >= 2:
            out.append(t2)
    return out


def read_doc(path):
    """返回 (全文文本, 表格列表)。docx 用 python-docx；md/txt 直读 + 解析 md 表格。"""
    p = Path(path)
    if p.suffix.lower() == ".docx":
        import docx
        d = docx.Document(str(p))
        parts = [par.text for par in d.paragraphs]
        tables = [[[c.text for c in r.cells] for r in tb.rows] for tb in d.tables]
        return "\n".join(parts), tables
    text = p.read_text(encoding="utf-8")
    return text, parse_md_tables(text)


# ----------------------------------------------------------------- 端口抽取
def cell_is_portlist(txt):
    """单元格是否'纯端口清单'：去分隔符后全为 2-5 位数字"""
    t = txt.replace("<br/>", " ").replace("<br>", " ").replace("\n", " ")
    t = re.sub(r"[、,，/;；\s]+", " ", t).strip()
    if not t:
        return []
    toks = t.split(" ")
    return toks if all(re.fullmatch(r"\d{2,5}", x) for x in toks) else []


def ports_from_tables(tables, tag):
    """从「表头含 端口/port」的表里抽端口列（避免把规格表里的 64/10/500 误判成端口）"""
    found = OrderedDict()
    for ri, rows in enumerate(tables):
        hdr_idx = None
        for r in rows[:3]:
            for ci, c in enumerate(r):
                if re.search(r"端口|port", c, re.I):
                    hdr_idx = ci
                    break
            if hdr_idx is not None:
                break
        if hdr_idx is None:
            continue
        for r in rows:
            if hdr_idx < len(r):
                for pt in cell_is_portlist(r[hdr_idx]):
                    found.setdefault(pt, []).append(
                        f"[{tag}·表{ri+1}] " + " | ".join(c.strip()[:22] for c in r))
    return found


def ports_from_text(text, tag):
    """命令行/正文证据层：ip:port、port=、nc -l...PORT"""
    found = OrderedDict()
    pats = [
        (re.compile(r"[:：](\d{2,5})(?![\d.])"), "url"),
        (re.compile(r"\bport\s*[=:]\s*(\d{2,5})", re.I), "cfg"),
        (re.compile(r"\bnc\s+-[\w ]*?(\d{2,5})(?![\d.])"), "nc"),
    ]
    for ln_no, line in enumerate(text.split("\n"), 1):
        # 排除已知干扰：CVE 号 / 随机数 / seq 循环 / Python 切片 / 密钥 / uid / 回环服务
        if re.search(r"CVE-\d{4}-\d+|RANDOM|seq\s+1\s+\d+|\[:\d+\]|ed25519|uid=|gid=|localhost:\d+/", line):
            continue
        for pat, kind in pats:
            for m in pat.finditer(line):
                found.setdefault(m.group(1), []).append(
                    f"[{tag}·{kind}] L{ln_no}: {line.strip()[:95]}")
    return found


def extract_ports(path, tag):
    text, tables = read_doc(path)
    out = OrderedDict()
    for d in (ports_from_tables(tables, tag), ports_from_text(text, tag)):
        for k, v in d.items():
            out.setdefault(k, []).extend(v)
    return out


# ----------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser(description="枚举型清单双向差集核对（端口/关键字）")
    ap.add_argument("source", help="来源文档（权威依据；md/txt/docx）")
    ap.add_argument("deliver", help="交付文档（待核对；md/txt/docx）")
    ap.add_argument("--mode", choices=["port", "terms"], default="port")
    ap.add_argument("--allow", default="", help="port 模式：已声明补充项，逗号分隔，从『多写』剔除")
    ap.add_argument("--terms", default="", help="terms 模式：待检查的实体词，逗号分隔")
    ap.add_argument("--src-label", default="源")
    ap.add_argument("--dst-label", default="交付")
    a = ap.parse_args()

    if a.mode == "terms":
        words = [w.strip() for w in a.terms.split(",") if w.strip()]
        if not words:
            print("terms 模式需 --terms", file=sys.stderr)
            return 2
        text, tables = read_doc(a.deliver)
        blob = text + "\n" + "\n".join(" ".join(c for c in r) for t in tables for r in t)
        missing = [w for w in words if w not in blob]
        print(f"=== 关键字覆盖核对（{len(words)} 词 → 交付文档 {a.dst_label}）===")
        for w in words:
            print(f"  {'✓' if w not in missing else '✗ 缺失'}  {w}")
        print(f"\n缺失 {len(missing)} 个：{missing if missing else '（无）'}")
        return 1 if missing else 0

    allow = {x.strip() for x in a.allow.split(",") if x.strip()}
    src, dst = extract_ports(a.source, a.src_label), extract_ports(a.deliver, a.dst_label)
    S, D = set(src), set(dst)
    leak = sorted(S - D, key=int)
    extra = sorted(D - S - allow, key=int)
    declared = sorted((D - S) & allow, key=int)

    print(f"源({a.src_label}) : {len(S):2d} 个 -> {sorted(S, key=int)}")
    print(f"交付({a.dst_label}) : {len(D):2d} 个 -> {sorted(D, key=int)}\n")
    print(f"=== ❌ 漏写（源有·交付无）：{len(leak)} ===")
    for p in leak:
        print(f"  [{p}]")
        for e in src[p][:3]:
            print("      " + e)
    print(f"\n=== ⚠️ 多写（交付有·源无·非声明）：{len(extra)} ===")
    for p in extra:
        print(f"  [{p}]")
        for e in dst[p][:3]:
            print("      " + e)
    if declared:
        print(f"\n=== 📌 已声明补充项（白名单）：{len(declared)} ===")
        print("  ", declared)
    print(f"\n=== ✅ 交集：{len(S & D)} 个 ===\n  ", sorted(S & D, key=int))
    print("\n闭合判定:", "★ 闭合（无漏写）" if not leak else "✗ 有漏写，需处置")
    return 1 if leak else 0


if __name__ == "__main__":
    sys.exit(main())
