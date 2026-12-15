#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
"""check_report_toolchain.py — 报告工具链自检（2026-11-06）

为什么要有它
------------
用户原话：「渲染器下次会不会又没了，然后又会导致输出的内容不一致」。

这个担心有依据，两种丢法都真实发生过：
  1. **2026-11-05 丢法**：报告用 `/tmp` 下的临时生成器手搓，`/tmp` 一清理就没了，
     下次只能重写一个 → 格式必然又不一样。这是"渲染器不存在"的丢法。
  2. **skill 升级丢法**：skill 升级是**整文件覆盖**，不报错但会静默冲掉本地修复。
     如果 `render_review_report.py` 或模板被旧版覆盖回去：
       · 模板退回没有 `{{K3_LBL}}` 的旧版 → KPI 第 3/4 卡又变回「已确认合规 / 现状测算」；
       · 渲染器退回没有 `check_sections()` 的旧版 → 单薄报告又能出；
       · 两处一起退 → 同一份结论文件渲染出两种报告，就是用户说的"输出内容不一致"。
     这是"渲染器还在、但已经是旧版"的丢法，更隐蔽。

所以：三件套齐备 + 契约完整，才算能出报告。本脚本只做检查，不改任何文件。

检查内容
--------
  A. 三个文件在不在：render_review_report.py / review-report-template.html / report_style_check.py
  B. 渲染器契约：REQUIRED_SECTIONS / check_sections / base_level / K1_LBL（骨架闸门 + 定级后缀 + KPI 标签）
  C. 模板契约：{{K1}}–{{K4}} + {{K1_LBL}}–{{K4_LBL}} + {{VERDICT}} + 正文区锚点
  C2. 主链路契约：S2c 默认全量 / 主链路显式传 --max-hits / 举证脚本认 .txt /
      模型语义分析层的分块基线·引文核验·两道 prompt 约束（防升级回退）
  D. 打印三件套指纹（SHA256 前 12 位），便于和上次比对是不是被换过

用法
----
  PY=~/.workbuddy/binaries/python/envs/default/bin/python
  $PY check_report_toolchain.py            # 人读
  $PY check_report_toolchain.py --json     # 机读（收尾体检接）

退出码：0 = 齐备可用；1 = 有缺失或被旧版覆盖（按提示修）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent

RENDERER = HERE / "render_review_report.py"
TEMPLATE = SKILL / "assets" / "review-report-template.html"
STYLE = HERE / "report_style_check.py"

# 渲染器必须含的符号（丢了就是被旧版覆盖）
RENDERER_MUST = {
    "REQUIRED_SECTIONS": "结论文件骨架清单（缺了 → 单薄报告又能出）",
    "def check_sections": "骨架闸门函数（缺了 → 正文写 2 行也照样出报告）",
    "def base_level": "定级后缀归一化（缺了 → P0·必须 会被判非法定级）",
    "K1_LBL": "KPI 标签可覆盖（缺了 → 第 3/4 卡回到「已确认合规 / 现状测算」）",
    "def map_findings": "整改清单编号（核心，绝不能丢）",
    "def check_manual": "人工专项三列必填校验",
    "def check_ledger_consistency": "台账 / 证据一致性闸（缺了 → 台账写全跑但快照是 SKIP、"
                                    "S2b 命中数手写、红像素当视觉确认，全能混进报告）",
    "_iter_ledger_rows": "台账行解析（S2b / S2c 这类带字母的步骤号必须认，缺了闸门空转）",
    "LEDGER_REMAKE_WORDS": "补跑 / 改口径说明词（区分「真补跑」与「默默升级」）",
    "PIXEL_WORDS": "像素类证据词（用来拦「像素占比冒充视觉确认」）",
    "S2C_CAP_WORDS": "S2c 上限披露词（缺了 → 80 条截断又能写成全量 0 缺陷）",
    "_cov_rows": "覆盖表行数统计（缺了 → ⑥⑦ 两道「底稿 vs 结论」对账闸无法工作）",
    "底稿台账有": "⑥ 底稿台账步骤不得少搬（缺了 → 41KB 塌成 24KB 那类事故可复发）",
    "覆盖表 " + chr(123) + "dcov": "⑦ 覆盖表条数不得缩水（缺了 → 逐项交代可被压成一句话）",
    "require_scope": "范围边界硬闸开关（缺了 → 报告可以完全不写「不审什么」）",
    "FULL_SECTIONS": "定版节清单真源（缺了 → 文档里的「定版 N 节」无从校验，只能手写必漂）",
}

# 模板必须含的占位符
TPL_MUST = {
    "{{K1}}": "P0 计数",
    "{{K2}}": "P1 计数",
    "{{K3}}": "第 3 卡数值",
    "{{K4}}": "第 4 卡数值",
    "{{K1_LBL}}": "第 1 卡标签",
    "{{K2_LBL}}": "第 2 卡标签",
    "{{K3_LBL}}": "第 3 卡标签（缺了 → 模板是旧版）",
    "{{K4_LBL}}": "第 4 卡标签（缺了 → 模板是旧版）",
    "{{VERDICT}}": "一句话结论",
    "{{META_EXTRA}}": "头部附加字段锚点（投标人 / 投标截止 / 控制价 / 报价）",
    "4. 正文区": "正文区锚点 SEC_BEGIN",
    "5. 页脚": "页脚锚点 SEC_END",
}


# 主链路契约：这三处都是「改对了但下次 skill 升级会被整文件覆盖回去」的点。
# 光靠文档记住没用，必须让体检脚本逐轮查。
ENGINE_MUST = {
    "check_revision_diff.py": [
        ("default=5000", "S2c 探针默认必须全量（default=80 会把后半册静默截断，"
                         "底稿却自称「已全量扫描」）"),
    ],
    "review_bid.py": [
        ("\"--max-hits\", \"5000\"", "主链路 S2c / S3.6 调用必须显式传全量上限，"
                                     "否则探针默认值一旦被覆盖回 80 又会漏检"),
    ],
    "extract_evidence_requirements.py": [
        ("path.suffix.lower() in (\".txt\", \".md\")",
         "招标文件是 .txt/.md 时不能崩（曾因硬用 docx.Document 导致采购文件整册未读、缺证假 0）"),
    ],
    # ⚠️ 模型语义分析层不放在 ENGINE_MUST 里做子串匹配：marker 若在文档字符串/自测里
    # 也出现过，子串匹配就永远命中，闸门形同虚设（2026-11-06 负向测试实测踩到）。
    # 改成导入模块直接比对**常量值**，改哪一行都能抓到 → 见 _check_semantic_layer()。
}


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()[:12]


SEMANTIC = HERE / "read_through_check.py"

# 模型语义分析层的硬约束：(取值方式, 期望, 说明)
SEMANTIC_MUST = [
    ("BLOCK_CHARS", 2000, "分块基线 2000 字符/块 —— 盲测 7 块 7 真 0 误报就是这个配置，"
                          "改任意值结论就不再对它成立"),
    ("MIN_QUOTE", 2, "引文最短 2 字 —— 调到 4 会把 3 字真错字「时时间」当「过短」拒掉（已踩过）"),
]

# 这两句必须活在 PROMPT / JUDGE_PROMPT 常量里（不是文件别处的注释）
SEMANTIC_PROMPT_MUST = [
    ("PROMPT", "宁可少报", "通读 prompt 的误报抑制约束（缺了 → 满屏风格建议淹没真错）"),
    ("PROMPT", "不要给改写建议", "通读 prompt 必须禁改写建议（要改写就是代笔，不是审标）"),
    ("PROMPT", "不要报", "通读 prompt 必须有排除项（否则标点风格、换行全被报上来）"),
    ("JUDGE_PROMPT", "拿不准一律判", "二审 prompt 的保守口径（缺了 → 假阳性被当风险报到客户面前）"),
    ("JUDGE_PROMPT", "不要提出新问题", "二审 prompt 必须禁新问题（否则与通读重叠、同一问题重复计数）"),
    ("JUDGE_PROMPT", "不要给改写建议", "二审 prompt 同样禁改写建议"),
]


def _check_semantic_layer() -> list[str]:
    """导入模块比对常量值（不用子串匹配 —— 子串会在文档字符串里误命中，闸门就空转了）。"""
    if not SEMANTIC.exists():
        return [f"模型语义分析层脚本不存在：{SEMANTIC}"
                "（探针抓不到的语义错字全靠它，缺了等于回到「0 命中 = 没错字」的假绿）"]
    sys.path.insert(0, str(HERE))
    try:
        import importlib

        m = importlib.import_module("read_through_check")
        m = importlib.reload(m)
    except Exception as e:  # noqa: BLE001 导入失败本身就是问题
        return [f"read_through_check.py 导入失败：{type(e).__name__}: {e}"]
    finally:
        if str(HERE) in sys.path:
            sys.path.remove(str(HERE))

    probs: list[str] = []
    for name, want, why in SEMANTIC_MUST:
        got = getattr(m, name, None)
        if got != want:
            probs.append(f"语义层 `{name}` = {got!r}，应为 {want!r} —— {why}")
    if not callable(getattr(m, "verify_items", None)):
        probs.append("语义层缺 `verify_items()` —— 引文不逐字核验，模型编的引文会原样进报告")
    for mod, kw, why in SEMANTIC_PROMPT_MUST:
        txt = getattr(m, mod, "")
        if kw not in txt:
            probs.append(f"语义层 `{mod}` 缺「{kw}」—— {why}")
    return probs


CHAIN_DOC = HERE.parent / "references" / "chains" / "bid-review.md"
# 只在特定情形追加的步骤：不算进「常驻步数」
OPTIONAL_STEPS = {"S12": "PDF 来稿", "S3.6": "复审 --prev"}


def _check_counts() -> list[str]:
    """文档里的步数 / 覆盖条数必须等于代码实测（2026-11-06 加）。

    为什么单列：这两个数字是判断「这次跑全了没」的依据，却一直是手写的——
    文档写「引擎项 21 条」而代码是 23 条，没有任何一处会发现。
    口径 fail-closed：文档里抠不到数字也算漂移（不写数字比写错更难查）。
    """
    import re as _re
    import sys as _sys
    _sys.path.insert(0, str(HERE))
    try:
        import review_bid as RB          # noqa: WPS433 —— 只读常量，不执行 main
    except Exception as e:
        return [f"无法导入 review_bid 读取覆盖表常量（{e}）——条数校验失效"]
    _sys.path.pop(0)

    src = RB.__file__ and Path(RB.__file__).read_text(encoding="utf-8", errors="ignore") or ""
    steps: list[str] = []
    for m in _re.finditer(r'L\.add\(\s*(?:f?)"([^"]+)"', src):
        sid = m.group(1).split()[0].rstrip("（")
        if _re.match(r"^S\d", sid) and sid not in steps:
            steps.append(sid)
    always = [x for x in steps if x not in OPTIONAL_STEPS]

    doc = CHAIN_DOC.read_text(encoding="utf-8", errors="ignore") if CHAIN_DOC.exists() else ""
    if not doc:
        return [f"链文档不存在：{CHAIN_DOC} —— 步数/条数无法核对"]
    m1 = _re.search(r"\*\*(\d+) 步\*\*", doc)
    m2 = _re.search(r"引擎项 (\d+) 条", doc)
    m3 = _re.search(r"人工专项 (\d+) 条", doc)

    errs: list[str] = []
    if not m1:
        errs.append("链文档里找不到「**N 步**」——步数没写死，读者无从判断跑全了没")
    elif int(m1.group(1)) != len(always):
        errs.append(f"链文档写「{m1.group(1)} 步」，代码常驻步骤是 {len(always)} 步"
                    f"（另有可选：{'、'.join(OPTIONAL_STEPS)}）—— 手写数字已漂")
    if not m2:
        errs.append("链文档里找不到「引擎项 N 条」——覆盖表条数没写死")
    elif int(m2.group(1)) != RB.N_AUTO:
        errs.append(f"链文档写「引擎项 {m2.group(1)} 条」，COVERAGE_ITEMS 里是 {RB.N_AUTO} 条")
    if not m3:
        errs.append("链文档里找不到「人工专项 N 条」——人工专项条数没写死")
    elif int(m3.group(1)) != RB.N_MANUAL:
        errs.append(f"链文档写「人工专项 {m3.group(1)} 条」，COVERAGE_ITEMS 里是 {RB.N_MANUAL} 条")

    # ── 现状数字全库对账（2026-11-06 补）────────────────────────────────
    # 原来只校验 chains/bid-review.md 一份，其余文档自由漂移：同一个「覆盖表条数」
    # 曾同时在 asset-index 写 29、checks 写 31、logic 写 33，三处没有一处报警。
    # 口径：行内含历史标记（当时/之前/曾…）＝叙述当时的事实，豁免不改。
    _n_total = RB.N_AUTO + RB.N_MANUAL
    _n_step = len(always)
    _n_auto, _n_man = RB.N_AUTO, RB.N_MANUAL
    _n_py = len(list((SKILL / "scripts").glob("*.py")))
    _n_ref = len(list((SKILL / "references").glob("*.md")))
    _n_chain = len(list((SKILL / "references" / "chains").glob("*.md")))
    try:
        _sys.path.insert(0, str(HERE))
        import render_review_report as _RR       # noqa: WPS433 —— 只取常量，不执行 main
        _n_sec = len(getattr(_RR, "FULL_SECTIONS", []))
    except Exception:
        _n_sec = 0                                # 取不到就不校验节数，不制造假红灯
    finally:
        _sys.path.pop(0)
    _RULES = (
        # 「覆盖表有 33 项」「定版结构：14 节」「人工专项判定（现行 10 项」
        # 这几种写法都真实出现过，规则一律留 0-8 个非数字字符的余量。
        (r"覆盖表[^0-9\n，。、]{0,8}(\d+)\s*项", (_n_total,), "覆盖表条数"),
        (r"(\d+)\s*项覆盖表", (_n_total,), "覆盖表条数"),
        (r"共\s*\*{0,2}(\d+)\s*步", (_n_step,), "常驻步数"),
        (r"常驻[^0-9\n]{0,6}(\d+)\s*步", (_n_step,), "常驻步数"),
        (r"按?序跑\s*\*{0,2}(\d+)\s*步", (_n_step,), "常驻步数"),
        (r"(\d+)\s*/\s*(\d+)\s*步已跑", (_n_step, _n_step), "步数覆盖"),
        (r"全量步骤\s*(\d+)\s*/\s*(\d+)", (_n_step, _n_step), "步数覆盖"),
        (r"(\d+)\s*[项条]人工专项", (_n_man,), "人工专项条数"),
        (r"人工专项[^0-9\n，。、]{0,8}(\d+)\s*[条项]", (_n_man,), "人工专项条数"),
        (r"引擎项[^0-9\n]{0,6}(\d+)\s*条", (_n_auto,), "引擎项条数"),
        # 资产总数随文件增减而变，最容易整套过期；要求后面跟「+」才校验，
        # 避开「其余 26 个脚本」「0 个脚本实现」这类叙述。
        (r"(\d+)\s*个脚本\s*\+", (_n_py,), "脚本总数"),
        (r"(\d+)\s*份\s*references", (_n_ref,), "references 总数"),
        (r"(\d+)\s*份链文件", (_n_chain,), "链文件数"),
    )
    if _n_sec:                                    # 节清单取到了才校验，否则跳过
        _RULES += ((r"定版[^0-9\n，。、]{0,8}(\d+)\s*节", (_n_sec,), "定版节数"),)
    _HIST = ("当时", "之前", "曾经", "旧口径", "原写", "那轮", "曾把", "曾因", "历史")
    _docs = [SKILL / "SKILL.md"] + sorted((SKILL / "references").glob("**/*.md"))
    _hits: dict[str, int] = {}                     # 每个概念被规则认领了几次
    for _f in _docs:
        if not _f.exists():
            continue
        _rel = _f.relative_to(SKILL)
        for _no, _ln in enumerate(_f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if any(w in _ln for w in _HIST):
                continue
            for _pat, _want, _name in _RULES:
                for _m in _re.finditer(_pat, _ln):
                    _hits[_name] = _hits.get(_name, 0) + 1
                    _got = tuple(int(g) for g in _m.groups())
                    if _got != _want:
                        _w = "/".join(map(str, _want))
                        errs.append(f"{_rel}:{_no} 写「{_m.group(0)}」，"
                                    f"{_name}实际是 {_w} —— 手写数字已漂")
    # 覆盖下限：每个概念必须至少被认领一次。全部改写成规则不认识的句式时，
    # 上面的正则会 0 命中 —— 0 命中≠没问题，是「这一层根本没在管」。
    for _pat, _want, _name in _RULES:
        if _hits.get(_name, 0) == 0:
            errs.append(f"「{_name}」在全部文档里一次都没被规则校验到 —— "
                        f"要么文档改成了规则不认识的句式，要么这项检查已空转；"
                        f"补一条 {_pat!r} 能认领的写法，或扩规则")

    # ── 反向覆盖：正则是 fail-open 的，换个句式就静默漏检 ─────────────────
    # 上面全在问「我认识的那些写法对不对」；没人问「有没有该查却没查的写法」。
    # 实测：节数曾写成「定版结构：14 节」、覆盖表写成「覆盖表有 33 项」，
    # 两种都被规则漏掉，闸门照样绿 —— 闸门只能证明「查过的都对」，
    # 证明不了「该查的都查了」。这一层反过来扫：行内出现概念词、旁边是
    # 「数字 + 该概念的量词」，却没有任何规则认领 → 必须给个交代。
    # 三种交代：① 扩规则认领；② 改写成受管句式；③ 登记 _REVERSE_ALLOW 写理由。
    _TOPICS = (
        (r"覆盖表", r"[项条]"), (r"人工专项", r"[项条]"), (r"引擎项", r"[条项]"),
        (r"定版", r"节"), (r"常驻|按序跑", r"步"), (r"步已跑", r"步"),
        (r"个脚本", r"个"), (r"份\s*references", r"份"), (r"份链文件", r"份"),
    )
    # 历史数值只豁免**那一个数字**：放过「由八条扩到」里的旧值，不放过新值。
    _HIST_PRE = _re.compile(r"(由|原|曾|当时|之前|旧)\s*\*{0,2}$")
    _REVERSE_ALLOW = (
        # （行内片段, 为什么不用管）
        ("0 个脚本实现", "说的是某能力零脚本实现，不是脚本总数口径"),
    )
    for _f in _docs:
        if not _f.exists():
            continue
        _rel = _f.relative_to(SKILL)
        for _no, _ln in enumerate(_f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if any(w in _ln for w in _HIST) or any(x in _ln for x, _r in _REVERSE_ALLOW):
                continue
            _spans = [(m.start(), m.end()) for _p, _w, _n in _RULES
                      for m in _re.finditer(_p, _ln)]
            for _topic, _unit in _TOPICS:
                _tps = [m.start() for m in _re.finditer(_topic, _ln)]
                if not _tps:
                    continue
                for _m in _re.finditer(r"(\d+)\s*" + _unit, _ln):
                    if not any(abs(_m.start() - t) <= 30 for t in _tps):
                        continue
                    if any(s <= _m.start() < e or s < _m.end() <= e for s, e in _spans):
                        continue
                    if _HIST_PRE.search(_ln[: _m.start()]):
                        continue
                    errs.append(
                        f"{_rel}:{_no} 出现「{_m.group(0)}」但没有任何规则认领它"
                        f"（同一行在说「{_topic}」）—— 手写数字漏检了："
                        f"要么扩规则，要么改写成受管句式（如「覆盖表 33 项」），"
                        f"要么在 check_report_toolchain._REVERSE_ALLOW 登记并写清理由")
    return errs


def _check_scope_layer() -> list[str]:
    """范围边界 + 签章 + 语义层接线：三项都是「做出来但没接线就等于没做」的点。

    用**导入模块取常量**而不是子串匹配：子串在注释/docstring 里也命中，闸门会空转
    （2026-11-06 已踩过一次）。
    """
    import sys as _sys
    _sys.path.insert(0, str(HERE))
    try:
        import review_bid as RB
    except Exception as e:
        return [f"无法导入 review_bid（{e}）——范围边界/人工专项校验失效"]
    _sys.path.pop(0)

    errs: list[str] = []
    oos = getattr(RB, "OUT_OF_SCOPE", None)
    if not oos:
        errs.append("review_bid 丢了 OUT_OF_SCOPE —— 底稿不会再列「本次不审什么」，"
                    "商务报价/资格文件会被当成查过了")
    elif not all(isinstance(x, (tuple, list)) and len(x) == 3 for x in oos):
        errs.append("OUT_OF_SCOPE 每项必须是（内容, 为什么, 怎么办）三元组 —— 底稿表格会渲染错位")

    names = " ".join(n for n, _k, _kd in RB.COVERAGE_ITEMS if _kd == "manual")
    for kw, why in (("3.27", "签章人工专项丢了 —— 废标第一大类又回到零覆盖"),
                    ("S2d", "模型通读人工专项丢了 —— 语义层没接线，探针天花板没人补")):
        if kw not in names:
            errs.append(f"覆盖表人工专项里没有 `{kw}` —— {why}")

    src = Path(RB.__file__).read_text(encoding="utf-8", errors="ignore")
    if "_walk_limited" not in src:
        errs.append("review_bid 丢了 `_walk_limited` —— auto_discover 若回到 glob('**')，"
                    "文件放在 /tmp 或 home 下会走穿整棵树，表现为「卡住、零输出」")
    return errs


def main() -> int:
    ap = argparse.ArgumentParser(description="报告工具链自检（三件套 + 契约）")
    ap.add_argument("--json", action="store_true", help="机读输出")
    a = ap.parse_args()

    problems: list[str] = []
    notes: list[str] = []
    fp: dict[str, str] = {}

    # ---- A. 三件套在不在 ----
    for p, label in ((RENDERER, "渲染器"), (TEMPLATE, "报告模板"), (STYLE, "样式闸门")):
        if not p.exists():
            problems.append(f"{label}不存在：{p}")
        else:
            fp[label] = sha(p)

    # ---- B. 渲染器契约 ----
    # ⛔ 真实符号用「导入后 hasattr」判定，**不用源码子串**：子串会被注释骗过 ——
    # 把 FULL_SECTIONS 改名成 _FULL_SECTIONS_OLD、再在注释里提一句，`sym in src`
    # 照样 True，闸门空转（2026-11-06 负向实测抓到，与范围闸那次的坑同源）。
    # 但**不是所有项都是模块属性**，分三类，判错会刷假红灯：
    #   ① `def xxx`        → 函数，hasattr + callable
    #   ② _ATTR_CHECK 里的 → 模块级常量 / 函数，hasattr
    #   ③ 其余             → 源码标记（模板占位符 K1_LBL、函数参数 require_scope、
    #                        报错文案「底稿台账有」、f-string 片断），只能查源码
    _ATTR_CHECK = {"REQUIRED_SECTIONS", "FULL_SECTIONS", "LEDGER_REMAKE_WORDS",
                   "PIXEL_WORDS", "S2C_CAP_WORDS", "_iter_ledger_rows", "_cov_rows"}
    if RENDERER.exists():
        src = RENDERER.read_text(encoding="utf-8", errors="ignore")
        _rr = None
        try:
            sys.path.insert(0, str(HERE))
            import render_review_report as _rr          # noqa: WPS433 —— 只取符号
        except Exception as e:
            problems.append(f"渲染器无法导入（{e}）—— 契约校验降级为源码匹配，可信度下降")
        finally:
            sys.path.pop(0)
        for sym, why in RENDERER_MUST.items():
            if sym.startswith("def "):
                ok = callable(getattr(_rr, sym[4:], None)) if _rr is not None else sym in src
            elif sym in _ATTR_CHECK:
                ok = hasattr(_rr, sym) if _rr is not None else sym in src
            else:
                ok = sym in src
            if not ok:
                problems.append(f"渲染器缺 `{sym}` —— {why}（疑似被 skill 升级覆盖成旧版）")
    # ---- C. 模板契约 ----
    if TEMPLATE.exists():
        tpl = TEMPLATE.read_text(encoding="utf-8", errors="ignore")
        for ph, why in TPL_MUST.items():
            if ph not in tpl:
                problems.append(f"模板缺 `{ph}` —— {why}")
        if "kpi-row" not in tpl:
            problems.append("模板缺 `kpi-row` 类 —— 样式闸门 P0-5 会判必需结构缺失")

    # ---- C2. 主链路契约（防 skill 升级把默认上限 / .txt 支持冲回旧版）----
    for fname, marks in ENGINE_MUST.items():
        p = HERE / fname
        if not p.exists():
            problems.append(f"主链路脚本不存在：{p}")
            continue
        src = p.read_text(encoding="utf-8", errors="ignore")
        for mark, why in marks:
            if mark not in src:
                problems.append(f"`{fname}` 缺 `{mark}` —— {why}（疑似被 skill 升级覆盖成旧版）")

    # ---- C3. 模型语义分析层（常量值比对，最容易被 skill 升级冲掉的一环）----
    problems.extend(_check_semantic_layer())
    if SEMANTIC.exists():
        fp["语义分析层"] = sha(SEMANTIC)

    # ---- C4. 文档数字 vs 代码实测（步数 / 引擎项 / 人工专项）----
    problems.extend(_check_counts())
    # ---- C5. 范围边界 / 签章 / 语义层接线（导入模块取常量，防被升级覆盖）----
    problems.extend(_check_scope_layer())

    # ---- D. 位置提醒：必须活在 skill 里，不能是 /tmp ----
    if "/tmp/" in str(RENDERER) or "/var/folders/" in str(RENDERER):
        problems.append(f"渲染器在临时目录（{RENDERER}）—— 会被系统清理，必须放 skill 的 scripts/ 下")
    else:
        notes.append(f"渲染器位置正常（skill 内，不随 /tmp 清理消失）：{RENDERER}")

    if a.json:
        print(json.dumps({"ok": not problems, "problems": problems,
                          "notes": notes, "fingerprint": fp}, ensure_ascii=False, indent=2))
    else:
        if problems:
            print("⛔ 报告工具链不完整，出报告前先修：", file=sys.stderr)
            for p in problems:
                print("   · " + p, file=sys.stderr)
            print("\n修复：从归档恢复 `scripts/render_review_report.py` / "
                  "`assets/review-report-template.html` / `scripts/read_through_check.py`"
                  "（找 *.bak-* 备份，别重写）。", file=sys.stderr)
        else:
            print("✅ 报告工具链齐备：渲染器 / 模板 / 样式闸门三件套契约完整，"
                  "模型语义分析层常量与两道 prompt 约束在位")
            for n in notes:
                print("   · " + n)
            print("   指纹（SHA256 前 12 位）：" +
                  "｜".join(f"{k} {v}" for k, v in fp.items()))
            print("   与上次比对指纹若有变化 → 确认是主动改的还是被覆盖了。")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
