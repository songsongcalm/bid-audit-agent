#!/bin/bash
# OctoBus 三层链路一键配置（在服务器宿主机执行）
# OctoBus 三层链路：service → instance → capset → 显式选择暴露方法 → 访问令牌
# 依赖：octobus 容器已用官方镜像启动（127.0.0.1:9000，挂载 /opt/octobus-data:/var/lib/octobus）
set -euo pipefail

ADMIN_TOKEN="${OCTOBUS_ADMIN_TOKEN:?请设置 OCTOBUS_ADMIN_TOKEN（OctoBus admin token）}"
OCTOBUS_ADDR="${OCTOBUS_ADDR:-http://127.0.0.1:9000}"
SERVICE_PKG="${1:-./octobus-service/bid-audit}"

run_octobus() {
  docker exec \
    -e OCTOBUS_ADMIN_TOKEN="$ADMIN_TOKEN" \
    -e OCTOBUS_ADDR="$OCTOBUS_ADDR" \
    octobus octobus "$@"
}

echo "[1/6] daemon status"
run_octobus status

echo "[2/6] 拷贝能力服务包进容器 + 导入（官方 SDK 格式）"
docker cp "$SERVICE_PKG" octobus:/tmp/bid-audit-import >/dev/null
run_octobus service import bid-audit /tmp/bid-audit-import --source-mode upload

echo "[3/6] 修复 runtime 入口可执行权限"
docker exec octobus chmod +x /var/lib/octobus/artifacts/services/bid-audit/runtime/bin/bid-audit.js || true

echo "[4/6] 创建实例（常驻）"
run_octobus instance create bid-audit-1 --service bid-audit

echo "[5/6] 创建能力集 + 显式选择暴露方法（不用全量放开）"
run_octobus capset create bid-audit-agent --name BidAuditAgent
run_octobus capset add-instance bid-audit-agent bid-audit-1 --no-all-methods
for m in CheckClientName CheckCompetitor CheckFatalRisk VerifyEvidence \
         CheckTypos CheckPositiveDeviation CheckUnsourcedTerms CheckRedundancy \
         CheckResponseTone RunFullReview; do
  run_octobus capset select-method bid-audit-agent bid-audit-1 "bidaudit.v1.BidAuditService/$m"
done

echo "[6/6] 自查（本地复跑）"
run_octobus capset list
run_octobus instance get bid-audit-1
echo "✅ OctoBus 三层链路配置完成"
