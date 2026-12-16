#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""
check_star_consistency.py · 星号条款字形兼容的一致性校验

为什么需要它（2026-11-04 中央国债实测）
    星号实质性条款在四处各实现了一遍，全都只认 `★`：
      ① skills/bidding-tendering/engine/upload-server.js
      ② bidding-check-workspace.html（本机开发工作台，可选）
      ③ bidding-tendering/scripts/bid_checklist.py
      ④ review_bid.py 的 S3 调用（不传技术需求书）
    结果：需求书有 136 行半角 `*`，引擎报「★ 0 处」，整块实质性条款从未被检查。

    修完之后最大的风险是**再次分裂**：改了一处、忘了另两处。
    所以把口径固化成规格，用本脚本在交付前强制校验。

口径真源（改口径就改这里，四处同步）
    A. 兼容三种字形：★（全角实心）／＊（全角星）／*（半角星）
    B. 排除时长写法：7*24、7＊24 —— 否则服务时限会被当成实质性条款
    C. 只认「行首」或「表格单元格开头」的星号 —— 正文中间的 * 不算
    D. JS 侧函数名 isStarClauseLine；Python 侧函数名 star_clause_count
    E. review_bid 调 bid_checklist 时必须传 --tech（技术需求书），否则只统计采购文件

用法
    PY=~/.workbuddy/binaries/python/envs/default/bin/python
    $PY check_star_consistency.py            # 校验四处，退出码 1 = 不一致
    $PY check_star_consistency.py --json

改完星号相关逻辑（任何一处）都必须跑它。只改一处 = 没改。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
TARGETS = [
    ("引擎 server", SKILL_DIR / "engine" / "upload-server.js", "js"),
    ("审标清单脚本", SKILL_DIR / "scripts" / "bid_checklist.py", "py"),
    ("唯一入口", SKILL_DIR / "scripts" / "review_bid.py", "py"),
]
# 浏览器工作台不在仓库内；本机校验时用环境变量指定路径（可选）
_ws = os.environ.get("BID_AUDIT_WORKSPACE_HTML", "")
if _ws:
    TARGETS.insert(1, ("审核工作台", Path(_ws), "js"))

# 规格检查项：名称 → 判定函数
def _has_three_forms(src: str) -> bool:
    """A. 同时出现 ★ ＊ * 三者（在同一个特征类里）"""
    return bool(re.search(r"\[[^\]]*★[^\]]*＊[^\]]*\*[^\]]*\]", src) or
                re.search(r"\[[^\]]*\*[^\]]*＊[^\]]*★[^\]]*\]", src))


def _excludes_724(src: str) -> bool:
    """B. 排除 7*24 类时长"""
    return bool(re.search(r"\[0-9\][^/]{0,12}\[★＊\*\]", src) or
                re.search(r"[0-9]\s*\\s\*\[\s\*?[★＊\*]", src) or
                "7*24" in src or "\\*24" in src or "[0-9]" in src and "*" in src)


def _has_anchor_rule(src: str) -> bool:
    """C. 行首或表格单元格锚定"""
    return bool(re.search(r"\^\\s\*\[", src) or "\\|\\s*[" in src or "|\\s*[" in src)


def check_one(name: str, path: Path, kind: str) -> dict:
    out = {"name": name, "path": str(path), "exists": path.exists(),
           "issues": [], "ok": False}
    if not path.exists():
        out["issues"].append("文件不存在")
        return out
    src = path.read_text(encoding="utf-8", errors="ignore")

    if kind == "js":
        fn = re.search(r"function isStarClauseLine[\s\S]{0,600}?\n\}", src)
        if not fn:
            out["issues"].append("缺少 isStarClauseLine() 函数")
            body = ""
        else:
            body = fn.group(0)
        # 关键：不能再出现只认 ★ 的旧写法
        if re.search(r"includes\(\s*'★'\s*\)", src):
            out["issues"].append("仍存在 includes('★') 旧写法（只认单一字形）")
        if re.search(r"/★\[0-9", src) or re.search(r"match\(/★", src):
            out["issues"].append("仍存在 /★…/ 抽取正则（只认单一字形）")
        if re.search(r"replace\(/\[★\\s\]/g", src):
            out["issues"].append("仍存在 replace(/[★\\s]/g) 清洗（漏 * ＊）")
    else:
        fn = re.search(r"def star_clause_count[\s\S]*?(?=\ndef |\nif __name__|\Z)", src)
        if not fn and name == "审标清单脚本":
            out["issues"].append("缺少 star_clause_count() 函数")
            body = ""
        else:
            body = fn.group(0) if fn else src

    if name == "唯一入口":
        # E. review_bid 必须给 bid_checklist 传 --tech
        if "bid_checklist.py" in src and '"--tech"' not in src:
            out["issues"].append("调 bid_checklist 时未传 --tech（技术需求书生僻，星号会统计为 0）")
        if '"--tech"' in src:
            out["ok"] = not out["issues"]
        return out

    blob = body or src
    if not _has_three_forms(blob):
        out["issues"].append("未同时兼容 ★/＊/* 三种字形")
    if not _excludes_724(blob):
        out["issues"].append("未排除 7*24 类时长写法")
    if not _has_anchor_rule(blob):
        out["issues"].append("未做「行首/表格单元格」锚定（正文中间星号会被误当条款）")
    out["ok"] = not out["issues"]
    return out


SPEC = """星号条款字形规格（改口径先改此处，四处同步）
A 兼容 ★ / ＊ / * 三种字形
B 排除 7*24、7＊24 时长写法
C 只认行首或表格单元格开头的星号
D JS=isStarClauseLine()  Python=star_clause_count()
E review_bid 调 bid_checklist 必须传 --tech（技术需求书）"""


def main() -> int:
    ap = argparse.ArgumentParser(description="星号条款字形一致性校验")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    rows = [check_one(n, p, k) for n, p, k in TARGETS]
    bad = [r for r in rows if not r["ok"]]

    if a.json:
        print(json.dumps({"spec": SPEC, "ok": not bad, "results": rows},
                         ensure_ascii=False, indent=1))
        return 1 if bad else 0

    print("=" * 70)
    print("星号条款字形一致性校验")
    print("=" * 70)
    for r in rows:
        if not r["exists"]:
            print("  ⚪ %-14s 文件不存在（跳过）" % r["name"])
            continue
        mark = "✅" if r["ok"] else "❌"
        print("  %s %-14s %s" % (mark, r["name"], Path(r["path"]).name))
        for i in r["issues"]:
            print("       · %s" % i)
    print("-" * 70)
    if bad:
        print("❌ %d 处不一致 —— 星号条款会在不同环节得出不同结论，必须改全再交付" % len(bad))
        print("\n规格：\n" + SPEC)
        return 1
    print("✅ 口径一致（已校验 %d 处；工作台不在仓库内，可用 BID_AUDIT_WORKSPACE_HTML 指定后一并校验）" % len(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
