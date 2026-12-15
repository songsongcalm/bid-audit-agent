#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""server_selfcheck.py — 服务器部署版 S0 审前自检（替代原 Node 浏览器工作台自检）

检查三件事（全部失败即 EXIT 1，审核前先修）：
  1. 规则真源 rules/*.json 齐全且可解析、关键表非空；
  2. S2 引擎 engine/upload-server.js 存在且 `node --check` 语法通过；
  3. 核心审核脚本与 S9 兄弟体检工具就绪。
不依赖 pydeps / 浏览器 / acorn；Node 由沙箱镜像自带。
"""
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
SKILLS = SKILL.parent

RULES = {
    "vendors.json": "vendors",
    "products.json": "products",
    "clients.json": "sales",
    "categories.json": "categories",
    "typo.json": "rules",
}
CORE_SCRIPTS = [
    "review_bid.py",
    "render_review_report.py",
    "extract_docx_text.py",
    "read_through_check.py",
    "check_typos.py",
    "check_revision_diff.py",
    "check_response_mapping.py",
    "person_cert_matrix.py",
]
SIBLING_TOOLS = [
    SKILLS / "docx-safe-edit" / "scripts" / "ooxml_structure_check.py",
    SKILLS / "docx-toolkit" / "scripts" / "docx_audit.py",
]


def main() -> int:
    node = "node"
    if "--node" in sys.argv:
        i = sys.argv.index("--node")
        if i + 1 < len(sys.argv):
            node = sys.argv[i + 1]

    errors = []

    # 1) 规则真源
    rules_dir = SKILL / "rules"
    ok_rules = 0
    for fn, key in RULES.items():
        p = rules_dir / fn
        if not p.exists():
            errors.append(f"缺规则文件 {fn}")
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            vals = data.get(key)
            if not vals:
                errors.append(f"规则文件 {fn} 的 {key} 为空")
            else:
                ok_rules += 1
        except Exception as e:
            errors.append(f"规则文件 {fn} 解析失败：{e}")

    # 2) Node + S2 引擎
    engine_js = SKILL / "engine" / "upload-server.js"
    node_ver = ""
    try:
        node_ver = subprocess.run([node, "-v"], capture_output=True, text=True, timeout=10).stdout.strip()
        if not node_ver:
            errors.append(f"Node 不可用：{node}")
    except Exception as e:
        errors.append(f"Node 不可用：{e}")
    if not engine_js.exists():
        errors.append(f"缺引擎脚本 {engine_js}")
    elif node_ver:
        p = subprocess.run([node, "--check", str(engine_js)], capture_output=True, text=True, timeout=30)
        if p.returncode != 0:
            errors.append("引擎脚本语法检查失败：" + ((p.stderr or p.stdout).strip()[:300]))

    # 3) 核心脚本 + S9 兄弟工具
    miss_core = [s for s in CORE_SCRIPTS if not (HERE / s).exists()]
    if miss_core:
        errors.append("缺核心脚本：" + "、".join(miss_core))
    miss_sib = [p.name for p in SIBLING_TOOLS if not p.exists()]
    if miss_sib:
        errors.append("缺 S9 体检工具：" + "、".join(miss_sib))

    if errors:
        print("SELFCHECK: 未通过")
        for e in errors:
            print(" - " + e)
        return 1

    note = (f"规则 {ok_rules}/{len(RULES)} 可解析｜{node_ver}｜引擎语法 OK"
            f"｜核心脚本 {len(CORE_SCRIPTS)}/{len(CORE_SCRIPTS)}｜S9 体检工具就绪")
    print("SELFCHECK: " + note)
    return 0


if __name__ == "__main__":
    sys.exit(main())
