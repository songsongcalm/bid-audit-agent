#!/bin/bash
# =============================================================================
# 标书审核 · 全量审核脚本（bid-audit-full.sh）
#
# 做什么：三阶段全量审核
#   ① 引擎（无模型参与，确定性）：review_bid.py 跑 18 步 —— 文本提取、招标条款抽取、
#      文字硬伤、单稿冗余、分块通读、结构体检、举证要求清单、模板体检、应答口吻、
#      人员五件套矩阵、截图举证、docx 结构/排版体检、漏项多写、点对点应答对照…
#      产出：执行台账 + 34 项检查项覆盖表 + 各步明细 + 11 项人工专项待办
#      未部署/未提供的步骤必须显式声明理由（--allow-skip），否则退出码非 0（审核不算完成）
#   ② 模型判读：逐条填 11 项人工专项（文本层能判的写结论与证据位置；需看图/看原件的
#      如实写「本次为文本层判定，视觉/原件复核待人工补」，「逐张看图」填「否」），
#      再跑 OctoBus RunFullReview（投标文件 + 招标文件一起传）与 VerifyEvidence 回原文校验，
#      按 16 节模板写 审核结论.md
#   ③ 注入 + 渲染：ops/inject_review_sections.py 把台账/覆盖表/人工专项表按底稿原样注入结论，
#      再由 render_review_report.py 过四道闸门出 HTML；闸门不过就不出报告
# 产物：审核报告.html（自包含单文件）+ 审核结论.md + 审核底稿.md（可回查每一步）
#
# 用法：
#   bash bid-audit-full.sh                                 # 源文件=桌面，报告输出到桌面
#   bash bid-audit-full.sh --src ~/Downloads/某项目         # 指定源目录
#   bash bid-audit-full.sh --out ~/Desktop/审核结果         # 指定输出目录
#   bash bid-audit-full.sh --scope "本次仅技术部分"          # 写清审查边界
#   bash bid-audit-full.sh --client 国家开发银行             # 本项目客户名（豁免该客户名命中）
#   bash bid-audit-full.sh --base-date 2026-12-10            # 投标截止日（年龄/有效期重算）
#   bash bid-audit-full.sh --keep                           # 不自动删除服务器上的源文件
#   BID_AUDIT_HOST=user@1.2.3.4 bash bid-audit-full.sh       # 换服务器
#   BID_AUDIT_SSH_KEY=~/.ssh/id_ed25519 bash bid-audit-full.sh   # 用密钥登录
#   BID_AUDIT_STAGE2_TIMEOUT=10800 bash bid-audit-full.sh    # 阶段二模型判读上限（秒），默认 7200（2 小时）
#
# 文件识别：桌面上的 bid.xxx（投标文件）与 tender.xxx（招标文件）；不改名则按关键词自动识别。
# 依赖：bash + python3 + ssh/scp；.doc/.rtf 转换用 macOS textutil 或 Linux LibreOffice；
#       .pdf 文字层提取用 pdftotext 或 python3 pymupdf
# =============================================================================

set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/bid-audit-common.sh"

common_parse "$@"
common_init
MODE=full

echo "=============================================="
echo " 标书审核 · 全量审核（引擎 18 步 + 模型判读 + HTML 报告）"
echo " 源文件目录：$SRC"
echo " 报告输出到：$OUT"
echo " 审服务器：$HOST"
echo "=============================================="

common_pick_files
common_prepare
common_upload full

TS=$(date +%Y%m%d_%H%M%S)
STAGE2_TIMEOUT="${BID_AUDIT_STAGE2_TIMEOUT:-7200}"
case "$STAGE2_TIMEOUT" in ''|*[!0-9]*) echo "❌ BID_AUDIT_STAGE2_TIMEOUT 需为整数秒（默认 7200）"; exit 1 ;; esac
INJ=""
if [ -f "$HERE/inject_review_sections.py" ]; then
  scp $SSH_OPTS -q "$HERE/inject_review_sections.py" "$HOST:/tmp/inject_review_sections.py" >/dev/null 2>&1 && INJ=/tmp/inject_review_sections.py
fi

# S0/S2 已部署（沙箱自带 node + skills/bidding-tendering/engine）；这里只声明「本次未提供的输入」
SKIP_TEXT="S6 未提供本次人员名单，结构层缺件由 S6.5 覆盖；S8 未提供历史标书；S12 本次未识别到业绩/资格门槛条款或未提供合同扫描件，文字层无法核对甲乙方，列为待人工核"

# ---------- 第 1 阶段：引擎 ----------
echo ""
echo "▶ 第 1 阶段 · 引擎全链路（review_bid.py，18 步台账 + 覆盖表 + 11 项人工专项）..."
printf '%s' "$SKIP_TEXT" > "$TMP/allow_skip.txt"
cat > "$TMP/stage1_inner.sh" <<INNER
#!/bin/bash
set -u
cd /workspace
python3 /opt/skill/bidding-tendering/scripts/review_bid.py /workspace/$BID_ENGINE_NAME \
  --rfp /workspace/tender_ref.txt --source /workspace/tender_ref.txt \
  --out /workspace/审核底稿.md \
  --allow-skip "\$(cat /workspace/bid_audit_allow_skip.txt)"
rc=\$?
echo ENGINE_EXIT=\$rc
exit \$rc
INNER
# 脚本文件直接走共享 workspace，避免 --command 多层引号把 --allow-skip 参数拆散
scp $SSH_OPTS -q "$TMP/allow_skip.txt" "$HOST:$WS/bid_audit_allow_skip.txt" || { echo "❌ 上传豁免声明失败"; exit 1; }
scp $SSH_OPTS -q "$TMP/stage1_inner.sh" "$HOST:$WS/bid_audit_stage1_inner.sh" || { echo "❌ 上传引擎脚本失败"; exit 1; }
cat > "$TMP/stage1.sh" <<REMOTE
set -u
WS=$WS
OUTDIR=$OUTDIR
WORK="\$OUTDIR/full_review"
mkdir -p "\$WORK"
rm --force "\$WORK/审核底稿.md" "\$WORK/审核底稿.manual.md" "\$WS/审核底稿.md" "\$WS/审核底稿.manual.md" 2>/dev/null || true
echo "   引擎启动中（约 30–90 秒，每 30 秒报一次进度）..."
docker exec agent-compose-daemon agent-compose --host http://127.0.0.1:7410 \\
  --file /data/bid-audit-agent/agent-compose.yml \\
  run bid_auditor --command "bash /workspace/bid_audit_stage1_inner.sh" > /tmp/bid_audit_stage1.log 2>&1 < /dev/null &
DPID=\$!
i=0
while kill -0 \$DPID 2>/dev/null; do
  sleep 5
  i=\$((i+1))
  if [ \$((i % 6)) -eq 0 ]; then
    LAST=\$(tail -1 /tmp/bid_audit_stage1.log 2>/dev/null | cut -c1-110)
    echo "   ⏳ 引擎运行中… 已等待 \$((i*5))s \${LAST:+｜\$LAST}"
  fi
done
wait \$DPID || true
tail -30 /tmp/bid_audit_stage1.log
grep -q "ENGINE_EXIT=0" /tmp/bid_audit_stage1.log || { echo "❌ 引擎阶段退出码非 0（见上方日志）"; exit 1; }
for f in 审核底稿.md 审核底稿.manual.md; do
  [ -f "\$WS/\$f" ] && cp "\$WS/\$f" "\$WORK/\$f"
done
if [ ! -s "\$WORK/审核底稿.md" ] || [ ! -s "\$WORK/审核底稿.manual.md" ]; then
  SB=\$(ls -1t /opt/agent-compose-data/sandboxes | head -1)
  for f in 审核底稿.md 审核底稿.manual.md; do
    [ -s "\$WORK/\$f" ] || cp "/opt/agent-compose-data/sandboxes/\$SB/workspace/\$f" "\$WORK/\$f" 2>/dev/null || true
  done
fi
[ -s "\$WORK/审核底稿.md" ] || { echo "❌ 未产出 审核底稿.md"; exit 1; }
[ -s "\$WORK/审核底稿.manual.md" ] || { echo "❌ 未产出 审核底稿.manual.md"; exit 1; }
# 阶段二会在新沙箱里读 /workspace，底稿必须放回项目 workspace 才能随沙箱初始化带入
cp "\$WORK/审核底稿.md" "\$WS/审核底稿.md"
cp "\$WORK/审核底稿.manual.md" "\$WS/审核底稿.manual.md"
ls -lh "\$WORK" | head -6
REMOTE
scp $SSH_OPTS -q "$TMP/stage1.sh" "$HOST:/tmp/bid_audit_stage1.sh" || { echo "❌ 上传脚本失败"; exit 1; }
ssh $SSH_OPTS "$HOST" 'bash /tmp/bid_audit_stage1.sh' || { echo "❌ 引擎阶段失败"; exit 1; }

# ---------- 第 2 阶段：模型判读 + 结论 ----------
echo ""
echo "▶ 第 2 阶段 · 模型判读（填 11 项人工专项、OctoBus 交叉验证、写 16 节结论）..."
cat > "$TMP/prompt.tpl" <<'PROMPT'
执行标书审核第 2 阶段：结论判读与撰写。

【输入】
- /workspace/审核底稿.md：引擎全量底稿（执行台账 + 检查项覆盖表 + 各步明细 + 招标条款抽取）
- /workspace/审核底稿.manual.md：11 项人工专项待办模板
- /workspace/bid_review.txt：投标文件纯文本
- /workspace/tender_ref.txt：招标文件文本
【范围】__SCOPE__
【本项目客户名】__CLIENT__
【投标截止日】__BASE_DATE__

【步骤，必须按序做】
1. 不要 cat 全文（底稿可能很大），用 grep/sed 按需取用，例如：
   sed -n '/一、执行台账/,/一之二/p' /workspace/审核底稿.md
   sed -n '/一之二、检查项覆盖表/,/一之三/p' /workspace/审核底稿.md
   sed -n '/二之二、招标文件条款抽取/,/三、人工必须确认/p' /workspace/审核底稿.md
   grep -n 'FatalRisk\|ClientName\|Competitor\|正偏离\|错别字' /workspace/审核底稿.md | head -40
2. 逐条填写 /workspace/审核底稿.manual.md 的 11 行人工专项（表格里「结论（必填）」「证据页码（必填）」「逐张看图（必填 是/否）」三列都要填）：
   · 文本层能判的按底稿结论写，并给出可回查的位置（如 底稿 S5 / 投标文件第 N 段）；
   · 需看图、看证书原件、看签章页的项，本环境是纯文本模型无法看图，「逐张看图」填「否」，
     结论写明「本次为文本层判定，视觉/原件复核待人工补」——不许写「已看图」；
   · 「输入缺失」「【待判定】」一律替换成实际判定（渲染器见到这两个前缀会拒绝出报告）。
3. 跑确定性能力并与底稿交叉验证（招标文件必须一起传，否则无出处检查会被跳过）：
   python3 /workspace/octobus_call.py RunFullReview --text-file /workspace/bid_review.txt --tender-file /workspace/tender_ref.txt
   对每条 BLOCK/WARN 用 VerifyEvidence 回原文校验，claim 必须用原文逐字片段：
   python3 /workspace/octobus_call.py VerifyEvidence --claim "<原文片段>" --source "<原文片段>"
4. 写 /workspace/审核结论.md（按 /opt/skill/bidding-tendering/assets/review-conclusion-template.md 的结构）：
   · 「# 元信息」：客户 / 项目 / 受审文件 / 依据文件 / 审核日期 / 审查对象 / 一句话结论（先说会不会废标）；
   · 「# 整改清单」：表格，列头 | 键 | 定级 | 事项 | 位置 | 处理 |，定级 P0/P1/提示/合规；
     条数尽量控制在 20 条以内（同类合并成一条；渲染器用圈码 ①-⑳ 编号，超过 20 条需延伸编号、硬上限 50 条——超了会拒出报告）；
     「键」只用英文/数字/下划线且不重复（正文交叉引用写「见清单[键]」）；
     P0 的「位置」必须能回原文定位，且至少含一个定位锚：第 N 行 / 第 N 章(节) / N.N / P4 /
     条款号 / 附件(附表)名 / 偏离表 / 表 N / 图 N；写法示例：投标文件 第 42-43 行（采购需求偏离表落款）、
     投标文件 第 3 章 3.2 节；不许写「全文」「详见底稿」这类泛化词（2026-12-16 实测被 P0 溯源闸拦下）；
   · 「# 章节」至少含：审核结论、执行台账（写一句占位即可，表格由脚本按底稿自动注入）、
     检查项覆盖表（同上）、人工专项判定（把 manual 表格贴进来）、P0 废标级风险专章、
     评分标准打分预测、审查范围与边界、人员核对专项、技术应答与偏离表、点对点应答与举证对照、
     文字硬伤核查、图片审核专项、遗留内容专项、已核销的假阳性、交付建议（整改建议）。
   · ⛔ 缺节＝白跑（渲染器 exit 2 拒出报告，2026-12-16 实测踩过：只写了 6 节被拦）：
     审核结论 / 执行台账 / 检查项覆盖表 / 人工专项判定 / 交付建议 是硬闸，缺一即拒；
     底稿「一之三」有内容时必须写「审查范围与边界」；底稿有图片或 OCR 数据时必须写
     「图片审核专项」。上面列的 16 节请逐节写出标题再填内容——无数据的节写
     「本次未提供-不在审查范围」或「不适用」，但标题不许省。写完先自检：
     grep '^## ' /workspace/审核结论.md 对照 /opt/skill/bidding-tendering/assets/review-conclusion-template.md
     的 16 节清单，缺节补齐、确认齐全后才能结束。
   · 数字、命中数、位置一律抄自底稿与工具输出，不得凭印象写；未提供的部分按范围声明写
     「本次未提供-不在审查范围」，不得臆造缺失结论。
5. 不要自己渲染 HTML（渲染与闸门由主机脚本统一执行，保证结论与底稿对账一致）。
6. 回复 3–6 行摘要：会不会废标、P0/P1 各几条、产物路径、需人工补做的事项。
PROMPT
python3 - "$TMP/prompt.tpl" "$TMP/prompt.txt" "$SCOPE" "$CLIENT_NAME" "$BASE_DATE" "$BID_ENGINE_NAME" <<'PYEOF'
import sys
tpl, out, scope, client, base, bidfile = sys.argv[1:7]
t = open(tpl, encoding="utf-8").read()
t = t.replace("__SCOPE__", scope or "（未声明）")
t = t.replace("__CLIENT__", client or "（未提供；如招标文件首段可识别客户名，据实填写）")
t = t.replace("__BASE_DATE__", base or "（未提供；如底稿或招标文件中可识别，据实填写）")
t = t.replace("__BID_FILE__", bidfile)
open(out, "w", encoding="utf-8").write(t)
PYEOF
cat > "$TMP/stage2.sh" <<'REMOTE'
set -u
OUTDIR=/opt/bid-audit/output
WORK="$OUTDIR/full_review"
PROJ=/opt/agent-compose-data/bid-audit-agent/workspace
STATE=/tmp/bid_audit_stage2.state
LOG=/tmp/bid_audit_stage2.out
AC="docker exec agent-compose-daemon agent-compose --host http://127.0.0.1:7410 --file /data/bid-audit-agent/agent-compose.yml"
echo $$ > /tmp/bid_audit_stage2.pid
: > "$LOG"
START=$(date +%s)
RUN_FULL=""
write_state() { printf 'STATUS=%s\nSTART=%s\nRUN=%s\n' "$1" "$START" "$RUN_FULL" > "$STATE"; }
write_state starting
echo "   模型判读在服务器后台运行（本机只做短连接轮询；SSH 瞬断不会中断任务）..." >> "$LOG"
MISSING=""
for f in 审核底稿.md 审核底稿.manual.md bid_review.txt tender_ref.txt; do
  [ -s "$PROJ/$f" ] || MISSING="$MISSING $f"
done
if [ -n "$MISSING" ]; then
  echo "❌ 阶段二缺少输入：${MISSING}（请重跑阶段一）" >> "$LOG"
  write_state missing_input
  exit 1
fi
# 阶段二只需要文本与底稿：原始 docx（真实标书可达 100MB+）不再带进沙箱——
# 沙箱初始化更快，也避免模型/工具误读二进制大文件把内存撑爆（2026-12-16 实测 115MB 标书触发 2.5G RSS + 3.9G swap）
rm -f "$PROJ"/bid_original.* "$PROJ"/tender_original.* 2>/dev/null || true
TIMEOUT=${BID_AUDIT_STAGE2_TIMEOUT:-7200}
$AC run bid_auditor -d --prompt "$(cat /tmp/bid_audit_prompt.txt)" > /tmp/bid_audit_run.log 2>&1 < /dev/null
RUN_FULL=$(sed -n 's/^Run: //p' /tmp/bid_audit_run.log 2>/dev/null | head -1)
if [ -z "$RUN_FULL" ]; then
  sed 's/^/   /' /tmp/bid_audit_run.log 2>/dev/null >> "$LOG"
  echo "❌ 启动模型判读失败（未拿到 Run ID）；服务器可查 inspect run / logs" >> "$LOG"
  write_state launch_failed
  exit 1
fi
write_state running
echo "   Run ID: ${RUN_FULL}（通常 5–15 分钟，大文件更久；上限 ${TIMEOUT}s）" >> "$LOG"
collect() {
  sleep 5
  FOUND=$(find /opt/agent-compose-data/sandboxes -name 审核结论.md -newermt "@$START" 2>/dev/null | head -1)
  [ -n "$FOUND" ] || return 1
  cp "$FOUND" "$WORK/审核结论.md" || return 1
  [ -f "$(dirname "$FOUND")/审核底稿.manual.md" ] && cp "$(dirname "$FOUND")/审核底稿.manual.md" "$WORK/审核底稿.manual.md"
  echo "   ✔ 结论已产出：$WORK/审核结论.md" >> "$LOG"
  return 0
}
i=0
while :; do
  sleep 15
  i=$((i+1))
  ELAPSED=$(( $(date +%s) - START ))
  if [ $((i % 2)) -eq 0 ]; then
    echo "   ⏳ 模型判读中… 已等待 ${ELAPSED}s（上限 ${TIMEOUT}s）" >> "$LOG"
  fi
  if collect; then write_state ok; exit 0; fi
  # 内存守卫：3.5G 小内存机 + 4G swap。真正危险的是「可用内存和 swap 余量都见底」把整机拖死
  # （04:00 实测事故：swap 3.9/4G 用尽 + 可用内存 70MB，整机换页抖动、SSH 近乎无响应）；
  # 只看 MemAvailable 会把 swap 还有大量余量的正常波动误杀（2026-12-16 10:29 实测：
  # 可用内存 93MB 但 swap 余量 3.64GB 仍被终止）。因此：可用内存 < 350MB 且（无 swap 或
  # swap 余量 < 1GB）才杀沙箱；可用内存偏低但 swap 尚有余量时只打告警、继续观察。
  read -r MA SWF SWT < <(awk '/^MemAvailable:/{a=$2} /^SwapFree:/{f=$2} /^SwapTotal:/{t=$2} END{print a+0, f+0, t+0}' /proc/meminfo 2>/dev/null)
  MA=${MA:-999999}; SWF=${SWF:-0}; SWT=${SWT:-0}
  if [ "$MA" -lt 350000 ]; then
    if [ "$SWT" -eq 0 ] || [ "$SWF" -lt 1000000 ]; then
      SID=$($AC inspect run "$RUN_FULL" 2>/dev/null | sed -n 's/^[[:space:]]*"sandbox_id": "\([a-f0-9]*\)".*/\1/p' | head -1)
      [ -n "$SID" ] && docker rm -f "agent-compose-${SID:0:12}" >/dev/null 2>&1
      echo "⚠️ 内存守卫触发：服务器可用内存 ${MA}kB 且 swap 余量 ${SWF}kB（均已见底），已终止本轮沙箱保护主机（多为标书过大或模型上游卡住）" >> "$LOG"
      write_state memory_guard
      exit 1
    fi
    if [ $((i % 4)) -eq 0 ]; then
      echo "   ⚠️ 可用内存 ${MA}kB 偏低，但 swap 余量 ${SWF}kB，暂不终止（继续观察）" >> "$LOG"
    fi
  fi
  if [ $((i % 4)) -eq 0 ]; then
    ST=$($AC inspect run "$RUN_FULL" 2>/dev/null | sed -n 's/^[[:space:]]*"status": "\([a-z_]*\)".*/\1/p' | head -1)
    case "$ST" in
      failed|error|stopped|cancelled|canceled|succeeded)
        if collect; then write_state ok; exit 0; fi
        if [ "$ST" = "succeeded" ]; then
          echo "❌ 模型判读任务 succeeded 但未产出 审核结论.md（模型可能没有写文件）；服务器可查 logs --run $RUN_FULL" >> "$LOG"
          write_state succeeded_no_file
        else
          echo "❌ 模型判读任务已结束（STATUS=${ST}），未产出审核结论.md；服务器可查 logs --run ${RUN_FULL}" >> "$LOG"
          write_state failed
        fi
        exit 1 ;;
    esac
  fi
  if [ "$ELAPSED" -ge "$TIMEOUT" ]; then
    echo "❌ ${TIMEOUT}s 内没有产出审核结论.md（可用 BID_AUDIT_STAGE2_TIMEOUT=秒数 调大上限；服务器可查 logs --run ${RUN_FULL}）" >> "$LOG"
    write_state timeout
    exit 1
  fi
done
REMOTE
cat > "$TMP/stage2_launch.sh" <<'REMOTE'
set -u
PIDF=/tmp/bid_audit_stage2.pid
[ -f "$PIDF" ] && kill "$(cat "$PIDF")" 2>/dev/null || true
sleep 0.3
rm -f /tmp/bid_audit_stage2.state /tmp/bid_audit_stage2.out
setsid nohup bash /tmp/bid_audit_stage2.sh >/dev/null 2>&1 < /dev/null &
sleep 2
cat /tmp/bid_audit_stage2.state 2>/dev/null
REMOTE
scp $SSH_OPTS -q "$TMP/prompt.txt" "$HOST:/tmp/bid_audit_prompt.txt" || { echo "❌ 上传 prompt 失败"; exit 1; }
scp $SSH_OPTS -q "$TMP/stage2.sh" "$HOST:/tmp/bid_audit_stage2.sh" || { echo "❌ 上传脚本失败"; exit 1; }
scp $SSH_OPTS -q "$TMP/stage2_launch.sh" "$HOST:/tmp/bid_audit_stage2_launch.sh" || { echo "❌ 上传脚本失败"; exit 1; }
ssh $SSH_OPTS "$HOST" "BID_AUDIT_STAGE2_TIMEOUT=$STAGE2_TIMEOUT bash /tmp/bid_audit_stage2_launch.sh" >/dev/null 2>&1 || true
echo "   等待期间每 15 秒查询一次；SSH 瞬断会自动重试/重连，不会把运行中的任务判失败"
LAST=0
EMPTY=0
while :; do
  sleep 15
  if ! ssh $SSH_OPTS -O check "$HOST" >/dev/null 2>&1; then
    rm -f "$TMP/ssh.sock"
    echo "   ⚠️ SSH 主连接已断开，正在重连（如提示口令请再输入一次；服务器上的判读任务不受影响）..."
    common_ssh_open || { echo "   ⚠️ 重连失败，稍后自动重试…"; continue; }
  fi
  POLL=$(ssh $SSH_OPTS "$HOST" "printf 'ST=%s\n' \"\$(sed -n 's/^STATUS=//p' /tmp/bid_audit_stage2.state 2>/dev/null)\"; tail -n +$((LAST+1)) /tmp/bid_audit_stage2.out 2>/dev/null" 2>/dev/null) || POLL=""
  if [ -z "$POLL" ]; then
    echo "   ⚠️ SSH 查询失败，任务仍在服务器运行，稍后自动重试…"
    continue
  fi
  ST=$(printf '%s\n' "$POLL" | sed -n '1s/^ST=//p')
  NEW=$(printf '%s\n' "$POLL" | tail -n +2)
  if [ -n "$NEW" ]; then
    printf '%s\n' "$NEW"
    LAST=$((LAST + $(printf '%s\n' "$NEW" | wc -l | tr -d ' ')))
  fi
  case "$ST" in
    ok) break ;;
    memory_guard)
      echo "❌ 阶段二因服务器内存与 swap 余量同时告急被保护性终止（STATUS=memory_guard）：判读进程占用过高，已杀掉沙箱保住主机"
      echo "   多为标书过大或模型上游卡住；可换小一点的标书重试，或换更大内存的服务器（BID_AUDIT_HOST=…）"
      exit 1 ;;
    ''|starting)
      EMPTY=$((EMPTY+1))
      if [ "$EMPTY" -ge 4 ]; then
        echo "❌ 阶段二后台任务没有启动成功（服务器可查 /tmp/bid_audit_stage2.out）"
        exit 1
      fi ;;
    launching|running) ;;
    *)
      echo "❌ 阶段二失败（STATUS=${ST}，详见上方日志；服务器保留现场与产物，可查 inspect run / logs）"
      exit 1 ;;
  esac
done

# ---------- 第 3 阶段：注入 + 渲染 ----------
echo ""
echo "▶ 第 3 阶段 · 注入机械表格 + 渲染 HTML 报告（闸门不过就不出报告）..."
cat > "$TMP/stage3.sh" <<REMOTE
set -u
OUTDIR=$OUTDIR
WORK="\$OUTDIR/full_review"
SKILL=/opt/agent-compose-data/bid-audit-agent/skills/bidding-tendering
INJ=${INJ:-/tmp/inject_review_sections.py}
python3 "\$INJ" "\$WORK/审核结论.md" --draft "\$WORK/审核底稿.md" --manual "\$WORK/审核底稿.manual.md" || exit 1
python3 "\$SKILL/scripts/render_review_report.py" "\$WORK/审核结论.md" \
  --draft "\$WORK/审核底稿.md" --manual "\$WORK/审核底稿.manual.md" \
  -o "\$WORK/审核报告.html"
echo "RENDER_EXIT=\$?"
ls -lh "\$WORK"
REMOTE
common_ssh_ready || echo "   ⚠️ SSH 连接不可用，将继续尝试（如失败请看下方报错）..."
scp $SSH_OPTS -q "$TMP/stage3.sh" "$HOST:/tmp/bid_audit_stage3.sh" || { echo "❌ 上传脚本失败"; exit 1; }
ssh $SSH_OPTS "$HOST" 'bash /tmp/bid_audit_stage3.sh'
rc=$?
[ $rc -ne 0 ] && echo "⚠️ 渲染闸门未通过（结论 md 仍会下载，闸门报错见上）"

# ---------- 下载 + 清理 ----------
echo ""
echo "▶ 下载报告到本机 ..."
common_ssh_ready || true
DL_OK=1
for f in 审核报告.html 审核结论.md 审核底稿.md; do
  dst="$OUT/${f%.*}-$TS.${f##*.}"
  rm -f "$dst"
  if scp $SSH_OPTS -q "$HOST:$OUTDIR/full_review/$f" "$dst" 2>"$TMP/scp_err.txt" && [ -s "$dst" ]; then
    echo "   ✔ $dst ($(du -h "$dst" | cut -f1))"
  else
    # 长时间运行后复用连接可能失效：重建主连接再试一次
    common_ssh_ready || true
    rm -f "$dst"
    if scp $SSH_OPTS -q "$HOST:$OUTDIR/full_review/$f" "$dst" 2>"$TMP/scp_err.txt" && [ -s "$dst" ]; then
      echo "   ✔ $dst ($(du -h "$dst" | cut -f1))"
    else
      DL_OK=0
      if [ "$f" = "审核报告.html" ]; then
        echo "   ⚠️ 未下载到 ${f}（多为渲染闸门未通过，报错见上方；服务器保留 /opt/bid-audit/output/full_review/）"
      else
        echo "   ⚠️ 未下载到 ${f}"
      fi
      [ -s "$TMP/scp_err.txt" ] && echo "      scp 报错：$(head -1 "$TMP/scp_err.txt")"
    fi
  fi
done
if [ "$DL_OK" -eq 1 ]; then
  common_cleanup
  echo ""
  echo "=============================================="
  echo "✔ 全量审核完成"
  echo "   报告：$OUT/审核报告-$TS.html"
  echo "   结论：$OUT/审核结论-$TS.md"
  echo "   底稿：$OUT/审核底稿-$TS.md"
  echo "   提示：真实标书源文件已从服务器删除（每天 00:00 也会自动清理已审源文件）"
  echo "=============================================="
else
  echo "   ⚠️ 有产物未下载成功：已保留服务器上的源文件与 full_review 产物（未自动清理），排查后可重跑或手动 scp 下载"
  exit 1
fi
