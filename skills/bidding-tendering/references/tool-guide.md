# BidGuard 标书检查引擎 — 架构与使用指南
<!-- skill-guard:bidding-tendering -->
> ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：references 只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。


> 本文档为 `bidding-tendering` skill 的工具参考，描述本地自动化检查引擎的架构、启动方法、能力边界与常见排查。

## 架构概览

```
bidding-check-workspace.html（5300+ 行，2.2MB 自包含单文件）
  ├─ 浏览器本地引擎（bgLocal）  ← 主引擎，双击即用
  │    ├─ 文件解析：docx/docm（内联 JSZip）、pdf（内联 PDF.js 3.11.174）、txt/md
  │    ├─ 规则引擎：extractCriteria → extractPoints → extractBidSections → findBestSection → matchCriteria
  │    ├─ 合规扫描：scanCompliance（检测竞品/无关客户名称混入）
  │    ├─ 文字硬伤扫描：衍字 / 同音误用 / 双标点 / 成对符号配平（2026-09-10 新增，见下「引擎能力」）
  │    ├─ 销售客户匹配：autoMatchSales / autoMatchClient（飞书映射快照）
  │    └─ 报告库：localStorage（bidguard_reports_v2）
  │
upload-server.js（1457 行，端口 8787）  ← 增强服务（可选）
  ├─ /api/parse-rfp     自动识别项目名/编号/截止时间/预算/招标人
  ├─ /api/check         服务端出报告（与前端 bgLocal 逻辑保持一致）
  ├─ /api/extract-text  文本提取（.doc 旧格式 / PDF>40MB 走服务端更快）
  └─ /api/reports        报告 CRUD
```

**浏览器模式**（默认）：零依赖、双击 HTML 即用、关页面即无。支持 docx/docm/pdf/txt/md。
**服务模式**（增强）：引用本地大文件路径 / PDF>40MB / .doc 旧格式时用，需 `node upload-server.js`。

## 规则真源：`rules/*.json` → 两端注入（2026-10-30 立）

**为什么改**：竞品词表原先存三处（HTML `BG_VENDORS` / `upload-server.js` `SERVER_VENDORS` / Python `VENDORS_FALLBACK`），
各自演化；历史上已出过「服务端 68 / 前端 92」不一致的事故。用户原话：「每次审核的结果都不可控」。

**现在的机制**：

```
skills/bidding-tendering/rules/vendors.json     ← 唯一真源（90 家，含 my_brands_excluded）
        │
        ├── gen-engine-rules.js  →  bidding-check-workspace.html 的 BG_VENDORS
        │                          upload-server.js 的 SERVER_VENDORS
        └── audit_bid_template.py 直接读 json（不再靠正则从 2.2MB HTML 捞）
```

```bash
NODE=$(ls -d ~/.workbuddy/binaries/node/versions/*/bin/node | sort -V | tail -1)
cd ~/WorkBuddy/招投标Skill
"$NODE" gen-engine-rules.js --check    # 审核前：校验两端与真源一致（不一致退码 1）
"$NODE" gen-engine-rules.js            # 改完 rules 后：注入两端（自动备份 *.bak-rules-<时间戳>）
```

**三条纪律**：
1. **改词表只改 `rules/vendors.json`**，然后跑生成器；手改 HTML/JS 会被下次生成覆盖。
2. **报告会自带「词表口径」行**（`audit_bid_template.py` 输出），写明本次用了几家、来自哪份；回落内置表会打 ⚠️ 告警，不再静默降级。
3. 生成器拒绝三种情况：真源缺文件 / 词表为空 / 词表里含我方品牌（`my_brands_excluded`）——避免把自家报成竞品。

**规则真源现状（2026-10-30，5 个文件 → 两端 12 个常量块）**

| 真源文件 | 内容 | 生成的块（HTML / server） |
|---|---|---|
| `vendors.json` | 竞品厂商 90（含我方品牌排除表） | `BG_VENDORS` / `SERVER_VENDORS` |
| `products.json` | 我司产品线 8 组 | `BG_PRODUCTS` / `SERVER_PRODUCTS` + **`BG_QT_KWS`（由 kws 并集派生，不再单独维护）** |
| `clients.json` | 客户：行业精选 77（带 sector+简称）/ 简称扩展 4 / 飞书全量 254 | `BG_CLIENTS` / `BG_CLIENT_ALIAS_EXT` / `SERVER_CLIENT_SALES` |
| `categories.json` | 无关产品品类 23 | `BG_CATEGORIES` / `PRODUCT_CATEGORIES` |
| `typo.json` | 文字硬伤 17（含探针E 3 条） | `typoLib` ×2 |

> 客户三类不是"重复"，是三种用途：行业精选用于按行业扫 + 简称命中，飞书全量用于认客户全称。
> 它们现在**同一份 json 的三个字段**，改一处不会漏另一处。

**审前自检（一条命令，会自愈）**：

```bash
cd ~/WorkBuddy/招投标Skill && "$(ls -d ~/.workbuddy/binaries/node/versions/*/bin/node | sort -V | tail -1)" bidguard-selfcheck.js --fix
```

它依次跑：5 个规则文件齐备 → `gen-engine-rules.js --check`（12 块两端一致，**漂移则自动重跑生成器**）→ `engine-consistency-test.js`（评分链路功能一致）。

**已验证的确定性闭环**（2026-10-30 实测）：

```
改 vendors.json 加一家  → --check 退出码 1（立刻报漂移）
                        → 生成器  → HTML 1 处 / server 1 处 都出现
                        → 撤回复原 → 两端归零、--check 退出码 0
```

**为什么不再需要"双端同改"**：数据类规则全部由生成器注入（改一处即三处生效）；
**逻辑类**（`bgLocal.analyze()` ↔ `/api/check`）仍是两套实现，但由 `engine-consistency-test.js` 守护
（当前 9 个函数签名一致、两组 fixture 输出一致）。**逻辑合并代价远大于收益，用测试守护是更划算的确定性。**

## 启动方法

### 浏览器模式（推荐）
直接双击 `bidding-check-workspace.html`，或用浏览器打开 `file://` 路径。无需任何服务进程。

### 服务模式
```bash
# 铁律①：必须用 node 绝对路径 —— PATH 里没有 node，`node upload-server.js` 必报
#        "No such file or directory"。版本目录名带后缀（22.22.2-2），别照抄 start-server.sh 里的旧路径。
# 铁律②：必须非沙箱 + 后台常驻（沙箱下 macOS 文件选择弹窗被 TCC 拦截；nohup & 会被执行环境回收）
NODE=$(ls -d /Users/liqiang/.workbuddy/binaries/node/versions/*/bin/node 2>/dev/null | sort -V | tail -1)
cd /Users/liqiang/WorkBuddy/招投标Skill
"$NODE" upload-server.js       # 端口 8787；AI 调用用 run_in_background:true 启动
```

访问：http://localhost:8787 （登录 admin / 本地口令，不入库）

### AI 代调流程（推荐，无需人工点页面）
本机可访问文件时，AI 直接用 API 出报告，**不必引导用户点浏览器**：

```bash
PY=/Users/liqiang/.workbuddy/binaries/python/envs/default/bin/python
# 1) 两份 docx 转文本（含表格行，见 scripts/extract_docx_text.py）
$PY ~/.workbuddy/skills/bidding-tendering/scripts/extract_docx_text.py <招标.docx> /tmp/rfp.txt
$PY ~/.workbuddy/skills/bidding-tendering/scripts/extract_docx_text.py <投标.docx> /tmp/bid.txt
# 2) POST /api/check-text（传文本直出完整报告 JSON，不落盘、不存档）
#    payload = {"rfpText":"…","bidText":"…","rfpName":"…","bidName":"…"}
#    报告键：project / summary / p0 / p1 / criteria / covered / products / compliance
```

> `/api/check-text` vs `/api/check`：前者**传文本、纯计算、不存档**（AI 代调首选）；
> 后者读 references.json + 上传目录并**存档**（前端"服务模式"用）。

### 启动排查清单
| 问题 | 原因 | 解决 |
|------|------|------|
| `No such file or directory`（第 1 行就报） | 用了裸 `node`，PATH 无 node；或照抄 start-server.sh 里失效的 `22.22.2` 旧路径 | 用上面的 `ls -d …/versions/*/bin/node \| sort -V \| tail -1` 动态取 |
| 服务几秒就断 / BrokenPipeError | 用了 `nohup &`（子进程被执行环境回收） | 用 `run_in_background: true` 启动（AI 场景必用） |
| 文件选择弹窗无响应 | 沙箱模式 TCC 拦截（-1743） | 非沙箱启动 |
| curl 返回 502 | 走了系统代理 | 加 `--noproxy '*'` |
| criteria 只抽到 1 条 | **竞争性谈判文件 / 非标准评分表格式**，引擎抽不到评分项 | 属引擎已知边界：**人工读原文抽评审办法**（见 `bid-review.md` 评审方式分流） |
| 数据"一改就没" | ROOT 硬编码了临时目录 | 确认 `ROOT = __dirname`（跟随代码位置） |
| 端口占用 | 旧进程未退出 | `/usr/sbin/lsof -nP -iTCP:8787 -sTCP:LISTEN` 检查并 kill |

## 引擎能力

### P0 废标风险
- ★号条款逐条响应核查（`starClauseCovered`：剥离前缀 → 4~8 字滑窗匹配，避免前 6 字误判）
- 资质**按需**检查（仅当招标文件实际要求该资质时才核查）——⚠️ **招标侧触发词必须是证书【专有全称】**，禁泛词：`著作权`会被合同条款"知识产权指…著作权…"命中、`ISO`会被 ISO9001 命中、`20000`会被金额命中、`安全运维/信息安全服务`会被服务描述命中（2026-09-10 国开行实测：裸`著作权`导致误报"招标要求软著证书"，而招标全文根本没这要求）。命中后措辞用「招标文件**提及**…请人工确认是否属强制要求」，不用"可能废标"
- 产品覆盖缺失检测（青藤产品线关键词在投标文件中是否出现）
- 风险表述检测——⚠️ 只列**指向投标人自身资格缺陷**的短语，且用第一人称限定：`我方/我司/本公司无法提供`、`正在办理`、`暂未取得`、`待补充` 等。**禁裸词**`未提供/无法提供/缺失/模糊/待定/无。`：会被引用条款（"如供应商未提供此偏离表…"）与应急预案（"外包无法提供服务时…"）命中，且 `无。` 在简历表里必命中（纯噪声）

### 文字硬伤扫描（2026-09-10 新增，来源：国开行技术标六轮复审经验固化）

关键词扫描抓不到的**三类裸眼盲区**，现由引擎自动拦截。产出 `report.typos`（明细）+ `report.typoCount`，并按类型合并为 `文字硬伤：xxx` 写进 `report.p0`（warn 级）。

| 探针 | 逻辑 | 误报控制 |
|---|---|---|
| **A 错字疫苗库** `typoLib` | 17 类高频错字串逐条 grep（待定→特定、析安全设备、涉及到、作为为、着着、成成果、极其[^重]、风险识[^别]、制做成、执人寿式、…时时间、职能配置、双标点、占位符 + **探针⑤三条见下**） | 几乎零误报，逐条报位置 |
| **B 疑似衍字** | 连续同字扫描 `([\u4e00-\u9fa5])\1` | `DUP_WHITE` 白名单排除词界连字（产产/行行/续续/文文/目目…），仍标「需人工确认」 |
| **C 双标点** | `，，。。、、；；：：！！？？` | 零误报 |
| **D 成对符号配平** | （）【】《》"" 逐段计数比对 | ⚠️ **必须剔除文档编号后再计数**，见下坑 |
| **E 语法搭配型**（2026-09-10 终审新增） | ①句号错位 `(?:满足\|具备\|…\|完成)。[\u4e00-\u9fa5]{2,6}[，,；;]` ②标点混排 `[。，、；：][,;]\|[,;][。，、；：]` ③缺谓语 `(?:帮助\|起到\|…)[\u4e00-\u9fa5]{0,4}(?:连续性\|可靠性\|可用性)` | ⚠️ 句号错位**必须卡「2–6 字后接逗号」**，放宽成「动词+句号+汉字」会误报 9/10（「电话技术支持。在电话支持…」全被误杀） |

**探针 E 的由来（值得记）**：国开行终审实测 3 条语法搭配型硬伤——句号错位（「应用软件满足。平滑移植」）、标点混排（「相关信息。,至少」）、缺谓语（「帮助自身业务连续性」）——**前六轮人工逐句复审 + 原四探针全程漏检**。原因是四探针只看"字/符号级"异常，对语法搭配**结构性失明**。这 3 条偏偏是"评委会直接看到"的低级错误 → 已固化为探针 E 并写入两端（实测该稿仅命中这 3 处、零误报）。**教训：A–D 探针的"零误报"容易让人误以为覆盖完整，实际存在整类盲区。**

**错字库维护铁律**：新逮到的错字串追加进 `typoLib`，**只增不删**，且**前端 `bgLocal.analyze()` 与服务端 `upload-server.js` 两处必须同步**（改一处会导致浏览器模式与服务模式结果不一致）。

**⚠️ 成对符号配平的两个坑（各踩一次，误报 5 处/次）**：
```js
// 正确写法：先剔除编号整体，再计数
let s = line.replace(/（[\d一二三四五六七八九十]+）/g, '');      // 剔除「（1）」
s = s.replace(/(^|[；;：:。、\s])[\d一二三四五六七八九十]+）/g, '$1'); // 剔除「1）」——须锚定行首/句末标点
ca = (s.match(/（/g)||[]).length; cb = (s.match(/）/g)||[]).length;
```
- 坑① 只按「左括号后是数字」排除 → 误杀「（二级）」「（50元以下罚款）」「（一般由黑客…）」
- 坑② 直接删「数字+）」→ 误伤「（7*24）」里的「24）」
- 两者都会让误报数飙到 5 处，收紧后才归零。

### 材料混用三类扫描（2026-09-10 新增，用户口径：会废标）

投标文件中出现【与本次招标无关的客户名称 / 无关厂商 / 无关产品】= 材料混用 → 评审可能认定为响应文件与本项目无关或材料不实 → **废标风险**，一律上报。

| 端 | 位置 | 结构 |
|---|---|---|
| 服务端 | `upload-server.js` → `scanComplianceServer(bid, rfp, projName)` | 返回 `{vendors, clients, products}`，随后由 `analyze()` 按类 push 进 `report.p0` |
| 前端 | `bidding-check-workspace.html` → `scanCompliance(rfpText, bidText, projectInfo)` | 返回**数组** `[{type:'vendor'\|'client'\|'product', name, level, scope?, ctx, sector?, owner?}]`（渲染层 3 处按 type 分组，含导出 HTML 报告 / 页面报告 / 竞品页） |

**词表（两端必须同名同内容，前端加 `BG_` 前缀）**：
- `SERVER_VENDORS` → `BG_VENDORS`（**91 词**，两端取并集；**子串去重只报最长名**；禁放品类词如「工控安全」、禁放我方品牌如「青藤云」〔含"藤云"却被当竞品，靠 `BG_QT_KWS` 兜底豁免才没误报，属隐患，2026-09-10 已剔除〕）
- `CLIENT_ORGS` → `BG_CLIENTS`（77 家金融客户，含简称：工行/农行/建行/交行/招行/中行/邮储/人寿/国寿/太保/人保/招行…）
- `SERVER_CLIENT_SALES` → `window.__CLIENT_SALES__` 的键（**飞书客户全量名单，254 家**）——浏览器版一直靠它扫客户**全称**（"新华人寿保险股份有限公司""中国华融资产管理股份有限公司"），**服务端原缺此表**，导致同份标书前端 12 条 / 服务端 10 条、warn/ok 计数都对不上；2026-09-10 用 `sync-engine-lists.js` 补齐，两端现已逐条一致（2026-10-30 起改由 `gen-engine-rules.js` 从 `rules/clients.json` 生成）
- `PRODUCT_CATEGORIES` → `BG_CATEGORIES`（23 个网安品类：特权账号管理/堡垒机/数据库审计/WAF/蜜罐/零信任/DLP…）
- `CLIENT_ALIAS_EXT` → `BG_CLIENT_ALIAS_EXT`（本项目客户别称展开：国开行/国开/开行/开发银行/CDB）
- `SERVER_PRODUCTS` 的 kws 合集 → `BG_QT_KWS`（青藤自有产品线，命中即豁免）

**三重豁免 + 产品后缀规则**（详细判定逻辑见 `bid-review-checks.md` Step 3.10）：本项目客户 / 业绩案例语境 / 2 字简称需机构语境；产品必须是「品类词 + 产品化后缀」。

**验证金标准 = 正反双向**：真实标书 `danger` 必须为 0（业绩里的客户名判 `ok`）；**同时**注入含真问题的文本必须逐条命中 `danger`。只验零误报不够，会漏掉被改坏的检出能力。

**⚠️ summary 计数必须在所有 p0.push 之后**——本轮踩坑：`analyze()` 里 summary 先算、合规条目后 push → `danger` 计数少 7 条。

**⚠️ 词表一致性由生成器保证，不要手抄**：所有数据类规则只在 `rules/*.json`，`node gen-engine-rules.js` 注入两端 12 个块（方向固定为 **rules → 两端**）。旧的 `sync-engine-lists.js`（HTML→server 反抄）已于 2026-10-30 废止并移入回收站——反抄方向本身就是漂移来源。**改完必须重启服务进程**（源码改动不会热加载），否则会出现「同步了但没生效」。

**⚠️ "词表条目数相等 ≠ 内容相等"**：本轮校验踩坑——用 `split(',')` 粗数两个对象数组的条目数都是 272 却长短不一：`CLIENT_ORGS`/`BG_CLIENTS` 是**对象数组**，必须解析出 `full + kws` 再逐项 diff；厂商表才适合按逗号数。**校验脚本要按数据结构写，别用一把尺子量所有表**。

**⚠️ 两端"条数一致"要通过 p0 逐条 diff 验证，不能只看 danger 数**：本轮真问题正是**danger 两端都是 0**、但 warn/ok 计数不同（前端 12 条 / 服务端 10 条）才暴露的。比对脚本见 `/tmp` 思路：两端各取 `report.p0` → 归一到 `{level, text}` → 双向差集。

**验证方式（改完必做）**：前端引擎可脱离浏览器实测——用 node `vm` 沙箱跑 `bidding-check-workspace.html` 中 `bgLocal` 所在 script 块（DOM API 打桩），再 `bgLocal.analyze(rfp,bid,names)`；`name` 参数须传**文件名数组**（传对象会报 `names.find is not a function`）。两端跑同一份标书应得到**相同条数**。

**⚠️ curl 测本机服务要加 `--noproxy '*'`**：环境里有代理时，`curl http://127.0.0.1:8787/` 会被代理接管并返回 `upstream connect failed: Connection refused (os error 61)`——**这不是服务挂了**，别误判为"同步没生效"。正确写法：`curl -s --noproxy '*' http://127.0.0.1:8787/ -o /tmp/probe.html -w "HTTP %{http_code} %{size_download}\n"`，再用 `grep <title>` 确认返回的是工作台页面（2.26MB）而不是 JSON 错误。

**🚨 审标 grep 必须用 `-E`（BSD grep 的 `\|` 是字面量，不是"或"）——本轮差点误报"素材洁净"**：macOS 自带 BSD grep 在 BRE 下**不支持 `\|` 交替**，`grep "中邮\|北京银行\|光大银行"` 会把它当成字面字符串去匹配 → **永远 0 命中**。表面结果是"素材洁净 ✅"，实际是**根本没扫**。本轮"非本产品线词 / 跨项目客户名"两项检查就是这样先给出了假阴性，改用 `grep -nE "A|B|C"` 重跑后才看到真实命中（微隔离 8 处，全在业绩案例里，属正当）。
**自检纪律：凡"应 0 命中"的检查，若真返回 0，必须用一条已知能命中的词做对照 grep 验证命令本身有效**（本轮正是用 `grep -c "青藤"` 得 11 才确认工具没问题、从而发现交替语法写错）。**"没查出来"和"没查"在输出上长得一样——这是审标最危险的一类假阴性。**

**⚠️ 服务要常驻**：agent 会话里 `run_in_background` 起的进程会被**环境回收**（日志显示 BrokenPipe），会话结束即失联。给用户用的正式启动方式是 `~/WorkBuddy/招投标Skill/start-server.sh`（内含端口占用检测 + node 路径动态探测），**必须以非受限方式启动**，否则 macOS 文件选择弹窗被拦截、上传功能不可用。

### P1 评分标准对照
- **extractCriteria**（4 模式按序匹配）：
  1. 纵向表格（`| 名称 | 分值 | 标准 |` 列格式，检测 `| \d+` ≥3 触发）
  2. PDF 拍平（北京银行型：名称/分组可拆行、合并/拆行修正归组）
  3. 段落线性化（中邮型：`（N分）名称` / `名称（N分）` 内联）
  4. 宽松兜底（旧表格行/内联 `XX方案（N分）`）
- **extractPoints**：从评分标准文本提取要求点（"包括：A、B、C" → ["A","B","C"]）
- **extractBidSections**：按行扫描投标文件，按标题层级（第X章=1, 一、=2, （一）=3, 1.=4）切分章节，边界按"下一个同级或更高级标题"
- **findBestSection**：按字符类型切 token + 2~6 字滑窗 + 强特征词 + 硬门槛（≥1 token 命中标题）
- **matchCriteria**：评分项 → 投标章节定位 + 要求点覆盖匹配（✅/❌ + 覆盖率%）

### 报告渲染（renderAutoReport）
- 总评横幅：风险等级 🔴/🟡/🟢 + 评分标准已定位分值 + 要求点平均覆盖率
- 重点提升项 Top 3（缺失要求点最多/覆盖度最低）
- 废标风险排查（P0）
- 评分项自动比对（P1）
- 评分要求点覆盖（卡片明细：✅/❌ 色标 + 整改指令）
- 递交前最终核对清单（Checklist，自动汇总 🔴/🟡 项）
- 合规扫描（竞品/无关客户名称混入）
- 可导出独立 HTML 报告

### 销售客户匹配
- 飞书「团队项目分配列表/客户管理表」映射快照，内联在 `window.__SALES_CLIENTS__ / __CLIENT_SALES__ / __CLIENT_ALIASES__`
- 招标人/项目名 → `autoMatchSales` 反查销售 → `autoMatchClient` 匹配客户
- 线上表只读不改，定期同步到本地

## 两端一致性铁律

**前端 `bgLocal` 与服务端 `upload-server.js` 的匹配函数必须逐一对齐**——仅凭"镜像过"不可信。以下函数在两端必须保持一致：
- `extractCriteria` / `extractPoints` / `extractBidSections` / `findBestSection` / `matchCriteria`
- `matchRequirement` / `splitToCoreTerms` / `extractQuantity` / `verifyQuantityInBid` / `starClauseCovered`
- `textSnippet` / `scanCompliance`
- **`typoLib` 错字疫苗库 + 文字硬伤五探针（A 错字串 / B 衍字 / C 双标点 / D 符号配平 / E 语法搭配型，含成对符号编号剔除）** ← 2026-09-10 新增·终审扩至五组，两端同步
- **`certRfpKw` 资质触发词表 + `riskWords` 风险词表** ← 2026-09-10 误报治理，两端同步（触发词只放专有全称/第一人称短语）
- **`SERVER_VENDORS`/`BG_VENDORS` + `CLIENT_ORGS`/`BG_CLIENTS` + `SERVER_CLIENT_SALES`/`__CLIENT_SALES__` + `PRODUCT_CATEGORIES`/`BG_CATEGORIES` + `CLIENT_ALIAS_EXT`/`BG_CLIENT_ALIAS_EXT` + `BG_QT_KWS` + `scanComplianceServer`/`scanCompliance`** ← 2026-09-10 材料混用三类扫描，两端同步
- **两端词表生成器 `gen-engine-rules.js`** ← 2026-10-30 取代 `sync-engine-lists.js`；服务端与浏览器端所有规则常量**只由它从 `rules/*.json` 生成**，都不手改

## 🚨 能力同步铁律（用户 2026-09-10 明确要求，长期有效）

**「以后所有的投标审核能力提升都要同步到工作台的引擎，要不每次都要我告诉你」**——凡是给审核引擎加/改能力（新探针、新词表、新判定、误报治理），**必须同时改两处**：

1. **服务端** `~/WorkBuddy/招投标Skill/upload-server.js`（服务模式入口 `POST /api/check-text`）
2. **浏览器版工作台** `~/WorkBuddy/招投标Skill/bidding-check-workspace.html` 的 `bgLocal.analyze()`（双击即用的零依赖模式）

**完成定义（缺一不算完成）**：
- 两端语法校验通过（提取 `<script>` 块 → `node --check`）
- **实跑两端比对，逐条一致**：服务端走 HTTP，前端用 node `vm` 沙箱加载 `bgLocal.analyze()`
- 词表类内容**由 `rules/*.json` 生成**（`node gen-engine-rules.js`，rules → 两端），**不手抄**；改完**重启服务进程**
- **比对要落到 p0 逐条 diff**（双向差集为空才算过）——只看 `danger` 数会被"两端都 0"骗过
- 若渲染层按类型/等级分组（导出报告 / 页面报告 / 竞品页 3 处），新增类别要同步接上，否则命中了也不显示
- 最后跑 `skill_audit.py` 收尾

**不改工作台 = 用户自己跑时仍然查不出来**（本能力首轮就踩过：AI 侧固化完毕但引擎零改动，用户当面指出缺口）。

修改任一端后，用 `diff` 对比确认同步。**改完必须实跑两端比对**（不只 `node --check` 语法）：服务端走 `POST /api/check-text`，前端用 vm 沙箱加载 `bgLocal.analyze()` 跑同一份文本，**两端条目数须逐条一致**——本轮就因测试脚本 `sed` 未生效而误读旧稿，一度误判"两端不一致"。

## 🚨 报告内容同步铁律（用户 2026-10-29 明确要求）

**审核规则/判据一经优化，必须同步优化最终报告输出；不能出现 skill 已改、底稿已改，而报告仍沿用旧结论、旧措辞或旧统计。** 此要求不只限于引擎代码改动：OCR 探针、证据判定、废标/扣分分级、材料要求解释、评分项判断、复审口径任何一项发生变化，都算触发。

### 同步四层（缺一不算完成）

1. **执行层**：检查脚本/工作台生成的底稿输出。确认分类、数字、状态及判据一致；OCR 检索结果不得被转换成事实判决。
2. **知识层**：更新本 `tool-guide.md`（若涉及引擎）及 `bid-review.md` 对应规则；在 `SKILL.md` 登记短指针，避免只改长参考文档而会话入口仍旧。
3. **生成层**：更新本轮使用的报告生成器、模板填充逻辑或报告手写规范。若由 AI 手工组报告，也必须以最新判据重写对应章节，不能仅改脚本/reference。
4. **交付层**：核对最终 HTML/PDF/Markdown 报告的结论、颜色/后果等级、整改动作、统计数字与证据原文；复审稿保留首版并加入「相对上一版」对照（已清零/部分修正/未动），除非用户明确要求覆盖。

### 完成闸门

- 按「招标要求 → 我方事实 → OCR/引擎检索提示 → 后果 → 整改动作」顺序复核；结论先于过程。
- 对每个本轮改动点，做**规则→底稿→报告**三方对照：关键句/分类/数字应一致，旧判词与旧统计不得残留。检索旧措辞时需人工区分历史教训引用和现行结论，历史引用可留但须清楚标为旧版误判。
- 报告继续通过 `report_style_check.py`；样式通过不代表内容对齐，必须另做内容核对。
- 留下判例和工作区日记；通过 `closeout.py --level mid --skill bidding-tendering` 及 `memory_gate.py --skill bidding-tendering --drift`。

**本次反例**：探针将「逃逸行为」切成「逃逸行」，把配有 6 张图的容器逃逸条款误列为 OCR 未命中；只修探针或参考文档而不修最终报告仍会对用户输出旧误判。修复后以图 205–210、OCR 可读告警与行为描述为证；OCR 未命中只能写成检索提示，不代表缺图或缺证。

## 限制与边界

- PDF > 40MB：浏览器模式提示转服务模式
- 超大 docx：浏览器模式较慢（JSZip 同步解压）
- .doc 旧格式：浏览器无法解析（需服务端 `antiword` 或 LibreOffice 转换后处理）
- 引擎匹配为**启发式**，存在漏/误；🔴 danger 项与"未找到章节"的评分项须人工复核
- 报告里的"预估得分/覆盖率"是信号不是结论，最终得分由评审决定

## Python 环境

`upload-server.js` 调用 Python 做 PDF 文本提取，必须用 venv：
```
PYTHON = /Users/liqiang/.workbuddy/binaries/python/envs/default/bin/python3
```
pypdf 只装在此 venv；裸 managed python 无 pypdf，PDF 会静默提取失败。装包：
```bash
/Users/liqiang/.workbuddy/binaries/python/envs/default/bin/pip install <pkg>
```

## 全角字符丢失防护

工具链路会静默丢失部分全角字符（实测丢失：点 `点` U+70B9；偶发：全角括号/分号）。
- **对策**：JS 正则中关键全角字符一律写 `\uXXXX` 转义
- **校验**：写完代码用 Python 校验目标字符 count 是否达标
- **症状**：正则匹配不到 → 解析异常（如截止时间 14:00 变 09:00）
