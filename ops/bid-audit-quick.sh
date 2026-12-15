#!/bin/bash
# =============================================================================
# 标书审核 · 快审脚本（bid-audit-quick.sh）
#
# 做什么：只跑 OctoBus 8 类确定性检查（客户名/竞品名/废标风险与截止时间/错别字/
#         正偏离/无出处表述/冗余/应答口吻），30–60 秒出 Markdown 报告并下载到本机。
# 适合：刚改完稿想快速摸底，或只想看机器能判的那几类硬伤。
# 不适合：正式交付前的完整审查——那用 bid-audit-full.sh（全量审核，5–30 分钟起，大文件更久）。
#         ⚠️ 全量审核的第 2 阶段里已经跑了同一套 8 类检查并与引擎台账交叉校验，
#            所以同一份稿子一般只跑全量即可，不必两个都跑。
#
# 用法：
#   bash bid-audit-quick.sh                              # 源文件=桌面，报告输出到桌面
#   bash bid-audit-quick.sh --src ~/Downloads/某项目      # 指定源目录
#   bash bid-audit-quick.sh --out ~/Desktop/审核结果      # 指定输出目录
#   BID_AUDIT_HOST=user@1.2.3.4 bash bid-audit-quick.sh   # 换服务器
#   BID_AUDIT_SSH_KEY=~/.ssh/id_ed25519 bash bid-audit-quick.sh   # 用密钥登录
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
MODE=quick

echo "=============================================="
echo " 标书审核 · 快审（OctoBus 8 类确定性检查）"
echo " 源文件目录：$SRC"
echo " 报告输出到：$OUT"
echo " 审服务器：$HOST"
echo "=============================================="

common_pick_files
common_prepare
common_upload quick

TS=$(date +%Y%m%d_%H%M%S)

echo ""
echo "▶ 触发快审（约 30–60 秒）..."
cat > "$TMP/quick.sh" <<'REMOTE'
set -u
OUTDIR=/opt/bid-audit/output
START=$(date +%s)
docker exec agent-compose-daemon agent-compose --host http://127.0.0.1:7410 \
  --file /data/bid-audit-agent/agent-compose.yml \
  run bid_auditor -d --prompt "执行标书审核：投标文件 /workspace/bid_review.txt，招标文件 /workspace/tender_ref.txt。不要整篇读入对话，直接运行 bash 命令 python3 /workspace/octobus_call.py RunFullReview --text-file /workspace/bid_review.txt --tender-file /workspace/tender_ref.txt；对不确定的 findings 用 grep -n 回原文复核，然后把 Markdown 审核报告写入 /workspace/quick_report.md，并在回复中给出 3 行摘要。" > /tmp/bid_audit_run.log 2>&1 < /dev/null
FOUND=""
for i in $(seq 1 30); do
  sleep 10
  FOUND=$(find /opt/agent-compose-data/sandboxes -name quick_report.md -newermt "@$START" 2>/dev/null | head -1)
  [ -n "$FOUND" ] && { sleep 3; break; }
done
[ -z "$FOUND" ] && { echo "❌ 5 分钟内没有生成快审报告"; exit 1; }
cp "$FOUND" "$OUTDIR/quick_report_latest.md"
echo "   ✔ 快审报告：$OUTDIR/quick_report_latest.md"
REMOTE
scp $SSH_OPTS -q "$TMP/quick.sh" "$HOST:/tmp/bid_audit_quick.sh" || { echo "❌ 上传脚本失败"; exit 1; }
ssh $SSH_OPTS "$HOST" 'bash /tmp/bid_audit_quick.sh' || { echo "❌ 快审失败"; exit 1; }

scp $SSH_OPTS -q "$HOST:$OUTDIR/quick_report_latest.md" "$OUT/快速报告-$TS.md" || { echo "❌ 下载失败"; exit 1; }
common_cleanup

echo ""
echo "=============================================="
echo "✔ 快审完成：$OUT/快速报告-$TS.md"
echo "   提示：正式交付前请用全量审核（bash ops/bid-audit-full.sh），"
echo "         它已包含这 8 类检查，并额外覆盖人员证书/截图举证/偏离表/漏项多写等全量项。"
echo "=============================================="
