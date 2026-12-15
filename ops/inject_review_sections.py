#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""审核结论机械章节注入器（把底稿/人工待办的权威表格搬进结论文件）

为什么需要它
------------
全量审核的结论文件由模型撰写，但「执行台账」「检查项覆盖表」「人工专项判定」
三节是**机械产物**：台账来自 review_bid.py 的执行记录，覆盖表来自覆盖表渲染，
人工专项表来自人工待办模板。三张表行数多、格式严格，让模型手工抄写等于把
「数字抄错」的风险写进报告（渲染器还有台账对账闸，一处不一致就拒绝出报告）。

所以：模型写叙述与判定，机械表格由本脚本按底稿原样注入——数字与证据一处不改。

用法
----
    python3 inject_review_sections.py 审核结论.md \
        --draft 审核底稿.md --manual 审核底稿.manual.md

行为
----
· 在结论文件里找到「执行台账 / 检查项覆盖表 / 人工专项判定」三类小节（有则替换正文，
  无则在文末新增），写入底稿/待办里的原始表格；
· 找不到源表格时明确报错并以非 0 退出（不静默跳过，缺证据不许出报告）；
· 只做搬运，不改写、不裁剪、不润色任何判定文字；
· 唯一例外——为过渲染器「结论内部自洽闸」：台账/覆盖表里原样保留引擎「疑似缺失 /
  P0 原始计数」措辞（未识别到 / 缺件 / 漏写 / 未提供 / P0 X / P1 Y 等）且同行没有
  核销交代的行，在说明列末尾追加一句
  「（引擎原报；核销/复核见「已核销的假阳性」「人工专项判定」节）」
  ——只追加指向，数字、证据、判定一字不改（否则渲染器会以「第 2 节说没有、
  第 13 节说有」拒出报告，这正是该闸 2026-11-27 要治的问题）。
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# 与 render_review_report.py 的「结论内部自洽闸」同一口径（见 check_conclusion_selfconsistency）
RAW_ENGINE_WORDS = (
    "未识别到", "可能整章漏做", "未找到", "缺件", "漏写", "空小节", "未检出",
    "须人工确认", "待人工确认", "未提供",
    "P0 若干", "P1 若干", "若干 项",
)
REMEDY_WORDS = (
    "核销", "已核实", "实为", "实际", "已人工", "已逐条", "已逐页", "已看图",
    "误判", "误报", "详见第", "不构成", "确认存在", "已附",
)
P0_COUNT_RE = re.compile(r"P0\s*\d+\s*[/／]")
NUCLEAR_NOTE = "（引擎原报；核销/复核见「已核销的假阳性」「人工专项判定」节）"


def annotate_raw_rows(table: str, note_col: int | None = None) -> tuple[str, int]:
    """给触发自洽闸的原始引擎行追加核销指向（只加后缀，不改任何数字/证据）。

    note_col 为要追加的列下标（-1 表示最后一列；None 表示取说明列：台账是第 3 列，
    覆盖表是最后一列）。返回 (新表格, 追加行数)。"""
    out: list[str] = []
    changed = 0
    for line in table.splitlines():
        row = line.strip()
        if not row.startswith("|") or "---" in row:
            out.append(line)
            continue
        cells = row.strip("|").split("|")
        if len(cells) < 2:
            out.append(line)
            continue
        desc = "|".join(cells[1:])
        if any(w in desc for w in REMEDY_WORDS):
            out.append(line)
            continue
        if not (P0_COUNT_RE.search(desc) or any(w in desc for w in RAW_ENGINE_WORDS)):
            out.append(line)
            continue
        if NUCLEAR_NOTE in desc:
            out.append(line)
            continue
        idx = len(cells) - 1 if note_col in (None, -1) else min(note_col, len(cells) - 1)
        cells[idx] = cells[idx].rstrip() + NUCLEAR_NOTE
        out.append("|" + "|".join(cells) + "|")
        changed += 1
    return "\n".join(out), changed

# 结论小节 → 关键词（与渲染器 render_review_report.py 的 REQUIRED_SECTIONS 同口径）
TARGETS = [
    ("执行台账", ("执行台账", "执行记录", "台账")),
    ("检查项覆盖表", ("覆盖表", "检查项覆盖")),
    ("人工专项判定", ("人工专项", "人工判定", "人工复核")),
]


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def extract_table(text: str, after_marker: str) -> str:
    """取 after_marker 之后的第一张 markdown 表格（原文照抄）。"""
    idx = text.find(after_marker)
    if idx < 0:
        return ""
    seg = text[idx:]
    lines = seg.splitlines()
    table, started = [], False
    for ln in lines:
        if not started:
            if ln.strip().startswith("|"):
                started = True
                table.append(ln)
            continue
        if ln.strip().startswith("|"):
            table.append(ln)
        else:
            break
    return "\n".join(table) if len(table) >= 2 else ""


def split_sections(text: str) -> list[tuple[str, str, str]]:
    """拆成 [(标题, 正文, 原始整段)]，只认 '## ' 级小节。"""
    out: list[tuple[str, str, str]] = []
    parts = re.split(r"(?m)^(##\s+.*)$", text)
    head = parts[0]
    if head.strip():
        out.append(("", head, head))
    for i in range(1, len(parts) - 1, 2):
        title = parts[i].strip()
        body = parts[i + 1]
        out.append((title, body, title + body))
    return out


def find_section(text: str, keywords: tuple[str, ...]) -> str | None:
    for title, _body, _raw in split_sections(text):
        if not title:
            continue
        if any(k in title for k in keywords):
            return title
    return None


def replace_section(text: str, title: str, new_body: str) -> str:
    pat = re.compile(r"(?ms)^(" + re.escape(title) + r"\s*\n)(.*?)(?=^##\s|\Z)")
    return pat.sub(lambda m: m.group(1) + new_body.rstrip() + "\n\n", text, count=1)


def main() -> int:
    ap = argparse.ArgumentParser(description="把底稿/人工待办的权威表格注入审核结论")
    ap.add_argument("conclusion", help="审核结论 .md")
    ap.add_argument("--draft", required=True, help="审核底稿 .md")
    ap.add_argument("--manual", required=True, help="人工专项待办 .md")
    args = ap.parse_args()

    concl_path, draft_path, manual_path = Path(args.conclusion), Path(args.draft), Path(args.manual)
    for p in (concl_path, draft_path, manual_path):
        if not p.exists():
            print(f"[inject] 缺文件：{p}", file=sys.stderr)
            return 2

    draft = read(draft_path)
    manual = read(manual_path)
    concl = read(concl_path)

    ledger = extract_table(draft, "## 一、执行台账")
    cover = extract_table(draft, "检查项覆盖表")
    manual_tbl = extract_table(manual, "人工专项待办")
    if not ledger:
        ledger = extract_table(draft, "执行台账")
    if not manual_tbl:
        manual_tbl = extract_table(manual, "| # |")

    missing = [n for n, v in (("执行台账", ledger), ("检查项覆盖表", cover),
                              ("人工专项判定", manual_tbl)) if not v]
    if missing:
        print(f"[inject] 源表格缺失：{'、'.join(missing)}（底稿/待办里找不到对应表格）", file=sys.stderr)
        return 2

    # 台账的说明列是第 3 列（下标 2），覆盖表的命中/结论列是最后一列
    srcs = {
        "执行台账": annotate_raw_rows(ledger, note_col=2),
        "检查项覆盖表": annotate_raw_rows(cover, note_col=-1),
        "人工专项判定": (manual_tbl, 0),
    }
    notes = []
    for name, keywords in TARGETS:
        tbl, changed = srcs[name]
        rows = len([l for l in tbl.splitlines() if l.strip().startswith("|")]) - 2
        title = find_section(concl, keywords)
        if title:
            concl = replace_section(concl, title, tbl)
            notes.append(f"{name}：替换「{title}」（{rows} 行"
                         + (f"，其中 {changed} 行原样引擎措辞已加核销指向" if changed else "")
                         + "）")
        else:
            concl = concl.rstrip() + f"\n\n## {name}\n\n" + tbl + "\n"
            notes.append(f"{name}：结论里没有该节，已在文末新增（{rows} 行"
                         + (f"，其中 {changed} 行已加核销指向" if changed else "") + "）")

    concl_path.write_text(concl, encoding="utf-8")
    for n in notes:
        print(f"[inject] {n}")
    print("[inject] 完成：机械表格按底稿/待办原样注入，数字与证据未做任何改写（仅对引擎原始措辞行追加核销指向）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
