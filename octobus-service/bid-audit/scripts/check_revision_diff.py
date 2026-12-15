#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""改后稿新旧 diff：复审专用，把「人读全文找叠字」变成「看候选清单」。

为什么单独成脚本：用户改稿多为删词式，易留叠字与语句残缺；关键词扫描抓不到，
必须逐段 diff + 复读点名行（判据见 bid-review-checks.md Step 3.5）。300 页人工通读
不现实，机器先把候选摊出来，人只判这十几条。

用法：
    python check_revision_diff.py --prev 上一版.docx --cur 本版.docx \
        [--out 候选.md] [--json 明细.json] [--max-hits 80]

退出码：0 = 无候选；1 = 有候选（需人工逐条判定，**不是脚本失败**）；2 = 输入/解析错误

⛔ 边界：本脚本只出「可疑候选」，不做最终判定。叠字/残缺/符号失配一律要人复读点名行。
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from pathlib import Path

# 全角字符一律写 \uXXXX：本机工具链路曾静默吞掉全角字符（实测丢「点」U+70B9）
END_OK = ("\u3002\uFF01\uFF1F\uFF1B\uFF1A\u3001\u2026"
          "\uFF09\u300B\u3011\u201D\u2019")
PAIRS = [("\uFF08", "\uFF09"), ("(", ")"),
         ("\u3010", "\u3011"), ("\u300A", "\u300B"),
         ("\u201C", "\u201D"), ("\u2018", "\u2019")]

# 高频虚词单字重复＝几乎必是误打（的的 / 了了 / 是是 …）
DUP_SINGLE = set(
    "\u7684\u4e86\u662f\u5728\u548c\u4e0e\u53ca\u6216\u5bf9\u4e3a\u4ee5\u4ece\u5411"
    "\u628a\u88ab\u5c31\u4e5f\u90fd\u8fd8\u53c8\u5f88\u6700\u66f4\u4e0d\u6ca1\u6709"
    "\u4f1a\u80fd\u53ef\u8981\u5e94\u987b\u9700\u8bf7\u6309\u4f9d\u7531\u4e8e\u81f3"
    "\u5230\u5185\u5916\u4e0a\u4e0b\u524d\u540e\u4e2d\u5176\u6b64\u5e76\u4e14\u4f46"
    "\u800c\u5219\u5c31\u7b49\u5373\u5df2\u518d\u53ea\u4ec5"
)
# 合法的量词重叠（一个一个查 / 一条一条对），不算叠字
DUP_WORD_OK = {"\u4e00\u4e2a", "\u4e00\u6761", "\u4e00\u6b65", "\u4e00\u6b21",
               "\u4e00\u5c42", "\u4e00\u6279", "\u4e00\u6bb5", "\u4e00\u79cd",
               "\u4e00\u8fb9", "\u4e00\u9762", "\u4e00\u884c", "\u4e00\u53e5"}

SENT_END = set(END_OK)


# ----------------------------------------------------------------- 取文本
def _iter_docx(path: Path):
    """按 body 顺序取段落 + 表格单元格，保留位置标签便于回查。"""
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(str(path))
    items = []
    pi = 0
    for child in doc.element.body.iterchildren():
        if child.tag == qn("w:p"):
            t = Paragraph(child, doc).text.strip()
            loc = "P%d" % pi
            pi += 1
            if t:
                items.append((loc, t))
        elif child.tag == qn("w:tbl"):
            tb = Table(child, doc)
            seen = set()
            for ri, row in enumerate(tb.rows):
                for ci, cell in enumerate(row.cells):
                    key = id(cell._tc)
                    if key in seen:      # 合并单元格会重复返回，去重避免自我重复
                        continue
                    seen.add(key)
                    t = cell.text.strip()
                    if t:
                        items.append(("T%d.%d" % (ri, ci), t))
    return items


def _iter_pdf(path: Path):
    """PDF 兜底：按页抽文本，按行切段。字序可能碎，仅供候选定位。"""
    try:
        from pypdf import PdfReader
    except ImportError:
        raise SystemExit("\u274c 需要 pypdf（用 venv 解释器）："
                         "~/.workbuddy/binaries/python/envs/default/bin/python")
    reader = PdfReader(str(path))
    items = []
    for pno, page in enumerate(reader.pages, 1):
        try:
            text = page.extract_text() or ""
        except Exception:
            continue
        for li, line in enumerate(text.split("\n")):
            t = line.strip()
            if t:
                items.append(("p%d.l%d" % (pno, li), t))
    return items


def iter_blocks(path: Path):
    suf = path.suffix.lower()
    if suf in (".docx", ".docm"):
        return _iter_docx(path)
    if suf == ".pdf":
        return _iter_pdf(path)
    if suf in (".txt", ".md"):
        items = []
        for i, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").split("\n")):
            t = line.strip()
            if t:
                items.append(("L%d" % i, t))
        return items
    raise SystemExit("\u274c 不支持的后缀：%s（支持 .docx / .pdf / .txt / .md）" % path.suffix)


# ----------------------------------------------------------------- 探针
def find_dup(text: str):
    """叠字：虚词单字重复 + 双字词紧邻重复（ABAB）。"""
    hits = []
    for i in range(len(text) - 1):
        if text[i] == text[i + 1] and text[i] in DUP_SINGLE:
            hits.append(("\u53e0\u5b57", text[max(0, i - 10):i + 12]))
            break                      # 同段同类型只报一次，避免刷屏
    for m in re.finditer(r"([\u4e00-\u9fa5]{2})\1", text):
        word = m.group(1)
        if word in DUP_WORD_OK:
            continue
        hits.append(("\u8bcd\u91cd\u590d", text[max(0, m.start() - 10):m.end() + 10]))
        break
    return hits


def find_unbalanced(text: str):
    out = []
    for o, c in PAIRS:
        n_o, n_c = text.count(o), text.count(c)
        if n_o != n_c:
            out.append(("\u7b26\u53f7\u5931\u914d",
                        "\u300c%s\u300d%d \u4e2a / \u300c%s\u300d%d \u4e2a\uff1a%s"
                        % (o, n_o, c, n_c, text[:50])))
    return out


def looks_truncated(text: str) -> bool:
    """改动段结尾没标点且有点长 → 疑似删词删断了。标题/短条目已由长度过滤。"""
    t = text.rstrip()
    if len(t) < 12:
        return False
    return t[-1] not in SENT_END


# 单稿模式（S2c）用：没有上一版可参照时，「无句末标点」误报太多（表格单元格、
# 条款项、编号行本来就不带句号）。改用「结尾悬在虚词/连接词上」这一更硬的判据：
# 正常中文段落几乎不会以「的 / 在 / 与 / 及 / 或 / 把 / 被 / 将」收尾，出现了
# 多半是删词删断了。首审与复审跑的是同一组探针类型，只是这一条的判据更精准。
TAIL_HANG = set("的了着过在和与及或为对从把被将因其之并但而则若如使让给以由经且于向到使较更最及按据按")


def solo_probes(text: str):
    """单稿探针：叠字 / 词重复 / 符号失配 / 悬空残句。返回 [(类型, 上下文), ...]。"""
    t = text.strip()
    if len(t) < 12:
        return []
    if t.startswith("===== PDF_PAGE") or t.startswith("|---") or t.startswith("```"):
        return []
    if not re.search(r"[\u4e00-\u9fa5]", t):
        return []
    hits = find_dup(t) + find_unbalanced(t)
    if t[-1] in TAIL_HANG:
        hits.append(("语句残缺", t[-60:] + " 〔结尾悬空虚词〕"))
    return hits


# ----------------------------------------------------------------- 对齐
# SequenceMatcher 最坏 O(n·m)：888 页 PDF 动辄 3~5 万段，直接比会卡几十分钟（用户明令不许卡住）。
# 超过 BIG_SEQ 段就先按 CHUNK 段合并成块做块级对齐，再对变动的块做段内细对齐。
# 复杂度从 O(n²) 降到 O((n/CHUNK)² + 块数·CHUNK²)，仍覆盖全文，不是抽样。
BIG_SEQ = 3000
CHUNK = 300


def opcodes(pt, ct):
    if len(pt) <= BIG_SEQ and len(ct) <= BIG_SEQ:
        yield from difflib.SequenceMatcher(None, pt, ct, autojunk=False).get_opcodes()
        return
    pch = ["\u0000".join(pt[i:i + CHUNK]) for i in range(0, len(pt), CHUNK)]
    cch = ["\u0000".join(ct[i:i + CHUNK]) for i in range(0, len(ct), CHUNK)]
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
            None, pch, cch, autojunk=False).get_opcodes():
        if tag == "equal":
            yield ("equal", i1 * CHUNK, min(len(pt), i2 * CHUNK),
                   j1 * CHUNK, min(len(ct), j2 * CHUNK))
            continue
        pi1, pi2 = i1 * CHUNK, min(len(pt), i2 * CHUNK)
        cj1, cj2 = j1 * CHUNK, min(len(ct), j2 * CHUNK)
        for t2, a1, a2, b1, b2 in difflib.SequenceMatcher(
                None, pt[pi1:pi2], ct[cj1:cj2], autojunk=False).get_opcodes():
            yield (t2, pi1 + a1, pi1 + a2, cj1 + b1, cj1 + b2)


# ----------------------------------------------------------------- 单稿模式
def run_solo(cur_p: Path, a) -> int:
    """单稿冗余探针（审标 S2c）：首审 / 复审**恒定**跑，复用 diff 同一组探针。

    与 diff 模式的差别只有两点：不需要上一版；不做段落增删对比（那需要两版）。
    叠字 / 词重复 / 符号失配 / 语句残缺四类在两种模式下口径一致。
    """
    print("▶ 单稿冗余探针：%s" % cur_p.name, flush=True)
    try:
        blocks = iter_blocks(cur_p)
    except SystemExit as e:
        print(str(e), file=sys.stderr)
        return 2
    except Exception as e:
        print("❌ 解析失败：%s" % e, file=sys.stderr)
        return 2
    if not blocks:
        print("❌ 本版未提取到任何文本", file=sys.stderr)
        return 2

    hits, seen = [], set()
    for loc, text in blocks:
        for kind, ctx in solo_probes(text):
            key = (kind, loc, ctx[:30])
            if key in seen:
                continue
            seen.add(key)
            hits.append((kind, loc, ctx))
            if len(hits) >= a.max_hits:
                break
        if len(hits) >= a.max_hits:
            break

    lines = ["# 单稿冗余探针（首审 / 复审恒定检查）", "",
             "- 本版：%s（%d 段）" % (cur_p.name, len(blocks)),
             "- 探针：叠字 / 词重复 ABAB / 符号失配 / 结尾悬空虚词（语句残缺）",
             "- 候选：%d 条%s" % (len(hits), "（已截断到 %d）" % a.max_hits
                                if len(hits) >= a.max_hits else ""),
             "", "| # | 类型 | 位置 | 上下文 |", "|---|---|---|---|"]
    for i, (kind, loc, ctx) in enumerate(hits, 1):
        lines.append("| %d | %s | %s | %s |"
                     % (i, kind, loc, ctx.replace("|", "\\|").replace("\n", " ")[:90]))
    if not hits:
        lines.append("| — | 无 | — | 全文未发现冗余候选 |")
    lines += ["", "> 本表只是候选，须回原文逐条复读点名行；没命中不等于没问题。",
              "> 复审另跑 S3.6 新旧 diff（多出「整段删除 / 新增段」两类）；本步两种模式都跑。"]
    body = "\n".join(lines)

    if a.out:
        out_p = Path(a.out).expanduser()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(body, encoding="utf-8")
        print("[清单] %s" % out_p)
    else:
        print(body)
    if a.json_out:
        jp = Path(a.json_out).expanduser()
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text(json.dumps({
            "mode": "solo", "cur": str(cur_p), "blocks": len(blocks),
            "hits": [{"kind": k, "loc": l, "context": c} for k, l, c in hits],
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print("[明细] %s" % jp)
    print("结果：候选 %d 条" % len(hits), flush=True)
    return 1 if hits else 0


# ----------------------------------------------------------------- 主流程
def main() -> int:
    ap = argparse.ArgumentParser(
        description="审标文字冗余探针：--solo 单稿（S2c，首审/复审恒定）；给 --prev 时额外做新旧 diff（S3.6）")
    ap.add_argument("--prev", required=False, default="", help="上一版（旧）；给 --solo 时不需要")
    ap.add_argument("--cur", required=True, help="本版（新），或 --solo 时的待查稿")
    ap.add_argument("--solo", action="store_true",
                    help="单稿模式（审标 S2c）：只跑叠字/词重复/残缺/符号失配，首审复审都跑")
    ap.add_argument("--out", default="", help="\u5019\u9009\u6e05\u5355 markdown \u8f93\u51fa\u8def\u5f84")
    ap.add_argument("--json", dest="json_out", default="", help="\u660e\u7ec6 json \u8f93\u51fa\u8def\u5f84")
    # 2026-11-06：默认 80 会静默截断后半册，底稿却写「已全量扫描」，是本次漏检根因。
    # 全量审查铁律下默认即全量；手工快速抽查可显式调小。
    ap.add_argument("--max-hits", type=int, default=5000,
                    help="candidate cap (default 5000 = full scan)")
    ap.add_argument("--max-del", type=int, default=40, help="\u6574\u6bb5\u5220\u9664\u5019\u9009\u4e0a\u9650\uff08\u9ed8\u8ba4 40\uff09")
    a = ap.parse_args()

    # 单稿模式：首审 / 复审恒定检查，不依赖上一版，也不做段落增删对比。
    if a.solo:
        cur_solo = Path(a.cur).expanduser()
        if not cur_solo.exists():
            print("❌ 文件不存在：%s" % cur_solo, file=sys.stderr)
            return 2
        return run_solo(cur_solo, a)
    if not a.prev:
        print("❌ 非 --solo 模式必须给 --prev <上一版>", file=sys.stderr)
        return 2

    prev_p = Path(a.prev).expanduser()
    cur_p = Path(a.cur).expanduser()
    for p in (prev_p, cur_p):
        if not p.exists():
            print("\u274c \u6587\u4ef6\u4e0d\u5b58\u5728\uff1a%s" % p, file=sys.stderr)
            return 2

    print("\u25b6 \u8bfb\u53d6\u4e24\u7248\u6587\u672c\uff1a%s \u2192 %s" % (prev_p.name, cur_p.name), flush=True)
    try:
        prev = iter_blocks(prev_p)
        cur = iter_blocks(cur_p)
    except SystemExit as e:
        print(str(e), file=sys.stderr)
        return 2
    except Exception as e:
        print("\u274c \u89e3\u6790\u5931\u8d25\uff1a%s" % e, file=sys.stderr)
        return 2
    if not prev:
        print("\u274c \u4e0a\u4e00\u7248\u672a\u63d0\u53d6\u5230\u4efb\u4f55\u6587\u672c\uff08\u626b\u63cf\u4ef6\uff1f\u9700\u5148 OCR\uff09", file=sys.stderr)
        return 2
    if not cur:
        print("\u274c \u672c\u7248\u672a\u63d0\u53d6\u5230\u4efb\u4f55\u6587\u672c", file=sys.stderr)
        return 2

    pt = [t for _, t in prev]
    ct = [t for _, t in cur]
    ploc = [l for l, _ in prev]
    cloc = [l for l, _ in cur]

    print("\u25b6 \u6bd4\u5bf9\uff1a\u4e0a\u4e00\u7248 %d \u6bb5 / \u672c\u7248 %d \u6bb5" % (len(pt), len(ct)), flush=True)
    if len(pt) > BIG_SEQ or len(ct) > BIG_SEQ:
        print("\u25b6 \u5927\u6587\u6863\uff08>%d \u6bb5\uff09\uff1a\u8d70\u5206\u5757\u5bf9\u9f50\uff0c\u907f\u514d SequenceMatcher "
              "\u5e73\u65b9\u7ea7\u8017\u65f6\u5361\u4f4f" % BIG_SEQ, flush=True)

    hits = []       # (类型, 本版位置, 上一版位置, 上下文, 备注)
    n_rew = n_ins = n_del = 0
    del_seen = 0

    for tag, i1, i2, j1, j2 in opcodes(pt, ct):
        if tag == "equal":
            continue
        if tag == "replace":
            pairs = min(i2 - i1, j2 - j1)
            n_rew += pairs
            for k in range(pairs):
                new, old = ct[j1 + k], pt[i1 + k]
                for kind, ctx in (find_dup(new) + find_unbalanced(new)):
                    hits.append((kind, cloc[j1 + k], ploc[i1 + k], ctx,
                                 "\u6539\u5199\u6bb5"))
                if looks_truncated(new) and not looks_truncated(old):
                    hits.append(("\u8bed\u53e5\u6b8b\u7f3a", cloc[j1 + k], ploc[i1 + k],
                                 new[-60:],
                                 "\u4e0a\u4e00\u7248\u6b64\u5904\u6709\u6807\u70b9\u7ed3\u5c3e\uff0c\u672c\u7248\u6ca1\u6709"))
            # 多出的旧段 = 整段删除；多出的新段 = 新增。
            # ⛔ 这两段必须单列：实测「删掉一句 + 改一句」会被 SequenceMatcher 并成一个
            #    replace 块，只计数不落候选，导致「整段删除」静默消失（2026-11-06 实测）。
            for k in range(i1 + pairs, i2):
                n_del += 1
                if len(pt[k]) < 15 or del_seen >= a.max_del:
                    continue
                del_seen += 1
                hits.append(("\u6574\u6bb5\u5220\u9664", "\u2014", ploc[k], pt[k][:80],
                             "\u5220\u4e86 %d \u5b57\uff0c\u786e\u8ba4\u662f\u6545\u610f\u5220" % len(pt[k])))
            for k in range(j1 + pairs, j2):
                n_ins += 1
                for kind, ctx in (find_dup(ct[k]) + find_unbalanced(ct[k])):
                    hits.append((kind, cloc[k], "\u2014", ctx, "\u65b0\u589e\u6bb5"))
                if looks_truncated(ct[k]):
                    hits.append(("\u8bed\u53e5\u6b8b\u7f3a", cloc[k], "\u2014", ct[k][-60:],
                                 "\u65b0\u589e\u6bb5\u672b\u5c3e\u65e0\u6807\u70b9"))
        elif tag == "insert":
            n_ins += j2 - j1
            for k in range(j1, j2):
                for kind, ctx in (find_dup(ct[k]) + find_unbalanced(ct[k])):
                    hits.append((kind, cloc[k], "\u2014", ctx, "\u65b0\u589e\u6bb5"))
                if looks_truncated(ct[k]):
                    hits.append(("\u8bed\u53e5\u6b8b\u7f3a", cloc[k], "\u2014", ct[k][-60:],
                                 "\u65b0\u589e\u6bb5\u672b\u5c3e\u65e0\u6807\u70b9"))
        elif tag == "delete":
            n_del += i2 - i1
            for k in range(i1, i2):
                if len(pt[k]) < 15 or del_seen >= a.max_del:
                    continue
                del_seen += 1
                hits.append(("\u6574\u6bb5\u5220\u9664", "\u2014", ploc[k], pt[k][:80],
                             "\u5220\u4e86 %d \u5b57\uff0c\u786e\u8ba4\u662f\u6545\u610f\u5220" % len(pt[k])))

    # 去重（同一位置同一类型只留一条）
    seen, uniq = set(), []
    for h in hits:
        key = (h[0], h[1], h[3][:30])
        if key in seen:
            continue
        seen.add(key)
        uniq.append(h)
    truncated = len(uniq) > a.max_hits
    uniq = uniq[:a.max_hits]

    # ---- 输出 ----
    lines = ["# \u6539\u540e\u7a3f diff \u5019\u9009\uff08\u4e0a\u4e00\u7248 \u2192 \u672c\u7248\uff09", "",
             "- \u4e0a\u4e00\u7248\uff1a%s\uff08%d \u6bb5\uff09" % (prev_p.name, len(pt)),
             "- \u672c\u7248\uff1a%s\uff08%d \u6bb5\uff09" % (cur_p.name, len(ct)),
             "- \u5dee\u5f02\uff1a\u6539\u5199 %d / \u65b0\u589e %d / \u5220\u9664 %d" % (n_rew, n_ins, n_del),
             "- \u5019\u9009\uff1a%d \u6761%s" % (len(uniq), "\uff08\u5df2\u622a\u65ad\u5230 %d\uff09" % a.max_hits if truncated else ""),
             "",
             "| # | \u7c7b\u578b | \u672c\u7248\u4f4d\u7f6e | \u4e0a\u4e00\u7248\u4f4d\u7f6e | \u4e0a\u4e0b\u6587 | \u5907\u6ce8 |",
             "|---|---|---|---|---|---|"]
    for i, (kind, cl, pl, ctx, note) in enumerate(uniq, 1):
        cell = ctx.replace("|", "\\|").replace("\n", " ")
        lines.append("| %d | %s | %s | %s | %s | %s |"
                     % (i, kind, cl, pl, cell[:90], note))
    if not uniq:
        lines.append("| \u2014 | \u65e0 | \u2014 | \u2014 | \u4e24\u7248\u6587\u672c\u65e0\u53ef\u7591\u5dee\u5f02 | \u4ecd\u9700\u4eba\u5de5\u62bd\u8bfb |")
    lines += ["", "> \u672c\u8868\u53ea\u662f\u5019\u9009\u3002\u53e0\u5b57 / \u6b8b\u7f3a / \u7b26\u53f7\u5931\u914d\u5fc5\u987b\u56de\u539f\u6587\u9010\u6761\u590d\u8bfb\u70b9\u540d\u884c\uff1b"
              "\u6ca1\u547d\u4e2d\u4e0d\u7b49\u4e8e\u6ca1\u95ee\u9898\u3002"]

    body = "\n".join(lines)
    if a.out:
        out_p = Path(a.out).expanduser()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(body, encoding="utf-8")
        print("[\u6e05\u5355] %s" % out_p)
    else:
        print(body)

    if a.json_out:
        jp = Path(a.json_out).expanduser()
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text(json.dumps({
            "prev": str(prev_p), "cur": str(cur_p),
            "prev_blocks": len(pt), "cur_blocks": len(ct),
            "rewritten": n_rew, "inserted": n_ins, "deleted": n_del,
            "hits": [{"kind": k, "cur_loc": c, "prev_loc": p, "context": x, "note": n}
                     for k, c, p, x, n in uniq],
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print("[\u660e\u7ec6] %s" % jp)

    print("\u7ed3\u679c\uff1a\u5019\u9009 %d \u6761\uff08\u6539\u5199 %d / \u65b0\u589e %d / \u5220\u9664 %d\uff09"
          % (len(uniq), n_rew, n_ins, n_del), flush=True)
    if uniq:
        print("\u26a0\ufe0f \u6709\u5019\u9009\u9700\u4eba\u5de5\u9010\u6761\u5224\u5b9a\uff08\u672c\u811a\u672c\u4e0d\u505a\u6700\u7ec8\u5b9a\u8bba\uff09")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
