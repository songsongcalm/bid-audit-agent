#!/usr/bin/env python3
"""经 OctoBus 网关调用标书审核能力的辅助脚本（使用 CAP_TOKEN / CAP_GRPC_TARGET）

支持全部 10 个能力：
  CheckClientName / CheckCompetitor / CheckFatalRisk / VerifyEvidence
  CheckTypos / CheckPositiveDeviation / CheckUnsourcedTerms / CheckRedundancy / CheckResponseTone / RunFullReview
"""
import argparse, base64, json, os, subprocess

p = argparse.ArgumentParser()
p.add_argument("method", help="BidAuditService 方法名")
p.add_argument("--text-file", help="整篇文本文件（.txt/.md）")
p.add_argument("--docx", help="直接传 .docx（服务端提取文本；适合新标书）")
p.add_argument("--tender-file", help="招标/需求书原文文件（CheckUnsourcedTerms / RunFullReview 用）")
p.add_argument("--prev-file", help="上一版标书文件（CheckRedundancy 新旧对比用）")
p.add_argument("--claim", help="结论（用于 VerifyEvidence）")
p.add_argument("--source", help="原文证据（用于 VerifyEvidence）")
p.add_argument("--json", help="直接传入 JSON 字符串")
a = p.parse_args()

if a.docx:
    payload = {
        "docx_base64": base64.b64encode(open(a.docx, "rb").read()).decode(),
        "filename": os.path.basename(a.docx),
    }
elif a.text_file:
    payload = {"text": open(a.text_file, encoding="utf-8").read()}
elif a.claim is not None:
    payload = {"claim": a.claim, "source_text": a.source or ""}
else:
    payload = json.loads(a.json or "{}")

if a.tender_file:
    payload["tender_text"] = open(a.tender_file, encoding="utf-8").read()
if a.prev_file:
    payload["prev_text"] = open(a.prev_file, encoding="utf-8").read()

payload_json = json.dumps(payload, ensure_ascii=False)
base_cmd = [
    "grpcurl", "-plaintext",
    "-H", "x-capability-sandbox-token: " + os.environ["CAP_TOKEN"],
    "-H", "x-octobus-capset: bid-audit-agent",
    "-H", "x-octobus-instance: bid-audit-1",
]
tail = [os.environ["CAP_GRPC_TARGET"], "bidaudit.v1.BidAuditService/" + a.method]
if len(payload_json) > 60000:
    # 大 payload（真实 888 页标书）走 stdin，避免命令行参数长度/MCP 413 限制
    r = subprocess.run(base_cmd + ["-d", "@"] + tail, input=payload_json, capture_output=True, text=True)
else:
    r = subprocess.run(base_cmd + ["-d", payload_json] + tail, capture_output=True, text=True)
print(r.stdout if r.stdout.strip() else r.stderr)
