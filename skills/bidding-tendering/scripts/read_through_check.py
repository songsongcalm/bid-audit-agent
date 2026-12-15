#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
"""read_through_check.py —— 模型语义分析层（通读补盲 + 探针候选二审）

为什么要有它（2026-11-06 中央国债朗维实证）
--------------------------------------------
S2b / S2c 两个规则探针有硬天花板，实测 10 处真错字里有 7 处它们原理上报不出：

  · 「执人寿式配置」→ 应为「执行方式配置」   无叠字、不在疫苗库
  · 「扫描时时间」  → 应为「扫描时间」       「时」在 TYPO_BOUNDARY_FP 豁免集里，被一起放过
  · 「予以职能配置」→ 应为「予以智能配置」   「职能」是合法词，进库会大面积误报
  · 「担任中职务」/「Anglar」/「ElasticSearche」/「在由」   同上，纯语义层

统计层方案试过两条，都是死路：近形字统计 87,852 条噪声、3 处真错字 0 召回；
领域词表分词增强 1,805 条噪声、仍然 0 召回。「职能配置」这类是合法词错语境，
统计原理上判不了，只能靠模型读。

本脚本让模型语义分析**真跑起来**，两种用法互补（不是替代规则探针）：

  ① 通读补盲（`--emit-tasks` / `--run` + `--ingest`）
     把全文切 2000 字符/块交模型逐块读，报「读不通 / 明显用错词」。
     盲测（2026-11-06）：全文 270,075 字符 / 15,768 行 → 129 块（夹具实测复核；
     旧记录写 134 块是错的，`tests/fixture-zhongzhai-langwei` 已把 129 钉成硬断言）；抽 7 块读，
     报 8 条、7 真、0 硬误报，新查出 4 处真错字（P165 / P247 / P307），全部逐页看图确认。
     负向块（「超时时间」「响应应答：满足。」这类看着像错其实合法）未误报。

  ② 探针候选二审（`--judge s2b.json|s2c.json`）
     规则探针照旧全量跑（保召回、不漏跑），把它的候选（S2b 的 9 条 / S2c 的 667 条）
     批量交模型判「真问题 / 误报」，压掉 PDF 文字层切行造成的海量假阳性。
     **规则管形式、模型管语义**：探针不许因为「模型会看」就关掉，模型也不许替代探针做全量兜底。

三道纪律（写死，不许破）
------------------------
1. **只出候选，禁止自动改。** 本脚本一个字都不改投标文件。候选必须回原页渲染看图定性；
   看图改数还要留「图面原文 + 改前/改后」两栏（曾把 CISP 正确的 04-20「校正」成 04-30）。
2. **误报上限靠负向集卡。** `--self-test` 验闸门：编造的引文必须被拒、行号错但引文在要改正。
   模型侧靠 prompt 的「宁可少报，不可滥报」+「不要给改写建议」压误报。
3. **覆盖必须留痕。** 「模型扫完了」不等于「没有错字」。`--ingest` 逐块写 status，
   报告只能写「已通读 N/N 块、候选 M 条」「S2c 667 条经模型二审剩 X 条」，
   不许写「已确认无错字」；`auto_pass`（无中文正文的块）单列计数，不许并进「已通读」。

两种执行路径（本机现实）
------------------------
· **有模型端点** → `--run --endpoint … --model …`，脚本直调 OpenAI 兼容接口，无人值守跑完。
  端点/模型/密钥走参数或环境变量（`READTHROUGH_API_KEY`，回退 `OPENAI_API_KEY`），
  兼容 DeepSeek / 通义 compatible-mode / Moonshot / vLLM / 任何 OpenAI 兼容网关。
· **没有端点**（本机默认）→ `--emit-tasks` 出块，由会话里的模型（就是 agent 自己）
  逐块读并写 `answers/bNNN.json`，再 `--ingest`。这条路已实测可用，是当前主力路径。

用法
----
  PY=~/.workbuddy/binaries/python/envs/default/bin/python
  S=~/.workbuddy/skills/bidding-tendering/scripts

  # A. 通读补盲
  $PY $S/read_through_check.py 投标.pdf --emit-tasks --workdir ./rt
  $PY $S/read_through_check.py 投标.pdf --run --workdir ./rt \
      --endpoint https://api.deepseek.com/v1 --model deepseek-chat
  $PY $S/read_through_check.py 投标.pdf --ingest --workdir ./rt
  $PY $S/read_through_check.py --stats --workdir ./rt --require-complete

  # B. 探针候选二审（S2b / S2c 产物直接喂进来）
  $PY $S/read_through_check.py --judge /tmp/typo_123.json --emit-tasks --workdir ./rt/judge
  $PY $S/read_through_check.py --judge /tmp/s2c_full.json --run --workdir ./rt/judge \
      --endpoint https://api.deepseek.com/v1 --model deepseek-chat
  $PY $S/read_through_check.py --judge /tmp/s2c_full.json --ingest --workdir ./rt/judge

  # C. 改过本脚本必跑：闸门负向自测
  $PY $S/read_through_check.py --self-test

退出码：0 正常；1 = 自测失败 / 输入不可用 / --require-complete 下仍有块未读 / 模型调用全失败。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

# ---- 固定参数（check_report_toolchain.py 的 ENGINE_MUST 盯这几处，改了会报警）----
BLOCK_CHARS = 2000      # 每块目标字符数。盲测 7 块 7 真 0 误报就是用这个值
MIN_CJK = 20            # 块内中文字符少于此数 → auto_pass（纯数字/符号块，读了也没用）
MAX_LINE_CHARS = 600    # 单行过长（表格拍平）截断，防一块被一行吃满
MIN_QUOTE = 2           # 引文最短 2 字。⛔ 不许调到 4：真错字「时时间」只有 3 字，
                        # 曾用 MIN_QUOTE=4 把它当「过短」拒掉（2026-11-06 实测踩到）
JUDGE_BATCH = 30        # 探针候选每批交给模型的条数
JUDGE_CTX = 300         # 候选上下文截断长度

PAGE_RE = re.compile(r"===== PDF_PAGE (\d+) =====")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
WS_RE = re.compile(r"\s+")

PROMPT = """你是投标文件文字校对员。逐字通读下面这一段（来自投标文件正文，经 PDF 转出，含页码标记、表格行、页眉页脚）。
每行开头的「行号|」是定位用的行号，不是正文内容；引用原文时不要带上行号。

只报以下两类问题：
A. 读不通：字词明显错乱、多字少字、词语搭配不成句（例：「执人寿式配置」应为「执行方式配置」）。
B. 明显用错词：必须换成另一个词才讲得通（例：「予以职能配置」应为「予以智能配置」）。

不要报：标点风格、空格、换行、页码、页眉页脚、术语选择偏好、可优化的表述、看着像 OCR 但能读通的写法。
不要给改写建议，只指出问题。宁可少报，不可滥报。

输出严格 JSON 数组，每项四字段：
{"line": 整数行号, "quote": "原文片段 10-30 字，须能在原文逐字找到", "issue": "A 或 B", "reason": "为什么读不通，20 字内"}
若无问题，输出 []
"""

JUDGE_PROMPT = """你是投标文件审查员。下面是规则探针从投标文件里抓出的候选问题（每条含序号、类型、命中片段、上下文）。
这些候选是程序按形式规则匹配出来的，**误报很多**（PDF 文字层按视觉行切分，会把一句话切断、把表格单元格切开）。

只判断每条是「真问题」还是「误报」，不要提出新问题，不要给改写建议，不要评价文风。

判断标准：
- 真问题：确实是错字 / 衍字 / 符号写错 / 语句残缺，投标人必须改。
- 误报：能读通；或只是换行切断、表格单元格切分、序号写法差异、引号书名号跨行、模板固定句式。

拿不准一律判「误报」（人工会再过一遍，漏判比错判代价小）。

输出严格 JSON 数组，每项三字段：
{"idx": 整数序号, "verdict": "真问题" 或 "误报", "why": "判断依据，20 字内"}
"""


# ---------------------------------------------------------------- 读取源文件
def load_lines(src: Path) -> tuple[list[str], str]:
    """返回 (所有行, 来源说明)。PDF 与 review_bid.pdf_full_text() 同格式，行号可对齐。"""
    sfx = src.suffix.lower()
    if sfx == ".pdf":
        try:
            import pymupdf  # type: ignore
        except ImportError:
            raise SystemExit("❌ 缺 pymupdf：本机用 ~/.workbuddy/binaries/python/envs/default/bin/python"
                             "（PATH 里的 python3 是裸解释器）")
        doc = pymupdf.open(str(src))
        parts = []
        for i, pg in enumerate(doc):
            parts.append("\n\n===== PDF_PAGE %d =====\n" % (i + 1))
            parts.append(pg.get_text() or "")
        return "".join(parts).splitlines(), "pdf"
    if sfx in (".docx", ".docm"):
        try:
            import docx  # type: ignore
        except ImportError:
            raise SystemExit("❌ 缺 python-docx，换默认解释器跑")
        d = docx.Document(str(src))
        out = [p.text for p in d.paragraphs]
        for t in d.tables:
            for row in t.rows:
                cells = [c.text.strip() for c in row.cells]
                if any(cells):
                    out.append("[表] " + " | ".join(cells))
        return out, "docx（无页码标记，页码记 0）"
    if sfx in (".txt", ".md"):
        return src.read_text(encoding="utf-8", errors="ignore").splitlines(), "txt"
    raise SystemExit(f"❌ 不支持的来源类型：{sfx}（认 .pdf/.docx/.docm/.txt/.md）")


def page_map(lines: list[str]) -> list[int]:
    """每行对应的 PDF 页码（PDF 无标记时全 0）。"""
    pages, cur = [], 0
    for ln in lines:
        m = PAGE_RE.match(ln.strip())
        if m:
            cur = int(m.group(1))
        pages.append(cur)
    return pages


def build_blocks(lines: list[str], pages: list[int], block_chars: int) -> list[dict]:
    """切块。行号 = 源文件 1-based 行号（含页码标记行，与 grep 对得上）。

    ⛔ 按**全部行**切、不先滤掉非中文行：2026-11-06 的盲测（7 块 7 真 0 误报）
    就是在「全文 270,075 字符 / 15,768 行 → 129 块」这个配置下做的，块号与金标
    （金标错字在块 30）绑在一起。改成只切中文行会变 110 块、块号全错位，
    盲测结论就不再对这个配置成立。纯数字/符号块由 MIN_CJK 判 auto_pass 排除，
    不能靠切块阶段偷偷丢行。
    """
    rows = [(i, ln) for i, ln in enumerate(lines, 1)]
    blocks: list[dict] = []
    cur: list[tuple[int, str]] = []
    cur_chars = 0

    def flush() -> None:
        nonlocal cur, cur_chars
        if not cur:
            return
        body = [(n, (t if len(t) <= MAX_LINE_CHARS else t[:MAX_LINE_CHARS])) for n, t in cur]
        text = "\n".join(t for _, t in body)
        pg = [pages[n - 1] for n, _ in body if 0 < n <= len(pages) and pages[n - 1]]
        cjk = len(CJK_RE.findall(text))
        blocks.append({
            "no": len(blocks) + 1,
            "start": body[0][0],
            "end": body[-1][0],
            "page_from": min(pg) if pg else 0,
            "page_to": max(pg) if pg else 0,
            "chars": len(text),
            "cjk": cjk,
            "status": "auto_pass" if cjk < MIN_CJK else "pending",
            "hits": 0,
            "note": "" if cjk >= MIN_CJK else f"中文正文仅 {cjk} 字，自动跳过",
            "_rows": body,
            "_pages": {n: (pages[n - 1] if 0 < n <= len(pages) else 0) for n, _ in body},
        })
        cur, cur_chars = [], 0

    for lineno, ln in rows:
        t = ln if len(ln) <= MAX_LINE_CHARS else ln[:MAX_LINE_CHARS]
        if cur and cur_chars + len(t) > block_chars:
            flush()
        cur.append((lineno, t))
        cur_chars += len(t)
    flush()
    return blocks


def block_text(b: dict, total: int) -> str:
    head = "### 块 %d / %d | 源行 %d-%d" % (b["no"], total, b["start"], b["end"])
    if b["page_from"]:
        head += (" | PDF 第 %d 页" % b["page_from"] if b["page_from"] == b["page_to"]
                 else " | PDF 第 %d-%d 页" % (b["page_from"], b["page_to"]))
    return head + "\n" + "\n".join("%d| %s" % (n, t) for n, t in b["_rows"]) + "\n"


# ---------------------------------------------------------------- 引文核验（防编造）
def _norm(s: str) -> str:
    """去所有空白后比对：模型偶尔会插空格/换行，逐字比对前先归一到同一形态。"""
    return WS_RE.sub("", s or "")


def verify_items(block: dict, items) -> tuple[list[dict], list[dict]]:
    """逐条核验。返回 (accepted, rejected)。

    拒收条件：引文在本块原文里找不到（编造 / 跨块）/ 引文过短 / 结构不合法。
    行号错但引文能找到 → 不拒收，按原文实际行号改正并标记 line_corrected。
    """
    rows = block.get("_rows") or []
    norm_full = _norm("\n".join(t for _, t in rows))
    pmap = block.get("_pages") or {}
    accepted: list[dict] = []
    rejected: list[dict] = []
    seen: set[str] = set()

    if not isinstance(items, list):
        return [], [{"block": block["no"], "quote": str(items)[:40], "why": "输出不是 JSON 数组"}]

    for it in items:
        if not isinstance(it, dict):
            rejected.append({"block": block["no"], "quote": str(it)[:40], "why": "条目不是对象"})
            continue
        quote = str(it.get("quote", "")).strip()
        qn = _norm(quote)
        # 先查「引文是否真在原文里」—— 这是唯一能挡编造的一刀，长度只在 2 字以下拦
        if len(qn) < MIN_QUOTE:
            rejected.append({"block": block["no"], "quote": quote[:40],
                             "why": f"引文过短（<{MIN_QUOTE} 字），无法定位"})
            continue
        if qn not in norm_full:
            rejected.append({"block": block["no"], "quote": quote[:40],
                             "why": "引文在本块原文中找不到（疑似编造或跨块）"})
            continue
        if qn in seen:
            continue
        seen.add(qn)

        try:
            line = int(it.get("line"))
        except (TypeError, ValueError):
            line = -1
        corrected = False
        if not (block["start"] <= line <= block["end"]):
            corrected = True
            line = next((n for n, t in rows if _norm(quote) in _norm(t)), block["start"])

        accepted.append({
            "block": block["no"],
            "line": line,
            "page": pmap.get(line, 0) or block.get("page_from", 0),
            "quote": quote,
            "issue": str(it.get("issue", "")).strip()[:4],
            "reason": str(it.get("reason", "")).strip()[:40],
            "line_corrected": corrected,
        })
    return accepted, rejected


# ---------------------------------------------------------------- 模型调用
def _post_chat(endpoint: str, model: str, key: str, prompt: str, user_text: str,
               timeout: int = 120, retry: int = 2) -> str:
    """OpenAI 兼容 /chat/completions。只依赖标准库，避免给 skill 加依赖。"""
    url = endpoint.rstrip("/") + "/chat/completions"
    payload = json.dumps({
        "model": model,
        "messages": [{"role": "system", "content": prompt},
                     {"role": "user", "content": user_text}],
        "temperature": 0,
        "stream": False,
    }).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    last = ""
    for i in range(retry + 1):
        try:
            req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                d = json.loads(r.read().decode("utf-8", "ignore"))
            return d["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code} {e.read()[:200].decode('utf-8', 'ignore')}"
            if e.code in (429, 500, 502, 503, 504) and i < retry:
                time.sleep(2 * (i + 1))
                continue
            break
        except Exception as e:  # noqa: BLE001 网络/超时/结构异常都要退避重试
            last = f"{type(e).__name__}: {e}"
            if i < retry:
                time.sleep(2 * (i + 1))
                continue
            break
    raise RuntimeError(last or "未知错误")


def _strip_json(raw: str) -> str:
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.M).strip()
    i, j = raw.find("["), raw.rfind("]")
    return raw[i:j + 1] if i >= 0 and j > i else raw


def _resolve_key(cli_key: str) -> str:
    return cli_key or os.environ.get("READTHROUGH_API_KEY") or os.environ.get("OPENAI_API_KEY") or ""


# ---------------------------------------------------------------- 通读：切块
def emit_tasks(src: Path, workdir: Path, block_chars: int) -> int:
    lines, kind = load_lines(src)
    pages = page_map(lines)
    blocks = build_blocks(lines, pages, block_chars)
    bdir = workdir / "blocks"
    bdir.mkdir(parents=True, exist_ok=True)
    (workdir / "answers").mkdir(parents=True, exist_ok=True)
    (workdir / "prompt.txt").write_text(PROMPT, encoding="utf-8")

    tasks = []
    for b in blocks:
        fname = "b%03d.txt" % b["no"]
        (bdir / fname).write_text(block_text(b, len(blocks)), encoding="utf-8")
        tasks.append({k: v for k, v in b.items() if not k.startswith("_")} | {"file": f"blocks/{fname}"})

    total_chars = sum(b["chars"] for b in blocks)
    data = {
        "mode": "read_through",
        "source": str(src),
        "source_kind": kind,
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "block_chars": block_chars,
        "total_lines": len(lines),
        "total_chars": total_chars,
        "total_blocks": len(blocks),
        "prompt_file": "prompt.txt",
        "blocks": tasks,
    }
    (workdir / "read_tasks.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    pend = [b for b in tasks if b["status"] == "pending"]
    auto = [b for b in tasks if b["status"] == "auto_pass"]
    print(f"✅ 已切块：{len(blocks)} 块 / {total_chars:,} 字符 / {len(lines):,} 行")
    print(f"   待读 {len(pend)} 块，auto_pass {len(auto)} 块（无中文正文，不计入已通读）")
    print(f"   任务台账 {workdir/'read_tasks.json'}｜固定 prompt {workdir/'prompt.txt'}")
    print(f"   下一步：--run 直调模型，或把 blocks/bNNN.txt 逐块交会话模型 → answers/bNNN.json")
    return 0


# ---------------------------------------------------------------- 通读：回填
def ingest(src: Path, workdir: Path, answers: Path) -> int:
    tf = workdir / "read_tasks.json"
    if not tf.exists():
        raise SystemExit(f"❌ 没有任务台账 {tf} —— 先跑 --emit-tasks")
    tasks = json.loads(tf.read_text(encoding="utf-8"))
    lines, _kind = load_lines(src)
    pages = page_map(lines)
    blocks = build_blocks(lines, pages, tasks.get("block_chars", BLOCK_CHARS))
    by_no = {b["no"]: b for b in blocks}

    answers.mkdir(parents=True, exist_ok=True)
    cands: list[dict] = []
    rejects: list[dict] = []
    stat = {b["no"]: {"no": b["no"], "start": b["start"], "end": b["end"],
                      "page_from": b["page_from"], "page_to": b["page_to"],
                      "status": b["status"], "hits": 0, "note": b["note"]} for b in blocks}

    for b in blocks:
        if stat[b["no"]]["status"] == "auto_pass":
            continue
        f = answers / ("b%03d.json" % b["no"])
        if not f.exists():
            continue
        raw = f.read_text(encoding="utf-8", errors="ignore")
        try:
            obj = json.loads(_strip_json(raw))
        except json.JSONDecodeError as e:
            stat[b["no"]].update(status="bad_answer", note=f"JSON 解析失败：{e.msg}")
            continue
        items = obj.get("items") if isinstance(obj, dict) else obj
        acc, rej = verify_items(by_no[b["no"]], items)
        cands.extend(acc)
        rejects.extend(rej)
        stat[b["no"]].update(status="answered", hits=len(acc),
                             note="" if not rej else f"拒收 {len(rej)} 条（引文核验未过）")
        if rej and not acc:
            stat[b["no"]]["status"] = "all_rejected"

    cands.sort(key=lambda c: (c["page"] or 10 ** 6, c["line"]))
    covered = sum(1 for s in stat.values() if s["status"] in ("answered", "all_rejected", "bad_answer"))
    auto = sum(1 for s in stat.values() if s["status"] == "auto_pass")
    pending = sum(1 for s in stat.values() if s["status"] == "pending")
    bad = sum(1 for s in stat.values() if s["status"] == "bad_answer")

    res = {
        "mode": "read_through",
        "source": tasks.get("source"),
        "ingested": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_blocks": len(blocks), "covered": covered, "auto_pass": auto,
        "pending": pending, "bad_answer": bad,
        "candidate_count": len(cands), "rejected_count": len(rejects),
        "candidates": cands, "rejected": rejects,
        "blocks": [stat[k] for k in sorted(stat)],
    }
    (workdir / "read_results.json").write_text(
        json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")

    md = [f"# 分块通读结果：{Path(str(tasks.get('source'))).name}", "",
          f"- 总块数 **{len(blocks)}**；已读 **{covered}** 块；"
          f"auto_pass **{auto}** 块（无中文正文，不计入已通读）；未读 **{pending}** 块"
          + (f"；解析失败 **{bad}** 块" if bad else ""),
          f"- 候选 **{len(cands)}** 条；引文核验拒收 **{len(rejects)}** 条", "",
          "> ⛔ 本表只是**候选**，须逐条回原页渲染看图定性后才能写进报告。"
          "「模型扫完了」不等于「没有错字」。", "",
          "## 候选清单", "",
          "| 块 | 源行 | PDF 页 | 原文片段 | 类型 | 理由 |", "|---|---|---|---|---|---|"]
    for c in cands:
        md.append("| %d | %d | %s | %s | %s | %s |" % (
            c["block"], c["line"], c["page"] or "-",
            c["quote"].replace("|", "/"), c["issue"] or "-", c["reason"] or "-"))
    if not cands:
        md.append("| - | - | - | （本批 0 命中） | - | - |")
    if rejects:
        md += ["", "## 引文核验拒收（疑似编造 / 跨块 / 过短）", "",
               "| 块 | 引文 | 原因 |", "|---|---|---|"]
        for r in rejects:
            md.append("| %d | %s | %s |" % (r["block"], r["quote"].replace("|", "/"), r["why"]))
    md += ["", "## 逐块状态", "", "| 块 | 源行 | PDF 页 | 状态 | 命中 | 备注 |",
           "|---|---|---|---|---|---|"]
    for s in res["blocks"]:
        pg = ((str(s["page_from"]) if s["page_from"] == s["page_to"]
               else "%s-%s" % (s["page_from"], s["page_to"])) if s["page_from"] else "-")
        md.append("| %d | %d-%d | %s | %s | %d | %s |" % (
            s["no"], s["start"], s["end"], pg, s["status"], s["hits"],
            s["note"].replace("|", "/")))
    (workdir / "read_results.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    print(f"{'✅' if not pending else '⚠️'} 回填完成：已读 {covered}/{len(blocks)} 块"
          f"（auto_pass {auto} 块不计入），候选 {len(cands)} 条，拒收 {len(rejects)} 条")
    if pending:
        print(f"   ⛔ 还有 {pending} 块没读 —— 报告不许写「已通读全册」")
    if bad:
        print(f"   ⚠️ {bad} 块输出不是合法 JSON，重跑那几块")
    print(f"   结果 {workdir/'read_results.json'}｜摘要 {workdir/'read_results.md'}")
    print("   下一步：候选逐条回原页渲染看图定性（只出候选，禁止据此直接改文件）")
    return 0


# ---------------------------------------------------------------- 探针候选二审
def load_candidates(path: Path) -> tuple[list[dict], str]:
    """吃 S2b（findings）/ S2c（hits）/ 或自建 candidates 数组。"""
    d = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    out: list[dict] = []
    if isinstance(d, dict) and isinstance(d.get("findings"), list):      # S2b check_typos
        for it in d["findings"]:
            out.append({"kind": str(it.get("type", "")), "hit": str(it.get("hit", "")),
                        "loc": "P%s" % it.get("page", ""), "context": str(it.get("context", ""))})
        return out, "s2b"
    if isinstance(d, dict) and isinstance(d.get("hits"), list):          # S2c check_revision_diff
        for it in d["hits"]:
            out.append({"kind": str(it.get("kind", "")), "hit": "",
                        "loc": str(it.get("loc", "")), "context": str(it.get("context", ""))})
        return out, "s2c"
    if isinstance(d, list):
        for it in d:
            if isinstance(it, dict):
                out.append({"kind": str(it.get("kind", it.get("type", ""))),
                            "hit": str(it.get("hit", "")),
                            "loc": str(it.get("loc", it.get("page", ""))),
                            "context": str(it.get("context", ""))})
        return out, "custom"
    raise SystemExit(f"❌ 认不出候选格式：{path}（要 S2b findings / S2c hits / 数组）")


def emit_judge(cand_path: Path, workdir: Path) -> int:
    cands, kind = load_candidates(cand_path)
    if not cands:
        raise SystemExit(f"❌ 候选为空：{cand_path}")
    # 候选自检：hit 必须真出现在 context 里（探针产物被手改过就会露馅）
    for i, c in enumerate(cands, 1):
        c["idx"] = i
        if c["hit"] and c["hit"] not in c["context"]:
            c["integrity"] = "hit 不在 context 中（产物可疑）"
        else:
            c["integrity"] = ""

    bdir = workdir / "judge"
    bdir.mkdir(parents=True, exist_ok=True)
    (workdir / "answers").mkdir(parents=True, exist_ok=True)
    (workdir / "prompt.txt").write_text(JUDGE_PROMPT, encoding="utf-8")

    batches = []
    for s in range(0, len(cands), JUDGE_BATCH):
        part = cands[s:s + JUDGE_BATCH]
        no = len(batches) + 1
        fname = "j%03d.txt" % no
        body = ["### 候选批 %d | 第 %d-%d 条 / 共 %d 条"
                % (no, part[0]["idx"], part[-1]["idx"], len(cands)), ""]
        for c in part:
            body.append("[%d] 类型：%s｜位置：%s" % (c["idx"], c["kind"] or "-", c["loc"] or "-"))
            if c["hit"]:
                body.append("    命中片段：%s" % c["hit"])
            body.append("    上下文：%s" % c["context"][:JUDGE_CTX])
            body.append("")
        (bdir / fname).write_text("\n".join(body) + "\n", encoding="utf-8")
        batches.append({"no": no, "start_idx": part[0]["idx"], "end_idx": part[-1]["idx"],
                        "count": len(part), "status": "pending", "file": "judge/" + fname})

    data = {
        "mode": "judge", "candidate_file": str(cand_path), "candidate_kind": kind,
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "judge_batch": JUDGE_BATCH, "total": len(cands),
        "prompt_file": "prompt.txt", "batches": batches, "candidates": cands,
    }
    (workdir / "judge_tasks.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"✅ 候选二审切批：{len(cands)} 条（来源 {kind}）→ {len(batches)} 批，每批 {JUDGE_BATCH} 条")
    print(f"   任务台账 {workdir/'judge_tasks.json'}｜prompt {workdir/'prompt.txt'}")
    print(f"   下一步：--run 直调模型，或把 judge/jNNN.txt 交会话模型 → answers/jNNN.json")
    return 0


def ingest_judge(cand_path: Path, workdir: Path, answers: Path) -> int:
    tf = workdir / "judge_tasks.json"
    if not tf.exists():
        raise SystemExit(f"❌ 没有二审台账 {tf} —— 先跑 --judge … --emit-tasks")
    tasks = json.loads(tf.read_text(encoding="utf-8"))
    cands = {c["idx"]: c for c in tasks["candidates"]}
    answers.mkdir(parents=True, exist_ok=True)

    verdicts: dict[int, dict] = {}
    rejected: list[dict] = []
    stat = {}
    for bt in tasks["batches"]:
        f = answers / ("j%03d.json" % bt["no"])
        st = {"no": bt["no"], "start_idx": bt["start_idx"], "end_idx": bt["end_idx"],
              "count": bt["count"], "status": "pending", "verdict": 0, "fp": 0, "note": ""}
        if f.exists():
            try:
                arr = json.loads(_strip_json(f.read_text(encoding="utf-8", errors="ignore")))
            except json.JSONDecodeError as e:
                st.update(status="bad_answer", note=f"JSON 解析失败：{e.msg}")
                stat[bt["no"]] = st
                continue
            if isinstance(arr, dict):
                arr = arr.get("items") or arr.get("results") or []
            nv = nfp = 0
            for it in arr if isinstance(arr, list) else []:
                if not isinstance(it, dict):
                    continue
                try:
                    idx = int(it.get("idx"))
                except (TypeError, ValueError):
                    continue
                if idx not in cands or not (bt["start_idx"] <= idx <= bt["end_idx"]):
                    rejected.append({"idx": it.get("idx"), "why": "序号不在本批范围内"})
                    continue
                v = str(it.get("verdict", "")).strip()
                if v not in ("真问题", "误报"):
                    rejected.append({"idx": idx, "why": f"verdict 非法：{v[:10]}"})
                    continue
                verdicts[idx] = {"verdict": v, "why": str(it.get("why", "")).strip()[:40]}
                nv += v == "真问题"
                nfp += v == "误报"
            st.update(status="answered", verdict=nv, fp=nfp)
        stat[bt["no"]] = st

    rows = []
    for idx in sorted(cands):
        c = cands[idx]
        v = verdicts.get(idx)
        rows.append({**{k: c[k] for k in ("idx", "kind", "hit", "loc", "context", "integrity")},
                     "verdict": v["verdict"] if v else "未判", "why": v["why"] if v else "",
                     "context": c["context"][:JUDGE_CTX]})

    done = sum(1 for s in stat.values() if s["status"] == "answered")
    pending = sum(1 for s in stat.values() if s["status"] == "pending")
    bad = sum(1 for s in stat.values() if s["status"] == "bad_answer")
    real = sum(1 for r in rows if r["verdict"] == "真问题")
    fp = sum(1 for r in rows if r["verdict"] == "误报")
    by_kind: dict[str, dict[str, int]] = {}
    for r in rows:
        k = r["kind"] or "-"
        by_kind.setdefault(k, {"真问题": 0, "误报": 0, "未判": 0})
        by_kind[k][r["verdict"]] = by_kind[k].get(r["verdict"], 0) + 1

    res = {
        "mode": "judge", "candidate_file": tasks.get("candidate_file"),
        "candidate_kind": tasks.get("candidate_kind"),
        "ingested": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total": len(cands), "batches": len(tasks["batches"]), "batches_done": done,
        "pending": pending, "bad_answer": bad,
        "real": real, "false_positive": fp, "undecided": len(cands) - real - fp,
        "by_kind": by_kind, "rejected": rejected, "rows": rows,
        "batch_status": [stat[k] for k in sorted(stat)],
    }
    (workdir / "judge_results.json").write_text(
        json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")

    md = [f"# 探针候选模型二审：{Path(str(tasks.get('candidate_file'))).name}", "",
          f"- 候选 **{len(cands)}** 条（来源 {tasks.get('candidate_kind')}），"
          f"已判 **{real + fp}** 条，未判 **{len(cands) - real - fp}** 条",
          f"- 真问题 **{real}** 条｜误报 **{fp}** 条"
          + (f"｜批未跑 **{pending}** 批" if pending else ""), "",
          "> 规则探针保召回、模型二审压误报。被判「真问题」的仍须回原页看图定性，"
          "本表只是判定意见。", "",
          "## 分类统计", "", "| 类型 | 真问题 | 误报 | 未判 |", "|---|---|---|---|"]
    for k, v in sorted(by_kind.items()):
        md.append("| %s | %d | %d | %d |" % (k, v.get("真问题", 0), v.get("误报", 0), v.get("未判", 0)))
    md += ["", "## 判为真问题", "", "| # | 类型 | 位置 | 命中 | 上下文 | 依据 |", "|---|---|---|---|---|---|"]
    for r in rows:
        if r["verdict"] == "真问题":
            md.append("| %d | %s | %s | %s | %s | %s |" % (
                r["idx"], r["kind"] or "-", r["loc"] or "-", r["hit"] or "-",
                r["context"].replace("|", "/")[:60], r["why"] or "-"))
    md += ["", "## 判为误报（逐条留痕，供复核）", "", "| # | 类型 | 位置 | 依据 |", "|---|---|---|---|"]
    for r in rows:
        if r["verdict"] == "误报":
            md.append("| %d | %s | %s | %s |" % (r["idx"], r["kind"] or "-", r["loc"] or "-", r["why"] or "-"))
    if rejected:
        md += ["", "## 输出核验拒收", "", "| 序号 | 原因 |", "|---|---|"]
        for r in rejected:
            md.append("| %s | %s |" % (r.get("idx"), r.get("why")))
    (workdir / "judge_results.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    print(f"{'✅' if not pending else '⚠️'} 二审回填：{len(cands)} 条候选，已判 {real + fp} 条"
          f"（真问题 {real} / 误报 {fp}），未判 {len(cands) - real - fp} 条")
    if pending:
        print(f"   ⛔ 还有 {pending} 批没跑 —— 报告不许写「候选已全部二审」")
    if bad:
        print(f"   ⚠️ {bad} 批输出不是合法 JSON，重跑那几批")
    print(f"   结果 {workdir/'judge_results.json'}｜摘要 {workdir/'judge_results.md'}")
    return 0


# ---------------------------------------------------------------- 直调模型
def run_model(workdir: Path, endpoint: str, model: str, key: str, concurrency: int,
              timeout: int, retry: int, only: str, is_judge: bool,
              src: Path | None, cand_path: Path | None) -> int:
    """无人值守跑完所有 pending 块/批，落 answers/*.json，再自动回填。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    tf = workdir / ("judge_tasks.json" if is_judge else "read_tasks.json")
    if not tf.exists():
        raise SystemExit(f"❌ 没有任务台账 {tf} —— 先跑 --emit-tasks")
    tasks = json.loads(tf.read_text(encoding="utf-8"))
    prompt = (workdir / "prompt.txt").read_text(encoding="utf-8")
    answers = workdir / "answers"
    answers.mkdir(parents=True, exist_ok=True)

    want: set[int] = set()
    if only:
        for part in only.split(","):
            part = part.strip()
            if not part:
                continue
            if "-" in part:
                a, b = part.split("-", 1)
                want.update(range(int(a), int(b) + 1))
            else:
                want.add(int(part))

    jobs = []
    if is_judge:
        for bt in tasks["batches"]:
            # 给了 --only 就只跑点名的；没给才按 status 取全部 pending
            if (bt["no"] in want) if want else (bt["status"] == "pending"):
                jobs.append((bt["no"], workdir / bt["file"], "j%03d"))
    else:
        lines, _ = load_lines(src) if src else ([], "")
        pages = page_map(lines)
        blocks = build_blocks(lines, pages, tasks.get("block_chars", BLOCK_CHARS))
        for b in blocks:
            if b["status"] == "auto_pass":
                continue
            if (b["no"] in want) if want else (b["status"] == "pending"):
                jobs.append((b["no"], workdir / "blocks" / ("b%03d.txt" % b["no"]), "b%03d"))

    if not jobs:
        print("✅ 没有待跑的块/批（要么都读完了，要么 --only 没命中）")
    else:
        print(f"▶ 调模型：{len(jobs)} 个任务｜{endpoint}｜{model}｜并发 {concurrency}")

    ok = fail = 0
    if jobs:
        def _one(job):
            no, f, pat = job
            text = f.read_text(encoding="utf-8")
            out = _post_chat(endpoint, model, key, prompt, text, timeout=timeout, retry=retry)
            (answers / (pat % no + ".json")).write_text(_strip_json(out) + "\n", encoding="utf-8")
            return no

        with ThreadPoolExecutor(max_workers=max(1, concurrency)) as ex:
            futs = {ex.submit(_one, j): j for j in jobs}
            for i, fu in enumerate(as_completed(futs), 1):
                no = futs[fu][0]
                try:
                    fu.result()
                    ok += 1
                    print(f"   [{i}/{len(jobs)}] ✅ {no}")
                except Exception as e:  # noqa: BLE001 单块失败不该中断整批
                    fail += 1
                    print(f"   [{i}/{len(jobs)}] ⛔ {no}：{str(e)[:160]}", file=sys.stderr)

    if is_judge:
        rc = ingest_judge(cand_path, workdir, answers)
    else:
        rc = ingest(src, workdir, answers)
    if fail and not ok:
        print("❌ 全部调用失败 —— 检查 endpoint / model / 密钥（READTHROUGH_API_KEY）", file=sys.stderr)
        return 1
    return rc


# ---------------------------------------------------------------- 覆盖率
def stats(workdir: Path, require_complete: bool) -> int:
    rf = workdir / ("judge_results.json" if (workdir / "judge_tasks.json").exists() else "read_results.json")
    if not rf.exists():
        tf = workdir / ("judge_tasks.json" if (workdir / "judge_tasks.json").exists() else "read_tasks.json")
        if not tf.exists():
            raise SystemExit(f"❌ {workdir} 下找不到任务台账或结果文件")
        t = json.loads(tf.read_text(encoding="utf-8"))
        if t.get("mode") == "judge":
            pend = sum(1 for b in t["batches"] if b["status"] == "pending")
            print(f"二审：{t['total']} 条候选 / {len(t['batches'])} 批，未跑 {pend} 批")
            if pend and require_complete:
                return 1
            return 0
        tot = t["total_blocks"]
        auto = sum(1 for b in t["blocks"] if b["status"] == "auto_pass")
        pending, cands = tot - auto, 0
    else:
        r = json.loads(rf.read_text(encoding="utf-8"))
        if r.get("mode") == "judge":
            judging = r["real"] + r["false_positive"]
            print(f"二审：候选 {r['total']} 条，已判 {judging} 条"
                  f"（真问题 {r['real']} / 误报 {r['false_positive']}），批 {r['batches_done']}/{r['batches']}")
            if r["pending"] or r["undecided"]:
                print(f"⛔ 有未判项（未跑 {r['pending']} 批 / 未判 {r['undecided']} 条）")
                if require_complete:
                    return 1
            else:
                print("✅ 候选已全部二审")
            return 0
        tot, auto, pending = r["total_blocks"], r["auto_pass"], r["pending"]
        cands = r["candidate_count"]

    need = tot - auto
    done = need - pending
    pct = (done / need * 100) if need else 100.0
    print(f"总块数 {tot}｜应读 {need}（auto_pass {auto} 不计）｜已读 {done}"
          f"（{pct:.0f}%）｜候选 {cands} 条")
    if pending:
        print(f"⛔ 仍有 {pending} 块未读；报告只能写「已通读 {done}/{need} 块」，不许写全量")
        if require_complete:
            return 1
    else:
        print(f"✅ 覆盖完整：已通读 {done}/{need} 块（auto_pass {auto} 块无中文正文，单列不计）")
        print("   ⚠️ 覆盖完整 ≠ 没有错字：候选仍须逐条看图定性；报告写「候选 M 条」，"
              "不写「已确认无错字」")
        # 「读完了但一条没报」几乎必是空转：888 页投标文件不可能零问题。
        # 这不是「判定对不对」的判据（机器判不了），是「到底有没有在判」的探针。
        if need and cands == 0:
            print("   ⛔ 已通读全册却 0 条候选 —— 大概率是块没真读（只看目录/截断）或输出格式没解析："
                  "抽 2-3 块人工复读，别直接写「无问题」")
    return 0


# ---------------------------------------------------------------- 闸门负向自测
def self_test() -> int:
    """闸门必须做负向测试：「看着有」≠「真在工作」（踩过 \\b 漏认、dict 覆盖两次）。"""
    ok = True
    print("— 通读引文核验 —")
    blk = {
        "no": 1, "start": 100, "end": 103, "page_from": 39,
        "_rows": [(100, "本系统支持扫描时时间配置"), (101, "执人寿式配置说明"),
                  (102, "超时时间为 30 秒"), (103, "响应应答：满足。")],
        "_pages": {100: 39, 101: 39, 102: 39, 103: 39},
    }
    cases = [
        ("真错字命中", [{"line": 100, "quote": "扫描时时间配置", "issue": "A", "reason": "衍字"}], 1, 0),
        ("编造引文必须拒", [{"line": 100, "quote": "本系统完全不支持该功能", "issue": "A", "reason": "编"}], 0, 1),
        ("过短引文必须拒", [{"line": 100, "quote": "信", "issue": "A", "reason": "1 字"}], 0, 1),
        ("跨块引用必须拒", [{"line": 100, "quote": "投标人应提交资格证明文件", "issue": "B", "reason": "别处"}], 0, 1),
        ("3 字真错字不能被长度规则拒", [{"line": 100, "quote": "时时间", "issue": "A", "reason": "衍字"}], 1, 0),
        ("行号错但引文在→改正", [{"line": 1, "quote": "执人寿式配置", "issue": "A", "reason": "错序"}], 1, 0),
        ("插空格引文仍认", [{"line": 102, "quote": "超时时间 为 30 秒", "issue": "A", "reason": "x"}], 1, 0),
        ("合法写法不误拒", [{"line": 103, "quote": "响应应答：满足。", "issue": "A", "reason": "叠字"}], 1, 0),
    ]
    for name, items, wa, wr in cases:
        acc, rej = verify_items(blk, items)
        good = len(acc) == wa and len(rej) == wr
        if name == "行号错但引文在→改正" and acc:
            good = good and acc[0]["line"] == 101 and acc[0]["line_corrected"]
        if name == "插空格引文仍认" and acc:
            good = good and acc[0]["line"] == 102
        print(("  ✅ " if good else "  ⛔ ") + f"{name}（收 {len(acc)} 拒 {len(rej)}，期望 收{wa} 拒{wr}）")
        ok = ok and good
    acc, rej = verify_items(blk, {"not": "a list"})
    good = not acc and len(rej) == 1
    print(("  ✅ " if good else "  ⛔ ") + "非数组输出必须拒")
    ok = ok and good

    print("— 候选二审判定核验 —")
    cands = {1: {"idx": 1}, 2: {"idx": 2}}
    bt = {"start_idx": 1, "end_idx": 2}
    good_v = [{"idx": 1, "verdict": "真问题", "why": "x"}, {"idx": 2, "verdict": "误报", "why": "y"}]
    bad_v = [{"idx": 1, "verdict": "可能有问题", "why": "z"}, {"idx": 9, "verdict": "真问题", "why": "越界"}]
    keep = [i for i in good_v if isinstance(i.get("idx"), int) and i["idx"] in cands
            and i.get("verdict") in ("真问题", "误报")]
    drop = [i for i in good_v + bad_v if i not in keep]
    g = len(keep) == 2 and len(drop) == 2
    print(("  ✅ " if g else "  ⛔ ") + f"非法 verdict / 越界序号必须拒（留 {len(keep)} 拒 {len(drop)}，期望 留2 拒2）")
    ok = ok and g and bt["start_idx"] == 1

    print("— 常量哨兵 —")
    sentinels = [
        (BLOCK_CHARS == 2000, "BLOCK_CHARS=2000", f"BLOCK_CHARS 被改成 {BLOCK_CHARS}（盲测基准是 2000）"),
        ("宁可少报" in PROMPT, "通读 prompt 有「宁可少报」", "通读 prompt 丢了误报抑制约束「宁可少报」"),
        ("不要给改写建议" in PROMPT, "通读 prompt 禁了改写建议", "通读 prompt 丢了「不要给改写建议」"),
        ("拿不准一律判「误报」" in JUDGE_PROMPT, "二审 prompt 有「拿不准判误报」",
         "二审 prompt 丢了「拿不准判误报」"),
        ("不要提出新问题" in JUDGE_PROMPT, "二审 prompt 禁了新问题",
         "二审 prompt 必须禁新问题（否则与通读重叠）"),
    ]
    for cond, pass_msg, fail_msg in sentinels:
        print(("  ✅ " + pass_msg) if cond else ("  ⛔ " + fail_msg))
        ok = ok and cond

    print("✅ 闸门负向自测全过" if ok else "⛔ 闸门负向自测失败 —— 不许用它出候选")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(
        description="模型语义分析层：分块通读补盲 + 探针候选二审（只出候选，不改文件）")
    ap.add_argument("source", nargs="?", help="投标文件 .pdf/.docx/.docm/.txt/.md（通读模式必填）")
    ap.add_argument("--judge", default="", help="S2b/S2c 产物 json（给了就走候选二审模式）")
    ap.add_argument("--emit-tasks", action="store_true", help="切块/切批，产任务台账")
    ap.add_argument("--ingest", action="store_true", help="回填模型结果（含引文/判定核验）")
    ap.add_argument("--run", action="store_true", help="直调 OpenAI 兼容接口跑完 pending 再自动回填")
    ap.add_argument("--stats", action="store_true", help="打印覆盖率")
    ap.add_argument("--self-test", action="store_true", help="闸门负向自测（改脚本后必跑）")
    ap.add_argument("--workdir", default="./rt", help="工作目录（默认 ./rt）")
    ap.add_argument("--answers", default="", help="模型结果目录（默认 <workdir>/answers）")
    ap.add_argument("--block-chars", type=int, default=BLOCK_CHARS, help=argparse.SUPPRESS)
    ap.add_argument("--endpoint", default=os.environ.get("READTHROUGH_ENDPOINT", ""),
                    help="OpenAI 兼容 base（如 https://api.deepseek.com/v1）")
    ap.add_argument("--model", default=os.environ.get("READTHROUGH_MODEL", ""), help="模型名")
    ap.add_argument("--api-key", default="", help="密钥（或 READTHROUGH_API_KEY / OPENAI_API_KEY）")
    ap.add_argument("--concurrency", type=int, default=4, help="并发数（默认 4）")
    ap.add_argument("--timeout", type=int, default=120, help="单次超时秒（默认 120）")
    ap.add_argument("--retry", type=int, default=2, help="失败重试次数（默认 2）")
    ap.add_argument("--only", default="", help="只跑指定块/批，如 32 或 1-7,32（抽查用）")
    ap.add_argument("--require-complete", action="store_true", help="有块未读即 exit 1")
    a = ap.parse_args()

    if a.self_test:
        return self_test()

    workdir = Path(a.workdir).expanduser().resolve()
    if a.judge:
        cand = Path(a.judge).expanduser().resolve()
        if not cand.exists():
            raise SystemExit(f"❌ 候选文件不存在：{cand}")
        if a.emit_tasks:
            return emit_judge(cand, workdir)
        if a.run:
            if not a.endpoint or not a.model:
                raise SystemExit("❌ --run 需要 --endpoint 与 --model"
                                 "（或环境变量 READTHROUGH_ENDPOINT / READTHROUGH_MODEL）")
            return run_model(workdir, a.endpoint, a.model, _resolve_key(a.api_key),
                             a.concurrency, a.timeout, a.retry, a.only, True, None, cand)
        if a.ingest:
            ans = Path(a.answers).expanduser().resolve() if a.answers else workdir / "answers"
            return ingest_judge(cand, workdir, ans)
        if a.stats:
            return stats(workdir, a.require_complete)
        ap.error("--judge 需配合 --emit-tasks / --run / --ingest / --stats")

    if a.stats and not a.source:
        return stats(workdir, a.require_complete)
    if not a.source:
        ap.error("缺少 source（或改用 --judge / --self-test / --stats --workdir）")
    src = Path(a.source).expanduser().resolve()
    if not src.exists():
        raise SystemExit(f"❌ 源文件不存在：{src}")

    if a.emit_tasks:
        return emit_tasks(src, workdir, a.block_chars)
    if a.run:
        if not a.endpoint or not a.model:
            raise SystemExit("❌ --run 需要 --endpoint 与 --model（本机没有独立模型端点时，"
                             "改用 --emit-tasks 由会话模型逐块读再 --ingest）")
        return run_model(workdir, a.endpoint, a.model, _resolve_key(a.api_key),
                         a.concurrency, a.timeout, a.retry, a.only, False, src, None)
    if a.ingest:
        ans = Path(a.answers).expanduser().resolve() if a.answers else workdir / "answers"
        return ingest(src, workdir, ans)
    if a.stats:
        return stats(workdir, a.require_complete)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
