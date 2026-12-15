---
name: bidding-tendering
description: 标书审核 skill（原 bidding-tendering 的完整审核子集，仅做投标文件审核；不含写标书/写技术需求书/立项）。覆盖客户名/竞品名残留、废标风险与截止时间、错别字、正偏离、无出处、冗余、应答口吻/举证悬空、人员证书/截图/表格签名核查、证据链原文核验，以及真实 888 页投标 PDF 全量审核流程（review_bid.py S0–S12 + 11 项人工专项 + HTML 渲染闸门）。规则词表 rules/*.json 为真实审核词表，保留不脱敏。
---

# 标书审核 skill（完整审核子集）

> 本目录是 agent-compose 的 skill 挂载目录，目录名 `bidding-tendering` 必须与 frontmatter `name` 一致。
> 本目录是**审核部分的完整子集**（46 文件；审核脚本、审核判据/参考文档、报告模板、真实规则词表 `rules/*.json` 与 S2 引擎 `engine/upload-server.js`）：仓库与服务器部署同一份审核 skill，逐字节一致；不包含写标书/需求书/立项能力（原完整 skill 仅保留在本机开发环境，不部署、不入库）。
> `rules/*.json` 是审核用客户/友商/品类/错别字规则词表（用于排查残留与误用），**属于审核规则、保留不脱敏**，否则无法按真实词表审核。

## 一、定位与边界

- **只做审核**：投标文件提交前对照招标文件/技术需求书，查废标风险、客户名/竞品名残留、错别字、正偏离、无出处表述、冗余、应答口吻、人员证书、截图举证、表格签名、证据链。
- **不做**：写标书、写技术需求书、立项报告、技术方案生成、点对点应答生成、材料入库与图库生成（本审核 skill 不包含）。
- **模型与脚本分工**：确定性命中/定位/阈值/原文包含性校验由脚本或 OctoBus 能力包完成；模型只做语境判断（真风险/误报/降级）、人工确认项与整改建议整合。
- **证据纪律**：关键结论必须能回原文逐字核验（`VerifyEvidence` 为忽略空白差异的字面包含校验；用原文片段而不是转述长句作 claim，否则会返回“未找到该结论”，这是调用写法问题不是新风险；claim 为空返回 INFO 未执行，source 为空返回 BLOCK/NoSource）。

## 二、OctoBus 能力（10 个显式暴露方法）

| 方法 | 作用 |
|---|---|
| `CheckClientName` | 私有客户名词表；业绩/案例语境命中 → 降级 WARN 并提示疑似合理提及 |
| `CheckCompetitor` | 私有竞品/他厂词表；合作/生态语境说明（建议删除或中性化） |
| `CheckFatalRisk` | 废标关键词 + 投标截止日期计算（已过期 → BLOCK） |
| `VerifyEvidence` | 原文包含性校验（忽略空白差异）：claim 不在 source_text 中 → BLOCK「疑似模型凭空生成」；空 claim → INFO 跳过；无 source → BLOCK/NoSource |
| `CheckTypos` | 调原 `scripts/check_typos.py`：同音误用/衍字/双标点/符号不配平/标点混排 |
| `CheckPositiveDeviation` | 调原 `scripts/check_positive_deviation.py`：只认偏离表「正偏离」行 |
| `CheckUnsourcedTerms` | 调原 `scripts/check_unsourced_terms.py`：须同时传 `tender_text`，否则明确 INFO 跳过不臆造 |
| `CheckRedundancy` | 调原 `scripts/check_revision_diff.py`：单稿叠字/词重复/残句/符号失配；传 `prev_text` 做新旧稿 diff |
| `CheckResponseTone` | 复用 `check_response_tone.py` 的 T1 口吻正则（所需/需求/需要/必须按上下文白名单豁免）+ T2「证明材料如下」举证悬空提示（文本层聚合 1 条 INFO） |
| `RunFullReview` | 聚合以上 8 类确定性检查（BLOCK/WARN/INFO + ledgerId） |

输入支持 `text` 或 `docx_base64`（容器内纯标准库提取段落+表格行）；真实词表由服务端 `BID_AUDIT_PRIVATE_CONFIG` 注入（`/opt/bid-audit-private/private.json`，395 客户 / 92 友商 / 6 废标词 / 3 豁免），skill 侧 `rules/*.json` 同时保留真实审核词表。

## 三、误报经验（来自实践，必须保留）

- 客户名出现在“业绩/曾为/服务过/验收/合作伙伴”语境：不是串稿，应按语境降级为 WARN/提示，而非直接废标。
- 竞品名出现在“合作伙伴/生态”语境：不是串稿但仍有独立性/利益冲突风险，保留 WARN 建议删除或中性化。
- 我方/投标人自身品牌名不按竞品处理（豁免）。
- `响应/应答` 等正文常用词不按错别字/口吻误报；`年青`（年龄/青年语境）等原误报词按上下文抑制；正常「增值税」不按错别字误报（恒等条目已删）。
- `VerifyEvidence` 是字面匹配（忽略空白差异）：模型用语义转述作 claim 会误报 BLOCK，应改用原文逐字片段复核；空 claim/无 source 有明确 INFO/NoSource 提示。
- 视觉核查（原 PDF 渲染图/证书水印/签章页）属人工专项；图片证据与文字层结论必须分开标注，不得由模型凭空生成。多页图先拼 `contact_sheet.py` 联络表整组看。

## 四、正式全量审标（原版技能流程，真实 888 页 PDF 已实测）

1. 输入：投标文件 PDF/DOCX、招标文件/技术需求书文本、PDF 原生核查 JSON（`--pdf-native`）。PDF 来稿由 `scripts/pdf_to_review_proxy.py` 还原为审标中间稿（`review_bid.py` 自动调用）。
2. 运行原版 `scripts/review_bid.py`（S0–S12，如 S0 自检、S2b 错别字、S2c 冗余、S2d 分块通读、S4 `audit_bid_template.py` 单文件模板体检、S8 跨材料复用污染需参考标书），产出底稿、人工待办、覆盖表、执行台账；SKIP 项需用户声明。
3. 逐条填 11 项人工专项（看图项用视觉模型/人工逐页看原 PDF，可用 `contact_sheet.py` 拼联络表；老 `.doc/.wps` 素材用 `extract_ole_images.py` 抽内嵌图；S2d 用 `read_through_check.py` 分块通读并人工判读）。
4. 按 `assets/review-conclusion-template.md` 写 16 节《审核结论.md》。
5. 用 `scripts/render_review_report.py --draft ... --manual ... -o 审核报告.html` 渲染，preflight/台账对账/P0 溯源/样式闸门需 exit 0。
6. 归档：真实标书与真实审核报告不留服务器/仓库，只存服务器外的离线私有位置（本机 gitignore 目录/仓库外压缩包）；服务器与仓库只保留脱敏样例与 demo 报告。

## 五、目录（完整审核子集）

- `references/`：9 份审核判据/参考文档——`bid-review.md`（操作流程方法论）、`bid-review-checks.md`（检查细则）、`bid-review-logic.md`（判定逻辑）、`chains/bid-review.md`（审标链路，核对步数/专项条数）、`templates.md`（废标/评分/Checklist 速查）、`tool-guide.md`（引擎架构与词表真源）、`personnel-evidence.md`（人员证据核查）、`screenshot-evidence-workflow.md`（截图举证核查）、`competitor-comparison-table.md`（竞品对比表口径）。
- `scripts/`：27 个审核/渲染/自检/人工辅助脚本（新增 `server_selfcheck.py` 服务端 S0 自检）——含唯一入口 `review_bid.py`、`audit_bid_template.py`（单文件模板体检 A1/A2/A3/J5 等）、`pdf_to_review_proxy.py`（PDF→审标中间稿）、`contact_sheet.py`、`extract_ole_images.py`、`check_personnel.py`、`check_screenshot_evidence.py`、`check_table_signature.py`、`scan_reuse_contamination.py`、`render_review_report.py`、`report_style_check.py`、`read_through_check.py`、`check_report_toolchain.py` 等。
- `rules/`：5 份真实审核词表——`clients.json`（行业精选 77 + 简称扩展 4 + 全量 254）、`vendors.json`（90 家友商/他厂）、`products.json`（8 组产品线）、`categories.json`（无关品类）、`typo.json`（错别字/标点）；**审核规则保留不脱敏**。
- `assets/`：3 份审核报告模板——16 节结论模板、唯一报告 HTML 模板、样式基准。
- 服务器部署形态：skill 只读挂载在沙箱 `/opt/skill/bidding-tendering/`（脚本 27 个在 `scripts/`，模板在 `assets/`，S2 引擎 `engine/upload-server.js` 用沙箱自带 Node 运行）；S9（docx 结构/排版体检）按「兄弟 skill」路径取 `SKILLS = HERE.parent.parent` → `/opt/skill/docx-safe-edit/scripts/ooxml_structure_check.py` 与 `/opt/skill/docx-toolkit/scripts/docx_audit.py`，这两个体检工具目录与本 skill 同级存放（只读体检模式，不启用 `--fix`）；缺失时 S9 判 FAIL，渲染闸门会拒绝出报告。

详细用法见仓库根 `README.md` 第八章（全部命令已在服务器实测）；正反向回归测试见 `tests/`。
