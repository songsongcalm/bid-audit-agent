#!/usr/bin/env node
// 标书审核能力服务包（官方 @chaitin-ai/octobus-sdk；对接原 bidding-tendering 审核脚本）
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { defineService, runServiceMain } from "@chaitin-ai/octobus-sdk";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SCRIPTS_DIR = path.resolve(__dirname, "..", "scripts");

// 私有词表：服务端环境变量注入，不经 Agent 传、不入库
// 本项目客户名豁免（如招标人自己），不算“其他客户名残留”（原 skill review_bid --client 口径）
function clientList() {
  const ex = words.exempt_clients || [];
  return (words.clients || []).filter((w) => !ex.some((e) => w.includes(e) || e.includes(w)));
}

// 私有词表：服务端环境变量注入，不经 Agent 传、不入库
const cfgPath = process.env.BID_AUDIT_PRIVATE_CONFIG || "";
let words = { clients: [], vendors: [], fatal: [] };
try {
  if (cfgPath && fs.existsSync(cfgPath)) words = JSON.parse(fs.readFileSync(cfgPath, "utf8"));
} catch (e) { /* 脱敏样例模式：空词表 */ }

const SEV = { BLOCK: "BLOCK", WARN: "WARN", INFO: "INFO" };

function withTmp(fn) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "bid-audit-"));
  try { return fn(dir); } finally { try { fs.rmSync(dir, { recursive: true, force: true }); } catch (e) {} }
}

function runPy(script, args, timeout = 30000) {
  return spawnSync("python3", [path.join(SCRIPTS_DIR, script), ...args], {
    encoding: "utf-8", timeout, maxBuffer: 20 * 1024 * 1024,
  });
}

function normText(req) {
  let text = req.text ?? req.Text ?? "";
  const b64 = req.docx_base64 ?? req.docxBase64 ?? req.DocxBase64 ?? "";
  if (!text && b64) {
    text = withTmp((dir) => {
      const p = path.join(dir, "input.docx");
      fs.writeFileSync(p, Buffer.from(b64, "base64"));
      const r = runPy("docx_to_text.py", [p], 20000);
      return (r.stdout || "").trim();
    });
  }
  return text || "";
}

// ===== 语境判据（来自实践：业绩描述中的客户名≠串稿；竞品在合作/生态语境需降级） =====
function ctxWindow(text, i, kw) {
  return text.slice(Math.max(0, i - 180), Math.min(text.length, i + kw.length + 120));
}
function classifyClient(text, i, kw) {
  const w = ctxWindow(text, i, kw);
  if (/业绩|案例|客户评价|验收|好评|曾为|曾服务|服务过|合作伙伴/.test(w)) {
    return { severity: SEV.WARN, detail: "命中处于业绩/案例/合作描述语境：经验判据为疑似合理提及而非串稿，需人工确认是否需脱敏" };
  }
  return { severity: SEV.BLOCK, detail: "客户名出现在方案/正文语境，疑似他项目标书残留" };
}
function classifyVendor(text, i, kw) {
  const w = ctxWindow(text, i, kw);
  if (/合作伙伴|生态|兼容|集成经验|合作/.test(w)) {
    return { severity: SEV.WARN, detail: "竞品名出现在合作/生态语境：非串稿但主动出现竞品名可能引发独立性/利益冲突质疑，建议删除或改写" };
  }
  return { severity: SEV.WARN, detail: "竞品/他厂名命中，需核对是否属于泄露他厂资料或应删除的表述" };
}

function scanWords(text, list, sev, classify, rule) {
  const hits = [];
  for (const kw of list || []) {
    if (!kw) continue;
    let i = text.indexOf(kw);
    while (i >= 0) {
      const info = classify ? classify(text, i, kw) : { severity: sev, detail: "" };
      hits.push({
        keyword: kw, position: i,
        context: text.slice(Math.max(0, i - 25), Math.min(text.length, i + kw.length + 25)),
        severity: info.severity, rule: rule || "", detail: info.detail || "",
      });
      i = text.indexOf(kw, i + kw.length);
    }
  }
  return hits;
}

// 废标风险：词表命中 + 投标截止时间是否已过（确定性日期计算）
function checkFatal(text) {
  const hits = scanWords(text, words.fatal || [], SEV.BLOCK, null, "FatalRisk/关键词");
  // 兼容：投标截止时间 / 投标文件递交截止时间 / 响应文件提交截止时间 / 递交截止日期
  // 日期支持 2026年12月10日 / 2026-12-10 / 2026/12/10，时间可选（缺省按当日 23:59:59）
  const re = /(?:投标(?:文件)?(?:递交)?|响应文件(?:提交|递交)?|递交|提交|报价)截止(?:时间|日期)[:：\s]*(\d{4})[年/-](\d{1,2})[月/-](\d{1,2})日?(?:\s*(\d{1,2})[:：](\d{2}))?/g;
  let m;
  const now = Date.now();
  while ((m = re.exec(text))) {
    const y = +m[1], mo = +m[2], d = +m[3];
    const hh = m[4] ? +m[4] : 23, mm = m[5] ? +m[5] : 59;
    if (mo < 1 || mo > 12 || d < 1 || d > 31 || hh > 23 || mm > 59) continue;
    // 标书载明的截止时间是北京时间（UTC+8）；服务容器时区是 UTC，
    // 必须显式按 +08:00 换算成 epoch，否则会把截止时间晚算 8 小时 → 已过期漏报。
    const deadline = Date.UTC(y, mo - 1, d, hh - 8, mm, 59);
    const chk = new Date(deadline + 8 * 3600 * 1000);
    if (chk.getUTCFullYear() !== y || chk.getUTCMonth() !== mo - 1 || chk.getUTCDate() !== d) continue;
    if (deadline < now) {
      hits.push({
        keyword: "已过投标截止时间", position: m.index, context: m[0],
        severity: SEV.BLOCK, rule: "FatalRisk/截止时间",
        detail: `文件载明截止时间 ${m[0].replace(/^.*?截止(?:时间|日期)[:：\s]*/, "")}（按北京时间 UTC+8 计算）早于当前时间，存在逾期送达/拒收风险（请核实实际递交时间）`,
      });
    }
  }
  return hits;
}

// ===== 原脚本接入（python3 原样执行，不重写规则） =====
function parseJsonFile(p) {
  try { return JSON.parse(fs.readFileSync(p, "utf-8")); } catch (e) { return null; }
}

function runTypos(text) {
  return withTmp((dir) => {
    const src = path.join(dir, "bid.txt");
    const jp = path.join(dir, "typos.json");
    fs.writeFileSync(src, text, "utf-8");
    const r = runPy("check_typos.py", [src, "--out", jp]);
    const d = parseJsonFile(jp);
    const raw = d?.findings || [];
    // 实测误报过滤（真实 888 页标书验证）：
    // 1) “2025 年某品牌…” → “年某→年轻” 是年份+品牌边界，不是错别字
    // 2) “协调调度/会议议题/集成适配配合/某运维维保” → 叠字探针跨词边界的假阳性
    const safeByChar = { "调": "协调调度", "题": "会议议题", "议": "会议议题", "配": "适配配合", "维": "维保" };
    let filtered = 0;
    const findings = [];
    for (const f of raw) {
      const type = String(f.type || ""), hit = String(f.hit || ""), ctx = String(f.context || "");
      // 防御：疫苗库若误配 “X→X” 恒等条目，会命中所有正常用法；恒等命中一律过滤
      if (type.includes("同音误用")) {
        const k = hit.indexOf("→");
        if (k > 0 && hit.slice(0, k) === hit.slice(k + 1)) { filtered++; continue; }
      }
      if (type.includes("同音误用") && hit.startsWith("年青") && /20\d{2}\s*年青/.test(ctx)) { filtered++; continue; }
      if (type.includes("衍字") && hit.length === 2 && hit[0] === hit[1]) {
        const phrase = safeByChar[hit[0]];
        if (phrase && ctx.includes(phrase)) { filtered++; continue; }
      }
      findings.push({
        rule: `Typo/${f.type}`, severity: "WARN", keyword: hit, position: -1,
        context: ctx, detail: f.page ? `第 ${f.page} 页` : "文本层定位",
      });
    }
    return {
      findings, ledger_id: `typos-${Date.now()}`,
      summary: `错别字/衍字/标点：${findings.length} 条（已过滤实测误报 ${filtered} 条）${r.status === 2 ? `（脚本错误: ${(r.stderr || "").slice(0, 120)}）` : ""}`,
    };
  });
}

function runPositiveDeviation(text) {
  return withTmp((dir) => {
    const src = path.join(dir, "bid.txt");
    const jp = path.join(dir, "pos.json");
    fs.writeFileSync(src, text, "utf-8");
    const r = runPy("check_positive_deviation.py", [src, "--json", jp]);
    const d = parseJsonFile(jp);
    const rows = d?.rows || [];
    const findings = rows.map((row) => ({
      rule: "PositiveDeviation/正偏离待核", severity: "WARN",
      keyword: String(row.clause || "正偏离"), position: -1,
      context: `招标要求 ${row.rfp_n} 项 / 应答 ${row.bid_n} 项；加码参数: ${(row.extra_params || []).join("、") || "—"}`,
      detail: `${row.check}；材料线索: ${row.proof_clue ? "有" : "无"}；${row.judgement}`,
    }));
    return {
      findings, ledger_id: `posdev-${Date.now()}`,
      summary: `正偏离举证待核：${rows.length} 行 / ${d?.paragraphs ?? "?"} 段${r.status === 2 ? `（脚本错误: ${(r.stderr || "").slice(0, 120)}）` : ""}`,
    };
  });
}

function runUnsourced(text, tenderText) {
  if (!tenderText || !tenderText.trim()) {
    return {
      findings: [{
        rule: "Unsourced/Skipped", severity: "INFO", keyword: "", position: -1, context: "",
        detail: "无出处表述筛查需要同时提供招标/需求书原文（tender_text），本轮未执行（不臆造结论）",
      }],
      ledger_id: `unsourced-${Date.now()}`, summary: "跳过：缺少 tender_text",
    };
  }
  return withTmp((dir) => {
    const doc = path.join(dir, "bid.txt");
    const tender = path.join(dir, "tender.txt");
    fs.writeFileSync(doc, text, "utf-8");
    fs.writeFileSync(tender, tenderText, "utf-8");
    const r = runPy("check_unsourced_terms.py", ["--doc", doc, "--tender", tender, "--json"]);
    let d = null;
    try { const s = (r.stdout || "").trim(); d = JSON.parse(s.slice(s.indexOf("{"), s.lastIndexOf("}") + 1)); } catch (e) {}
    const rows = (d?.rows || []).filter((x) => x.verdict === "SUSPECT");
    const findings = rows.map((x) => ({
      rule: `Unsourced/${x.kind}`, severity: "WARN", keyword: String(x.word || ""), position: -1,
      context: String(x.sample || ""), detail: `出现 ${x.count} 次且招标原文中未找到${x.hint ? `；${x.hint}` : ""}（SUSPECT 需回招标原文人工核）`,
    }));
    return {
      findings, ledger_id: `unsourced-${Date.now()}`,
      summary: `无出处表述筛查：SUSPECT ${rows.length} 条 / 有出处 ${(d?.ok ?? 0)} 条${r.status === 2 ? `（脚本错误: ${(r.stderr || "").slice(0, 120)}）` : ""}`,
    };
  });
}

function runRedundancy(text, prevText) {
  const isPdfText = text.includes("===== PDF_PAGE");
  return withTmp((dir) => {
    const cur = path.join(dir, "cur.txt");
    const jp = path.join(dir, "red.json");
    fs.writeFileSync(cur, text, "utf-8");
    let args;
    if (prevText && prevText.trim()) {
      const prev = path.join(dir, "prev.txt");
      fs.writeFileSync(prev, prevText, "utf-8");
      args = ["--prev", prev, "--cur", cur, "--json", jp];
    } else {
      args = ["--cur", cur, "--solo", "--json", jp];
    }
    const r = runPy("check_revision_diff.py", args);
    const d = parseJsonFile(jp);
    const rawHits = d?.hits || [];
    let filtered = 0;
    const findings = [];
    for (const h of rawHits) {
      const kind = String(h.kind || "候选");
      const ctx = String(h.context || "");
      // 实测误报：标书固定栏目标题“响应应答”被叠字探针当成“应应” (真实 888 页标书 193/197 命中)
      if (kind.includes("叠字") && ctx.includes("响应应答")) { filtered++; continue; }
      // PDF 文本层分页/换行截断导致「符号失配」「语句残缺」大面积假阳性（实测 190 + 278）
      if (isPdfText && (kind.includes("语句残缺") || kind.includes("符号失配"))) { filtered++; continue; }
      findings.push({
        rule: `Redundancy/${kind}`, severity: "WARN",
        keyword: kind, position: -1,
        context: ctx.slice(0, 200),
        detail: `位置: ${h.loc || h.cur_loc || "—"}${h.note ? `；${h.note}` : ""}`,
      });
    }
    return {
      findings, ledger_id: `redundancy-${Date.now()}`,
      summary: `冗余/差异探针：候选 ${findings.length} 条（${prevText && prevText.trim() ? "新旧两版 diff" : "单稿 solo"}；已过滤实测误报 ${filtered} 条${isPdfText ? "，PDF 文本请以 docx/原文件复核符号/残句类" : ""}）${r.status === 2 ? `（脚本错误: ${(r.stderr || "").slice(0, 120)}）` : ""}`,
    };
  });
}

function runResponseTone(text) {
  const findings = [];
  const pats = [
    [/(所供产品|所提供服务|所提供产品|所供产品和服务|本公司|我司)(需|须)/g, "主语+需/须（主体错位）"],
    [/需(兼容|支持|提供|具备|满足|直接|通过|包含|覆盖)/g, "需+动词（照抄义务口吻）"],
    [/(维度|范围|内容|功能)需/g, "名词+需"],
    [/应(支持|具备|提供|满足|包含|覆盖)/g, "应+动词"],
    [/须(支持|具备|提供|满足|包含|覆盖)/g, "须+动词"],
  ];
  const whitelist = /所需|需求|需要|必须/;
  for (const [re, label] of pats) {
    let m;
    while ((m = re.exec(text))) {
      // 豁免按上下文窗口判断（与 check_response_tone.py 对齐）：
      // 覆盖 所需/需求/需要/必须；只看前一字会漏掉「需要」「必须」的前导字。
      const win = text.slice(Math.max(0, m.index - 2), m.index + m[0].length + 1);
      if (whitelist.test(win)) continue;
      findings.push({
        rule: "Tone/T1-应答口吻残留", severity: "WARN", keyword: m[0], position: m.index,
        context: text.slice(Math.max(0, m.index - 25), m.index + m[0].length + 25),
        detail: label + "：应答句残留招标义务动词，建议改为承诺式表述",
      });
    }
  }
  const kw = "证明材料如下";
  const t2Pos = [];
  let idx = text.indexOf(kw);
  while (idx >= 0) {
    const following = text.slice(idx, idx + 120);
    if (!/截图|附图|附件|证书|图\s*\d|证明材料[:：]/.test(following)) t2Pos.push(idx);
    idx = text.indexOf(kw, idx + kw.length);
  }
  // 实测：PDF 文本层不含图片，逐条报“悬空”会产生上百条噪声（真实标书 119 条）；
  // 因此聚合为一条 INFO，明确提示需回原 docx/PDF 看图核验，不臆造“无图”结论。
  if (t2Pos.length > 0) {
    findings.push({
      rule: "Tone/T2-举证悬空(待看图)", severity: "INFO", keyword: kw, position: t2Pos[0],
      context: text.slice(Math.max(0, t2Pos[0] - 20), t2Pos[0] + kw.length + 50),
      detail: `文本层检出 ${t2Pos.length} 处「证明材料如下」（位置前10: ${t2Pos.slice(0, 10).join(",")}）；文本层无法核图片数量，须对照原文件逐页看图确认，不能据此直接判悬空`,
    });
  }
  return {
    findings, ledger_id: `tone-${Date.now()}`,
    summary: `应答口吻/举证：T1 口吻 ${findings.filter(f => f.rule.includes("T1")).length} 条；T2 举证待看图 ${t2Pos.length} 处（聚合1条INFO）`,
  };
}

function toFinding(h) {
  return {
    rule: h.rule || "", severity: h.severity || "INFO", keyword: h.keyword || "",
    position: h.position ?? -1, context: h.context || "", detail: h.detail || "",
  };
}

// 空输入不能“零命中=通过”：所有文本类方法统一返回明确 INFO 提示（fail-closed 语义）
const EMPTY_DETAIL = "未提供 text 或 docx_base64（或 docx 提取文本为空），未执行检查（不臆造结论）";
function emptyAuditHits(prefix) {
  return {
    hits: [{ keyword: "", position: -1, context: "", severity: SEV.INFO, rule: "Input/Empty", detail: EMPTY_DETAIL }],
    ledger_id: `${prefix}-${Date.now()}`,
  };
}
function emptyReview(prefix) {
  return {
    findings: [{ rule: "Input/Empty", severity: SEV.INFO, keyword: "", position: -1, context: "", detail: EMPTY_DETAIL }],
    ledger_id: `${prefix}-${Date.now()}`, summary: "输入为空，未执行检查",
  };
}

function fullReview(req) {
  const text = normText(req);
  const tenderText = req.tender_text ?? req.tenderText ?? "";
  const prevText = req.prev_text ?? req.prevText ?? "";
  const findings = [];
  const parts = [];
  if (!text) return emptyReview("full");
  // JS 既有能力（含语境判据）
  const client = scanWords(text, clientList(), SEV.BLOCK, classifyClient, "ClientName");
  const vendor = scanWords(text, words.vendors || [], SEV.WARN, classifyVendor, "Competitor");
  const fatal = checkFatal(text);
  findings.push(...client.map(toFinding), ...vendor.map(toFinding), ...fatal.map(toFinding));
  parts.push(`客户名 ${client.length}`, `竞品名 ${vendor.length}`, `废标风险 ${fatal.length}`);
  for (const [label, res] of [
    ["错别字", runTypos(text)], ["正偏离", runPositiveDeviation(text)],
    ["无出处", runUnsourced(text, tenderText)], ["冗余", runRedundancy(text, prevText)],
    ["口吻", runResponseTone(text)],
  ]) {
    findings.push(...(res.findings || []));
    parts.push(`${label} ${(res.findings || []).length}`);
  }
  const sevCount = { BLOCK: 0, WARN: 0, INFO: 0 };
  for (const f of findings) sevCount[f.severity] = (sevCount[f.severity] || 0) + 1;
  return {
    findings, ledger_id: `full-${Date.now()}`,
    summary: `全量确定性检查：共 ${findings.length} 条（BLOCK ${sevCount.BLOCK}/WARN ${sevCount.WARN}/INFO ${sevCount.INFO}）；${parts.join("；")}`,
  };
}

const service = defineService({
  handlers: {
    "bidaudit.v1.BidAuditService/CheckClientName": (ctx) => {
      const text = normText(ctx.request);
      if (!text) return emptyAuditHits("client");
      return { hits: scanWords(text, clientList(), SEV.BLOCK, classifyClient, "ClientName"), ledger_id: `client-${Date.now()}` };
    },
    "bidaudit.v1.BidAuditService/CheckCompetitor": (ctx) => {
      const text = normText(ctx.request);
      if (!text) return emptyAuditHits("vendor");
      return { hits: scanWords(text, words.vendors || [], SEV.WARN, classifyVendor, "Competitor"), ledger_id: `vendor-${Date.now()}` };
    },
    "bidaudit.v1.BidAuditService/CheckFatalRisk": (ctx) => {
      const text = normText(ctx.request);
      if (!text) return emptyAuditHits("fatal");
      return { hits: checkFatal(text), ledger_id: `fatal-${Date.now()}` };
    },
    "bidaudit.v1.BidAuditService/VerifyEvidence": (ctx) => {
      // MCP 网关可能把 snake_case 映射为 camelCase，两种都兼容（实踩）
      const claim = String(ctx.request.claim ?? ctx.request.Claim ?? "");
      const src = String(ctx.request.source_text ?? ctx.request.sourceText ?? ctx.request.SourceText ?? "");
      const ledger_id = `evidence-${Date.now()}`;
      if (!claim.trim()) {
        return {
          hits: [{ keyword: "", position: -1, context: "", severity: "INFO", rule: "VerifyEvidence/Empty", detail: "未提供待核验结论（claim 为空），本轮未执行校验（不臆造结论）" }],
          ledger_id,
        };
      }
      if (!src.trim()) {
        return {
          hits: [{ keyword: claim, position: -1, context: "", severity: "BLOCK", rule: "VerifyEvidence/NoSource", detail: "未提供原文证据（source_text 为空），结论缺少原文支撑" }],
          ledger_id,
        };
      }
      // 字面包含校验，忽略空白差异（PDF 抽取/换行换段常与 claim 的空白不同）
      const squash = (s) => s.replace(/\s+/g, "");
      const ok = squash(src).includes(squash(claim));
      return {
        hits: ok ? [] : [{
          keyword: claim, position: -1, context: "", severity: "BLOCK", rule: "VerifyEvidence",
          detail: "原文未找到该结论（按忽略空白差异的字面包含校验），疑似模型凭空生成或转述；请改用原文逐字片段作 claim",
        }],
        ledger_id,
      };
    },
    "bidaudit.v1.BidAuditService/CheckTypos": (ctx) => {
      const text = normText(ctx.request);
      return text ? runTypos(text) : emptyReview("typos");
    },
    "bidaudit.v1.BidAuditService/CheckPositiveDeviation": (ctx) => {
      const text = normText(ctx.request);
      return text ? runPositiveDeviation(text) : emptyReview("posdev");
    },
    "bidaudit.v1.BidAuditService/CheckUnsourcedTerms": (ctx) => {
      const text = normText(ctx.request);
      return text ? runUnsourced(text, ctx.request.tender_text ?? ctx.request.tenderText ?? "") : emptyReview("unsourced");
    },
    "bidaudit.v1.BidAuditService/CheckRedundancy": (ctx) => {
      const text = normText(ctx.request);
      return text ? runRedundancy(text, ctx.request.prev_text ?? ctx.request.prevText ?? "") : emptyReview("redundancy");
    },
    "bidaudit.v1.BidAuditService/CheckResponseTone": (ctx) => {
      const text = normText(ctx.request);
      return text ? runResponseTone(text) : emptyReview("tone");
    },
    "bidaudit.v1.BidAuditService/RunFullReview": (ctx) => fullReview(ctx.request),
  },
});
runServiceMain(service);
