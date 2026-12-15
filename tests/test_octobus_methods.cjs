#!/usr/bin/env node
/*
 * OctoBus 服务包 10 个方法的正反向端到端测试（直连 service instance gRPC）。
 *
 * 运行环境：服务器 octobus 容器内（有 @grpc/grpc-js / @grpc/proto-loader 与私有词表）：
 *   docker cp tests/test_octobus_methods.cjs octobus:/tmp/
 *   docker exec octobus node /tmp/test_octobus_methods.cjs
 *   docker exec -u 0 octobus rm -f /tmp/test_octobus_methods.cjs
 *
 * 环境变量（可选）：
 *   BID_AUDIT_PRIVATE_CONFIG=/opt/private/private.json
 *   BID_AUDIT_PROTO=/var/lib/octobus/artifacts/services/bid-audit/runtime/proto/bid_audit.proto
 *   BID_AUDIT_NODE_MODULES=/var/lib/octobus/artifacts/services/bid-audit/runtime/node_modules
 *   BID_AUDIT_GRPC_TARGET=127.0.0.1:<port>   （默认用 octobus instance list 自动发现）
 *
 * 输出只打印用例名与断言，不打印私有词表词条。
 */
const fs = require("node:fs");
const path = require("node:path");
const { execSync, spawnSync } = require("node:child_process");

const NM = process.env.BID_AUDIT_NODE_MODULES
  || "/var/lib/octobus/artifacts/services/bid-audit/runtime/node_modules";
const grpc = require(path.join(NM, "@grpc/grpc-js"));
const protoLoader = require(path.join(NM, "@grpc/proto-loader"));
const PROTO = process.env.BID_AUDIT_PROTO
  || "/var/lib/octobus/artifacts/services/bid-audit/runtime/proto/bid_audit.proto";
const CFG = process.env.BID_AUDIT_PRIVATE_CONFIG || "/opt/private/private.json";

function resolveTarget() {
  if (process.env.BID_AUDIT_GRPC_TARGET) return process.env.BID_AUDIT_GRPC_TARGET;
  const out = execSync("octobus instance list", { encoding: "utf-8" });
  const data = JSON.parse(out);
  const inst = (data.instances || []).find((x) => x.ID === "bid-audit-1");
  if (!inst || !inst.ListenAddr) throw new Error("instance bid-audit-1 not found");
  return inst.ListenAddr;
}

const cfg = JSON.parse(fs.readFileSync(CFG, "utf-8"));
const exempt = cfg.exempt_clients || [];
const clients = (cfg.clients || []).filter((w) => !exempt.some((e) => w.includes(e) || e.includes(w)));
const vendors = cfg.vendors || [];
const fatal = cfg.fatal || [];
if (!clients.length || !vendors.length || !fatal.length) {
  console.error("private config missing word lists:", { clients: clients.length, vendors: vendors.length, fatal: fatal.length });
  process.exit(2);
}

const pkgDef = protoLoader.loadSync(PROTO, {
  keepCase: true, longs: String, enums: String, defaults: true, oneofs: true,
});
const pkg = grpc.loadPackageDefinition(pkgDef);
const Client = pkg.bidaudit.v1.BidAuditService;
const client = new Client(resolveTarget(), grpc.credentials.createInsecure());

function call(method, req) {
  return new Promise((resolve, reject) => {
    const deadline = new Date(Date.now() + 120000);
    client[method](req, { deadline }, (err, res) => (err ? reject(err) : resolve(res)));
  });
}

let passed = 0, failed = 0;
const failures = [];
function check(name, cond, info) {
  if (cond) { passed++; console.log(`[PASS] ${name}`); }
  else { failed++; const msg = typeof info === "function" ? info() : info; failures.push(`${name}: ${msg}`); console.log(`[FAIL] ${name} -> ${msg}`); }
}
function hasRule(list, rule, sev) {
  return (list || []).some((x) => x.rule === rule && (!sev || x.severity === sev));
}
function rules(list) { return (list || []).map((x) => `${x.severity}:${x.rule}`).join(", "); }

// 北京时间（UTC+8）格式化：容器 TZ=UTC，用 UTC getter 读 “now+8h” 即为北京时间墙上时间
function fmtBeijing(epochMs, style) {
  const d = new Date(epochMs + 8 * 3600 * 1000);
  const p = (n) => String(n).padStart(2, "0");
  const y = d.getUTCFullYear(), mo = d.getUTCMonth() + 1, day = d.getUTCDate();
  const hh = d.getUTCHours(), mi = d.getUTCMinutes();
  return style === "iso" ? `${y}-${p(mo)}-${p(day)} ${p(hh)}:${p(mi)}` : `${y}年${mo}月${day}日 ${p(hh)}:${p(mi)}`;
}

function makeDocxBase64(text) {
  const py = `
import base64, io, zipfile
xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
<w:p><w:r><w:t>${text}</w:t></w:r></w:p></w:body></w:document>"""
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr("word/document.xml", xml)
print(base64.b64encode(buf.getvalue()).decode())`;
  const r = spawnSync("python3", ["-c", py], { encoding: "utf-8" });
  if (r.status !== 0) throw new Error("build docx failed: " + r.stderr);
  return r.stdout.trim();
}

async function main() {
  const clientWord = clients[0];
  const vendorWord = vendors[0];
  const fatalWord = fatal[0];
  const exemptWord = exempt[0] || "";

  // ---------- CheckClientName ----------
  {
    const r = await call("CheckClientName", { text: `本项目的技术方案中引用了${clientWord}的接口规范。` });
    check("CheckClientName 正向-方案语境 BLOCK",
      hasRule(r.hits, "ClientName", "BLOCK") && r.hits.some((h) => h.keyword === clientWord && h.position >= 0),
      () => JSON.stringify(rules(r.hits)));
    const r2 = await call("CheckClientName", { text: `我公司曾为${clientWord}提供安全设备部署服务，项目顺利验收，获得客户好评。` });
    check("CheckClientName 语境降级-业绩语境 WARN",
      hasRule(r2.hits, "ClientName", "WARN") && (r2.hits[0] || {}).detail.includes("业绩"),
      () => JSON.stringify(rules(r2.hits)));
    const r3 = await call("CheckClientName", { text: "本项目采用下一代防火墙与主机安全防护系统，支持集中管理与日志审计。" });
    check("CheckClientName 反向-干净文本 0 命中", r3.hits.length === 0, () => JSON.stringify(rules(r3.hits)));
    if (exemptWord) {
      const r4 = await call("CheckClientName", { text: `本项目采购人为${exemptWord}，按其要求编制投标文件。` });
      check("CheckClientName 豁免-本项目客户名不报", !r4.hits.some((h) => h.keyword === exemptWord), () => JSON.stringify(rules(r4.hits)));
    }
    const r5 = await call("CheckClientName", { text: "" });
    check("CheckClientName 空输入 INFO 提示", hasRule(r5.hits, "Input/Empty", "INFO"), () => JSON.stringify(rules(r5.hits)));
  }

  // ---------- CheckCompetitor ----------
  {
    const r = await call("CheckCompetitor", { text: `方案中描述了${vendorWord}的某项功能实现方式。` });
    check("CheckCompetitor 正向-普通语境 WARN",
      hasRule(r.hits, "Competitor", "WARN") && (r.hits[0] || {}).detail.includes("竞品/他厂名"),
      () => JSON.stringify(rules(r.hits)));
    const r2 = await call("CheckCompetitor", { text: `我公司是${vendorWord}的合作伙伴，具备丰富的生态集成经验。` });
    check("CheckCompetitor 语境说明-合作/生态语境仍 WARN",
      hasRule(r2.hits, "Competitor", "WARN") && (r2.hits[0] || {}).detail.includes("独立性"),
      () => JSON.stringify(rules(r2.hits)));
    const r3 = await call("CheckCompetitor", { text: "本项目采用下一代防火墙与主机安全防护系统。" });
    check("CheckCompetitor 反向-干净文本 0 命中", r3.hits.length === 0, () => JSON.stringify(rules(r3.hits)));
  }

  // ---------- CheckFatalRisk ----------
  {
    const r = await call("CheckFatalRisk", { text: `投标文件存在${fatalWord}情形。` });
    check("CheckFatalRisk 正向-废标关键词 BLOCK", hasRule(r.hits, "FatalRisk/关键词", "BLOCK"), () => JSON.stringify(rules(r.hits)));

    const past = fmtBeijing(Date.now() - 2 * 3600 * 1000);
    const r2 = await call("CheckFatalRisk", { text: `投标截止时间：${past}` });
    check("CheckFatalRisk 正向-北京时间已过期(2h前) BLOCK（时区回归）",
      hasRule(r2.hits, "FatalRisk/截止时间", "BLOCK"), () => JSON.stringify(rules(r2.hits)));

    const pastIso = fmtBeijing(Date.now() - 2 * 3600 * 1000, "iso");
    const r3 = await call("CheckFatalRisk", { text: `投标截止时间：${pastIso}` });
    check("CheckFatalRisk 正向-ISO 日期格式已过期 BLOCK", hasRule(r3.hits, "FatalRisk/截止时间", "BLOCK"), () => JSON.stringify(rules(r3.hits)));

    const future = fmtBeijing(Date.now() + 48 * 3600 * 1000);
    const r4 = await call("CheckFatalRisk", { text: `投标截止时间：${future}` });
    check("CheckFatalRisk 反向-未过期不报截止时间", !hasRule(r4.hits, "FatalRisk/截止时间"), () => JSON.stringify(rules(r4.hits)));

    const r5 = await call("CheckFatalRisk", { text: "投标截止时间：2026年2月31日 09:00" });
    check("CheckFatalRisk 反向-非法日期不误报", !hasRule(r5.hits, "FatalRisk/截止时间"), () => JSON.stringify(rules(r5.hits)));
  }

  // ---------- VerifyEvidence ----------
  {
    const src = "我方郑重承诺：\n所提交的全部投标文件真实有效，并愿按招标文件要求履行合同义务。";
    const r = await call("VerifyEvidence", { claim: "投标文件真实有效", source_text: src });
    check("VerifyEvidence 正向-原文包含(跨空白) 0 命中", r.hits.length === 0, () => JSON.stringify(rules(r.hits)));
    const r2 = await call("VerifyEvidence", { claim: "我方承诺免费提供三年原厂服务", source_text: src });
    check("VerifyEvidence 正向-原文没有 BLOCK", hasRule(r2.hits, "VerifyEvidence", "BLOCK"), () => JSON.stringify(rules(r2.hits)));
    const r3 = await call("VerifyEvidence", { claim: "", source_text: src });
    check("VerifyEvidence 空 claim → INFO 跳过（不冤枉臆造）",
      hasRule(r3.hits, "VerifyEvidence/Empty", "INFO"), () => JSON.stringify(rules(r3.hits)));
    const r4 = await call("VerifyEvidence", { claim: "投标文件真实有效", source_text: "" });
    check("VerifyEvidence 无 source_text → BLOCK 无证据支撑",
      hasRule(r4.hits, "VerifyEvidence/NoSource", "BLOCK"), () => JSON.stringify(rules(r4.hits)));
  }

  // ---------- CheckTypos ----------
  {
    const r = await call("CheckTypos", { text: "本次投标采用布署方案，，请核对。" });
    const f = r.findings || [];
    check("CheckTypos 正向-疫苗库+双标点 WARN",
      f.length >= 2 && f.some((x) => x.rule === "Typo/②同音误用" && x.keyword === "布署→部署")
      && f.some((x) => x.rule === "Typo/③双标点") && f.every((x) => x.severity === "WARN"),
      () => JSON.stringify(rules(f)));
    const r2 = await call("CheckTypos", { text: "报价包含增值税，税率按国家规定执行。" });
    check("CheckTypos 反向-增值税正常用法不误报（恒等条目回归）", (r2.findings || []).length === 0, () => JSON.stringify(rules(r2.findings)));
    const r3 = await call("CheckTypos", { text: "请开具增殖税专用发票。" });
    check("CheckTypos 正向-增殖税仍能识别", (r3.findings || []).some((x) => x.keyword === "增殖税→增值税"), () => JSON.stringify(rules(r3.findings)));
    const r4 = await call("CheckTypos", { text: "2025 年青年节活动方案。" });
    check("CheckTypos 反向-年青边界语境过滤", (r4.findings || []).length === 0, () => JSON.stringify(rules(r4.findings)));
    const r5 = await call("CheckTypos", { text: "负责协调调度、会议议题、适配配合、运维维保工作。" });
    check("CheckTypos 反向-叠字跨词边界过滤", (r5.findings || []).length === 0, () => JSON.stringify(rules(r5.findings)));
    const r6 = await call("CheckTypos", { text: "提供了完整方案案，请审阅。" });
    check("CheckTypos 正向-真叠字仍报", (r6.findings || []).some((x) => x.rule === "Typo/①衍字"), () => JSON.stringify(rules(r6.findings)));
    const r7 = await call("CheckTypos", { text: "" });
    check("CheckTypos 空输入 INFO 提示", hasRule(r7.findings, "Input/Empty", "INFO"), () => JSON.stringify(rules(r7.findings)));
    const r8 = await call("CheckTypos", { docx_base64: makeDocxBase64("本次采用布署方案。") });
    check("CheckTypos docx_base64 输入可提取并命中", (r8.findings || []).some((x) => x.keyword === "布署→部署"), () => JSON.stringify(rules(r8.findings)));
  }

  // ---------- CheckPositiveDeviation ----------
  {
    const pos = "1 | 并发连接数、吞吐量 | 并发连接数、吞吐量、响应时延 | 正偏离";
    const r = await call("CheckPositiveDeviation", { text: pos });
    check("CheckPositiveDeviation 正向-正偏离行 WARN",
      hasRule(r.findings, "PositiveDeviation/正偏离待核", "WARN")
      && (r.findings[0] || {}).context.includes("招标要求 2 项 / 应答 3 项"),
      () => JSON.stringify(rules(r.findings)));
    const neg = "1 | 并发连接数、吞吐量 | 并发连接数 | 负偏离\n2 | 并发连接数 | 并发连接数 | 无偏离\n我方指标优于招标要求。";
    const r2 = await call("CheckPositiveDeviation", { text: neg });
    check("CheckPositiveDeviation 反向-负偏离/无偏离/口头加码不报", (r2.findings || []).length === 0, () => JSON.stringify(rules(r2.findings)));
  }

  // ---------- CheckUnsourcedTerms ----------
  {
    const r = await call("CheckUnsourcedTerms", { text: "建立台账机制，故障响应及时率不低于99%。" });
    check("CheckUnsourcedTerms 反向-缺 tender_text 明确 INFO 跳过",
      (r.findings || []).length === 1 && hasRule(r.findings, "Unsourced/Skipped", "INFO"),
      () => JSON.stringify(rules(r.findings)));
    const r2 = await call("CheckUnsourcedTerms", {
      text: "建立台账机制，故障响应及时率不低于99%。",
      tender_text: "招标要求：提供运维服务，响应及时。",
    });
    check("CheckUnsourcedTerms 正向-无出处 SUSPECT WARN",
      (r2.findings || []).some((x) => x.keyword === "台账" && x.rule.startsWith("Unsourced/"))
      && (r2.findings || []).every((x) => x.severity === "WARN"),
      () => JSON.stringify(rules(r2.findings)));
    const r3 = await call("CheckUnsourcedTerms", {
      text: "建立台账机制，承诺响应及时率不低于99%。",
      tender_text: "招标要求：提供台账，建立机制，考核响应及时率。",
    });
    check("CheckUnsourcedTerms 反向-招标有出处不报", (r3.findings || []).length === 0, () => JSON.stringify(rules(r3.findings)));
  }

  // ---------- CheckRedundancy ----------
  {
    const r = await call("CheckRedundancy", { text: "本项目将提供完整方案方案。" });
    check("CheckRedundancy 正向-单稿词重复 WARN",
      hasRule(r.findings, "Redundancy/词重复", "WARN"), () => JSON.stringify(rules(r.findings)));
    const r2 = await call("CheckRedundancy", { text: "响应应答如下：我司完全满足招标要求。" });
    check("CheckRedundancy 反向-固定栏目响应应答不误报", (r2.findings || []).length === 0, () => JSON.stringify(rules(r2.findings)));
    const r3 = await call("CheckRedundancy", { text: "本项目将提供完整的技术方案与实施计划，包括设备安装调试所需的所有配件与辅材的" });
    check("CheckRedundancy 正向-非PDF语句残缺 WARN",
      hasRule(r3.findings, "Redundancy/语句残缺", "WARN"), () => JSON.stringify(rules(r3.findings)));
    const r4 = await call("CheckRedundancy", { text: "===== PDF_PAGE 1 =====\n本项目将提供完整的技术方案与实施计划，包括设备安装调试所需的所有配件与辅材的" });
    check("CheckRedundancy 反向-PDF文本层语句残缺过滤", (r4.findings || []).length === 0, () => JSON.stringify(rules(r4.findings)));
    const r5 = await call("CheckRedundancy", {
      prev_text: "第一章 项目概述与总体实施方案说明。\n第二章 服务承诺与响应方案说明。",
      text: "第二章 服务承诺与响应方案说明。",
    });
    check("CheckRedundancy 正向-新旧稿整段删除 WARN",
      hasRule(r5.findings, "Redundancy/整段删除", "WARN"), () => JSON.stringify(rules(r5.findings)));
  }

  // ---------- CheckResponseTone ----------
  {
    const r = await call("CheckResponseTone", { text: "我司需在合同签订后完成部署。" });
    check("CheckResponseTone 正向-主语+需 WARN",
      hasRule(r.findings, "Tone/T1-应答口吻残留", "WARN") && (r.findings[0] || {}).keyword === "我司需",
      () => JSON.stringify(rules(r.findings)));
    const r2 = await call("CheckResponseTone", { text: "系统需支持集中管理。" });
    check("CheckResponseTone 正向-需+动词 WARN", hasRule(r2.findings, "Tone/T1-应答口吻残留", "WARN"), () => JSON.stringify(rules(r2.findings)));
    const r3 = await call("CheckResponseTone", { text: "我司需要提供完整的实施方案。" });
    check("CheckResponseTone 反向-需要支持/需要提供白名单", !hasRule(r3.findings, "Tone/T1-应答口吻残留"), () => JSON.stringify(rules(r3.findings)));
    const r4 = await call("CheckResponseTone", { text: "系统必须支持国产化要求。" });
    check("CheckResponseTone 反向-必须支持白名单", !hasRule(r4.findings, "Tone/T1-应答口吻残留"), () => JSON.stringify(rules(r4.findings)));
    const r5 = await call("CheckResponseTone", { text: "系统所需支持能力如下。" });
    check("CheckResponseTone 反向-所需支持白名单", !hasRule(r5.findings, "Tone/T1-应答口吻残留"), () => JSON.stringify(rules(r5.findings)));
    const r6 = await call("CheckResponseTone", { text: "证明材料如下：我司具备相关资质。" });
    check("CheckResponseTone 正向-T2 举证待看图 INFO 聚合",
      (r6.findings || []).length === 1 && hasRule(r6.findings, "Tone/T2-举证悬空(待看图)", "INFO"),
      () => JSON.stringify(rules(r6.findings)));
    const r7 = await call("CheckResponseTone", { text: "证明材料如下：见截图1。" });
    check("CheckResponseTone 反向-有截图线索不报 T2", (r7.findings || []).length === 0, () => JSON.stringify(rules(r7.findings)));
  }

  // ---------- RunFullReview ----------
  {
    const past = fmtBeijing(Date.now() - 2 * 3600 * 1000);
    const combined = [
      `${clientWord}的技术方案中出现客户名。`,
      `我公司曾为${clientWord}提供部署服务，顺利验收。`,
      `我公司是${vendorWord}的合作伙伴。`,
      `投标文件存在${fatalWord}情形。`,
      `投标截止时间：${past}`,
      "本次投标采用布署方案。",
      "1 | 并发连接数、吞吐量 | 并发连接数、吞吐量、响应时延 | 正偏离",
      "我司需在合同签订后完成部署。",
    ].join("\n");
    const r = await call("RunFullReview", { text: combined });
    const f = r.findings || [];
    const count = { BLOCK: 0, WARN: 0, INFO: 0 };
    for (const x of f) count[x.severity] = (count[x.severity] || 0) + 1;
    const parts = ["客户名", "竞品名", "废标风险", "错别字", "正偏离", "无出处", "冗余", "口吻"];
    const okSummary = parts.every((p) => (r.summary || "").includes(p))
      && (r.summary || "").includes(`共 ${f.length} 条`)
      && (r.summary || "").includes(`BLOCK ${count.BLOCK}/WARN ${count.WARN}/INFO ${count.INFO}`);
    check("RunFullReview 聚合-BLOCK/WARN/INFO 统计与分项一致",
      okSummary && (r.ledger_id || "").startsWith("full-"), () => r.summary);
    check("RunFullReview 聚合-含未给出 tender 的跳过 INFO",
      f.some((x) => x.rule === "Unsourced/Skipped" && x.severity === "INFO"), () => JSON.stringify(rules(f)));
    check("RunFullReview 聚合-包含多种规则类型",
      ["ClientName", "Competitor", "FatalRisk/关键词", "FatalRisk/截止时间", "Typo/", "PositiveDeviation/", "Tone/"]
        .every((pre) => f.some((x) => (x.rule || "").startsWith(pre))),
      () => JSON.stringify([...new Set(f.map((x) => x.rule))]));

    const r2 = await call("RunFullReview", { text: "" });
    check("RunFullReview 空输入 INFO 提示",
      (r2.findings || []).length === 1 && hasRule(r2.findings, "Input/Empty", "INFO") && r2.summary === "输入为空，未执行检查",
      () => JSON.stringify({ summary: r2.summary, rules: rules(r2.findings) }));
  }

  console.log(`\n===== 合计 ${passed + failed} 项：PASS ${passed} / FAIL ${failed} =====`);
  if (failed) { console.log("失败明细：\n- " + failures.join("\n- ")); process.exitCode = 1; }
  client.close();
}

main().catch((e) => { console.error(e); process.exit(1); });
