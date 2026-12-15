#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""review_bid.py — 对话内「一条命令跑完整审核」编排器（2026-10-30）

为什么需要它
------------
用户原话：「我基本不会用浏览器去执行，基本都是在这个对话框去审核，帮我穿起来，保证完全执行」。
问题不是"没有工具"，而是**工具散成七八条命令、靠人记得跑**——漏跑一步就是一次返工，
而且事后无法证明"这次审核到底跑了哪些项"。

设计要点（三条，都是踩出来的）
------------------------------
1. **执行台账**：每一步都记 RUN / SKIP(原因) / FAIL(退出码)，最后打印一张表。
   「跑了哪些、跳了哪些、为什么跳」必须可回读——这比结论本身更重要。
2. **必需步骤没跑 = 整个审核不算完成**（退出码 1）。SKIP 只在"条件不适用"时合法，
   且必须在报告顶部列为「未覆盖风险」。
3. **引擎无人值守**：不再依赖浏览器。起 upload-server.js → POST /api/check-text
   拿引擎报告（评分链路、★条款、材料混用、文字硬伤都在服务端 analyze 里）。
4. **人员材料五件套（S6.5）无参数也照跑**：缺件和空小节不会自己报错，靠「记得传 --people」
   才查等于默认判过。结构层必跑；有效期必须逐张看图（视觉确认优先，OCR 只做定位）。

用法
----
  PY=~/.workbuddy/binaries/python/envs/default/bin/python
  $PY review_bid.py 投标.docx --rfp 招标.docx --client 国家开发银行 --out 审核底稿.md
  $PY review_bid.py 投标.docx --client 某客户                  # 无招标文件（单文件体检）
  $PY review_bid.py 投标.docx --rfp 招标.docx --people 张三,李四 --ref 历史标书.docx
  $PY review_bid.py 投标.docx --rfp 招标.docx --skip-ocr        # 赶时间跳过图内 OCR
  $PY review_bid.py 投标.docx --merged-final                    # 最终合稿提交（两册合成一册）
  $PY review_bid.py 投标.pdf --rfp 招标.docx --source 需求书.docx \
       --pdf-native 原生核查.json --out 审核底稿.md            # PDF 来稿：自动转中间稿，全量照跑
  $PY review_bid.py 投标.docx --allow-skip "用户声明：本次无 XX 项"  # 仅用户明确不适用时才允许 SKIP

⛔ 全量审查铁律（用户 2026-11-04 明令：「只要我让你审的，都需要全量跑审查，
   那一次不适用的我会告诉你」）：默认一律全量；**不得自行判断「不适用」而跳过**。
   任何 SKIP 未给 --allow-skip 即判审核未完成、EXIT 1。PDF 来稿必须给
   --pdf-native，否则 S3/S6.5/S7 对象层三步记 FAIL。

退出码：0 = 必需步骤全部执行成功且无未授权跳过、覆盖表零漂移
        1 = 有必需步骤未执行/失败/未授权跳过，或覆盖表有个别条目未登记
            （底稿仍会落盘，写明缺口与覆盖表）
        2 = 覆盖校验本身失效（判据文档缺失 / 解析条数低于下限）→ 本次审核判无效，
            不出报告，先修判据文档

可观测性（2026-11-06 加，治「有时候会卡住」）
--------------------------------------------
· **心跳**：每一步结束立刻打印一行 `[07] ✅ S2 引擎分析 … (12.3s | 累计 95s)` 并 flush。
  走管道执行时 stdout 是块缓冲，不 flush 等于没打印 —— 这是「卡住」观感的第一层原因。
· **预喊**：每个子脚本启动前先打 `▶ 正在跑 xxx.py …`，超时立刻打 `⏱️ 超时中断`。
· **增量落盘**：`<底稿名>.progress.md` 每步刷新一次台账 + 各步输出（截断 4000 字）。
  原来底稿只在 main() 末尾写一次，第 16 步崩了 → 前 15 步全丢 → 只能整轮重跑。
· **崩溃兜底**：atexit + SIGINT/SIGTERM 都会落盘并打印「停在第 N 步『X』」。
· 以上**只改输出与落盘时机**，不新增任何 SKIP 分支、不放宽任何判据。
"""
from __future__ import annotations

import argparse
import atexit
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parent.parent


def _find_engine_dir() -> Path:
    cands = [
        os.environ.get("BIDGUARD_ENGINE_DIR", ""),
        str(HERE.parent / "engine"),            # 随 skill 交付的引擎（服务器/沙箱走这条）
        str(Path.home() / "WorkBuddy" / "招投标Skill"),  # 本机旧工作台
    ]
    for c in cands:
        if c and (Path(c) / "upload-server.js").exists():
            return Path(c)
    return HERE.parent / "engine"


NODE_DIR = _find_engine_dir()
NODE_BIN = None


def find_node() -> str | None:
    # 1) 显式指定 / PATH / 常见路径（服务端沙箱镜像自带 /usr/bin/node）
    env_node = os.environ.get("BIDGUARD_NODE", "")
    if env_node and Path(env_node).exists():
        return env_node
    w = shutil.which("node")
    if w:
        return w
    for p in (Path("/usr/bin/node"), Path("/usr/local/bin/node")):
        if p.exists():
            return str(p)
    # 2) 本机 WorkBuddy 自带 Node
    base = Path.home() / ".workbuddy/binaries/node/versions"
    if not base.is_dir():
        return None
    cands = sorted([p / "bin/node" for p in base.iterdir() if (p / "bin/node").exists()],
                   key=lambda p: p.parent.parent.name, reverse=True)
    return str(cands[0]) if cands else None


def port_open(host="127.0.0.1", port=8787, timeout=0.6) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def http_json(url: str, payload: dict | None = None, timeout=180):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


# ---------------------------------------------------------------- 台账
class Ledger:
    """执行台账。除了记录，还负责两件事：**心跳**和**增量落盘**。

    2026-11-06 用户反馈「有的时候会卡住」。查下来不是逻辑卡死，是三层叠加：
      ① add() 只写内存不打印，20 步跑完才在末尾一次性 print → 全程空屏；
      ② 全文 0 处 flush=True，管道/后台执行时 stdout 块缓冲 → 连最后那次打印都延迟；
      ③ 底稿只在 main() 末尾写一次，中途崩溃/超时 → 前面所有结果全丢，只能整轮重跑。
    所以这里把「记一笔」升级成「记一笔 + 立刻喊一声 + 立刻落盘」。
    注意：只动输出与落盘时机，**不碰任何检查逻辑与覆盖判据**（全量审查铁律不变）。
    """

    def __init__(self, progress_path: "Path | None" = None):
        self.rows = []          # (步骤, 状态, 说明, 秒)
        self.outputs = {}       # 步骤 -> 文本
        # 批注 × 缺失三态摘要（S4 产出）。单独存放而不并进 S4 那句说明，
        # 否则覆盖表里引用 S4 的 6 行会各挂一遍同样的批注数字，看不出每行自己命中什么。
        self.cc_summary = ""
        self.progress_path = progress_path
        self.t0 = time.time()
        self._seq = 0
        self._closed = False
        self.done = False        # 正常跑完（含 exit 1/2 的「有缺口」）→ atexit 不再喊「已中止」

    def add(self, step: str, status: str, note: str, secs: float = 0.0, out: str = ""):
        self.rows.append((step, status, note, secs))
        if out:
            self.outputs[step] = out
        self._seq += 1
        icon = {"RUN": "✅", "SKIP": "➖", "FAIL": "❌"}.get(status, status)
        elapsed = time.time() - self.t0
        # flush=True 是必须的：走管道执行时 stdout 是块缓冲，不 flush 就等于没打印。
        print(f"[{self._seq:02d}] {icon} {step}  {note[:52]}  "
              f"({secs:.1f}s | 累计 {elapsed:.0f}s)", flush=True)
        self.flush_progress()

    def flush_progress(self, final: bool = False):
        """把当前台账 + 各步输出写成进度快照。崩溃后仍能看出「跑到哪、卡在哪」。

        每步重写整份（几十 KB，开销可忽略）比追加写更稳：追加在并发/中断时容易写出半行。
        """
        if not self.progress_path or self._closed:
            return
        try:
            n_run = sum(1 for r in self.rows if r[1] == "RUN")
            n_skip = sum(1 for r in self.rows if r[1] == "SKIP")
            n_fail = sum(1 for r in self.rows if r[1] == "FAIL")
            lines = [
                "# 审核进度快照（每步自动刷新，中途崩溃可回读）",
                "",
                f"- 开始时间：{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(self.t0))}",
                f"- 已运行：{time.time() - self.t0:.0f}s",
                f"- 已完成步骤：{len(self.rows)} 步（RUN {n_run} / SKIP {n_skip} / FAIL {n_fail}）",
                f"- 状态：{'已结束' if final else '进行中——最后一行即当前/最近完成的一步'}",
                "",
                self.render(),
                "",
                "> 本文件是崩溃/超时时的兜底快照。正常结束后请以正式底稿为准。",
                "",
                "## 各步输出（每步截断 4000 字符）",
                "",
            ]
            for step, status, note, secs in self.rows:
                body = self.outputs.get(step)
                if not body:
                    continue
                lines += [f"### {step}（{status}）", "", "```", body.strip()[:4000], "```", ""]
            self.progress_path.write_text("\n".join(lines), encoding="utf-8")
        except Exception as e:  # 快照失败绝不能影响主流程
            # 写一次就置空：目录不可写时不该每步刷一条同样的警告（会把心跳淹掉）
            self.progress_path = None
            print(f"⚠️ 进度快照写入失败（不影响审核）：{e}", file=sys.stderr, flush=True)

    def render(self) -> str:
        lines = ["| 步骤 | 状态 | 说明 | 耗时 |", "|---|---|---|---|"]
        icon = {"RUN": "✅", "SKIP": "➖", "FAIL": "❌"}
        for step, status, note, secs in self.rows:
            lines.append(f"| {step} | {icon.get(status, status)} {status} | {note} | {secs:.1f}s |")
        return "\n".join(lines)


def install_crash_guards(L: "Ledger") -> None:
    """崩溃/中断也要把半成品落盘，并明确告诉用户「停在哪一步」。

    原来底稿只在 main() 末尾 write_text 一次，第 16 步抛异常 = 前 15 步一起消失。
    用户看到的现象就是「卡了很久，然后什么都没有」→ 只能重跑 → 再卡一轮。
    """

    def _on_exit():
        # atexit 在 sys.exit / 未捕获异常 / 正常返回时都会执行，所以要靠 L.done 区分：
        # 正常结束只落盘不喊话，只有真崩溃才提示「停在哪一步」。
        L.flush_progress(final=True)
        if L.done or not L.rows:
            return
        last = L.rows[-1]
        print(f"\n⚠️ 审核异常中止。停在第 {len(L.rows)} 步「{last[0]}」（{last[1]}）"
              f"—— 半成品快照已落盘：{L.progress_path}", file=sys.stderr, flush=True)

    atexit.register(_on_exit)

    def _on_sigint(signum, frame):
        print("\n⏹️ 收到中断信号，正在落盘半成品……", file=sys.stderr, flush=True)
        L.done = True
        L.flush_progress(final=True)
        sys.exit(130)

    try:
        signal.signal(signal.SIGINT, _on_sigint)
        signal.signal(signal.SIGTERM, _on_sigint)
    except (ValueError, OSError):
        pass  # 非主线程/受限环境，静默降级（不影响审核）


# 单步超时分级（2026-11-06）：以前 PDF 转换和截图举证都顶 600s，撞上限只返回 124，
# 屏幕上一句话都没有 → 看起来就是卡死。现在按步分级，且超时立刻喊出来。
TIMEOUT_PDF_PROXY = 1800   # 888 页 PDF 还原文字层：实测 4~5 分钟，留足冗余
TIMEOUT_HEAVY = 900        # 截图举证（逐条条款找图 + 图内 OCR）
TIMEOUT_NORMAL = 600       # 常规检查器


# ------------------------------------------------- 判例锚定表（experience_index 认这个）
# 只登记「代码里真有实现」的项；判例库里对应的经验靠 `review_bid.py#代码` 才升级成规则级。
RULES = {
    "S00": "能力覆盖矩阵：缺输入也照跑，但必须逐项给已跑/未覆盖+原因（判例 C-20261104-02）",
    "S01": "评审方式判定 + 废标/无效响应条款抽取",
    "S02": "评分标准逐条对照 + ★/＊实质性条款应答",
    "S03": "结构体检（含图内 OCR）",
    "S05": "举证要求清单：招标要求提供 vs 投标已提供（判例 C-20261104-07）",
    "S06": "材料混用三兄弟（他厂名/他客名/无关产品线）",
    "S07": "应答口吻 + 举证悬空（判例 C-20261027 系列）",
    "S08": "人员章一致性",
    "S08.5": "人员证件五件套矩阵：逐人落位数图，空小节必报（判例 C-20261104-36）",
    "S09": "截图举证（条款→应答→紧邻图）",
    "S10": "跨材料复用/串稿（含另一册自动比对）+ 漏项多写差集",
}


# ------------------------------------------------- 检查项覆盖表（判据9，2026-11-04 补）
# 为什么：bid-review.md 判据9 写了「报告必须有检查项覆盖表，0 命中也要写」，
# 但引擎从未输出过 —— 规则写在文档里、代码里没有，等于没这条。用户因此无法
# 回读「这次到底查了哪些项、哪项是 0 命中、哪项压根没跑」。
#
# 设计：覆盖项 = 引擎能力（auto，状态取自台账）+ 必须人工的专项（manual）。
# 状态一律显式给出，不允许「没出现＝没问题」这种默认。
# items: (检查项, 归属步骤前缀, 方式)   前缀按台账步骤名首个空格前片段精确匹配。
# 检查项名字里带 `Step 3.x` 的，与 bid-review-checks.md 的章节号一一对应（防漂移用）。
COVERAGE_ITEMS = [
    ("评审方式判定 + 废标/无效响应条款抽取", "S1.5", "auto"),
    ("评分标准逐条对照（得分项）", "S2", "auto"),
    ("★/* 实质性条款应答", "S2", "auto"),
    ("Step 3.8 文字硬伤五探针（错别字/衍生字/双标点/符号配平/标点混排）", "S2b", "auto"),
    ("Step 3.8 单稿冗余探针（叠字/词重复/语句残缺/符号失配）", "S2c", "auto"),
    ("结构体检 7 项（含图内 OCR）", "S3", "auto"),
    ("举证要求清单（招标要求提供 vs 投标已提供）", "S3.5", "auto"),
    ("Step 3.10 材料混用：他厂名", "S4", "auto"),
    ("Step 3.10 材料混用：其他客户名", "S4", "auto"),
    ("Step 3.10 材料混用：无关产品/无关业务", "S4", "auto"),
    ("Step 3.11 占位符 / 批注残留 / 隐私信息（IP、手机号）", "S4", "auto"),
    ("空章节 + 表格空壳 + 关键列空白", "S4", "auto"),
    ("Step 3.12 体量 / 章节深度 / 深度一致性七项", "S4", "auto"),
    ("应答口吻（需/须/应残留）+ 举证悬空", "S5", "auto"),
    ("人员章一致性（姓名/角色/社保主体）", "S6", "auto"),
    ("Step 3.17 人员证件五件套矩阵（逐人落位：缺件 / 空小节）", "S6.5", "auto"),
    ("Step 3.16 截图举证（招标参数 ↔ 就近配图 ↔ 图内 OCR；含正偏离符合段/超出段双段举证）", "S7", "auto"),
    ("Step 3.14 跨材料复用 / 串稿（含另一册自动比对）", "S8", "auto"),
    ("docx 结构合法性 + 排版规格", "S9", "auto"),
    ("漏项 / 多写（枚举清单双向差集）", "S10", "auto"),
    ("Step 3.19 点对点应答条目名逐字对照（★漏条/改写 = 废标风险）", "S11", "auto"),
    ("专用资格门槛：由投标人签署的同类项目案例（资格要求6）+ 原厂授权", "S12", "auto"),
    ("Step 3.5 复审改后稿：新旧文本 diff（叠字/残缺/符号配平）", "", "manual"),
    ("Step 3.6 承诺性副词口径一致性（招标用词 ↔ 投标同向）", "", "manual"),
    ("Step 3.7 改后稿陷阱：XML 层计数 / 符号配平 / 落盘核验", "", "manual"),
    ("Step 3.15 批注 × 缺失三态闭环（stale/orphan/leaks/pending，随 S4 自动产出）", "S4", "auto"),
    ("Step 3.17 证书有效期：逐张看图（视觉确认优先，禁 OCR 定论）", "", "manual"),
    ("Step 3.17 学历材料（毕业证+学位证 对账）", "", "manual"),
    ("Step 3.17 证明材料水印（原厂投 vs 代理投）", "", "manual"),
    ("Step 3.17 人员替换 / 候选人甄别（社保谁缴）", "", "manual"),
    ("Step 3.18 图内敏感信息遮盖（OCR 只当发现器）", "", "manual"),
    ("Step 3.27 签字盖章完整性（逐页看图：公章 / 骑缝 / 小签 / 签署日期）", "", "manual"),
    ("Step 3.28 业绩合同相对方逐张核（业绩表客户名 ⇄ 合同首页甲方乙方；多合同并列不算错配）", "", "manual"),
    ("S2d 模型分块通读（语义层：只出候选，须回原页定性）", "", "manual"),
]

# 人工专项条数不手写：文档与提示语一律引用这个常量（手写「8 项」已经漂过一次）。
N_MANUAL = sum(1 for _n, _k, _kind in COVERAGE_ITEMS if _kind == "manual")
N_AUTO = sum(1 for _n, _k, _kind in COVERAGE_ITEMS if _kind == "auto")

# 本次**不审**的东西必须写出来（判据9 的延伸）。
# 为什么：覆盖表有 31 项、还有一条叫「业绩与资格门槛」，读起来像全覆盖；
# 而「投标函/开标一览表/分项报价/保证金/有效期/正副本/法代证明/授权委托/资格审查」
# 在 22 条判据里 0 条成项。**没写的边界 = 默认查过了**，这是最危险的默认值。
# 青藤常态是集成商投标、原厂只供产品出授权，技术册由售前出、商务册由集成商合成，
# 所以这条边界是真实业务边界，不是偷懒——但必须写在报告里让人看得见。
OUT_OF_SCOPE = [
    ("投标函 / 开标一览表 / 分项报价表",
     "报价与商务承诺由集成商在商务册出具；金额算术关系不核，投标函的签章仍会被 Step 3.27 逐页翻",
     "把商务册一并发来，人工核；或另起一轮只审商务册"),
    ("投标保证金 / 保函", "走财务与商务流程，不落在技术文档里",
     "核招标「保证金」条款 + 银行回单，人工"),
    ("投标有效期 / 正副本份数 / 装订密封", "形式条款由商务册与封装环节管",
     "对招标「投标文件的组成/份数」逐条核，人工"),
    ("法定代表人身份证明 / 授权委托书", "签署类材料必须原件核，文本层与 OCR 都判不了真伪",
     "看原件扫描件的签字笔迹与日期，人工"),
    ("资格文件（营业执照 / 财务报告 / 社保缴纳 / 无重大违法记录 / 信用中国截图）",
     "属资格审查，由商务册提交；技术册里引用的资格附件照核（举证清单 + 资格门槛），证照真伪与有效期不核",
     "按招标资格审查表逐条核商务册，人工"),
    ("报价一致性（投标函大写金额 ↔ 开标一览表 ↔ 分项报价合计）", "需商务册三处对照，技术册无报价表",
     "三份并排核，人工；数字写错可被 S2b/S2c 当文字错误兜住，但算术关系不核"),
    ("电子标书平台上传 / 加密 / CA 签章", "平台操作，不是文档审查",
     "按平台操作手册自查"),
    ("招标文件本身的合规性 / 采购程序合法性", "不在审标范围（那是代理机构与监管的事）",
     "—"),
]

# 不列入覆盖表的 Step：它们是**判据/反面教训**，不是一个可执行检查项。
# 加白名单必须写理由，防止把真检查项也豁免掉。
COVERAGE_SKIP_STEPS = {
    "Step 3.9": "关键词假阳性治理——是判据（怎么判），不是检查项",
    "Step 3.13": "「字段为空」两个读陷阱——是防误报判据，不是检查项",
    "Step 3.20": "PDF 中间稿标题层级误判——是根因判据（已内建双闸），检查项落在 S3/S6.5",
    "Step 3.21": "全量零 SKIP 的必给参数清单——是执行要求，检查结果体现在台账/覆盖表本身",
    "Step 3.22": "资格门槛口径回招标原文抠——是定级判据，检查项落在 S12",
    "Step 3.23": "人员材料两个误判口径（社保月数/学历学位）——是定级判据，检查项落在 S6.5/S12",
    "Step 3.24": "可观测性与报告出口（心跳/快照/闸门分级/渲染器）——是执行与交付要求，"
                 "检查结果体现在台账、覆盖表与报告本身，不是独立检查项",
    "Step 3.25": "复审 diff 自动化与三态口径——是执行判据，"
                 "检查结果落在台账 S3.6 与人工待办三项，不是独立检查项",
    "Step 3.26": "首审/复审检查项恒定（S2c 单稿探针）——是执行判据，"
                 "检查结果落在台账 S2c 与覆盖表，不是独立检查项",
}

# 2026-11-06：防「静默归零」。coverage_drift 靠解析 checks.md 的 `### Step 3.x` 工作，
# 一旦文件被拆走/标题降级/改名，它会解析到 0 条 → 返回空 → 看起来「零缺项」，
# 实际是把闸门关了。这里用条数下限兜住：少于下限即视为解析失效，必须报出来。
EXPECTED_STEPS_MIN = 19

ICON_ST = {"RUN": "✅ 已跑", "SKIP": "➖ 未跑", "FAIL": "❌ 失败"}


def parse_allow_skip(text: str) -> dict[str, str]:
    """把 `--allow-skip "S8 理由；S11 理由"` 拆成 {S8: 理由, S11: 理由}。

    2026-11-27 中行维保加固。背景：用户已声明「S11 采购方偏离表是六列格式，引擎认不出，
    已人工做完 11 部分对照」，但台账说明列仍保留引擎原话「未识别到偏离表（可能整章
    漏做点对点应答），须人工确认」。结果同一份报告第 2 节说「可能漏做」、第 7 节说
    「确实存在且逐条对照过」—— 用户原话「报告有问题啊，上下你自己写的就有矛盾的地方」。
    既然用户已给出核销理由，就该用他的理由覆盖引擎原话，而不是两句都留着。
    """
    out: dict[str, str] = {}
    for seg in re.split(r"[；;]\s*(?=S\d)", text or ""):
        m = re.match(r"\s*S(\d+)(?:\.\d+)?\s*(.*)$", seg)
        if m and m.group(2).strip():
            out["S" + m.group(1)] = m.group(2).strip(" :：，,。")
    return out


def coverage_table(L: "Ledger", allow_skip: str = "") -> list[str]:
    """渲染覆盖表。命中/结论一列：auto 项取台账说明（含 P0 计数），manual 项一律提示写结论。

    2026-11-16 补：`--allow-skip` 原先只影响退出码和一行声明，覆盖表仍写「➖ 未跑」，
    于是渲染器 preflight 必然拒绝出报告 —— 用户已声明的豁免形同虚设（嘉实万相扩容实证）。
    现在被声明的步骤在覆盖表标「✅ 用户声明不适用」，理由沿用台账原文，不隐藏未执行事实。
    """
    waived = {f"S{n}" for n in re.findall(r"\bS(\d+)\b", allow_skip or "")}
    by_key = {}
    for step, status, note, _ in L.rows:
        by_key.setdefault(step.split()[0].rstrip("（"), (status, note))
    out = ["## 一之二、检查项覆盖表（0 命中也要写结论，判据9）", "",
           "| 检查项 | 谁做 | 状态 | 命中 / 结论 |", "|---|---|---|---|"]
    n_auto_run = n_auto = n_manual = n_waived = 0
    for name, key, kind in COVERAGE_ITEMS:
        if kind == "manual":
            n_manual += 1
            out.append(f"| {name} | 人工 | ⏳ 待判 | 本次须在结论里逐条写明（含 0 命中） |")
            continue
        n_auto += 1
        st, note = by_key.get(key, ("SKIP", "该步未出现在台账（未跑或用了 --engine-only）"))
        is_waived = st == "SKIP" and key in waived
        if st == "RUN":
            n_auto_run += 1
        if is_waived:
            n_waived += 1
        _note = note
        if is_waived:
            # 被用户声明豁免的步骤，覆盖表说明也用声明理由，别留「该步未出现在台账
            # （未跑或用了 --engine-only）」这种引擎原话 —— 与「已声明不适用」自相矛盾
            _why = parse_allow_skip(allow_skip).get(key, "")
            if _why:
                _note = _why
        if "批注" in name and getattr(L, "cc_summary", ""):
            _note = (f"{note}；批注 {L.cc_summary}" if note else f"批注 {L.cc_summary}")
        icon = "✅ 用户声明不适用" if is_waived else ICON_ST.get(st, st)
        out.append(f"| {name} | 引擎 {key} | {icon} | {_note} |")
    _tail = f"> 覆盖：引擎项 {n_auto_run}/{n_auto} 已跑"
    if n_waived:
        _tail += f"，另有 {n_waived} 项用户声明本次不适用（未执行，理由见台账）"
    out += ["", _tail + f"；人工专项 {n_manual} 项"
                f"（人工项不跑=本次审核不完整，报告结论必须逐条给出判定）。", ""]
    return out


def scope_facts(a, bid, is_pdf: bool) -> dict[str, str]:
    """本次审查口径的四项事实（2026-11-09 补，判例 23 / 42 / 19 / 35）。

    ⚠️ 为什么必须有：招标依据每次形式都不同（邀请/磋商/采购文件/需求说明书/
    清单表），需求书可能独立成文件也可能并在招标文件里；提交方式（最终合稿 vs
    分册提交）直接决定人员五件套缺件按「合并各册」还是「本册」判。这四项判错，
    后面所有结论都会错成超纲或漏应答。判例 C-20261104-02 定案是「缺输入照跑、
    但必须写明未覆盖项，不硬拦」，所以这里只声明，不 return 拒绝。
    """
    rfp = Path(os.path.expanduser(a.rfp)) if a.rfp else None
    src = Path(os.path.expanduser(a.source)) if a.source else None
    if not rfp:
        basis = "未给（无招标判据源）"
    else:
        basis = rfp.name + ("｜⚠️ .doc 老格式，须先 textutil -convert html 再自建 docx（判例 23）"
                            if rfp.suffix.lower() == ".doc" else "")
    if not src:
        source = "未给"
    elif rfp and src.resolve() == rfp.resolve():
        source = "与判据源同一份（技术需求在招标文件内）"
    else:
        source = src.name + "（独立需求书）"
    mode = {"final": "最终合稿（缺件按合并各册判）",
            "separate": "分册提交（缺件按本册判）"}.get(
                a.submit_mode,
                ("最终合稿（由 --merged-final 推断）" if a.merged_final
                 else "分册提交｜⚠️ 未显式声明，按默认口径"))
    if is_pdf:
        form = "PDF 来稿 → 文字层中间稿" + (
            " + --pdf-native 原生核查" if a.pdf_native else
            "｜⚠️ 未给 --pdf-native，对象层步骤记 FAIL")
    else:
        form = bid.suffix.lower().lstrip(".") + " 文档"
    subject = "他方/竞品标书" if a.subject == "competitor" else "本方标书"
    return {"判据源（--rfp）": basis, "需求书（--source）": source,
            "提交方式": mode, "来稿形态": form, "审查对象": subject}


def scope_declaration(facts: dict[str, str]) -> list[str]:
    """把口径写进底稿「一之三」，交付时随边界一起搬进结论文件。"""
    risks: list[str] = []
    if "未给" in facts["判据源（--rfp）"]:
        risks.append("无招标判据源 → 评分对照 / ★条款 / 废标条款无从溯源，"
                     "报告不得写「符合招标要求」")
    if "未给" in facts["需求书（--source）"]:
        risks.append("未给需求书 → S10 漏项双向差集可能无源，覆盖表须逐项写明")
    if "未显式声明" in facts["提交方式"]:
        risks.append("提交方式是推断值 → 人员五件套缺件口径可能判反，确认后加 --submit-mode 重跑")
    if "⚠️ 未给 --pdf-native" in facts["来稿形态"]:
        risks.append("PDF 对象层未覆盖 → 图内 OCR / 五件套数图 / 举证配图的「0 图」结论不采信")
    out = ["### 本次审查口径（先确认，判错后面全错）", "",
           "| 项 | 本次取值 |", "|---|---|"]
    out += [f"| {k} | {v} |" for k, v in facts.items()]
    out += ["", "> ⚠️ 有误请加 `--rfp` / `--source` / `--submit-mode` 重跑。"
            "**本次不硬拦**——判例「回退」定案：缺输入照跑，但必须写明口径与限制。"]
    if risks:
        out += ["", "**本次口径带来的已知限制：**"] + [f"- {r}" for r in risks]
    if facts.get("审查对象", "").startswith("他方"):
        out += ["", "### 他方 / 竞品标书审查口径（C-20261109-02）", "",
                "- 动笔前先确认：是否**同一原厂同一产品**、是否均为授权投标人（看授权书项目编号与所投产品应答段）。"
                "不预设投标人一律是集成商，后面也会有原厂直接投标。",
                "- **同源豁免仅限三类**：原厂方案 / 原厂案例 / 针对不同集成商的授权 → 写「不构成缺陷」，"
                "禁止列敏感点、禁止串标暗示与质疑性动作。",
                "- ⛔ **投标人自有内容一律不豁免**：技术方案 / 实施 / 服务承诺 / 人员配备 / 报价雷同仍是真串稿，"
                "照常定位照常定级。别整册豁免。",
                "- 评分办法写「由投标人签署」时，原厂案例双方共用、对两家同样不计分，"
                "只核本人签署案例是否排进前 N。",
                "- **分差只落四类**：价格 / 由投标人本人签署的业绩 / 投标人自身资质 / 人员配备与形式合规。",
                "- KPI 用「待确认 / 观察项」，**不填估算分**；价格分须开标后比对全部报价，不单方测算。",
                "- 用户中途补充定位信息 → 必须回改已交付报告的结论 / 竞争格局 / 清单，"
                "并扫旧口径残留词归零后重新交付，不许只在答复里口头更正。", ""]
    out += [""]
    return out


def scope_boundary(decl: list[str] | None = None) -> list[str]:
    """「本次不审什么」——必须印在底稿里，且要能被搬进结论文件。

    单开一节 `## 一之三` 而不是并进覆盖表：覆盖表的每一行都会被 check_draft 要求
    「已跑」，而这里列的是**压根不在本链能力范围**的东西，并进去会让 preflight
    把范围外误判成漏跑；分开写反而能一层层说清「谁管这块」。
    """
    out = ["## 一之三、本次不在审查范围（默认边界，不是漏跑）", ""]
    if decl:
        out += decl
    out += ["> 本链是**技术册审查**（技术应答 / 人员材料 / 图证 / 文字 / 形式）。下面这些指**不做实体核验**，"
            "不是「条款没看」——分清三层：",
            ">",
            "> ① **条款层照抽**：商务/资格类的废标条款会被抽出来当判据（P0 只能来自招标原文）；",
            "> ② **技术册内引用照核**：业绩合同、原厂授权、人员证件等资格附件，只要在技术册里就进检查；",
            "> ③ **签章照翻页**：投标函、资格声明、偏离表等页面由人工专项 Step 3.27 逐页看。",
            ">",
            "> 不做的是**商务册的实体核对**：报价算术关系、保证金回单、证照真伪与有效期、"
            "正副本份数与装订密封、平台上传与 CA 签章。",
            "",
            "| 不做实体核验的内容 | 为什么 | 确需审怎么办 |", "|---|---|---|"]
    out += [f"| {a} | {b} | {c} |" for a, b, c in OUT_OF_SCOPE]
    out += ["", "> ⛔ 交付前把这一节搬进结论文件的「审查范围与边界」——"
                "**报告不写边界，客户会默认这些也查过了**。", ""]
    return out


def coverage_drift() -> tuple[bool, list[str]]:
    """防漂移：bid-review-checks.md 里出现的 Step 3.x 若没进覆盖表，返回 (是否致命, 明细)。

    规则与实现分居两处，靠人记同步必然过期；这里做一次静态比对，漂了就报出来。
    条数下限：解析到的 Step 少于 EXPECTED_STEPS_MIN 时说明**解析本身失效**
    （文件被拆分 / 标题级别改动 / 改名），必须报警而不是返回空。

    分级（2026-11-06，用户反馈「跑一半卡住／白跑」后改）：
      致命 True  = 判据文档缺失，或解析条数低于下限 → 覆盖校验已失效，
                   本次「零缺项」不可信，调用方 exit 2（审核无效，别再往下出报告）。
      致命 False = 个别 Step 未登记 → 底稿顶部红字 + exit 1（收紧，但不作废整轮）。
    原来只有一档：只 print 一句警告，最终仍 return 0，等于闸门根本没关。
    """
    f = HERE.parent / "references" / "bid-review-checks.md"
    if not f.exists():
        return True, ["<判据文档 bid-review-checks.md 不存在：覆盖表无法校验，前置校验已失效>"]
    steps = set(re.findall(r"^### (Step 3\.\d+)", f.read_text(encoding="utf-8"), re.M))
    if len(steps) < EXPECTED_STEPS_MIN:
        return True, [f"<只解析到 {len(steps)} 条 Step 3.x（下限 {EXPECTED_STEPS_MIN}）："
                      f"疑似判据文档被拆分或标题级别被改，覆盖校验已失效，本次「零缺项」不可信>"]
    have = " ".join(n for n, _, _ in COVERAGE_ITEMS)
    miss = sorted(s for s in steps
                  if s not in have and s not in COVERAGE_SKIP_STEPS)
    return False, miss


def classify(rc: int, out: str, label: str = "") -> tuple[str, str]:
    """检查器脚本的退出码语义：0=通过，1=查出问题（**不是失败**），>=2=脚本报错/超时。
    返回 (状态, 说明)。以前把 1 当 FAIL，等于每份有问题的稿子都被判"审核没跑成"。"""
    if rc == 0:
        head = next((l.strip() for l in out.splitlines() if l.strip().startswith(("✅", "✔", "无"))), "无问题")
        return "RUN", head[:60]
    if rc == 1:
        # 2026-11-27 中行维保修：原来只认半角 `[P0]` 与 `P0:1`，而人员的脚本输出是
        # `【P0】1 项`（全角括号）与 `合计 P0 1 / P1 0`（空格分隔），两种都匹配不到，
        # 于是台账写「P0 若干 项」——「若干」搬进报告等于没交代，且必然与 KPI 的数字冲突。
        m = (re.search(r"[\[【]P0[^】\]]*[】\]]\s*(\d+)\s*项", out)
             or re.search(r"P0[:：]?\s*(\d+)\s*[/／]", out)
             or re.search(r"P0[:：]\s*(\d+)", out))
        if m:
            return "RUN", f"查出问题（P0 {m.group(1)} 项，明细见底稿）"
        # 少数脚本（S10 双向差集）不用 P0 口径，报的是「漏写：N」
        m2 = re.search(r"漏写[^：:\n]*[：:]\s*(\d+)", out)
        if m2:
            return "RUN", f"查出漏写 {m2.group(1)} 项（须逐条甄别，见底稿）"
        return "RUN", "查出问题（明细见底稿）"
    return "FAIL", f"脚本执行失败（退出码 {rc}）"


def run_script(args, timeout=None, label=""):
    """执行 skill 内脚本（用当前解释器），返回 (rc, stdout+stderr, secs)。

    timeout=None 取 TIMEOUT_NORMAL。运行前先喊一句「正在跑 X」，超时必须明说：
    原来静默 600s 后只返回一个 124，用户看到的就是「卡了半天、然后某步莫名失败」。
    """
    timeout = timeout or TIMEOUT_NORMAL
    script = Path(str(args[0])).name if args else "?"
    tag = f"（{label}）" if label else ""
    print(f"▶ 正在跑 {script}{tag} …", flush=True)
    t0 = time.time()
    try:
        p = subprocess.run([sys.executable] + args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or ""), time.time() - t0
    except subprocess.TimeoutExpired:
        print(f"⏱️ 超时中断：{script}{tag} 跑了 {timeout}s 仍未结束 —— "
              f"本步结论不可信，台账将记 FAIL", file=sys.stderr, flush=True)
        return 124, f"超时（>{timeout}s）", time.time() - t0


def pdf_proxy(bid: Path, native_path: str = "") -> tuple[Path, dict]:
    """PDF 来稿 → 审标中间稿 docx（全量链路的唯一入口适配，2026-11-04）。

    下游检查器只吃 python-docx 对象。不生成中间稿，等于把 PDF 来稿排除在
    「唯一入口」之外 —— 那就会退回「几个定点脚本 + 无台账 + 无覆盖表」的老问题。
    中间稿只含文字层；对象层结论必须由 --pdf-native 的原生核查结果覆盖。
    以图片形式存在、文字层搜不到的材料，由 visual_materials 作「审标附注」登记。
    """
    out = Path("/tmp") / ("review_proxy_%d_%s.docx" % (os.getpid(), bid.stem))
    meta_path = str(out.with_suffix(".json"))
    manifest = Path("/tmp") / ("review_manifest_%d.txt" % os.getpid())
    args = [str(HERE / "pdf_to_review_proxy.py"), str(bid),
            "-o", str(out), "--json", meta_path]
    if native_path and Path(os.path.expanduser(native_path)).exists():
        nd = json.loads(Path(os.path.expanduser(native_path)).read_text(encoding="utf-8"))
        mats = nd.get("visual_materials", []) or []
        if mats:
            manifest.write_text("\n".join(str(x) for x in mats), encoding="utf-8")
            args += ["--visual-manifest", str(manifest)]
    rc, log, _ = run_script(args, timeout=TIMEOUT_PDF_PROXY, label="PDF 还原文字层（大稿可跑 5~10 分钟）")
    if rc != 0 or not out.exists():
        print(log)
        raise SystemExit("❌ PDF 中间稿生成失败 —— 全量审查中止（不允许降级为定点核查）")
    meta = json.loads(Path(meta_path).read_text(encoding="utf-8"))
    return out, meta


def pdf_full_text(bid: Path) -> str:
    """PDF 抽取全文字层（带 `===== PDF_PAGE N =====` 标记），供 check_typos 等文本层检查定位页码。

    为什么单独抽一份：下游检查器只吃 python-docx 中间稿（无页码标记），而错别字/衍生字
    核查必须能回指到 PDF 页码。这份标记文本与中间稿同源（同一 pymupdf 抽取），互不替代。
    """
    import pymupdf
    out = Path("/tmp") / ("review_fulltext_%d_%s.txt" % (os.getpid(), bid.stem))
    doc = pymupdf.open(str(bid))
    parts = []
    for i, pg in enumerate(doc):
        parts.append("\n\n===== PDF_PAGE %d =====\n" % (i + 1))
        parts.append(pg.get_text() or "")
    out.write_text("".join(parts), encoding="utf-8")
    return str(out)


def docx_text(path: Path) -> str:
    """docx → 纯文本（段落 + 表格行）。不依赖外部脚本，避免二次解析差异。"""
    try:
        import docx  # python-docx
    except ImportError:
        return ""
    d = docx.Document(str(path))
    parts = [p.text for p in d.paragraphs if p.text.strip()]
    for t in d.tables:
        for row in t.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                parts.append("[表] " + " | ".join(cells))
    return "\n".join(parts)


# 废标类措辞的实际写法远比"废标"两个字多（漏一种写法 = 漏一条废标判据）
VOID_PAT = re.compile(r"(废标|作废|无效响应|响应无效|无效投标|投标无效|否决|不予接受|不予接收|按无效|取消(?:其)?(?:投标|中标|成交)?资格|视为(?:无效|放弃|不响应)|不予受理)")
CLARIFY_PAT = re.compile(r"(澄清|补遗|修改通知|答疑|变更公告|更正公告)")
EVIDENCE_PAT = re.compile(r"(证明材料|截图|复印件|扫描件|演示|加盖公章|原件备查)")
METHOD_PAT = re.compile(r"(综合(?:评分|评估)法|最低(?:评标|投标)价法|经评审的最低|竞争性磋商|竞争性谈判|单一来源|询价|邀请招标|公开招标)")


def classify_rfp_kind(text: str) -> str:
    """识别「依据文件的类型」——不叫招标文件也算招标（2026-11-16 用户补充）。

    为什么单列：询价函/比价函是合法招标依据，只是要求简单、常无评分表。
    台账里写清类型，用户一眼能看出系统认对了，也避免把「无评分表」误当缺件。
    """
    # 采购邀请文件／采购文件：中国银行体系常用（2026-11-27 中行维保实测，
    # 文件里同时出现「招标要求」「供应商须知」「谈判」，只按「招标」识别会失真）
    if re.search(r"采购邀请文件|采购邀请公告|邀请文件|采购文件", text):
        return "采购邀请"
    if re.search(r"询价|比价文件|比价函|比选文件", text):
        return "询价（比价）"
    if "竞争性磋商" in text:
        return "竞争性磋商"
    if "竞争性谈判" in text:
        return "竞争性谈判"
    if "单一来源" in text:
        return "单一来源"
    if re.search(r"招标文件|公开招标|邀请招标", text):
        return "招标"
    if re.search(r"需求说明书|技术需求书|采购需求", text):
        return "需求书"
    return "未识别"


def extract_rfp_clauses(rfp_text: str, limit: int = 40) -> dict:
    """从招标文件里抽出「可能构成废标的原文」「版本提示」「评审方式」「证明材料要求」。
    为什么：工具判"有没有废标条款"本质是关键词检索，漏一种写法就是漏一条判据；
    把原文摆出来让人逐条确认，比给一个"未发现"的结论安全得多。"""
    lines = [l.strip() for l in rfp_text.split("\n")]
    void, clarify, evidence = [], [], []
    for i, l in enumerate(lines):
        if not l or len(l) < 4:
            continue
        if VOID_PAT.search(l) and len(void) < limit:
            void.append(l[:220])
        if CLARIFY_PAT.search(l) and len(clarify) < 5:
            clarify.append(l[:160])
        if EVIDENCE_PAT.search(l) and len(evidence) < 8:
            evidence.append(l[:160])
    methods = []
    for m in METHOD_PAT.finditer(rfp_text):
        if m.group(1) not in methods:
            methods.append(m.group(1))
    return {"void": void, "clarify": clarify, "evidence": evidence, "methods": methods}


def looks_like_tender(text: str, name: str) -> bool:
    """传错文件防呆：投标稿正文出现大量招标文件特征（投标人须知/开标/评标/中标/招标文件章节）时提示。"""
    if any(k in name for k in ("投标", "响应", "应答", "标书")):
        return False
    head = text[:4000]
    hits = sum(k in head for k in ("投标人须知", "开标", "评标委员会", "中标通知书", "招标文件", "投标文件的递交", "废标"))
    return hits >= 3


def _walk_limited(root: Path, max_depth: int = 3, max_entries: int = 20000):
    """广度优先、**真限深**的目录遍历，产出 (路径, 相对深度)。

    为什么不用 `glob(root/"**"/pat, recursive=True)`：那句注释写着「限深 2 层」，
    实际 `**` 会**先把整棵树走完再按 relpath 过滤**——样本放在 `/tmp` 时 root 会落到
    `/`，等于扫整个磁盘；放在 `~/WorkBuddy/xxx` 时扫整个 home。2026-11-06 实测
    冒烟跑 45 秒零输出、心跳都不出，就是卡在这里（用户长期反馈的「有时候会卡住」
    很可能就是这个）。这里改成 BFS 真截断，并加条目上限兜底。
    """
    import os
    level = [(root, 0)]
    seen = 0
    while level:
        nxt = []
        for d, dep in level:
            try:
                with os.scandir(d) as it:
                    for e in it:
                        seen += 1
                        if seen > max_entries:
                            return
                        try:
                            if e.is_dir(follow_symlinks=False):
                                if dep < max_depth and not e.name.startswith((".", "~$")):
                                    nxt.append((Path(e.path), dep + 1))
                            elif e.is_file(follow_symlinks=False):
                                yield Path(e.path), dep + 1
                        except OSError:
                            continue
            except OSError:
                continue
        level = nxt


def auto_discover(bid: Path):
    """找招标文件 / 需求书：**由近及远**，最近一层唯一命中即用。

    真实项目目录常是「一个大文件夹里分投标/招标/需求」子目录，所以只在同级找会漏。
    规则（宁可找不到，也不猜错——猜错会把评分表对着错的需求书算）：
      · 搜索顺序：投标文件所在目录 → 上级 → 上上级（最多 3 层）
      · 某一层命中 1 个 → 用它；命中 ≥2 个 → **不猜**，留给用户指定
      · 找不到独立需求书 → 回落用招标文件当源（技术需求书常在招标正文里）
    """
    pats = {
        "rfp": ["*招标*.docx", "*磋商*.docx", "*采购*.docx", "*谈判*.docx"],
        "source": ["*需求书*.docx", "*需求规格*.docx", "*技术要求*.docx"],
    }
    roots = []
    d = bid.parent
    for _ in range(3):
        roots.append(d)
        if d.parent == d:
            break
        d = d.parent

    got = {"rfp": "", "source": ""}
    hit_where = {"rfp": "", "source": ""}
    for key, ps in pats.items():
        for root in roots:
            hits = []
            if not root.is_dir():
                continue
            for f, dep in _walk_limited(root, 3):
                if f.name.startswith("~$") or f == bid:
                    continue
                if any(f.match(pat) for pat in ps):
                    hits.append(str(f))
            hits = sorted(set(hits))
            if len(hits) == 1:
                got[key] = hits[0]
                hit_where[key] = str(Path(hits[0]).parent.relative_to(root)) or "（同级）"
                break
            if len(hits) > 1:
                print(f"⚠️ {root} 下有多份可能的{('招标文件' if key=='rfp' else '需求书')}，"
                      f"不自动选：{', '.join(Path(h).name for h in hits[:3])}")
                break

    got["source_fallback"] = False
    got["where"] = hit_where
    if not got["source"] and got["rfp"]:      # 需求书常在招标文件正文里
        got["source"] = got["rfp"]
        got["source_fallback"] = True
    return got


def find_sibling_volume(bid: Path) -> str:
    """找本项目另一册（技术册↔商务册），用于跨材料复用比对。

    现状：S8 依赖 --ref 历史标书，实战几乎不提供 → 长期 SKIP，串稿检查名存实亡。
    改法：没给 --ref 时，自动用同目录/上级目录的**另一册**比对——分册投标时
    技术册与商务册本就该互相核对（业绩、人员、资质是否串稿）。
    只认唯一命中，多份不猜（猜错比不猜更糟）。

    ⛔ 2026-11-05 修两个误抓（中债三份实测）：
      ① **PDF 来稿本身就是完整单册**，不存在"另一册"，一律不找；
      ② 旧判据只要文件名含「技术」二字就当中标候选，结果把桌面上的
         「2026-1103-中信证券…技术方案.docx」当成联恒的另一册，污染 S8
         与 S6.5 矩阵（多出一份 0 人的无关文档）。改为必须带**分册标记**，
         且与投标文件共享 ≥4 字连续片段（同项目名）。
    """
    if bid.suffix.lower() == ".pdf":
        return ""
    import glob
    SPLIT_MARK = ("技术册", "商务册", "技术部分", "商务部分", "技术标", "商务标",
                  "技术文件", "商务文件")
    d = bid.parent
    base = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", bid.stem)

    def _share4(a: str, b: str) -> bool:
        """两串是否有 ≥4 字连续公共片段（同项目名判据）。"""
        for i in range(len(a) - 3):
            if a[i:i + 4] in b:
                return True
        return False

    cands = []
    for root in [d, d.parent]:
        for f in glob.glob(str(root / "*.docx")):
            p = Path(f)
            if p.name.startswith("~$") or p.resolve() == bid.resolve():
                continue
            nm = p.name
            if not any(k in nm for k in SPLIT_MARK):
                continue
            other = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", p.stem)
            if not _share4(base, other):
                continue
            cands.append(str(p))
        if cands:
            break
    cands = sorted(set(cands))
    return cands[0] if len(cands) == 1 else ""

PDF_OBJECT_STEPS = ("S3", "S6", "S6.5", "S7", "S11")


def apply_pdf_native(L: "Ledger", native_path: str, pdf_meta: dict) -> list[str]:
    """PDF 输入：对象层三步的结论必须来自 PDF 原生核查，而不是中间稿。

    中间稿不含内嵌图片，S3 图内 OCR / S6.5 五件套数图 / S7 举证配图在这份
    稿子上必然得到「0 图」类假缺陷 —— 不可采信。要么给原生核查结果（RUN 并
    注明来源），要么记 FAIL 强制补齐；**绝不允许静默跳过**（全量审查铁律）。
    """
    k = lambda step: step.split()[0].rstrip("（")
    if not native_path or not Path(os.path.expanduser(native_path)).exists():
        for i, r in enumerate(L.rows):
            if k(r[0]) in PDF_OBJECT_STEPS:
                L.rows[i] = (r[0], "FAIL",
                             "PDF 对象层未做原生核查（须给 --pdf-native）；中间稿 0 图结果不采信",
                             r[3])
        return ["--pdf-native 未提供：对象层三步记 FAIL"]
    d = json.loads(Path(os.path.expanduser(native_path)).read_text(encoding="utf-8"))
    cl = d.get("evidence_claims", {}) or {}
    pm = d.get("person_matrix", {}) or {}
    mapping = {
        "S3": (f"【PDF 原生核查】{pdf_meta.get('pages', '?')} 页 / "
               f"{pdf_meta.get('text_pages', '?')} 页有文字 / "
               f"{d.get('image_pages', '?')} 页有图；图内 OCR：{d.get('ocr_note', '未记录')}"),
        "S6.5": (f"【PDF 原生核查】{pm.get('persons', '?')} 人 × {pm.get('kinds', '?')} 类；"
                 f"缺件 {pm.get('gaps', '?')} 项 / 空小节 {pm.get('empty', '?')} 项；"
                 f"{pm.get('note', '')}；有效期逐张看图"),
        "S6": d.get("person_check_note", ""),
        "S7": (f"【PDF 原生核查】举证声明 {cl.get('total', '?')} 处，"
               f"附实图 {cl.get('with_image', '?')} 处；"
               f"截图举证：{d.get('screenshot_note', '未记录')}"),
        "S11": d.get("mapping_note", ""),
    }
    for i, r in enumerate(L.rows):
        if k(r[0]) in mapping and mapping[k(r[0])]:
            newnote = mapping[k(r[0])]
            # S3 的结构体检本身在文字层有效，只把图内 OCR 结论追加，别把整条结论冲掉
            if k(r[0]) == "S3" and r[2]:
                newnote = r[2] + "；" + newnote
            # PDF 原生核查覆盖时一律置 RUN：中间稿上的 SKIP/假 P0 不代表来稿实体缺失
            L.rows[i] = (r[0], "RUN", newnote, r[3])
    errs = []
    for key in PDF_OBJECT_STEPS:
        if not any(k(r[0]) == key for r in L.rows):
            errs.append("台账缺对象层步骤 %s" % key)
    # S12 业绩/资格门槛：专用资格要求「由投标人签署的同类项目案例」是废标门槛，
    # 只能靠看合同扫描件的甲乙方确认，文字层摘要表往往不列乙方（中债三家实测）。
    pn = d.get("performance_note", "")
    if pn and not any(k(r[0]) == "S12" for r in L.rows):
        L.add("S12 业绩与资格门槛（资格要求6：由投标人签署的同类案例 + 原厂授权）",
              "RUN", pn, 0)
    return errs


def main() -> int:
    ap = argparse.ArgumentParser(description="对话内一条命令跑完整投标审核")
    ap.add_argument("bid", help="投标/响应文件（.docx）")
    ap.add_argument("--rfp", help="招标/谈判文件（.docx / .md / .txt）——给了才做评分对照与★条款")
    ap.add_argument("--client", default="", help="本项目客户名（含别称，逗号分隔）→ 豁免该类客户命中")
    ap.add_argument("--people", default="", help="本次人员（逗号分隔）→ 人员章一致性检查")
    ap.add_argument("--base-date", default="", help="投标截止日 YYYY-MM-DD → 年龄/有效期重算")
    ap.add_argument("--merged-final", dest="merged_final", action="store_true",
                    help="最终合稿提交（两册合成一册）→ 人员五件套缺件按「合并各册」数判定，"
                         "本册空但另一册有的不计缺件")
    ap.add_argument("--submit-mode", dest="submit_mode",
                    choices=["auto", "final", "separate"], default="auto",
                    help="提交方式：final=最终合稿（缺件按合并各册判）/ separate=分册提交（按本册判）/ "
                         "auto（默认）=沿用 --merged-final 推断，并在底稿标明「未显式声明」。"
                         "显式给出时覆盖 --merged-final")
    ap.add_argument("--subject", dest="subject", choices=["self", "competitor"], default="self",
                    help="审查对象：self=本方标书（默认）/ competitor=他方/竞品标书。"
                         "competitor 时底稿写明同源豁免边界（仅原厂方案/案例/授权三类），"
                         "KPI 不填估算分，分差只落四类")
    ap.add_argument("--ref", nargs="*", default=[], help="历史标书 → 跨材料复用扫描")
    ap.add_argument("--source", default="", help="源文档（需求书/上一版）→ 漏项双向差集")
    ap.add_argument("--prev", default="",
                    help="上一版投标稿（.docx/.pdf）→ 复审专用：跑新旧 diff 出叠字/残缺/删段候选（S3.6）。"
                         f"不给仍跑 S2c 单稿冗余探针，{N_MANUAL} 项人工专项恒定必填；"
                         "给 --prev 只是台账额外多 S3.6 段落增删对比标签")
    ap.add_argument("--allow", default="", help="已声明的补充项（传给 crosscheck_enum，不算多写）")
    ap.add_argument("--no-auto", dest="no_auto", action="store_true",
                    help="关闭同目录自动发现（默认会找招标/需求书）")
    ap.add_argument("--out", default="", help="底稿输出路径（默认 ./审核底稿-<投标文件名>.md）")
    ap.add_argument("--skip-ocr", action="store_true", help="跳过图内 OCR（快，但漏图内公司名/内网IP）")
    ap.add_argument("--engine-only", action="store_true", help="只跑引擎（快速初筛）")
    ap.add_argument("--pdf-native", dest="pdf_native", default="",
                    help="PDF 来稿的对象层原生核查结果 JSON（图片/签章/举证/人员五件套）；"
                         "PDF 模式必给，否则对象层步骤记 FAIL")
    ap.add_argument("--allow-skip", dest="allow_skip", default="",
                    help="用户明确声明「本次不适用」的检查项及理由。"
                         "不提供时任何 SKIP 都判审核未完成（全量审查铁律）")
    a = ap.parse_args()

    bid = Path(os.path.expanduser(a.bid))
    if not bid.exists():
        print(f"❌ 找不到投标文件：{bid}", file=sys.stderr)
        return 2
    # PDF 来稿同样必须走全量链路：先还原文字层中间稿，不许改做定点核查（用户铁律 2026-11-04）
    is_pdf = bid.suffix.lower() == ".pdf"
    check_bid = bid
    pdf_meta = {}
    if is_pdf:
        check_bid, pdf_meta = pdf_proxy(bid, a.pdf_native)
        print(f"🔎 PDF 来稿：已生成审标中间稿 {check_bid.name}"
              f"（{pdf_meta.get('pages','?')} 页文字层）—— 全量链路照跑，"
              f"对象层结论以 --pdf-native 原生核查为准")
    # PDF 来稿：额外抽一份带页码标记的全文，供文本层错别字/衍生字核查定位
    full_text_path = ""
    if is_pdf:
        try:
            full_text_path = pdf_full_text(bid)
        except Exception as e:
            print("⚠️ PDF 全文抽取失败（错别字核查将跳过）：%s" % e, file=sys.stderr)

    if not a.no_auto:
        auto = auto_discover(bid)
        if not a.rfp and auto["rfp"]:
            a.rfp = auto["rfp"]
            print(f"🔎 自动识别招标文件：{Path(a.rfp).name}"
                  f"（在 {auto['where'].get('rfp', '?')} 子目录；可用 --no-auto 关掉）")
        if not a.source and auto["source"]:
            a.source = auto["source"]
            if auto.get("source_fallback"):
                print(f"🔎 未找到独立需求书，改用招标文件作为源文档：{Path(a.source).name}")
                print("   （技术需求书通常在招标文件正文里；若需求书是单独文件，用 --source 指定它）")
            else:
                print(f"🔎 自动识别需求书：{Path(a.source).name}"
                      f"（在 {auto['where'].get('source', '?')} 子目录；可作为 --source 显式指定）")

    # 显式提交方式优先于 --merged-final（保留旧参数，判例里的用法不能破）
    if a.submit_mode == "final":
        a.merged_final = True
    elif a.submit_mode == "separate":
        a.merged_final = False
    facts = scope_facts(a, bid, is_pdf)
    for _k, _v in facts.items():
        print(f"  📌 {_k}：{_v}", flush=True)

    # 底稿路径提前算：进度快照要立刻用到它，也是崩溃/超时时的兜底落点。
    out_path = Path(a.out) if a.out else Path.cwd() / f"审核底稿-{bid.stem}.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)  # --out 指到新目录时不再末尾才炸
    L = Ledger(progress_path=out_path.with_suffix(".progress.md"))
    install_crash_guards(L)
    t_start = time.time()
    warn_tender = False
    print(f"▶ 开始审核：{bid.name}")
    print(f"  底稿：{out_path}")
    print(f"  进度快照：{L.progress_path}", flush=True)
    print("  （每步都会实时打印一行；若长时间无新行，最后一行即卡住的步骤）", flush=True)

    # ---------- S0 审前自检（规则/逻辑两端一致；无旧 Node 工作台时走服务器部署自检） ----------
    node = find_node()
    sc = NODE_DIR / "bidguard-selfcheck.js"
    if node and sc.exists():
        # 用 node 跑（不是 python）
        t0 = time.time()
        try:
            p = subprocess.run([node, str(sc), "--fix"], capture_output=True, text=True, timeout=300)
            rc, out, secs = p.returncode, (p.stdout or "") + (p.stderr or ""), time.time() - t0
        except Exception as e:
            rc, out, secs = 1, str(e), time.time() - t0
        ok = rc == 0
        L.add("S0 审前自检（规则/逻辑两端一致）", "RUN" if ok else "FAIL",
              "三行全绿" if ok else "见输出：规则漂移或逻辑不一致，先修再审", secs, out)
        if not ok:
            print(out)
    else:
        # 服务器交付集没有浏览器工作台与 acorn，改用部署自检：
        # 规则真源 JSON 齐全可解析 + 引擎脚本存在且语法通过 + Node/核心脚本可用
        selfcheck = HERE / "server_selfcheck.py"
        t0 = time.time()
        if selfcheck.exists() and node:
            try:
                p = subprocess.run([sys.executable, str(selfcheck), "--node", node],
                                   capture_output=True, text=True, timeout=120)
                rc, out = p.returncode, (p.stdout or "") + (p.stderr or "")
            except Exception as e:
                rc, out = 1, str(e)
            ok = rc == 0
            brief_note = next((ln.strip() for ln in out.splitlines() if ln.strip().startswith("SELFCHECK:")), "")
            if brief_note.startswith("SELFCHECK:"):
                brief_note = brief_note.split(":", 1)[1].strip()
            L.add("S0 审前自检（服务器部署：规则+引擎+Node）", "RUN" if ok else "FAIL",
                  brief_note or ("自检通过" if ok else "自检失败，见输出"), time.time() - t0, out)
            if not ok:
                print(out)
        else:
            L.add("S0 审前自检（服务器部署：规则+引擎+Node）", "FAIL",
                  f"缺少 server_selfcheck.py 或 Node（node={node}）", time.time() - t0)

    # ---------- S1 文本提取 ----------
    t0 = time.time()
    bid_text = docx_text(check_bid) if check_bid.suffix.lower() in (".docx", ".docm") else ""
    rfp_text = ""
    if a.rfp:
        rp = Path(os.path.expanduser(a.rfp))
        if rp.suffix.lower() in (".docx", ".docm"):
            rfp_text = docx_text(rp)
        elif rp.exists():
            rfp_text = rp.read_text(encoding="utf-8", errors="ignore")
    secs = time.time() - t0
    if bid_text:
        warn_tender = looks_like_tender(bid_text, bid.name)
        note1 = f"投标 {len(bid_text):,} 字" + (f"｜招标 {len(rfp_text):,} 字" if rfp_text else "｜无招标文本")
        if warn_tender:
            note1 += "｜⚠️ 正文像招标文件"
        L.add("S1 文本提取", "RUN", note1, secs)
    else:
        L.add("S1 文本提取", "FAIL", "投标文本为空（可能是 .doc 旧格式或加密文档）", secs)

    # ---------- S1.5 招标文件条款抽取（把废标判据摆到台面上） ----------
    clauses = None
    if rfp_text:
        t0 = time.time()
        clauses = extract_rfp_clauses(rfp_text)
        nv, nm = len(clauses["void"]), len(clauses["methods"])
        _kind = classify_rfp_kind(rfp_text)
        note = f"依据类型：{_kind}｜废标类原文 {nv} 条｜评审方式候选 {nm} 个｜版本/澄清提示 {len(clauses['clarify'])} 条"
        if _kind == "询价（比价）":
            note += "｜询价比价类：无评分表属正常，评分对照记不适用"
        if nv == 0:
            note += "｜⚠️ 未见废标类表述（技术层面废标项=0，除非有扫描件未提取）"
        L.add("S1.5 招标文件条款抽取", "RUN", note, time.time() - t0)
    else:
        L.add("S1.5 招标文件条款抽取", "SKIP", "未提供招标文件", 0)

    # ---------- S2 引擎分析（无人值守：起服务 → POST /api/check-text） ----------
    report = None
    engine_js = NODE_DIR / "upload-server.js"
    if rfp_text and bid_text and node and engine_js.exists():
        started = False
        srv = None
        t0 = time.time()
        run_dir = Path(tempfile.mkdtemp(prefix="bidguard-engine-"))
        try:
            # 引擎随 skill 只读挂载，复制到可写临时目录再启动（服务启动时会在自身目录建 bid_files/reports）
            shutil.copy(str(engine_js), str(run_dir / "upload-server.js"))
            if not port_open():
                srv = subprocess.Popen([node, "upload-server.js"], cwd=str(run_dir),
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       start_new_session=True)
                started = True
                for _ in range(30):
                    if port_open():
                        break
                    time.sleep(0.5)
            resp = http_json("http://127.0.0.1:8787/api/check-text",
                             {"rfpText": rfp_text, "bidText": bid_text,
                              "rfpName": Path(a.rfp).name, "bidName": bid.name})
            report = resp.get("report") if resp.get("ok") else None
            note = "引擎报告已生成" + ("（本命令拉起服务）" if started else "（复用已运行服务）")
            L.add("S2 引擎分析（评分/★条款/材料混用/文字硬伤）", "RUN" if report else "FAIL",
                  note if report else f"服务返回异常：{str(resp)[:120]}", time.time() - t0)
        except Exception as e:
            L.add("S2 引擎分析", "FAIL", f"调用失败：{e}", time.time() - t0)
        finally:
            if started and srv is not None:
                try:
                    srv.terminate()
                    srv.wait(timeout=3)
                except Exception:
                    try:
                        srv.kill()
                    except Exception:
                        pass
            shutil.rmtree(run_dir, ignore_errors=True)
    else:
        if not rfp_text:
            why = "无招标文件文本（引擎评分对照需两端）"
        elif not node:
            why = "缺 node 运行时"
        elif not engine_js.exists():
            why = f"缺引擎脚本：{engine_js}"
        else:
            why = "缺文本"
        L.add("S2 引擎分析", "SKIP", why, 0)

    # ---------- S2b 文字硬伤核查（错别字/衍生字/双标点/符号配平/标点混排） ----------
    # 审查必执行步骤（2026-11-04 用户明令）：之前埋在 S2→audit_bid_template 里不进台账，
    # 导致「跑了但没展示」。现独立成步、必出结论（含 0 命中），并挂进覆盖表。
    # 退出码语义：check_typos 0=无命中 1=有命中；两步都算「步骤完成」，不算 FAIL。
    t0 = time.time()
    typos_src = full_text_path if (is_pdf and full_text_path) else check_bid
    typo_json = str(Path("/tmp") / ("typo_%d.json" % os.getpid()))
    if typos_src and Path(typos_src).exists():
        try:
            rc, out, _ = run_script([str(HERE / "check_typos.py"), str(typos_src),
                                     "--out", typo_json], timeout=300)
            summary = ""
            try:
                sj = json.loads(Path(typo_json).read_text(encoding="utf-8"))
                summary = "；".join("%s %d" % (k, v) for k, v in sj.get("summary", {}).items()) or "0 命中"
            except Exception:
                summary = (out or "")[:120]
            note = ("0 命中" if rc == 0 else "查出：%s（建议级，非废标/评分硬伤，交付报告须列具体页码）" % summary)
            L.add("S2b 文字硬伤核查（错别字/衍生字/双标点/符号配平/标点混排）", "RUN", note, time.time() - t0)
        except Exception as e:
            L.add("S2b 文字硬伤核查", "FAIL", "脚本异常：%s" % e, time.time() - t0)
    else:
        L.add("S2b 文字硬伤核查", "SKIP", "无文本源（PDF 全文抽取失败或非文档）", 0)

    # ---------- S2c 单稿冗余探针（首审 / 复审恒定执行） ----------
    # 2026-11-06 用户定案：「首审复审整体执行的检查项应该是一样的，只不过复审
    # 会有复审的标签」。叠字/词重复/语句残缺/符号失配不能只在给 --prev 时才查。
    # 本步无条件跑；复审的 S3.6 只是**额外**多出「整段删除 / 新增段」两类，不替代本步。
    t0 = time.time()
    solo_out = Path("/tmp") / ("_solo_%d.md" % os.getpid())
    if typos_src and Path(typos_src).exists():
        try:
            rc, sout, _ = run_script(
                [str(HERE / "check_revision_diff.py"), "--solo", "--cur", str(typos_src),
                 "--max-hits", "5000", "--out", str(solo_out)], timeout=TIMEOUT_NORMAL)
            body2c = (solo_out.read_text(encoding="utf-8", errors="ignore")
                      if solo_out.exists() else sout)
            if rc in (0, 1):
                _m2c = re.search(r"候选[：:]\s*(\d+)\s*条", body2c)
                note2c = ("0 命中" if rc == 0 else
                          "候选 %s 条待人工判定（非 P0；明细见底稿本节）"
                          % (_m2c.group(1) if _m2c else "若干"))
                L.add("S2c 单稿冗余探针（叠字/词重复/残缺/符号失配）",
                      "RUN", note2c, time.time() - t0, body2c)
            else:
                L.add("S2c 单稿冗余探针", "FAIL",
                      "脚本失败（退出码 %d）" % rc, time.time() - t0, sout)
        except Exception as e:
            L.add("S2c 单稿冗余探针", "FAIL", "脚本异常：%s" % e, time.time() - t0)
    else:
        L.add("S2c 单稿冗余探针", "SKIP", "无文本源（与 S2b 同因）", 0)

    # ---------- S2d 模型分块通读（语义层：切块 + 建任务台账；判读不在这步） ----------
    # 为什么必须单列：S2b 只认叠字 + 30 余对固定错字，产品名拼写
    # （Anglar→Angular、ElasticSearche→Elasticsearch）与表格模板行（担任中职务）
    # **原理上全盲**，S2c 四类也抓不到（2026-11-06 朗维实测 10 处硬伤里 4 处由此发现）。
    # 补这一层只能靠模型逐块读原文，规则做不到。
    # ⛔ 本步只切块、**不假装读过**：本机没有独立模型端点，判读由会话模型或人工完成。
    #    台账必须如实写「已判 K/N」；判读没做完，报告就不许写「已通读全册」。
    #    （2026-11-06 之前这能力只躺在磁盘上：编排器/判据/链文档 0 引用 = 审标时不会跑。）
    t0 = time.time()
    rt_dir = out_path.with_suffix(".readthrough")
    if typos_src and Path(typos_src).exists():
        try:
            tasks_json = rt_dir / "read_tasks.json"
            need_emit = True
            if tasks_json.exists():
                try:
                    _old = json.loads(tasks_json.read_text(encoding="utf-8"))
                    need_emit = (Path(str(_old.get("source", ""))).resolve()
                                 != Path(typos_src).resolve()
                                 or int(_old.get("block_chars", 0)) != 2000)
                except Exception:
                    need_emit = True
            if need_emit:
                rc_rt, out_rt, _ = run_script(
                    [str(HERE / "read_through_check.py"), str(typos_src),
                     "--emit-tasks", "--workdir", str(rt_dir)], timeout=900)
                if rc_rt not in (0, 1):
                    raise RuntimeError("read_through_check 退出码 %d：%s"
                                       % (rc_rt, (out_rt or "")[:200]))
            total = auto = 0
            if tasks_json.exists():
                _tj = json.loads(tasks_json.read_text(encoding="utf-8"))
                total = int(_tj.get("total_blocks", 0) or 0)
                auto = sum(1 for b in (_tj.get("blocks") or [])
                           if b.get("status") == "auto_pass")
            covered = cand = 0
            res_json = rt_dir / "read_results.json"
            if res_json.exists():
                _rj = json.loads(res_json.read_text(encoding="utf-8"))
                covered = int(_rj.get("covered", 0) or 0)
                cand = len(_rj.get("candidates") or [])
            todo = max(0, total - auto)
            note = (f"切块 {total} 块（2000 字/块，auto_pass {auto} 块不计入）；"
                    f"已判 {covered}/{todo}，候选 {cand} 条")
            if covered < todo:
                note += (" —— ⛔ 模型判读未完成，语义层未覆盖：只出候选、须回原页看图定性，"
                         "报告不许写「已通读全册」")
            L.add("S2d 模型分块通读（语义层：切块建台账，判读由模型/人工完成）", "RUN",
                  note, time.time() - t0, "切块目录：%s" % rt_dir)
        except Exception as e:
            L.add("S2d 模型分块通读", "FAIL", "脚本异常：%s" % e, time.time() - t0)
    else:
        L.add("S2d 模型分块通读", "SKIP", "无文本源（与 S2b 同因）", 0)

    if a.engine_only:
        pass
    else:
        # ---------- S3 结构体检 7 项 ----------
        args = [str(HERE / "bid_checklist.py"), str(check_bid)]
        if a.rfp:
            args += ["--rfp", a.rfp]
        if a.source:
            # 星号条款常在技术需求书里，不传会把「★0 处」当成没有实质性条款（2026-11-04 实测）
            args += ["--tech", a.source]
        if a.client:
            args += ["--client", a.client]
        if not a.skip_ocr:
            args += ["--ocr"]
        rc, out, secs = run_script(args)
        st, note = classify(rc, out)
        L.add("S3 结构体检 7 项（含图内 OCR）" if not a.skip_ocr else "S3 结构体检 7 项（OCR 已跳过）",
              st, note, secs, out)

        # ---------- S3.5 举证要求清单（招标要求提供什么 → 投标提供了没有） ----------
        # 判据：先建清单再核投标，只有「必须提供材料」类未提供才算缺证；
        # 「材料或文字皆可」「文字应答即可」提供与否都不判缺证（2026-11-04 用户三定律）。
        if a.rfp or a.source:
            ev_parts, ev_missing, ev_secs = [], 0, 0.0
            for src in [x for x in (a.rfp, a.source) if x]:
                # 分册时把另一册一并送去核对：材料常在商务册，只核当前册会报假缺失
                against = [str(check_bid)]
                _sib = find_sibling_volume(bid)
                if _sib:
                    against.append(_sib)
                rc, out, secs = run_script([str(HERE / "extract_evidence_requirements.py"),
                                            str(src), "--against"] + against)
                ev_secs += secs
                m = re.search(r"投标文件未找到 (\d+) 条", out or "")
                if m:
                    ev_missing += int(m.group(1))
                ev_parts.append("【%s】%s" % (Path(src).name, out))
            ev_body = "\n\n".join(ev_parts)
            if ev_missing:
                # 2026-11-27 修正状态语义：脚本正常跑完、只是「查出缺口」＝RUN，
                # 与 S2b「查出问题也是 RUN」一致。以前记 FAIL，会连带把整轮判成
                # 「审核没跑成」，渲染器 preflight 直接拒绝出报告；而这份清单本身
                # 误报率很高（把「流程说明/澄清条款/废标情形/技术指标」都当举证要求，
                # 中行维保实测 6 条全是误判），更不能因为它挡死报告。
                L.add("S3.5 举证要求清单（已要求 vs 已提供）", "RUN",
                      "必须提供材料类中 %d 条未在投标文件找到（须逐条甄别，多为流程说明/澄清条款误判）" % ev_missing,
                      ev_secs, ev_body)
            else:
                L.add("S3.5 举证要求清单（已要求 vs 已提供）", "RUN",
                      "要求提供的材料均已在投标文件找到", ev_secs, ev_body)
        else:
            L.add("S3.5 举证要求清单（已要求 vs 已提供）", "SKIP",
                  "未给 --rfp / --source，无法建清单", 0)

        # ---------- S3.6 改后稿新旧 diff（只在给了 --prev 时跑） ----------
        # S3.6 是**复审专属的额外标签**（新旧段落增删对比），不是文字冗余检查本身。
        # 叠字/词重复/残缺/符号失配由 S2b + S2c 在首审与复审下恒定执行；
        # 不给 --prev 时不入台账，也不是 SKIP（否则零 SKIP 闸会把每份首审都判未完成）。
        if a.prev:
            prev_p = Path(os.path.expanduser(a.prev))
            if not prev_p.exists():
                L.add("S3.6 改后稿 diff（叠字/残缺/增删；服务 Step 3.5-3.7）", "FAIL",
                      "上一版文件不存在：%s" % prev_p, 0)
            else:
                print("▶ 改后稿 diff：%s → %s" % (prev_p.name, check_bid.name), flush=True)
                d_out = Path("/tmp/_rdiff_%d.md" % os.getpid())
                rc, out, secs = run_script(
                    [str(HERE / "check_revision_diff.py"), "--prev", str(prev_p),
                     "--cur", str(check_bid), "--max-hits", "5000", "--out", str(d_out)],
                    timeout=TIMEOUT_NORMAL)
                body36 = d_out.read_text(encoding="utf-8", errors="ignore") if d_out.exists() else out
                if rc == 0:
                    st36, note36 = "RUN", "两版无可疑差异（仍需人工抽读点名行）"
                elif rc == 1:
                    # 候选清单 md 里是「- 候选：N 条」，stdout 里是「结果：候选 N 条」
                    _m36 = re.search(r"候选[：:]\s*(\d+)\s*条", body36) or \
                        re.search(r"候选\s+(\d+)\s+条", out)
                    st36 = "RUN"
                    note36 = ("候选 %s 条待人工判定（非 P0；明细见底稿本节）"
                              % (_m36.group(1) if _m36 else "若干"))
                else:
                    st36, note36 = "FAIL", "diff 脚本失败（退出码 %d）；上一版可能无文字层" % rc
                L.add("S3.6 改后稿 diff（叠字/残缺/增删；服务 Step 3.5-3.7）", st36, note36, secs, body36)

        # ---------- S4 单文件模板体检 ----------
        args4 = [str(HERE / "audit_bid_template.py"), str(check_bid), "--out", "/tmp/_audit_%d.md" % os.getpid()]
        if a.client:
            args4 += ["--client", a.client]
        if a.rfp:
            args4 += ["--rfp", a.rfp]
        rc, out, secs = run_script(args4)
        tmp4 = Path("/tmp/_audit_%d.md" % os.getpid())
        body4 = tmp4.read_text(encoding="utf-8", errors="ignore") if tmp4.exists() else out
        st, note = classify(rc, body4)
        # 2026-11-04 修：audit_bid_template.py 把发现写成 md 报告、退出码恒 0，
        # classify() 会抓到头部标语「无问题」→ 覆盖表跟着显示无问题，把批注残留、
        # 空章节等 P1 整体吞掉（中债项目实测：S4 记「无问题」，正文却有 10 条批注 + 15 处 leaks）。
        # 改按底稿实际条目去重计数（汇总表与详情表会重复列同一批条目），并把批注三态摘要并入说明。
        try:
            _seg = body4
            _m4 = re.search(r"^### S4 模板体检.*$", _seg, re.M)
            if _m4:
                _seg = _seg[_m4.end():]
                # 切到下一个外层步骤标题。不能用 ^#{2,3} —— 该段内嵌了脚本输出代码块，
                # 块里有「## 结论：」这类行，会把切分点提前到 329 字符处（实测踩过）。
                _mn = re.search(r"^### ", _seg, re.M)
                if _mn:
                    _seg = _seg[:_mn.start()]
            # 四元组去重：同一批次条目在「汇总部」和「详情段」各列一次，位置列相同可归并；
            # 三元组会把同类不同位置的条目（如 4 条奇安信）误并成 1 条。
            _rows = set(re.findall(
                r"^\|\s*(P[0-2])\s*\|\s*([^|]+?)\s*\|\s*`?([^|`]+?)`?\s*\|\s*([^|]*?)\s*\|", _seg, re.M))
            _n0 = sum(1 for _t in _rows if _t[0] == "P0")
            _n1 = sum(1 for _t in _rows if _t[0] == "P1")
            _bits = []
            if _n0 or _n1:
                _bits.append("P0 %d / P1 %d 条" % (_n0, _n1))
            _cc = []
            for _lab, _pat in (("stale", r"C批注-已过期须删\s*\|\s*`?([^|`]+?)`?\s*\|"),
                               ("orphan", r"C批注-锚点游离\s*\|\s*`?([^|`]+?)`?\s*\|"),
                               ("leaks", r"C漏项-空章节且无批注\s*\|\s*`?([^|`]+?)`?\s*\|"),
                               ("pending", r"C待补项[^|]*\|\s*`?([^|`]+?)`?\s*\|")):
                _mm = re.search(_pat, _seg)
                if _mm:
                    _cc.append("%s %s" % (_lab, _mm.group(1).strip()))
            if _cc:
                L.cc_summary = "／".join(_cc)
            if _bits:
                note = "；".join(_bits)
            elif _cc:
                note = ""       # 有批注命中就没有「无问题」这句话，别让 classify 的头部标语留在这儿
        except Exception:
            pass
        L.add("S4 模板体检（A 材料混用/B 占位符/C 批注/D 隐私/F 承诺/H 五探针/I 体量/J 深度）",
              st, note, secs, body4)
        if tmp4.exists():
            tmp4.unlink()

        # ---------- S5 应答口吻/举证悬空 ----------
        rc, out, secs = run_script([str(HERE / "check_response_tone.py"), str(check_bid), "--strict"])
        st, note = classify(rc, out)
        # PDF 中间稿不含内嵌图片 → 「有配图的条款」必然为 0，举证悬空条数是假缺陷
        # （2026-11-05 中债三份实测：联恒 23 条「悬空」全部源于中间稿无图，
        #   原生核查显示 110 处举证声明均在 3 页内检出图片）。口吻部分仍然有效。
        if is_pdf and re.search(r"有配图的条款\s*0\s*条", out or ""):
            mt = re.search(r"口吻残留.*?[:：]\s*(\d+)\s*处", out or "")
            st = "RUN"
            note = ("口吻残留 %s 处；**举证悬空部分在 PDF 中间稿上不可判**（中间稿无内嵌图，"
                    "「0 条有配图」是结构性假缺陷），已由 S7 PDF 原生核查覆盖"
                    % (mt.group(1) if mt else "?"))
        L.add("S5 应答口吻与举证悬空", st, note, secs, out)

        # ---------- S6 人员章（给了 --people 才跑） ----------
        if a.people:
            # 必须带 --strict：否则查出 P0 也返回 0，编排器会记成"✅ 无问题"（2026-11-04 中债实测假绿）
            args6 = [str(HERE / "check_personnel.py"), str(check_bid), "--people", a.people, "--strict"]
            if a.base_date:
                args6 += ["--base-date", a.base_date]
            rc, out, secs = run_script(args6)
            st, note = classify(rc, out)
            L.add("S6 人员章一致性", st, note, secs, out)
        else:
            L.add("S6 人员章一致性", "SKIP",
                  "未给 --people；人员章若有改动请补跑（结构层缺件已由 S6.5 覆盖）", 0)

        # ---------- S6.5 人员材料五件套矩阵（必跑，不依赖 --people） ----------
        # 为什么必须独立成步、且无参数也照跑：
        #   ① 缺件和空小节不会自己报错——某人「社保证明材料」标题在、正文 0 图 0 文，
        #      任何按图汇总的脚本都发现不了（中债实测：商务册 10 人社保小节全空，旧台账零提示）；
        #   ② S6 没给 --people 就整块 SKIP，等于把「人员章到底齐不齐」默认判成没问题。
        # 本步只做结构层（数图/判空缺）；有效期必须逐张看图，见覆盖表人工项与 Step 3.17。
        # 分册投标时同时扫另一册（人员证照常拆在两册里），否则一半人落不到位。
        pcm_json = "/tmp/_pcm_%d.json" % os.getpid()
        pcm_targets = [str(check_bid)]
        sib_pcm = find_sibling_volume(bid)
        if sib_pcm:
            pcm_targets.append(sib_pcm)
        pcm_args = [str(HERE / "person_cert_matrix.py")] + pcm_targets + ["--json", pcm_json]
        if a.base_date:
            pcm_args += ["--cutoff", a.base_date]
        rc65, out65, s65 = run_script(pcm_args, timeout=300)
        st65, note65 = classify(rc65, out65)
        FIVE = ["身份证", "社保", "学历", "资质", "经验"]
        try:
            _pcm = json.loads(Path(pcm_json).read_text(encoding="utf-8"))
            Path(pcm_json).unlink()
            main_key = Path(pcm_targets[0]).name

            def _lacks(kinds, k):
                v = kinds.get(k)
                return not v or (not v["imgs"] and not v["text"])

            # 同一个人可能同时出现在本册和另一册（分册常整章复制）——必须按人名合并，
            # 否则「20 人」里有一半是重复计数，缺件数也被算两遍。
            merged = {}
            for vol, ps in _pcm.items():
                for p in ps:
                    nm = re.sub(r"\s+", "", p["person"])
                    slot = merged.setdefault(nm, {})
                    for k, v in p["kinds"].items():
                        cur = slot.setdefault(k, {"imgs": 0, "text": 0})
                        cur["imgs"] = max(cur["imgs"], v["imgs"])
                        cur["text"] = max(cur["text"], len(v["text"]))
            n_p = len(merged)
            main_gap = sum(1 for p in _pcm.get(main_key, []) for k in FIVE if _lacks(p["kinds"], k))
            all_gap = sum(1 for v in merged.values() for k in FIVE if _lacks(v, k))
            n_empty = sum(1 for p in _pcm.get(main_key, []) for k in FIVE
                          if p["kinds"].get(k) and not p["kinds"][k]["imgs"]
                          and not p["kinds"][k]["text"])
            if n_p:
                # 合稿口径（用户 2026-11-04 确认：本项目最后合稿提交）：两册合成一册后，
                # 「本册空、另一册有」的材料会一起带进合稿，不算缺件；只有「两册都空」才是真缺。
                # 分册提交时才按本册数——所以这里两个数都给，由 --merged-final 决定哪个算问题。
                cross = (len(pcm_targets) > 1 and main_gap > all_gap)
                if all_gap:
                    note65 = f"{n_p} 人；合并各册仍缺 {all_gap} 项（本册空小节 {n_empty} 项）"
                    if cross:
                        note65 += (f"；本册缺 {main_gap} 项，其中 {main_gap - all_gap} 项另一册有"
                                   + ("（合稿即补齐，须在合稿稿复核该小节有图）"
                                      if a.merged_final else "（分册提交须回填）"))
                    note65 += "；有效期须逐张看图"
                elif cross and a.merged_final:
                    # 合稿后齐全：本册那几处缺口由另一册补上，不算问题，但要提示在合稿稿里复核
                    st65 = "RUN"
                    note65 = (f"合稿口径：{n_p} 人；合并各册齐备——本册 {main_gap} 项由另一册补足，"
                              "合稿时须复核这些小节带图；有效期仍须逐张看图")
                elif cross:
                    # 分册提交：本册缺就是缺（另一册有只能说明材料现成，省了重新出证明）
                    note65 = (f"{n_p} 人；本册缺 {main_gap} 项（另一册有，材料现成）"
                              "——分册提交须回填，合稿提交可自动补齐；有效期须逐张看图")
                else:
                    note65 = f"{n_p} 人；五件套齐备（有效期仍须逐张看图）"
            else:
                note65 = "未识别到人员材料章节——须人工确认是否漏交人员章，不可当齐备"
        except Exception:
            pass
        L.add("S6.5 人员材料五件套矩阵（" + "＋".join(Path(t).name for t in pcm_targets) + "）",
              st65, note65, s65, out65)

        # ---------- S7 前置：正偏离双段举证候选（纯文本层，不依赖 OCR / 招标文件） ----------
        # 判例 C-20261109-03（用户口径）：只认偏离表明确标注「正偏离」的行，
        # 拿该行应答参数清单去核证明材料是否覆盖；**不靠措辞判定是否正偏离**。
        # ⛔ 只出待核清单：脚本不读图不做 OCR，覆盖与否须人回材料逐项定性。
        # 不新增台账行、不新增 S 编号（会动 17 步链路的数字闸），结果并进 S7 的 note。
        _pd_json = out_path.with_suffix(".posdev.json")
        _pd_rc, _pd_out, _pd_secs = run_script(
            [str(HERE / "check_positive_deviation.py"), str(check_bid),
             "--json", str(_pd_json)], timeout=180)
        _pd_note = "正偏离候选读取失败"
        try:
            _pd_n = int(json.loads(_pd_json.read_text(encoding="utf-8")).get("count", 0))
            _pd_note = f"正偏离待核 {_pd_n} 行（偏离表标注驱动，材料须覆盖应答参数）"
        except Exception as e:
            _pd_note = f"正偏离探测异常：{e}"

        # ---------- S7 截图举证（有招标+未跳过时才跑，重） ----------
        if a.rfp and not a.skip_ocr:
            # 2026-11-04 实测：给整份采购文件 → 「投标人须知前附表」（保证金/踏勘/投标有效期）
            # 被当成技术条款，14 条 OCR 未命中里 11 条是这类误报。S2 用整份、S7 只能用技术需求书。
            # 注意 check_screenshot_evidence 的 extract_rfp_params 只吃 .docx（python-docx），
            # 需求书若是 md/txt 必须回落到 rfp，否则直接抛异常。
            src_ok = a.source and Path(a.source).suffix.lower() in (".docx", ".doc")
            s7_src = a.source if src_ok else a.rfp
            if src_ok:
                print(f"🔎 S7 举证核查用技术需求书：{Path(a.source).name}（避免采购文件非技术条款误报）")
            else:
                print("⚠️ 无 .docx 技术需求书，S7 退回用整份采购文件抽条款 → 非技术条款可能误报为「缺图」")
            rc, out, secs = run_script([str(HERE / "check_screenshot_evidence.py"), str(check_bid),
                                        "--rfp", s7_src, "--proof", "auto"], timeout=900)
            st, note = classify(rc, out)
            src_tag = "技术需求书" if src_ok else "整份采购文件(可能含误报)"
            L.add(f"S7 截图举证核查（招标要求 + 逐条配图｜源={src_tag}）", st,
                  f"{note}｜{_pd_note}", secs + _pd_secs, out + "\n\n" + _pd_out)
        else:
            L.add("S7 截图举证核查", "SKIP", f"无招标文件或 --skip-ocr｜{_pd_note}",
                  _pd_secs, _pd_out)

        # ---------- S8 跨材料复用 ----------
        refs = list(a.ref or [])
        sib = ""
        # 注意：不受 --no-auto 影响 —— 该参数只管「猜招标文件/需求书」，
        # 另一册是同一项目的确定文件，不比对等于放掉串稿检查。
        if not refs:
            sib = find_sibling_volume(bid)
            if sib:
                refs = [sib]
                print(f"🔎 未给 --ref，改用本项目另一册做跨材料比对：{Path(sib).name}")
        if refs:
            args8 = [str(HERE / "scan_reuse_contamination.py"), str(check_bid)] + \
                    (["--client", a.client] if a.client else []) + ["--ref"] + refs
            rc, out, secs = run_script(args8)
            st, note = classify(rc, out)
            label = "S8 跨材料复用扫描（对比另一册）" if sib else "S8 跨材料复用扫描（对比历史标书）"
            L.add(label, st, note, secs, out)
        else:
            L.add("S8 跨材料复用扫描", "SKIP",
                  "未给 --ref 且未找到另一册；若参考过历史标书请补跑", 0)

        # ---------- S9 结构合法性（PDF 走页对象层，docx 走 OOXML） ----------
        if is_pdf:
            # PDF 没有 docx 对象层，但仍要给结构结论，不能静默 SKIP（全量审查铁律）
            note9 = (f"PDF 结构：{pdf_meta.get('pages','?')} 页 / "
                     f"{pdf_meta.get('text_pages','?')} 页可提取文字 / "
                     f"未加密={not pdf_meta.get('encrypted')}；"
                     "OOXML 结构与排版规格对 PDF 不适用（非跳过，已给结构结论）")
            L.add("S9 PDF 结构体检（页对象层）", "RUN", note9, 0)
        else:
            rc1, out1, s1 = run_script([str(SKILLS / "docx-safe-edit/scripts/ooxml_structure_check.py"), str(check_bid)])
            rc2, out2, s2 = run_script([str(SKILLS / "docx-toolkit/scripts/docx_audit.py"), str(check_bid)])
            st1, n1 = classify(rc1, out1)
            st2, n2 = classify(rc2, out2)
            st = "FAIL" if "FAIL" in (st1, st2) else "RUN"
            L.add("S9 docx 结构 + 排版体检", st, f"结构：{n1}｜排版：{n2}", s1 + s2, out1 + "\n\n" + out2)

        # ---------- S10 漏项/多写（引擎能力：枚举清单双向差集） ----------
        if a.source:
            args10 = [str(HERE / "crosscheck_enum.py"), a.source, str(check_bid)]
            if a.allow:
                args10 += ["--allow", a.allow]
            rc10, out10, s10 = run_script(args10)
            st, note = classify(rc10, out10)
            L.add("S10 漏项/多写（双向差集）", st, note, s10, out10)
        else:
            L.add("S10 漏项/多写（双向差集）", "SKIP", "未给 --source 且同目录没找到需求书", 0)

        # ---------- S11 点对点应答条目名逐字对照（判例 C-20261103-03） ----------
        # 为什么必须单列一步：判据一直写在 playbook 里，但库里没有实现，每次靠人眼扫；
        # 漏条/改写★条款这两类错误在 30 次「投标应答」修正里占大头。
        if a.rfp:
            mp_json = "/tmp/_mapping_%d.json" % os.getpid()
            rc11, out11, s11 = run_script([str(HERE / "check_response_mapping.py"),
                                           "--tender", a.rfp, "--bid", str(check_bid),
                                           "--json", mp_json, "--strict"])
            st11, note11 = classify(rc11, out11)
            if "未识别到偏离表" in (out11 or ""):
                # ⛔ 2026-11-05 修假绿：旧代码在这里仍写「全部逐字一致（? 条）」。
                # 中间稿把 PDF 表格拍平成段落 → 偏离表识别不到，跟「逐字一致」
                # 是两回事；docx 来稿识别不到则是真问题（可能整章漏做应答）。
                st11 = "SKIP"
                note11 = ("PDF 文字层无表格结构，未识别到偏离表 → 本步在中间稿上不可判，"
                          "偏离表实体须按 PDF 原生页视觉核对" if is_pdf else
                          "未识别到偏离表（可能整章漏做点对点应答），须人工确认")
            elif st11 == "RUN" and rc11 == 0:
                m = re.search(r"逐字一致 \| (\d+)", out11)
                note11 = f"全部逐字一致（{m.group(1) if m else '?'} 条）"
            L.add("S11 点对点应答对照（条目名 vs 偏离表原文）", st11, note11, s11, out11)
        else:
            L.add("S11 点对点应答对照（条目名 vs 偏离表原文）", "SKIP",
                  "未提供招标文件，无法逐字对照", 0)

    # ---------- 汇总 ----------
    # 用户声明的不适用项，说明列改用用户给的理由（见 parse_allow_skip 的注释）。
    # 保留「未执行」的事实（状态仍是 SKIP），只是不再让引擎的原判措辞留在报告里，
    # 否则会与正文「实际都有」直接冲突。
    _waive = parse_allow_skip(a.allow_skip)
    if _waive:
        for i, (step, status, note, secs) in enumerate(L.rows):
            for sid, why in _waive.items():
                if step.startswith(sid + " ") and status == "SKIP":
                    L.rows[i] = (step, status, f"**用户声明本次不适用**：{why}", secs)
                    break

    native_errs = apply_pdf_native(L, a.pdf_native, pdf_meta) if is_pdf else []
    fails = [r for r in L.rows if r[1] == "FAIL"]
    skips = [r for r in L.rows if r[1] == "SKIP"]
    head = [
        f"# 投标审核底稿 · {bid.name}",
        "",
        f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}　总耗时 {time.time()-t_start:.1f}s",
        f"- 投标文件：`{bid}`",
        *([f"- PDF 审标中间稿：`{check_bid}`（仅文字层，图片/对象层结论不采信）",
           f"- PDF 对象层原生核查：`{a.pdf_native or '未提供'}`"] if is_pdf else []),
        f"- 招标文件：`{a.rfp}`" if a.rfp else "- 招标文件：**未提供**（无评分对照/★条款）",
        f"- 客户名：{a.client or '未提供'}",
        "",
        "## 一、执行台账（跑了什么 / 跳了什么，一眼可查）",
        "",
        L.render(),
        "",
    ]
    head += coverage_table(L, a.allow_skip)
    # 覆盖表正下方写死本次模式：检查项恒定，区别只在有没有 S3.6 这个额外标签。
    _rev_note = next((r[2] for r in L.rows if r[0].startswith("S3.6")), "")
    _solo_raw = next((r[2] for r in L.rows if r[0].startswith("S2c")), "")
    _ms = re.search(r"候选\s*(\d+)\s*条", _solo_raw)
    _solo_n = ("候选 %s 条" % _ms.group(1)) if _ms else ("0 命中" if "0 命中" in _solo_raw else "已跑")
    if a.prev:
        head += [f"> 🔁 **复审模式**：检查项与首审完全相同，额外多一个 S3.6 diff 标签（{_rev_note}）。"
                 "Step 3.5 结论须回「五、各步明细 → S3.6」逐条判定候选，"
                 f"并与 S2c 单稿探针（{_solo_n}）交叉核对，判完再写人工待办。", ""]
    else:
        head += [f"> 📄 **首审模式**：检查项与复审完全相同，S2b + S2c 文字冗余探针已全量跑（{_solo_n}）；"
                 f"{N_MANUAL} 项人工专项一律必填，**不因没有上一版而减项**。"
                 "本次只是没有 S3.6 段落增删对比标签。如实为复审，补 `--prev 上一版.docx` 重跑。", ""]
    head += scope_boundary(scope_declaration(facts))
    drift_fatal, drift = coverage_drift()
    if drift_fatal:
        # 覆盖校验本身失效时，底稿必须在最显眼处写死，否则这份底稿会被当成「零缺项」继续用
        head += ["> ⛔ **覆盖校验本身失效**：", "> " + "；".join(drift),
                 ">", "> 本次「零缺项」不可信，**审核判无效**，先修判据文档再重跑。", ""]
    elif drift:
        head += [f"> ⚠️ 覆盖表缺项：`bid-review-checks.md` 里的 {'、'.join(drift)} 未登记进 COVERAGE_ITEMS，"
                 "本次报告**未覆盖**这几项，请先补登记再交付。", ""]
    if fails:
        head += [f"> ❌ **必需步骤失败 {len(fails)} 项**：" + "、".join(r[0] for r in fails) + "——本次审核不算完成。", ""]
    if skips:
        head += ["## 二、未覆盖风险（SKIP 项）", ""]
        head += [f"- **{r[0]}**：{r[2]}" for r in skips]
        head += [""]
    if native_errs:
        head += ["> ❌ PDF 对象层核查缺口：" + "；".join(native_errs), ""]
    # 用户铁律 2026-11-04：「只要我让你审的，都需要全量跑审查，那一次不适用的我会告诉你」
    # 所以跳过只能由用户授权；脚本自己判「不适用」一律不算完成。
    if skips and not a.allow_skip:
        head += ["> ⛔ **全量审查铁律**：本次有 %d 项跳过，且未提供 `--allow-skip`"
                 "（用户未声明本次不适用）→ **本次审核不算完成**。"
                 "请补齐输入重跑，或由用户明确声明不适用项及理由。" % len(skips), ""]
    if a.allow_skip:
        head += [f"> ✅ 用户声明的本次不适用项：{a.allow_skip}", ""]

    if warn_tender:
        head += ["> ⚠️ **疑似传错文件**：这份 docx 正文包含「投标人须知/开标/评标/中标」等招标文件特征，"
                 "更像是**招标文件**而不是投标文件。请确认输入的是我方投标稿。", ""]
    if clauses:
        head += ["## 二之二、招标文件条款抽取（**逐条人工确认**）", "",
                 f"- 评审方式候选：{'、'.join(clauses['methods']) or '未识别（须人工判定）'}",
                 f"- 废标类原文命中：{len(clauses['void'])} 条" + ("（0 条 = 技术层面废标项为 0，除非扫描件未提取）" if not clauses['void'] else ""),
                 ""]
        if clauses["void"]:
            head += ["**① 可能构成废标/无效响应的原文（每条都要确认适用性）**", ""]
            head += [f"{i+1}. {v}" for i, v in enumerate(clauses["void"])]
            head += [""]
        if clauses["clarify"]:
            head += ["**② 版本/澄清提示（确认拿到的是最新版，含补遗）**", ""]
            head += [f"- {c}" for c in clauses["clarify"]]
            head += [""]
        if clauses["evidence"]:
            head += ["**③ 证明材料相关措辞（决定 S7 举证核查的严格度）**", ""]
            head += [f"- {e}" for e in clauses["evidence"]]
            head += [""]

    head += ["## 三、人工必须确认的两件事（工具不能替代）", "",
             "1. **先判评审方式**：综合评分法 → 审得分优化；最低价/谈判/单一来源 → 审满足性 + 形式合规。**判错方向 = 白审**。",
             "2. **P0 必须回招标原文溯源**：招标文件没有「废标/作废/无效/否决/不予接收」条款 → 技术层面废标项 = 0，只能记失分。引擎的 P0 ≠ 本项目废标项。",
             ""]

    if report:
        def brief(rep):
            p0 = rep.get("p0") or []
            danger = [x for x in p0 if x.get("level") == "danger"]
            return (f"- 引擎：P0 级 {len(danger)} 条 / 全部 p0 {len(p0)} 条；"
                    f"评分项 {len(rep.get('criteria') or [])} 个；"
                    f"覆盖 {rep.get('coverage') or rep.get('summary', {})}")
        head += ["## 四、引擎结论（服务端 analyze 输出）", "", brief(report), "",
                 "```json", json.dumps(report, ensure_ascii=False, indent=1)[:6000], "```", ""]

    head += ["## 五、各步明细", ""]
    for step, status, note, secs in L.rows:
        body = L.outputs.get(step)
        if not body:
            continue
        head += [f"### {step}（{status}）", "", "```", body.strip()[:12000], "```", ""]

    out_path.write_text("\n".join(head), encoding="utf-8")

    # 人工专项待办模板（C 档，2026-11-06）：
    # ⛔ 不做「脚本阻塞等人工填 json」——机器等人工＝真卡住，而且这些项本来就是
    #    会话里看图、回招标原文抠的，让脚本等待毫无意义。改为**只吐模板、不阻塞**，
    #    由 render_review_report.py 出报告前校验是否逐条填满（校验强度不降）。
    todo_path = out_path.with_suffix(".manual.md")
    try:
        todo = ["# 人工专项待办（引擎跑不到，必须逐条给结论）", "",
                f"- 投标文件：{bid.name}",
                f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
                "- 用法：逐条在「结论」行填判定，填完交给报告渲染器；未填完不允许出报告。",
                "",
                "| # | 检查项 | 结论（必填） | 证据页码（必填） | 逐张看图（必填 是/否） |",
                "|---|---|---|---|---|"]
        # ⛔ 2026-11-06 用户定案：「首审复审整体执行的检查项应该是一样的，只不过复审
        #    会有复审的标签」。人工专项**恒定必填**，条数见 N_MANUAL，复审只多一个 S3.6 标签。
        #    此前首审把 3.5/3.6/3.7 自动写成「输入缺失」是错的：3.6 承诺口吻根本不
        #    依赖上一版；3.7 的符号配平 S2b/S2c 已覆盖。现在结论列填【待判定】+ 本次
        #    依据（是提示、不是结论），渲染器识别前缀后照样拒绝出报告。
        def _brief(raw: str) -> str:
            m = re.search(r"候选\s*(\d+)\s*条", raw)
            if m:
                return "候选 %s 条" % m.group(1)
            return "0 命中" if "0 命中" in raw else (raw or "未跑")

        _prev_ok = bool(a.prev) and Path(os.path.expanduser(a.prev)).exists()
        _solo_note = _brief(next((r[2] for r in L.rows if r[0].startswith("S2c")), ""))
        _diff_note = _brief(next((r[2] for r in L.rows if r[0].startswith("S3.6")), ""))
        _hint35 = ("复审：S3.6 diff（%s）+ S2c 单稿探针（%s），逐条判定"
                   % (_diff_note, _solo_note)) if _prev_ok else (
                   "首审无上一版：叠字/词重复/残缺/符号失配已由 S2b+S2c 全量扫描（%s）；"
                   "按单稿探针结论逐条判定，并写明「本次无新旧 diff 可比」" % _solo_note)
        _hint = {
            "Step 3.5": _hint35,
            "Step 3.6": "承诺性副词口径与招标用词逐条比对（首审/复审必做，与有无上一版无关）",
            "Step 3.7": ("符号配平已由 S2b/S2c 覆盖；改稿后另核 XML 层计数与落盘状态"
                         if _prev_ok else
                         "符号配平已由 S2b/S2c 覆盖；本次无改稿动作，XML 层计数与落盘核验如实写明可核范围"),
            "Step 3.27": ("逐页看签章页（封面/投标函/偏离表/资格声明）：应盖未盖＝废标风险；"
                          "红像素只能证「没有」不能证「有」，结论须写看图动作"),
            "Step 3.28": ("逐张看业绩合同首页的甲方乙方，与业绩表客户名对照："
                          "集成商/代理商转售合同的相对方≠最终用户（实测 6 例中 3 例）；"
                          "多项目并列各附合同不算错配；评分办法写「由投标人签署」时，"
                          "原厂案例双方共用都不计分，只核本人签署案例是否排进前 N"),
            "S2d": ("按 `<底稿>.readthrough/blocks/` 逐块判读（或 `--judge` 二审 S2b/S2c 候选），"
                    "答案写进 `<该目录>/answers/bNNN.json`，再 `read_through_check.py <投标源文件> "
                    "--ingest --workdir <该目录>` 回填；结论写「已判 K/N 块、候选 M 条、已逐页定性 X 条」，"
                    "没判完不许写「无错字」"),
        }
        for i, (name, _key, kind) in enumerate(
                [x for x in COVERAGE_ITEMS if x[2] == "manual"], 1):
            h = next((v for k, v in _hint.items() if name.startswith(k)), "")
            concl = ("【待判定】" + h.replace("|", "/")).strip() if h else ""
            todo.append(f"| {i} | {name} | {concl} |  |  |")
        todo += ["", "> 0 命中也要写「已核，未发现」；不许留空。",
                 "> 「【待判定】」是模板提示，**不是结论**——必须替换成实际判定，"
                 f"渲染器见到该前缀会拒绝出报告。{N_MANUAL} 项在首审 / 复审下都要填，检查项不减。"]
        todo_path.write_text("\n".join(todo), encoding="utf-8")
    except Exception as e:
        print(f"⚠️ 人工待办模板写入失败（不影响审核）：{e}", file=sys.stderr, flush=True)
        todo_path = None

    # 屏幕摘要（一屏结论）
    print("=" * 66)
    print(f"投标审核 · {bid.name}")
    print("=" * 66)
    for step, status, note, secs in L.rows:
        icon = {"RUN": "✅", "SKIP": "➖", "FAIL": "❌"}[status]
        print(f"{icon} {step:<42}{note[:40]}")
    print("-" * 66)
    print(f"底稿：{out_path}")
    if todo_path:
        print(f"人工待办：{todo_path}")
    if a.prev:
        _rn2 = next((r[2] for r in L.rows if r[0].startswith("S3.6")), "未执行")
        print(f"🔁 改后稿 diff：{_rn2} —— Step 3.5 须回底稿逐条判定后写进人工待办")
    elif todo_path:
        print(f"📄 首审模式：{N_MANUAL} 项人工专项与复审完全相同、一律必填；"
              f"S2c 单稿冗余探针已跑（{_solo_n}）。本次无 S3.6 段落增删标签，"
              "如实为复审，补 --prev 上一版.docx 重跑")
    if clauses:
        print(f"📋 招标条款：废标类原文 {len(clauses['void'])} 条、评审方式 {('/'.join(clauses['methods']) or '未识别')}"
              f"—— 底稿「二之二」逐条确认")
    if warn_tender:
        print("⚠️ 疑似传错文件：正文像招标文件而非投标稿，请确认")
    drift_fatal, drift = coverage_drift()
    if drift_fatal:
        print(f"⛔ 覆盖校验本身失效：{'；'.join(drift)}")
        print("   → 本次「零缺项」不可信，审核判无效（EXIT 2）。先修判据文档/覆盖表再跑。")
        L.done = True
        return 2
    if drift:
        print(f"⚠️ 覆盖表缺项：{'、'.join(drift)} 未登记进 COVERAGE_ITEMS —— 这几项本次未覆盖")
    print(f"📋 覆盖表见底稿「一之二」：人工专项 {sum(1 for _, _, k in COVERAGE_ITEMS if k == 'manual')} 项"
          "不跑=审核不完整，结论须逐条写（0 命中也写）")
    unexcused = [] if a.allow_skip else skips
    if unexcused:
        print(f"⛔ 有 {len(unexcused)} 项跳过且用户未声明不适用 —— 全量审查未完成")
    if native_errs:
        print(f"❌ PDF 对象层核查缺口：{'；'.join(native_errs)}")
    if fails or unexcused or native_errs or drift:
        print(f"❌ 必需步骤失败 {len(fails)} 项 / 未授权跳过 {len(unexcused)} 项 "
              f"/ 对象层缺口 {len(native_errs)} 项 —— 这次审核不算完成")
        L.done = True
        return 1
    ran = len([r for r in L.rows if r[1] == "RUN"])
    total = len([r for r in L.rows if r[1] in ("RUN", "SKIP")])
    print(f"覆盖：{ran}/{total} 步已跑" + ("，缺：" + "、".join(r[0].split()[0] for r in skips) if skips else "（全跑）"))
    L.done = True
    return 0


if __name__ == "__main__":
    sys.exit(main())
