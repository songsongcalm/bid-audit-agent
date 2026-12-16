#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——
#    先 `Skill(bidding-tendering)` 再动手：入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""render_review_report.py — 审核报告唯一渲染器（2026-11-06）

为什么必须有它
--------------
2026-11-05 中央国债四份报告，前三份用 /tmp 下的临时生成器手搓，结果：
  · KPI 数字手写，与整改清单不是同一来源 → 差一条对不上；
  · 优先级列把「①②③」当图标复用，4 条 P1 全写②，正文「见清单④」无处可指；
  · 生成器随 /tmp 清理消失，下次要重写一遍 → 格式必然又不一样。
结论：报告不能「每次现写一个生成器」。这里做成唯一出口，且**数字只算一次**。

三条硬规矩（对应 report_style_check.py 的判据）
-----------------------------------------------
1. **同源计数**：KPI 全部由整改清单现算，不接受手填。谁改清单，KPI 自动跟着变。
2. **序号只由渲染器给**：清单条目用「键」标识（英文/拼音短名），正文写 `见清单[seal]`，
   渲染器统一编号成 ①–⑳ 并替换引用。人不再手写圈码，指错条目从机制上不可能。
3. **缺项不出报告**（preflight，缺一条 exit 2）：
   · 底稿存在且含「检查项覆盖表」
   · 覆盖表里引擎项必须全部 ✅ 已跑（出现 ➖/❌ → 全量审查没跑完）
   · 人工专项待办必须逐条填满（结论 / 证据页码 / 是否逐张看图 三列非空）
4. **骨架不全不出报告**（`check_sections`，2026-11-06 朗维补）：
   结论文件「# 章节」必须含 审核结论 / 执行台账 / 检查项覆盖表 / 人工专项判定 /
   交付建议 五节，缺一节 exit 2。**渲染器只读结论文件的 `## ` 小节，底稿正文
   一个字都不会自动接续进来** —— 底稿跑得再全，不搬进结论文件，报告就是单薄的。
   遗留/人员/技术应答/假阳性核销四节缺了只打提醒，不拦。
5. **台账与证据对不上不出报告**（`check_ledger_consistency`，2026-11-06 朗维补）：
   ① 台账标 RUN 而进度快照是 SKIP、且没写补跑经过 → 拦；
   ② 人工专项填「逐张看图=是」但结论只写红像素 / 量化 → 拦；
   ③ 正文同句既讲红像素又讲视觉确认 → 拦；
   ④ 台账写的 S2b 命中数 ≠ 探针产物 json 的 total → 拦；
   ⑤ S2c 声称「全量 / 0 缺陷」却没披露 80 条上限截断 → 拦。
   **这一闸是可验证的，不是口号**：它拿进度快照、探针 json、人工表三份原始产物对账，
   对不上就 exit 2。新增任何结论文本时，数字必须抄自产物，不能凭印象写。

用法
----
  PY=~/.workbuddy/binaries/python/envs/default/bin/python
  $PY render_review_report.py 审核结论-朗维.md \\
      --draft 审核底稿-朗维.md --manual 审核底稿-朗维.manual.md \\
      -o 投标文件/2026-1105-客户-朗维投标文件审核报告.html

  先看还缺什么、不出文件：
  $PY render_review_report.py 审核结论-朗维.md --check-only

结论文件（唯一手写物）格式
--------------------------
  # 元信息
  - 客户: 中央国债登记结算有限责任公司
  - 项目: 2026 年网络安全加固项目
  - 项目编号: CGTC-2026-001
  - 评标方式: 综合评分法
  - 受审文件: 朗维投标文件v3.pdf
  - 依据文件: 采购文件.doc；第五章 技术需求书.docx
  - 审核日期: 2026-11-05
  - 现状测算: 72

  # 整改清单
  | 键 | 定级 | 事项 | 位置 | 处理 |
  |---|---|---|---|---|
  | seal | P0 | 六处签字盖章全空 | 投标书 P4… | 逐处签署并加盖公章 |

  # 章节
  ## 一、审核结论
  正文；引用清单条目写 `见清单[seal]`，渲染器替换为 `见清单①`。
  需要插整改清单表的位置写 `{{FINDINGS_TABLE}}`（不写则自动放最后）。

退出码：0 = 出报告且通过样式闸门；1 = 报告已出但样式闸门有 P0（产物会保留供排查）；
        2 = preflight 不通过（缺底稿/覆盖项未跑/人工待办没填完），**不出报告**
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TPL = HERE.parent / "assets" / "review-report-template.html"

# 圈码编号：①-⑳（\u2460-\u2473）+ ㉑-㉟（\u3251-\u325f）+ ㊱-㊿（\u32b1-\u32bf），最多 50 条。
# 2026-12-16：真实大标书模型一次给了 21 条整改（>20）→ 渲染器以「圈码不够用」拒出报告（RENDER_EXIT=2），
# 12 分钟的模型判读白费。现扩到 50 条兜底；prompt 仍要求尽量 ≤20 条、同类合并。
CIRCLED = ([chr(0x2460 + i) for i in range(20)]
           + [chr(0x3251 + i) for i in range(15)]
           + [chr(0x32B1 + i) for i in range(15)])
LEVELS = ("P0", "P1", "提示", "合规")
LEVEL_ORDER = {k: i for i, k in enumerate(LEVELS)}
LEVEL_CLASS = {"P0": "danger", "P1": "warn", "提示": "info", "合规": "ok"}


def base_level(lv: str) -> str:
    """取基础定级：`P0·必须` → `P0`。

    2026-11-06 朗维：用户要求「按昨天的具体逻辑出」，昨天定级列写的是
    「P0·必须 / P1·强烈建议 / P1·建议 / 提示」，紧迫度与是否否却是两个维度，
    揉在一个词里读数最顺。所以定级列允许带「·后缀」，KPI 与排序只认前半段。
    """
    return re.split(r"[·・.\-—\s]", (lv or "").strip(), maxsplit=1)[0].strip()

# 正文区在模板中的锚点（模板注释里的分节标尺，改模板时这几个字必须保留）
SEC_BEGIN = "<!-- ===================== 4. 正文区"
SEC_END = "<!-- ===================== 5. 页脚"


# ------------------------------------------------------------------ 解析
def read(p: Path) -> str:
    return Path(p).read_text(encoding="utf-8", errors="ignore")


def split_sections(text: str) -> dict[str, str]:
    """按 `# 一级标题` 切块。返回 {标题: 正文}。"""
    out: dict[str, str] = {}
    cur = "_preamble"
    buf: list[str] = []
    for line in text.splitlines():
        m = re.match(r"^#\s+(.+?)\s*$", line)
        if m:
            out[cur] = "\n".join(buf).strip()
            cur = m.group(1).strip()
            buf = []
        else:
            buf.append(line)
    out[cur] = "\n".join(buf).strip()
    return out


def parse_meta(block: str) -> dict[str, str]:
    meta = {}
    for line in block.splitlines():
        m = re.match(r"^\s*[-*]\s*([^:：]+)[:：]\s*(.*)$", line)
        if m:
            meta[m.group(1).strip()] = m.group(2).strip()
    return meta


def parse_table(block: str) -> list[dict[str, str]]:
    """解析 md 表（首个非空行是表头）。返回 [{列名: 值}]。"""
    rows: list[list[str]] = []
    for line in block.splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c or "-") for c in cells):
            continue  # 分隔行
        rows.append(cells)
    if len(rows) < 2:
        return []
    head = rows[0]
    return [dict(zip(head, r + [""] * (len(head) - len(r)))) for r in rows[1:]]


def parse_sections_md(block: str) -> list[tuple[str, str]]:
    """解析 `## 一、标题` 形式的正文章节。"""
    out: list[tuple[str, str]] = []
    cur = ""
    buf: list[str] = []
    for line in block.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            if cur or buf:
                out.append((cur, "\n".join(buf).strip()))
            cur = m.group(1).strip()
            buf = []
        else:
            buf.append(line)
    if cur or buf:
        out.append((cur, "\n".join(buf).strip()))
    return [(t, b) for t, b in out if t]


# ------------------------------------------------------------- md → html
def esc(s: str) -> str:
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def inline(s: str) -> str:
    """行内：**加粗** / `code` / [文字](url) → a。先转义再上标签。"""
    s = esc(s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', s)
    return s


def md_to_html(block: str, findings_table: str = "") -> str:
    """极简 md → 模板可用 HTML。只支持报告里真正会用到的子集，不引外部库。"""
    if not block.strip():
        return ""
    # {{FINDINGS_TABLE}} 占位：用不含 < > 的哨兵标记，
    # 否则它会被当成普通段落转义成 &lt;div&gt;，class 名泄漏进正文 → 样式闸门 P0-2。
    token = "\x00FINDINGS\x00"
    if "{{FINDINGS_TABLE}}" in block:
        block = block.replace("{{FINDINGS_TABLE}}", "\n" + token + "\n")
    lines = block.splitlines()
    out: list[str] = []
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        if not s:
            i += 1
            continue
        if s == token:
            out.append(findings_table)
            i += 1
            continue
        # 表格
        if s.startswith("|"):
            j = i
            while j < len(lines) and lines[j].strip().startswith("|"):
                j += 1
            rows = parse_table("\n".join(lines[i:j]))
            if rows:
                head = list(rows[0].keys())
                html = ['<div class="table-scroll"><table class="data"><thead><tr>']
                html += [f"<th>{inline(h)}</th>" for h in head]
                html += ["</tr></thead><tbody>"]
                for r in rows:
                    html.append("<tr>" + "".join(f"<td>{inline(r.get(h, ''))}</td>" for h in head) + "</tr>")
                html += ["</tbody></table></div>"]
                out.append("".join(html))
            i = j
            continue
        # 提示框
        if s.startswith(">"):
            j = i
            buf = []
            while j < len(lines) and lines[j].strip().startswith(">"):
                buf.append(lines[j].strip().lstrip(">").strip())
                j += 1
            out.append(f'<div class="box info">{inline(" ".join(buf))}</div>')
            i = j
            continue
        # 有序 / 无序列表
        if re.match(r"^[-*]\s+", s) or re.match(r"^\d+[.)]\s+", s):
            ordered = bool(re.match(r"^\d+[.)]\s+", s))
            tag = "ol" if ordered else "ul"
            cls = "steps" if ordered else "list"
            j = i
            items = []
            while j < len(lines) and (re.match(r"^[-*]\s+", lines[j].strip())
                                     or re.match(r"^\d+[.)]\s+", lines[j].strip())):
                items.append(re.sub(r"^(?:[-*]|\d+[.)])\s+", "", lines[j].strip()))
                j += 1
            out.append(f'<{tag} class="{cls}">'
                       + "".join(f"<li>{inline(x)}</li>" for x in items)
                       + f"</{tag}>")
            i = j
            continue
        # 小标题
        if s.startswith("###"):
            out.append(f"<h3>{inline(s.lstrip('#').strip())}</h3>")
            i += 1
            continue
        # 段落
        j = i
        buf = []
        while j < len(lines) and lines[j].strip() and not (
                lines[j].strip().startswith(("|", ">", "#", "- ", "* "))
                or lines[j].strip() == token
                or re.match(r"^\d+[.)]\s+", lines[j].strip())):
            buf.append(lines[j].strip())
            j += 1
        if buf:
            out.append(f"<p>{inline(' '.join(buf))}</p>")
            i = j
        else:
            out.append(f"<p>{inline(s)}</p>")
            i += 1
    return "\n".join(x for x in out if x)


def build_findings_table(rows: list[dict[str, str]]) -> str:
    """整改清单表。表头必须是 序号/定级/事项/位置/处理 —— report_style_check P0-7 靠它识别。"""
    html = ['<div class="table-scroll"><table class="data"><thead><tr>'
            '<th class="c">序号</th><th class="c">定级</th><th>事项</th>'
            '<th>位置</th><th>处理</th></tr></thead><tbody>']
    for r in rows:
        lv = r["定级"]
        lvb = r.get("_lv") or base_level(lv)
        html.append(
            '<tr class="hi">' if lvb == "P0" else "<tr>"
        )
        html.append(f'<td class="c">{r["序号"]}</td>'
                    f'<td class="c"><span class="tag {LEVEL_CLASS.get(lvb, "info")}">{esc(lv)}</span></td>'
                    f'<td>{inline(r["事项"])}</td><td>{inline(r["位置"])}</td>'
                    f'<td>{inline(r["处理"])}</td></tr>')
    html.append("</tbody></table></div>")
    return "".join(html)


# --------------------------------------------------------------- preflight
def check_draft(draft: Path) -> list[str]:
    """底稿体检：必须存在、必须含覆盖表、引擎项必须全部已跑。"""
    errs: list[str] = []
    if not draft.exists():
        return [f"底稿不存在：{draft} —— 先跑 review_bid.py，不许跳过引擎直接写报告"]
    text = read(draft)
    if "检查项覆盖表" not in text:
        errs.append("底稿缺少「检查项覆盖表」—— 无法证明本次查了哪些项，不许出报告")
        return errs
    # 取覆盖表段
    seg = text.split("检查项覆盖表", 1)[1]
    seg = re.split(r"\n##\s", seg, maxsplit=1)[0]
    rows = parse_table(seg)
    if not rows:
        errs.append("覆盖表解析为空 —— 表格结构被改动，覆盖校验失效")
        return errs
    for r in rows:
        who = (r.get("谁做") or "").strip()
        st = (r.get("状态") or "").strip()
        name = (r.get("检查项") or "").strip()
        if who.startswith("人工"):
            continue
        # 「用户声明不适用」是用户明确豁免（review_bid --allow-skip 的落点），
        # 未执行事实已在台账与覆盖表理由列写明，不再阻断出报告。
        if "已跑" in st or "声明不适用" in st:
            continue
        errs.append(f"引擎项未跑完：{name}（{who} → {st or '无状态'}）")
    return errs


# 结论文件「# 章节」的必备骨架。缺一项即拒绝出报告。
# 2026-11-06 朗维实证：preflight 只查底稿，结论文件里只写 5 节也照样出报告，
# 于是 17 行执行台账 / 31 项覆盖表 / 10 人矩阵 / 11 行核销表全留在底稿没进正文，
# 报告从 41KB 塌到 24KB —— 引擎该跑的没少，是「引擎跑出来的东西」没搬进结论文件。
# 这条闸门就是那道自动接续检查：骨架不全 → 不许出，别拿单薄报告交差。
REQUIRED_SECTIONS: list[tuple[str, tuple[str, ...]]] = [
    ("审核结论", ("审核结论", "总体结论")),
    ("执行台账", ("执行台账", "执行记录", "台账")),
    ("检查项覆盖表", ("覆盖表", "检查项覆盖")),
    ("人工专项判定", ("人工专项", "人工判定", "人工复核")),
    ("交付建议", ("交付建议", "整改建议", "交付说明")),
]
# 这四节按项目形态可能改名，不做硬闸，缺了打提醒（正文能写就该写）
EXPECTED_SECTIONS: list[tuple[str, tuple[str, ...]]] = [
    ("遗留内容专项", ("遗留",)),
    # 判例 C-20261026（用户「为什么没有审核图片」）要求图片审核独立成节，
    # 六个维度各给数与定性，不许只塞进「已核销的假阳性」。纯文字稿才允许缺，
    # 底稿有图数据时由 check_sections(require_images=…) 升级为硬闸。
    ("图片审核专项", ("图片审核", "图内核查", "图片核查")),
    ("人员核对专项", ("人员",)),
    ("技术应答与偏离表", ("技术应答", "偏离")),
    ("假阳性核销", ("核销", "假阳性", "文字层")),
]


# 定版完整结构（2026-11-06 立，唯一真源）。
# ⛔ 这份**不做硬闸**——「四家横向对比」只在多家投标时有意义、「审查范围与边界」
# 只在底稿列了「一之三」时必需；拿它硬卡会把合规报告判死。
# 它的用途有两个：① 文档里「定版 N 节」的 N 由此算出，不再手写（手写必漂：
# 曾同时存在 13 节 / 八项人工专项两套旧口径）；② 交付前人打 h2 清单逐节对数时照它。
FULL_SECTIONS = [
    "执行台账", "检查项覆盖表", "P0 废标级风险专章", "评分标准打分预测",
    "审查范围与边界",
    "人员核对专项", "技术应答与偏离表", "点对点应答与举证对照", "文字硬伤核查",
    "图片审核专项", "遗留内容专项", "已核销的假阳性", "人工专项判定", "多标横向对比",
    "交付建议", "提交前整改清单",
]


def baseline_gaps(html: str) -> list[str]:
    """与 2026-11-09 报告基准（FULL_SECTIONS 16 节）比对，返回缺的节名。

    ⛔ 唯一真源就是 FULL_SECTIONS，不另存一份清单（手写必漂）。
    人看的样式样张：`assets/review-report-baseline-20261109.html`；
    写报告的起手模板：`assets/review-conclusion-template.md`。
    """
    titles = [re.sub(r"<[^>]+>", "", m.group(1)).strip()
              for m in re.finditer(r"<h2[^>]*>(.*?)</h2>", html, re.S)]
    blob = "\n".join(titles)
    return [s for s in FULL_SECTIONS if s not in blob]


def check_sections(sec_md: str, meta: dict[str, str] | None = None,
                   require_scope: bool = False,
                   require_images: bool = False) -> tuple[list[str], list[str]]:
    """结论文件骨架体检。返回 (致命, 提醒)。

    只认 `## ` 小节的标题，避免正文里顺口提到「台账」就算过关。
    「审核结论」允许由头部 verdict 承载（元信息里的「一句话结论」）：
    2026-11-06 朗维那版报告就是这种结构——结论在 KPI 下方的一句话块里，
    正文第一节直接是执行台账。两处都没有才算缺。
    """
    meta = meta or {}
    titles = [t for t, _ in parse_sections_md(sec_md)]
    if not titles:
        return (["结论文件「# 章节」下没有任何 `## 一、xxx` 小节 —— 报告只有元信息和清单，"
                 "正文是空的；执行台账/覆盖表/各步明细必须搬进来"], [])
    blob = "\n".join(titles)
    fatal: list[str] = []
    warn: list[str] = []
    has_verdict = bool((meta.get("一句话结论") or "").strip())
    for name, keys in REQUIRED_SECTIONS:
        if any(k in blob for k in keys):
            continue
        if name == "审核结论" and has_verdict:
            continue          # 头部 verdict 已承载结论，正文不必再来一节
        fatal.append(f"结论文件缺「{name}」一节 —— 底稿里有对应数据就必须搬进结论文件，"
                     f"渲染器只读结论文件的 `## ` 小节，不会自动接续底稿正文")
    for name, keys in EXPECTED_SECTIONS:
        if not any(k in blob for k in keys):
            warn.append(f"结论文件没有「{name}」一节 —— 若本项已查，请补写；确无此项可忽略")
    # 「审查范围与边界」：底稿「一之三」列了本次不审的商务/资格/平台类内容。
    # 报告不写这一节，客户会把「没查」读成「查过没问题」——这是最危险的默认值。
    if require_scope and not any("范围" in t for t in titles):
        fatal.append("结论文件没有「审查范围与边界」一节 —— 底稿「一之三」已列出本次不审的内容"
                     "（商务报价 / 资格文件 / 平台操作），报告必须写明边界；"
                     "不写＝默认这些也查过了")
    # 判例 C-20261026：图片审核必须独立成节（OCR 覆盖数 / 图内公司名 / 内网 IP /
    # 测试痕迹 / 图文对应 / 敏感信息遮盖，每维度给数与定性）。此前定版 14 节里没有
    # 这一节，数字只能散在「已核销的假阳性」里，用户当场问过「为什么没有审核图片」。
    # ⚠️ 只在底稿确实有图数据时硬卡：纯文字稿没有图，要求一节反而逼人造数据。
    if require_images and not any(k in t for t in titles
                                  for k in ("图片审核", "图内核查", "图片核查")):
        fatal.append("底稿有图内 OCR / 图片 / 截图举证数据，结论文件却没有「图片审核专项」一节 —— "
                     "判例要求独立成节逐维度给数与定性（OCR 覆盖数 / 图内公司名 / 内网 IP / "
                     "测试痕迹 / 图文对应 / 敏感信息遮盖），不许只写在「已核销的假阳性」里")
    return fatal, warn


def check_manual(manual: Path, draft_text: str = "") -> list[str]:
    """人工专项恒定必填：结论 / 证据页码 / 是否逐张看图。

    2026-11-06 用户定案：「首审复审整体执行的检查项应该是一样的，只不过复审会有
    复审的标签」。复审只是台账多一个 S3.6（额外的新旧段落增删对比），**不是**在
    检查项上做减法。因此：
    - 取消「输入缺失」自动放行——检查项恒定，不接受以缺输入代替判定；
    - 模板里的「【待判定】」只是本次依据提示，不是结论，见到就拒绝出报告；
    - 保留交叉校验：底稿已有 S3.6 却仍写「输入缺失」→ 明确报自相矛盾。
    """
    if not manual.exists():
        return [f"人工专项待办不存在：{manual} —— 先跑 review_bid.py 生成模板，再逐条填"]
    rows = parse_table(read(manual))
    if not rows:
        return [f"人工专项待办解析为空：{manual}"]
    draft_has_diff = "S3.6 改后稿 diff" in draft_text
    errs: list[str] = []
    for r in rows:
        no = (r.get("#") or r.get("序号") or "?").strip()
        name = (r.get("检查项") or "").strip()
        concl = (r.get("结论（必填）") or "").strip()
        page = (r.get("证据页码（必填）") or "").strip()
        look = (r.get("逐张看图（必填 是/否）") or "").strip()
        if concl.startswith("【待判定】"):
            errs.append(f"人工专项第 {no} 条「{name}」仍是模板提示【待判定】，未写实际判定"
                        f"（首审按 S2b/S2c 单稿探针结论写，复审按 S3.6 diff 候选写）")
            continue
        if concl.startswith("输入缺失"):
            errs.append(f"人工专项第 {no} 条「{name}」写「输入缺失」——检查项恒定，"
                        f"不接受以缺输入代替判定；请写明本次实际查了什么、结论是什么"
                        + ("（底稿已有 S3.6 diff，更不能这么写）" if draft_has_diff else ""))
            continue
        miss = [k for k, v in (("结论", concl), ("证据页码", page), ("逐张看图", look)) if not v]
        if miss:
            errs.append(f"人工专项第 {no} 条「{name}」缺 {('、'.join(miss))}")
        elif look not in ("是", "否"):
            errs.append(f"人工专项第 {no} 条「{name}」的「逐张看图」必须填「是」或「否」，现为「{look}」")
    return errs


# ⑧ P0 结论溯源闸：泛化位置词 / 可定位锚
_VAGUE_LOC = {"全文", "详见底稿", "见底稿", "若干处", "多处", "未标注", "待补", "无", "-", "—", "N/A"}
_LOC_ANCHOR = re.compile(
    r"P\s*\d+|L\s*\d+|S\s*\d+|第\s*\d+|\d+\.\d+|\d+\s*[页章节条]|附件|附表|封面|投标函|"
    r"偏离表|承诺函|资格声明|清单|表\s*\d+|图\s*\d+")


def check_p0_traceability(fixlist_md: str) -> list[str]:
    """P0 每条必须能回原文逐字定位（preflight 第 8 项）。

    判例依据（投标应答场景，9 条同源）：3 枚举合法语境 / 4 表格读单元格 / 16 复合词截数 /
    17 缺章节先算内容量 / 18 主体区分 / 24「报告每条缺陷都要能指回招标原文某一句」/
    25 四块判据分管辖 / 32 数字回底稿核对 / 36 量化数字写明统计口径。
    过去这些全散在各脚本内部，出报告前没有统一闸——误报进了 P0 也没人拦。
    ⚠️ 只卡「位置」这一列的可定位性，不替人判断结论对错；清单为空由第 6 项管，不重复报。
    """
    if not fixlist_md.strip():
        return []
    errs: list[str] = []
    for i, r in enumerate(parse_table(fixlist_md), 1):
        if base_level((r.get("定级") or "").strip()) != "P0":
            continue
        loc = (r.get("位置") or "").strip()
        item = (r.get("事项") or "").strip()[:24]
        if not loc or loc in _VAGUE_LOC:
            errs.append(f"整改清单第 {i} 条 P0「{item}」的位置写「{loc or '空'}」—— "
                        f"P0 必须能回原文逐字定位（页码 / 章节 / 条款号 / 附件名），"
                        f"不许用「全文」「详见底稿」这类泛化词")
        elif not _LOC_ANCHOR.search(loc):
            errs.append(f"整改清单第 {i} 条 P0「{item}」的位置「{loc}」找不到定位锚—— "
                        f"写清页码（P4）、章节号（3.2）、条款号或附件名，"
                        f"否则无法回原文复核，误报会直接进报告")
    return errs


def map_findings(raw: list[dict[str, str]]) -> tuple[list[dict[str, str]], dict[str, str]]:
    """给整改清单编号（只在这里编号），并返回 键 → 圈码 映射。"""
    errs: list[str] = []
    seen: set[str] = set()
    for i, r in enumerate(raw, 1):
        key = (r.get("键") or "").strip()
        lv = (r.get("定级") or "").strip()
        if not key:
            errs.append(f"整改清单第 {i} 行缺「键」（正文靠它引用，如 seal / delivery）")
        elif not re.fullmatch(r"[A-Za-z0-9_-]+", key):
            errs.append(f"整改清单第 {i} 行「键」只能用英文/数字/下划线：{key}")
        elif key in seen:
            errs.append(f"整改清单「键」重复：{key}（正文引用会指错条目）")
        seen.add(key)
        if base_level(lv) not in LEVELS:
            errs.append(f"整改清单第 {i} 行定级非法：{lv or '空'}（只允许 {'/'.join(LEVELS)}，"
                        f"可带「·必须 / ·强烈建议」等紧迫度后缀）")
        for col in ("事项", "位置", "处理"):
            if not (r.get(col) or "").strip():
                errs.append(f"整改清单第 {i} 行「{col}」为空")
    if errs:
        raise ValueError("\n".join(errs))
    raw = sorted(raw, key=lambda r: LEVEL_ORDER[base_level(r["定级"])])  # 稳定排序：同级保持手写顺序
    out, kmap = [], {}
    for i, r in enumerate(raw):
        if i >= len(CIRCLED):
            raise ValueError(f"整改清单超过 {len(CIRCLED)} 条，圈码不够用；先合并同类项")
        row = dict(r)
        row["序号"] = CIRCLED[i]
        row["_lv"] = base_level(r["定级"])   # 基础级：只给 KPI 和底色用，不进表
        map_key = r["键"].strip()
        kmap[map_key] = CIRCLED[i]
        out.append(row)
    return out, kmap


def resolve_refs(html: str, kmap: dict[str, str]) -> tuple[str, list[str]]:
    """把正文里的 见清单[键] 换成 见清单①。返回 (新文本, 错误列表)。"""
    bad: list[str] = []

    def _rep(m):
        k = m.group(1)
        if k not in kmap:
            bad.append(k)
            return m.group(0)
        return f"见清单{kmap[k]}"

    return re.sub(r"见清单\s*[\[［]([A-Za-z0-9_-]+)[\]］]", _rep, html), bad


# --------------------------------------------- 台账 / 证据一致性闸（2026-11-06）
LEDGER_REMAKE_WORDS = ("补跑", "改口径", "转化", "重跑", "复跑", "随后", "后来", "追加", "初跑")

# 引擎原始判定措辞（2026-11-27 中行维保加固）。
# 这些词进台账/覆盖表说明把引擎原判**原样搬进了报告**，没写核销结论：
# 引擎认不出采购方的六列偏离表，就报「S11 未识别到偏离表（可能整章漏做点对点应答）」，
# 而正文第七节写「偏离表确实存在，11 部分逐条对照」→ 同一份报告第 2 节说没有、
# 第 7 节说有。读者只会判整份不可信，哪怕第 7 节才是对的。
RAW_ENGINE_WORDS = (
    "未识别到", "可能整章漏做", "未找到", "缺件", "漏写", "空小节", "未检出",
    "须人工确认", "待人工确认", "未提供",
    # 「P0 若干 / P1 若干」是脚本没解析出具体数时的占位措辞，搬进报告就等于没交代，
    # 且必然与 KPI 的确定数字冲突（中行维保 S6/S10 两行都踩过）
    "P0 若干", "P1 若干", "若干 项",
)
# 同行出现任一，即视为已对引擎原话做过二次核销，允许保留原话
REMEDY_WORDS = (
    "核销", "已核实", "实为", "实际", "已人工", "已逐条", "已逐页", "已看图",
    "误判", "误报", "详见第", "不构成", "确认存在", "已附",
)
VISUAL_WORDS = ("看图", "视觉", "原图", "放大", "逐张")
PIXEL_WORDS = ("红像素", "像素占比", "像素量化")
S2C_CAP_WORDS = ("上限", "截断", "未扫", "部分覆盖", "只扫", "仅前", "非全量")


def _cov_rows(text: str) -> int:
    """数覆盖表的数据行（不含表头与分隔行）。底稿与结论文件用同一把尺。"""
    if "覆盖表" not in text:
        return 0
    seg = text.split("覆盖表", 1)[1]
    seg = re.split(r"\n##\s", seg, maxsplit=1)[0]
    n = 0
    for line in seg.splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 3:
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        if cells[0] in ("检查项", "项目", "序号", "#"):
            continue
        n += 1
    return n


def _iter_ledger_rows(block: str):
    """抽台账行：| S8 跨材料复用 | RUN | 说明 | → (步骤号, 状态, 说明)。"""
    for line in block.splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 3:
            continue
        # 步骤号允许带小写后缀：S2b / S2c / S6.5 / S1.5 都要认。
        # ⚠️ 2026-11-06 实踩：原先写 `(S\d+(?:\.\d+)?)\b`，"S2b" 在 "2" 后面紧跟 "b"，
        # 不是词边界，整条 S2b / S2c 台账行被静默跳过 → ④⑤ 两项闸永远不生效。
        m = re.match(r"(S\d+[a-z]?(?:\.\d+)?)", cells[0])
        if not m:
            continue
        yield m.group(1), cells[1], " ".join(cells[2:])


def _find_typo_json(note: str, near: Path) -> Path | None:
    """定位 S2b 探针产物：先认台账里写的路径，再找同目录，最后回落 /tmp。

    ⛔ 2026-11-30 加约束：/tmp 是**跨项目共享**的，check_typos 默认把 typo_<pid>.json
    丢在那里。回落 /tmp 会捡到上一个项目的产物——工银瑞信那次就是被 11-27 中行合稿
    遗留的 typo_43831.json（total=81）拦住，报「台账写命中 22 处、产物 total 是 81」。
    现在回落 /tmp 时只认「比结论文件更新」的产物（说明是本次跑的）；都不是就当没有，
    让 ④ 闸跳过，而不是拿别人的数字下判断。
    """
    for cand in re.findall(r"[\w./\-]+\.json", note):
        p = Path(os.path.expanduser(cand))
        if p.is_file():
            return p
    ps = [p for p in near.glob("typo*.json") if p.is_file()]
    if ps:
        return max(ps, key=lambda x: x.stat().st_mtime)
    # 回落 /tmp：必须比结论文件新，否则是别的项目遗留
    try:
        base = near.stat().st_mtime if near.exists() else 0.0
    except OSError:
        base = 0.0
    ps = [p for p in Path("/tmp").glob("typo*.json")
          if p.is_file() and p.stat().st_mtime >= base]
    if ps:
        return max(ps, key=lambda x: x.stat().st_mtime)
    return None


def check_ledger_consistency(concl: Path, draft: Path, manual: Path) -> list[str]:
    """台账 / 探针产物 / 人工专项三处必须对得上，对不上不许出报告。

    2026-11-06 朗维加固。用户原话「为什么检查又不稳定了，为什么会漏这么多」
    「渲染器稳定，以后输出不要又丢这个丢那个，每次都不一样」。翻查后确认，
    反复出现的漏与不一致，多数不是引擎算错，而是**三处各写一套、写完没人对账**：
      1. 台账写「17 步全 RUN、零 SKIP」，进度快照里 S8 明确是 SKIP，补跑了也没回写；
      2. S2b 台账写「命中 9 处、3 处为真」，列出的 6 个词在探针产物里一条都没有；
      3. 把红像素占比当「视觉确认」写，P10 那个 0.00313 的真身是身份证国徽。
    本闸把这些钉死，同类错以后出不了报告。
    """
    errs: list[str] = []
    txt = read(concl)
    chapter = split_sections(txt).get("章节", "")
    # ⚠️ 只认第一次出现的步骤号：台账在第一节，后面各节的假阳性表也会出现
    # 「| S2b「衍字」… | 7 | … |」这种行，若直接 dict 构造会被后者覆盖，
    # 台账状态和命中数就全丢了（2026-11-06 实踩：④⑤ 两项因此空转）。
    ledger: dict[str, tuple[str, str]] = {}
    for sid, st, note in _iter_ledger_rows(chapter):
        ledger.setdefault(sid, (st, note))
    if not ledger:
        return ["执行台账解析为空：章节里找不到「| S0 … | RUN | 说明 |」形态的台账表"
                "（报告必须逐步骤交代，台账是引擎项与人工项的汇合处）"]

    # ① 台账 RUN 与进度快照 SKIP 必须对账
    prog = draft.with_suffix(".progress.md")
    if prog.exists():
        prog_rows = list(_iter_ledger_rows(read(prog)))
        skipped = {sid for sid, st, _ in prog_rows if "SKIP" in st.upper() or "跳过" in st}
        for sid in sorted(skipped):
            if sid not in ledger:
                continue
            st, note = ledger[sid]
            if "RUN" in st.upper() and not any(w in st + note for w in LEDGER_REMAKE_WORDS):
                errs.append(
                    f"台账 {sid} 标 RUN，但进度快照 {prog.name} 里它是 SKIP。确已补跑就把实际"
                    f"经过（补跑 / 改口径 / 转化）写进说明列，没补跑就改回 SKIP —— 不许默默升级")
        # ①b 反方向：快照里跑过的步骤，台账不能漏写（"跑了没写"就是漏交代）
        ran = {sid for sid, st, _ in prog_rows if "RUN" in st.upper()}
        for sid in sorted(ran - set(ledger)):
            if sid in ("S3.6",):      # 复审标记，不单列台账步骤
                continue
            errs.append(f"进度快照里 {sid} 是 RUN，但结论台账没有这一步 —— 跑过没写等于没交代")

    # ② 人工专项「逐张看图=是」不得只凭像素或 OCR
    if manual.exists():
        for r in parse_table(read(manual)):
            no = (r.get("#") or "?").strip()
            cell = r.get("结论（必填）") or ""
            if (r.get("逐张看图（必填 是/否）") or "").strip() != "是":
                continue
            if any(w in cell for w in PIXEL_WORDS) and not any(w in cell for w in VISUAL_WORDS):
                errs.append(
                    f"人工专项第 {no} 条填「逐张看图=是」，但结论里只有像素 / 量化口径、没有看图"
                    f"动作 —— 像素占比推不出视觉结论，两者不能互相顶替")

    # ③ 正文同一句里既讲红像素又讲视觉确认 = 证据串档
    for line in txt.splitlines():
        if any(w in line for w in PIXEL_WORDS) and "视觉确认" in line:
            errs.append("结论正文出现「红像素…视觉确认」同句 —— 像素统计不是视觉确认；"
                        "拆成「逐张看图（主证据）」与「红像素（仅辅助）」两段写")
            break

    # ④ S2b 命中数必须等于探针产物 total
    for sid, (_st, note) in sorted(ledger.items()):
        if not sid.startswith("S2b"):
            continue
        m = re.search(r"命中\s*(\d+)\s*[处条]", note)
        typo = _find_typo_json(note, concl.parent)
        if not (m and typo):
            continue
        try:
            total = int(json.loads(read(typo)).get("total", -1))
        except Exception:
            continue
        if total >= 0 and int(m.group(1)) != total:
            errs.append(f"台账 {sid} 写「命中 {m.group(1)} 处」，探针产物 {typo.name} 的 total 是 "
                        f"{total} —— 报告里的数字必须来自产物，不许手写")

    # ⑤ S2c 有上限就必须披露，不披露不许写「全量 / 0 缺陷」
    for sid, (_st, note) in sorted(ledger.items()):
        if not sid.startswith("S2c"):
            continue
        if re.search(r"全量|0\s*条真缺陷|零真缺陷", note) and not any(w in note for w in S2C_CAP_WORDS):
            errs.append(f"台账 {sid} 声称「全量 / 0 条真缺陷」，却没写探针上限与截断情况 —— "
                        f"check_revision_diff.py 默认 80 条即 break，不披露等于把部分覆盖写成全量")

    # ⑥ 底稿台账的步骤，结论文件必须一步不少（2026-11-06 加）
    # 治的就是「底稿跑了 19 步、报告只写 5 节」：41KB 塌到 24KB 那次，台账整段没搬，
    # 而当时所有闸门都只看结论文件自身，没有任何一处回头对底稿。
    if draft.exists():
        drows = {sid for sid, _s, _n in _iter_ledger_rows(read(draft))}
        drows.discard("S3.6")           # 复审标签，底稿有结论可不单列
        lost = sorted(drows - set(ledger))
        if lost:
            errs.append(f"底稿台账有 {'、'.join(lost)} 这些步骤，结论文件台账里没有 —— "
                        f"跑过没搬＝没交代；逐步搬进「执行台账」，0 命中也要写")

        # ⑦ 覆盖表条数不得缩水（判据9：0 命中也要写，不许合并成一句「未发现问题」）
        dcov, ccov = _cov_rows(read(draft)), _cov_rows(txt)
        if dcov and not ccov:
            errs.append("结论文件有「覆盖表」标题但解析不到数据行 —— 表格没搬或结构被改，"
                        "覆盖校验失效")
        elif ccov and ccov < dcov:
            errs.append(f"底稿覆盖表 {dcov} 行，结论文件只剩 {ccov} 行 —— 覆盖表是逐项交代，"
                        f"不许压缩；缺的项等于没交代")
    return errs


def check_conclusion_selfconsistency(concl: Path) -> list[str]:
    """结论文件内部自洽闸（2026-11-27 中行维保加固）。

    用户原话两次：「报告有问题啊，上下你自己写的就有矛盾的地方」「上面写没看到社保，
    没看到偏离表，点对点没看到，实际都有，同时你报告下面你又说有」。翻查后根因不是
    引擎算错，而是**台账与覆盖表把引擎原判原样搬进报告**：引擎按三列格式找不到偏离表，
    就写「S11 未识别到偏离表（可能整章漏做点对点应答）」；正文第七节却写「技术需求
    偏离表确实存在，只是采购方用六列格式，11 部分已逐条对照」。第 2 节说没有、第 7 节
    说有，同一份报告自相矛盾，读者只会整份不信 —— 哪怕第 7 节才是对的。

    本闸三条，纯机械可判，不依赖语义理解：
      ① 台账 / 覆盖表行出现引擎「疑似缺失」措辞，同行必须写明核销结论，否则拒出；
      ② 整改清单的 P0 / P1 条数必须等于元信息 KPI1 / KPI2（清单与顶部数字同源）；
      ③ 正文 `见清单[key]` 的 key 必须能在整改清单里找到（防改键名后留死链接）。
    """
    errs: list[str] = []
    txt = read(concl)
    blocks = split_sections(txt)
    chapter = blocks.get("章节", "")
    meta = parse_meta(blocks.get("元信息", ""))

    # ① 引擎原判不许裸奔进报告
    # 范围只取「执行台账」与「检查项覆盖表」两节：第十二节「已核销的假阳性」本来就是
    # 「引擎结论 ⇄ 核销依据」两列对照表，节标题已声明核销，逐行再要求写「核销」是误伤。
    # 列只查第 2 列起（第 1 列是步骤名，其中「缺件 / 空小节」是步骤定义的一部分，
    # 如「Step 3.17 人员证件五件套矩阵（逐人落位：缺件 / 空小节）」）。
    for title, body in parse_sections_md(chapter):
        if not any(k in title for k in ("执行台账", "覆盖表")):
            continue
        for line in body.splitlines():
            row = line.strip()
            if not row.startswith("|") or "---" in row:
                continue
            cells = row.strip("|").split("|")
            if len(cells) < 2:
                continue
            desc = "|".join(cells[1:])      # 跳过步骤名列
            if any(w in desc for w in REMEDY_WORDS):
                continue
            # 同一类问题的另一种写法：说明列直接抄引擎的「P0 1 / P1 3 条」计数，
            # 而不说核销后是多少 —— 与顶部 KPI（P0 通常为 0）并排放着，读者必然困惑。
            if re.search(r"P0\s*\d+\s*[/／]", desc):
                errs.append(
                    f"覆盖表 / 台账这一行只抄了引擎的原始计数「{desc.strip()[:40]}」，"
                    f"没说核销后是多少 —— 与顶部 KPI 并排会被读成「报告自己承认有 P0」。"
                    f"改法：写成「引擎原报 P0 X / P1 Y，核销后 0 / 0（见第十二节）」")
                continue
            if not any(w in desc for w in RAW_ENGINE_WORDS):
                continue
            errs.append(
                f"台账 / 覆盖表这一行把引擎原判原样搬进了报告、没写核销结论："
                f"「{row[:56]}」—— 引擎认不出表格格式时会报「未识别到 / 缺件」，这与正文章节"
                f"「实际都有」直接冲突，读者只会判整份报告不可信。"
                f"改法：写成「引擎原报 X，实为 Y（见第 N 节）」或「引擎原报 X，已核销」")

    # ② 整改清单与 KPI 必须同源
    rows = parse_table(blocks.get("整改清单", ""))
    p0 = p1 = 0
    keys: set[str] = set()
    for r in rows:
        lv = (r.get("定级") or "").strip().upper()
        k = (r.get("键") or "").strip()
        if k:
            keys.add(k)
        if lv.startswith("P0"):
            p0 += 1
        elif lv.startswith("P1"):
            p1 += 1

    def _num(field: str) -> int | None:
        m = re.search(r"\d+", meta.get(field, "") or "")
        return int(m.group()) if m else None

    k1, k2 = _num("KPI1"), _num("KPI2")
    if k1 is not None and k1 != p0:
        errs.append(f"元信息 KPI1 = {k1}，整改清单里 P0 只有 {p0} 条 —— "
                    f"顶部三个数字必须与清单同源，不许各写一套")
    if k2 is not None and k2 != p1:
        errs.append(f"元信息 KPI2 = {k2}，整改清单里 P1 只有 {p1} 条 —— "
                    f"顶部三个数字必须与清单同源，不许各写一套")

    # ③ 正文引用的清单键必须存在
    for m in re.finditer(r"见清单\[([^\]]+)\]", chapter):
        key = m.group(1).strip()
        if key not in keys:
            errs.append(f"正文写「见清单[{key}]」，整改清单里没有这个键 —— "
                        f"键名改过但引用没跟着改，渲染出来是一句死链接")
    return errs


# ------------------------------------------------------------------ 渲染
def render(concl: Path, draft: Path, manual: Path, out: Path,
           allow_no_baseline: bool = False) -> int:
    pre: list[str] = []
    pre += check_draft(draft)
    pre += check_manual(manual, read(draft) if draft.exists() else "")
    # ⑧ P0 溯源：结论文件里每条 P0 都要能回原文定位，别把「全文」当出处
    if concl.exists():
        pre += check_p0_traceability(split_sections(read(concl)).get("整改清单", ""))
    if pre:
        print("⛔ preflight 不通过，拒绝出报告（全量审查未完成）：", file=sys.stderr)
        for e in pre:
            print("   · " + e, file=sys.stderr)
        return 2

    blocks = split_sections(read(concl))
    _meta = parse_meta(blocks.get("元信息", ""))
    _draft_txt = read(draft) if draft.exists() else ""
    _require_scope = "本次不在审查范围" in _draft_txt
    # 底稿出现这些词＝本次确实产生了图片层数据，报告必须独立成节（见 check_sections）
    _require_images = any(k in _draft_txt for k in ("图内", "OCR", "图片", "截图举证"))
    sec_fatal, sec_warn = check_sections(blocks.get("章节", ""), _meta,
                                        _require_scope, _require_images)
    if sec_fatal:
        print("⛔ 结论文件骨架不全，拒绝出报告（正文没搬全就交，等于少写一份）：", file=sys.stderr)
        for e in sec_fatal:
            print("   · " + e, file=sys.stderr)
        print(f"   必备小节：{' / '.join(n for n, _ in REQUIRED_SECTIONS)}", file=sys.stderr)
        return 2
    for w in sec_warn:
        print("⚠️  " + w, file=sys.stderr)

    # 他方 / 竞品标书审查闸门（判例 36 / 37 + C-20261109-02）：
    # 结论 md 元信息写「审查对象: 他方标书」时，报告必须有竞争格局节，
    # 且 KPI4 / 现状测算不许填估算分（没开标、没全部报价，单方测算必错）。
    if any(k in (_meta.get("审查对象") or "") for k in ("他方", "竞品", "另一家")):
        comp: list[str] = []
        _titles = [t for t, _ in parse_sections_md(blocks.get("章节", ""))]
        if not any(("竞争格局" in t or "横向对比" in t) for t in _titles):
            comp.append("审查对象是他方标书，结论文件却没有「竞争格局 / 多标横向对比」一节 —— "
                        "同源豁免边界与四类分差无处交代，客户会默认按审自家标书读")
        _k4 = (_meta.get("KPI4") or _meta.get("现状测算")
               or _meta.get("预估总分") or "").strip()
        if re.fullmatch(r"[\d.]+", _k4):
            comp.append(f"审查对象是他方标书，KPI4 / 现状测算却填了估算分「{_k4}」—— "
                        f"改「待确认 / 观察项」；价格分须开标后比对全部报价，不得单方测算")
        if comp:
            print("⛔ 他方标书审查口径不合规，拒绝出报告：", file=sys.stderr)
            for e in comp:
                print("   · " + e, file=sys.stderr)
            return 2

    led = check_ledger_consistency(concl, draft, manual)
    if led:
        print("⛔ 台账 / 证据对不上，拒绝出报告（报告里的数字与证据类型必须能追溯到产物）：",
              file=sys.stderr)
        for e in led:
            print("   · " + e, file=sys.stderr)
        return 2

    selfc = check_conclusion_selfconsistency(concl)
    if selfc:
        print("⛔ 报告内部自相矛盾，拒绝出报告（同一份报告不许第 2 节说没有、第 7 节说有）：",
              file=sys.stderr)
        for e in selfc:
            print("   · " + e, file=sys.stderr)
        return 2

    meta = parse_meta(blocks.get("元信息", ""))
    need = ["客户", "项目", "受审文件", "审核日期"]
    miss = [k for k in need if not meta.get(k)]
    if miss:
        print(f"⛔ 结论文件「元信息」缺：{'、'.join(miss)}", file=sys.stderr)
        return 2

    try:
        rows, kmap = map_findings(parse_table(blocks.get("整改清单", "")))
    except ValueError as e:
        print("⛔ 整改清单有问题：", file=sys.stderr)
        for line in str(e).splitlines():
            print("   · " + line, file=sys.stderr)
        return 2
    if not rows:
        print("⛔ 整改清单为空 —— 一份「零问题」的投标报告要么是没审，要么是没写", file=sys.stderr)
        return 2

    table_html = build_findings_table(rows)

    # ---- 正文章节 ----
    secs_html: list[str] = []
    has_slot = "{{FINDINGS_TABLE}}" in blocks.get("章节", "")
    idx_cn = "一二三四五六七八九十"
    for n, (title, body) in enumerate(parse_sections_md(blocks.get("章节", ""))):
        body_html = md_to_html(body, table_html)
        # 评分标准打分预测节挂 score 类（2026-11-09 恢复历史章节）：
        # 样式写在模板 CSS 里，产物 `<style>` 与模板同源，不引入内联 style。
        is_score = "评分" in title and ("预测" in title or "对照" in title)
        cls = "sec score" if is_score else "sec"
        if is_score:
            _tot = (meta.get("预估总分") or "").strip()
            head = ""
            if _tot:
                head += f'<div class="score-total">预估总分约 {inline(_tot)} / 100</div>'
            head += ('<div class="score-note">预估得分是信号不是结论，最终得分由评审决定；'
                     '价格分须开标后比对全部报价，未开标写「待开标」</div>')
            body_html = head + body_html
        secs_html.append(f'<div class="{cls}">\n  <h2>{inline(title)}</h2>\n  {body_html}\n</div>')
    if not has_slot:
        # ⛔ 2026-11-16 起不再兜底自动追加。原来「没写占位就放最后」会造出第 17 节
        # 「整改清单」，与模板第十六节「提交前整改清单」重复，而且两份清单来源不同
        # （一份手写、一份 findings），必然对不上——嘉实万相扩容实测。
        # 模板 `assets/review-conclusion-template.md` 第十六节就是 `{{FINDINGS_TABLE}}`，
        # 缺它说明结论文件不是从模板起手抄的，直接拦下来，别让兜底掩盖违规。
        print("⛔ 结论文件缺少 {{FINDINGS_TABLE}} 占位符，拒绝出报告：", file=sys.stderr)
        print("   模板第十六节「提交前整改清单」的正文就是这个占位符（assets/review-conclusion-template.md 第 78 行）。",
              file=sys.stderr)
        print("   缺它时旧版会在末尾自动追加一节「整改清单」→ 报告变 17 节，且与手写清单对不上。",
              file=sys.stderr)
        print("   改法：结论文件必须从模板整份复制后填内容，清单表一律留占位符、不手写。", file=sys.stderr)
        return 2

    body_all = "\n".join(secs_html)
    body_all, bad_refs = resolve_refs(body_all, kmap)
    if bad_refs:
        print(f"⛔ 正文引用了不存在的清单条目：{'、'.join(sorted(set(bad_refs)))}"
              f"（可用：{'、'.join(sorted(kmap))}）", file=sys.stderr)
        return 2

    # ---- 模板装配 ----
    if not TPL.exists():
        print(f"⛔ 报告模板不存在：{TPL}", file=sys.stderr)
        return 2
    tpl = read(TPL)
    i0, i1 = tpl.find(SEC_BEGIN), tpl.find(SEC_END)
    if i0 < 0 or i1 < 0 or i1 < i0:
        print("⛔ 模板正文区锚点缺失（SEC_BEGIN/SEC_END）—— 模板被改动过，先修模板",
              file=sys.stderr)
        return 2
    html = tpl[:i0] + body_all + "\n\n" + tpl[i1:]

    # ---- 同源计数：KPI 只从整改清单算，不接受手填 ----
    n_p0 = sum(1 for r in rows if r["_lv"] == "P0")
    n_p1 = sum(1 for r in rows if r["_lv"] == "P1")
    n_ok = sum(1 for r in rows if r["_lv"] == "合规")
    n_note = sum(1 for r in rows if r["_lv"] == "提示")
    verdict_cls = "danger" if n_p0 else ("warn" if n_p1 else "ok")
    verdict_text = meta.get("一句话结论") or (
        f"共 {n_p0} 项废标级（P0）、{n_p1} 项待整改（P1）；"
        + ("P0 未清空前不建议递交。" if n_p0 else "无废标级风险，按 P1 清单整改后可递交。")
    )
    verdict_html = (f'<div class="verdict {verdict_cls}"><div class="vh">一句话结论</div>'
                    f'<p>{inline(verdict_text)}</p></div>')
    # 模板自带一个 .verdict 容器，这里整块替换掉，避免出现两个结论块
    html = re.sub(r'<div class="verdict">\s*<div class="vh">一句话结论</div>\s*'
                  r'\{\{VERDICT\}\}\s*</div>', verdict_html, html)
    html = re.sub(r'<div class="verdict[^"]*">\s*<div class="vh">一句话结论</div>\s*\{\{VERDICT\}\}\s*</div>',
                  verdict_html, html)

    repl = {
        "REPORT_TITLE": f"{meta['客户']} · {meta['项目']} 投标文件审核报告",
        "BID_FILE": meta["受审文件"],
        "RFP_FILE": meta.get("依据文件", "—"),
        "PROJECT_NO": meta.get("项目编号", "—"),
        "EVAL_MODE": meta.get("评标方式", "—"),
        "DATE": meta["审核日期"],
        "K1": str(n_p0),
        "K1_LBL": meta.get("KPI1标签", "废标级风险 P0"),
        "K2": meta.get("KPI2", str(n_p1)),
        "K2_LBL": meta.get("KPI2标签", "P1 评分风险"),
        "K3": meta.get("KPI3", str(n_ok)),
        "K3_LBL": meta.get("KPI3标签", "已确认合规"),
        "K4": meta.get("KPI4", meta.get("现状测算", "—")),
        "K4_LBL": meta.get("KPI4标签", "现状测算 / 100"),
        "VERDICT": verdict_text,
        "METHOD": meta.get("审核方法", "review_bid.py 全量链路（引擎 + 人工专项逐条）"),
        "TIMESTAMP": meta.get("审核日期", ""),
        "SEC1_TITLE": "",
        "SEC1_BODY": "",
    }
    for k, v in repl.items():
        html = html.replace("{{%s}}" % k, esc(v).replace("&#x27;", "'"))

    # 头部附加字段：只在元信息里写了才渲染，不留空占位。
    # 2026-11-06 朗维：昨天那份头部有「投标人 / 投标截止 / 最高控制价」，
    # 模板固定五项没有它们，读者却最需要（尤其报价与控制价的关系）。
    extra = "".join(
        f'\n    <span class="meta-item">{k}：<b>{esc(meta[k])}</b></span>'
        for k in ("投标人", "投标截止", "最高控制价", "投标报价", "投标有效期")
        if (meta.get(k) or "").strip()
    )
    html = html.replace("{{META_EXTRA}}", extra)

    left = re.findall(r"\{\{\s*[A-Za-z0-9_]+\s*\}\}", html)
    if left:
        print(f"⛔ 仍有未替换占位符：{'、'.join(sorted(set(left)))}", file=sys.stderr)
        return 2

    # ---- 基准校验：以后一律用 2026-11-09 的 16 节版（用户定版） ----
    # 缺节默认拒绝出报告；确因项目形态需减项，显式加 --allow-no-baseline 才放行。
    gaps = baseline_gaps(html)
    if gaps:
        msg = (f"与 2026-11-09 报告基准（{len(FULL_SECTIONS)} 节）相比缺 {len(gaps)} 节："
               f"{'、'.join(gaps)}")
        if allow_no_baseline:
            print(f"⚠️  {msg}（--allow-no-baseline 已放行，交付前须逐节对数）",
                  file=sys.stderr)
        else:
            print(f"⛔ 报告不符合基准，拒绝出报告：{msg}", file=sys.stderr)
            print("   → 从 assets/review-conclusion-template.md 起手补齐；"
                  "确需减项加 --allow-no-baseline", file=sys.stderr)
            return 2

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    print(f"✅ 报告已生成：{out}")
    print(f"   整改清单 {len(rows)} 条（P0 {n_p0} / P1 {n_p1} / 提示 {n_note} / 合规 {n_ok}）"
          f"—— KPI 与清单同源计算")

    # ---- 出报告后立刻过样式闸门（同一个真源，不靠人记） ----
    chk = HERE / "report_style_check.py"
    if chk.exists():
        p = subprocess.run([sys.executable, str(chk), str(out)],
                           capture_output=True, text=True)
        if p.returncode != 0:
            print("🔴 样式闸门未通过（报告已保留，按下面逐条修）：", file=sys.stderr)
            print((p.stdout or p.stderr or "").strip()[:3000], file=sys.stderr)
            return 1
        print("✅ 样式闸门通过（与模板同源、序号唯一、交叉引用可解析）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="审核报告唯一渲染器（KPI 与整改清单同源）")
    ap.add_argument("conclusion", help="结论文件 .md（元信息 + 整改清单 + 章节）")
    ap.add_argument("--draft", default="", help="底稿 .md（默认按结论文件名推导）")
    ap.add_argument("--manual", default="", help="人工专项待办 .md（默认按底稿推导）")
    ap.add_argument("-o", "--out", default="", help="输出 HTML")
    ap.add_argument("--check-only", dest="check_only", action="store_true",
                    help="只做 preflight，不出报告")
    ap.add_argument("--allow-no-baseline", dest="allow_no_baseline", action="store_true",
                    help="允许报告少于 2026-11-09 基准的 16 节（项目形态确需减项时用；"
                         "默认缺任一节即拒绝出报告）")
    a = ap.parse_args()

    concl = Path(os.path.expanduser(a.conclusion))
    if not concl.exists():
        print(f"❌ 结论文件不存在：{concl}", file=sys.stderr)
        return 2
    # 底稿/报告名按「替换角色词」推导，不是「删掉角色词」。
    # 旧写法 stem=replace("审核结论-","") 会把 `2026-1106-审核结论-朗维.md`
    # 推成 `审核底稿-2026-1106-朗维.md`，而实际文件名是 `2026-1106-审核底稿-朗维.md`
    # ——日期前缀被拼到角色词前面，默认推导必然找不到（2026-11-06 实测）。
    _stem = concl.stem
    _draft_stem = _stem.replace("审核结论", "审核底稿")
    if _draft_stem == _stem:                    # 文件名不含「审核结论」→ 回落旧习惯
        _draft_stem = f"审核底稿-{_stem}"
    draft = Path(os.path.expanduser(a.draft)) if a.draft else concl.parent / f"{_draft_stem}.md"
    if a.manual:
        manual = Path(os.path.expanduser(a.manual))
    else:
        # 人工专项待办有两种实际写法：`底稿.manual.md`（review_bid 默认产物）
        # 与 `2026-1106-人工专项-朗维.md`（人工改名后的）。按存在性择一，
        # 都不在时回落到默认产物名，好让报错提示指向该生成的那个。
        _mcand = [draft.with_suffix(".manual.md"),
                  concl.parent / f"{_draft_stem.replace('审核底稿', '人工专项')}.md"]
        manual = next((c for c in _mcand if c.exists()), _mcand[0])
    out = (Path(os.path.expanduser(a.out)) if a.out
           else concl.parent / f"{_stem.replace('审核结论', '审核报告')}.html")

    if a.check_only:
        _blocks = split_sections(read(concl))
        _draft_txt = read(draft) if draft.exists() else ""
        _require_scope = "本次不在审查范围" in _draft_txt
        _require_images = any(k in _draft_txt for k in ("图内", "OCR", "图片", "截图举证"))
        sec_fatal, sec_warn = check_sections(
            _blocks.get("章节", ""), parse_meta(_blocks.get("元信息", "")),
            _require_scope, _require_images)
        for w in sec_warn:
            print("⚠️  " + w)
        errs = (sec_fatal + check_draft(draft)
                + check_manual(manual, read(draft) if draft.exists() else "")
                + check_p0_traceability(_blocks.get("整改清单", ""))
                + check_conclusion_selfconsistency(concl)
                + check_ledger_consistency(concl, draft, manual))
        if errs:
            print("⛔ preflight 不通过：")
            for e in errs:
                print("   · " + e)
            return 2
        print("✅ preflight 通过（结论文件骨架齐全、底稿覆盖项已跑完、人工专项已填满、"
              "台账与探针产物对得上）")
        return 0

    return render(concl, draft, manual, out, a.allow_no_baseline)


if __name__ == "__main__":
    sys.exit(main())
