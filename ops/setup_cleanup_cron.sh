#!/usr/bin/env bash
# 在服务器上安装「审核后自动清理源文件、保留报告」定时任务（幂等）。
# 用法：sudo bash ops/setup_cleanup_cron.sh
set -euo pipefail
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$BASE_DIR/ops/cleanup_sources.py"
INSTALL_DIR="/opt/bid-audit"
TARGET="$INSTALL_DIR/cleanup_sources.py"
LOG="$INSTALL_DIR/cleanup.log"

install -d -m 755 "$INSTALL_DIR"
install -m 755 "$SRC" "$TARGET"
touch "$LOG"
chmod 644 "$LOG"

TMP="$(mktemp)"
# 保留其它已有 cron 项，去掉旧的同类项，避免重复
(crontab -l 2>/dev/null || true) | grep -v 'bid-audit-cleanup' > "$TMP" || true
cat >> "$TMP" <<CRON
# bid-audit-cleanup: 每天 00:00 清理已审核源文件（保留报告；审核中的新上传文件不动）
0 0 * * * /usr/bin/python3 /opt/bid-audit/cleanup_sources.py --apply --only-reviewed >> /opt/bid-audit/cleanup.log 2>&1 # bid-audit-cleanup
CRON
crontab "$TMP"
rm -f "$TMP"
echo "[ok] installed $TARGET and root crontab:"
crontab -l | grep 'bid-audit-cleanup'
