#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""server_selfcheck.py — 服务器部署版 S0 审前自检（替代原 Node 浏览器工作台自检）

检查四件事（全部失败即 EXIT 1，审核前先修）：
  1. 规则真源 rules/*.json 齐全且可解析、关键表非空；
  2. S2 引擎 engine/upload-server.js 的内联规则表（vendors/clients/products/categories/typoLib）
     与 rules/*.json 逐项一致——防止“规则声明了但没被消费/两端漂移”；
  3. S2 引擎存在且 `node --check` 语法通过；
  4. 核心审核脚本与 S9 兄弟体检工具就绪。
不依赖 pydeps / 浏览器 / acorn；Node 由沙箱镜像自带。
"""
import json
import re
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




def _js_block(js, const_name):
    m = re.search(r"const\s+" + re.escape(const_name) + r"\s*=\s*\[(.*?)\n\];", js, re.S)
    return m.group(1) if m else None


def _js_strings(block):
    return [m.group(1).replace("\\'", "'")
            for m in re.finditer(r"'((?:[^'\\]|\\.)*)'", block or "")]


def _js_object_list(block, with_key):
    if with_key:
        pat = r"\{\s*key:'([^']*)'\s*,\s*name:'([^']*)'\s*,\s*kws:\[([^\]]*)\]\s*\}"
        return [(m.group(1), m.group(2), tuple(_js_strings(m.group(3))))
                for m in re.finditer(pat, block or "")]
    pat = r"\{\s*name:'([^']*)'\s*,\s*kws:\[([^\]]*)\]\s*\}"
    return [(m.group(1), tuple(_js_strings(m.group(2))))
            for m in re.finditer(pat, block or "")]


def check_engine_sync(rules_dir, engine_js, errors):
    """校验引擎内联规则表与 rules/*.json 一致，返回通过项数（最多 5）。"""
    if not engine_js.exists():
        return 0
    js = engine_js.read_text(encoding="utf-8")
    ok = 0
    checks = []
    try:
        vj = json.loads((rules_dir / "vendors.json").read_text(encoding="utf-8"))["vendors"]
        js_v = _js_strings(_js_block(js, "SERVER_VENDORS"))
        checks.append(("vendors", set(js_v) == set(vj), f"引擎 {len(set(js_v))} 家 / 真源 {len(set(vj))} 家"))
        cj = json.loads((rules_dir / "clients.json").read_text(encoding="utf-8"))["sales"]
        js_c = _js_strings(_js_block(js, "SERVER_CLIENT_SALES"))
        checks.append(("clients.sales", js_c == cj, f"引擎 {len(js_c)} 家 / 真源 {len(cj)} 家"))
        pj = json.loads((rules_dir / "products.json").read_text(encoding="utf-8"))["products"]
        js_p = _js_object_list(_js_block(js, "SERVER_PRODUCTS"), True)
        exp_p = [(x["key"], x["name"], tuple(x["kws"])) for x in pj]
        checks.append(("products", js_p == exp_p, f"引擎 {len(js_p)} 组 / 真源 {len(exp_p)} 组"))
        catj = json.loads((rules_dir / "categories.json").read_text(encoding="utf-8"))["categories"]
        js_cat = _js_object_list(_js_block(js, "PRODUCT_CATEGORIES"), False)
        exp_cat = [(x["name"], tuple(x["kws"])) for x in catj]
        checks.append(("categories", js_cat == exp_cat, f"引擎 {len(js_cat)} 类 / 真源 {len(exp_cat)} 类"))
        tj = json.loads((rules_dir / "typo.json").read_text(encoding="utf-8"))["rules"]
        m = re.search(r"const typoLib = \[(.*?)\n  \];", js, re.S)
        js_t = re.findall(r"\{\s*re:/((?:\\.|[^/])*)/\s*,\s*msg:'", m.group(1)) if m else []
        checks.append(("typoLib", js_t == [x["pattern"] for x in tj], f"引擎 {len(js_t)} 条 / 真源 {len(tj)} 条"))
    except Exception as e:
        errors.append(f"规则与引擎一致性检查异常：{e}")
        return ok
    for name, good, detail in checks:
        if good:
            ok += 1
        else:
            errors.append(f"规则未同步：{name}（{detail}）——改 rules/*.json 后须同步 engine/upload-server.js")
    return ok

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

    # 2) 规则真源 ↔ 引擎内联表一致性
    engine_js = SKILL / "engine" / "upload-server.js"
    sync_ok = check_engine_sync(rules_dir, engine_js, errors)

    # 3) Node + S2 引擎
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

    # 4) 核心脚本 + S9 兄弟工具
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

    note = (f"规则 {ok_rules}/{len(RULES)} 可解析｜引擎内联表同步 {sync_ok}/5｜{node_ver}｜引擎语法 OK"
            f"｜核心脚本 {len(CORE_SCRIPTS)}/{len(CORE_SCRIPTS)}｜S9 体检工具就绪")
    print("SELFCHECK: " + note)
    return 0


if __name__ == "__main__":
    sys.exit(main())
