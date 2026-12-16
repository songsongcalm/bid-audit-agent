# 标书审核 Agent（bid-audit-agent）

基于 `agent-compose` + `OctoBus` 的可自动运行标书审核 Agent：每天定时或手动触发，读取待审投标文件，经 OctoBus 网关调用确定性审核能力，由模型做语境研判，输出附原文证据与 ledgerId 的审核报告；审核完成后自动清理服务器上留存的源文件，只保留报告。

> **授权与使用边界**：仅限考核评估用途，**禁止商用**、再分发或生产部署，详见根目录 `LICENSE`。仓库与服务器演示环境不含真实投标文件与真实审核报告；审核用客户/竞品/废标词表属于检查规则（不是标书/报告内容），仓库 `skills/bidding-tendering/rules/*.json` 与服务器审核规则同源保留、不脱敏。仓库与服务器部署同一份**完整审核子集** skill（46 文件逐字节一致：审核脚本、判据文档、报告模板、规则词表同源），不含写标书等写链能力；原完整 skill 仅保留在本机开发环境，不部署、不入库。

> **运行环境与登录信息（考核交付物②）**：**登录地址 `60.205.190.4`｜用户名 `root`｜SSH 端口 `22`**。登录方式为 SSH 公钥登录：考官公钥按考核说明写入服务器 `/root/.ssh/authorized_keys`（公钥由考官提供；仓库不保存任何密码、私钥或 API Key）。`agent-compose`（`127.0.0.1:7410`）与 `OctoBus`（`127.0.0.1:9000`）只监听本机回环、不对公网发布；SSH 登录后按 §八 的命令即可核验项目、触发器、能力集、显式方法与审计日志。
>
> **考核要求对照（交付物①/② 与 §3.4 / §5）**：
>
> | 考核要求 | 本仓库 / 服务器对应 | 位置 |
> |---|---|---|
> | GitHub 仓库含全部源码、配置、知识与规则文件 | `agent-compose.yml`、`octobus-service/`、`skills/bidding-tendering/`（46 文件 = `SKILL.md` + 27 脚本 + 9 判据文档 + 5 规则词表 + 3 模板 + 引擎）、`ops/`、`tests/`、`docs/`、`workspace/` | §二、§三、§四；`git ls-files` |
> | README：部署说明 | 部署步骤、运行状态、逐条验收命令与实测输出 | §三、§七、§八 |
> | README：设计说明 | 模型/脚本分工、为什么经 OctoBus、10 个能力方法与边界、知识与判据 | §四 |
> | README：实施过程中遇到的问题及处理方式 | 24 条真实问题记录（现象 → 定位 → 处理 → 验证） | §五 |
> | 不得含明文密钥，凭据一律以环境变量占位 | `.env.example` 只含占位值；真实 `.env` 被 `.gitignore` 排除；模型 Key 仅注入 daemon 环境；仓库工作树与 git 历史扫描 0 命中 | §三 0)、§六 |
> | 自拟课题在 README 说明场景与预期价值 | 标书合规/材料混用自动审核（安全运营方向）：场景、预期价值、边界 | §一 |
> | 服务端口暴露范围与鉴权 | 控制面 Bearer Token（无 token 返回 401）；OctoBus `IncludeAllMethods=false` 显式 10 方法；两者只绑 `127.0.0.1`；安全组仅开放 SSH 22 | §二、§四、§8.7 |
> | 知识实质性（§5.2 四正五反口径） | 具体可执行判据、失效与误判经验、真实数据提炼、非显然取舍、规则 → 代码消费点 | §四「知识与判据」 |
> | 交付前五项自检 | 重启自恢复、项目/触发器与能力集可查、至少一轮完整运行留痕、仓库无明文密钥；考官公钥由考官提供后写入 `authorized_keys` | §七、§8.0、`docs/部署状态-服务器实测.md` 第十三节 |

## 一、场景与预期价值（自拟课题说明）

本课题自拟为「投标文件合规与材料混用自动审核」，属**安全运营（投标合规审核）**方向，服务于安全厂商售前/交付团队的投标前检查。仓库与服务器演示环境只用脱敏样例验证，不含真实标书与报告内容。

### 场景

- 安全厂商售前/交付团队在投标文件提交前，对照招标文件/技术需求书检查：客户名/竞品名残留、废标风险（密封/盖章/截止时间）、错别字、正偏离、无出处表述、文字冗余、应答口吻/举证悬空、结论证据链。
- 单份标书体量大（开发阶段实测真实标书 888 页、115MB 级），人工逐项核对耗时且易漏；不同人/不同轮次口径不一致；审核结论缺少可追溯的原文证据。
- 手工对话框审核不可复跑、不可审计，无法证明「调用了哪些检查、依据哪条规则、命中了哪一行」。

### 预期价值

- **自动初筛 + 语境研判**：确定性检查（词表命中、截止日期计算、正则/标点、偏离表解析、原文包含校验）由脚本 / OctoBus 能力完成，每次结果一致；模型只做语境判断、定级与整改建议整合。实测真实标书全量链路：引擎阶段 13.4 秒、模型判读 615.6 秒，产出 53,346 B HTML 报告（§七）。
- **降低废标与串稿风险**：覆盖客户/竞品名残留、截止/密封/盖章、正偏离待核、无出处表述、错别字/标点、口吻/举证悬空等高频问题，输出可定位到行/节/表的整改清单与原文证据。
- **可审计、可复跑**：所有能力调用经 OctoBus 网关并写审计日志（`grpc_code: OK`），关键结论带 `ledgerId` 并经 `VerifyEvidence` 回原文校验；触发、运行记录、报告产出与源文件清理全链路留痕。
- **数据最小化**：审核完成后自动清理服务器上的已审源文件，只保留报告；仓库与服务器不含真实标书正文与真实审核报告内容。

### 边界

- 只做审核，不含写标书、写技术需求书、立项报告、点对点应答生成、材料入库等能力；**审核用客户/竞品/废标词表是规则清单，不脱敏**（仓库与服务器 `skills/bidding-tendering/rules/*.json` 同源同版本；服务器 OctoBus 另注入 `/opt/bid-audit-private/private.json`）；真实标书源文件审核完成后自动清理；真实标书与真实审核报告已移出服务器与仓库（仅存本机仓库外私有归档），服务器只保留脱敏样例与基于样例的演示报告。

## 二、技术架构

| 组件 | 来源（官方） | 本仓库文件 / 部署配置 |
|---|---|---|
| agent-compose daemon | `github.com/chaitin/agent-compose`<br>`ghcr.io/chaitin/agent-compose` | `agent-compose.yml`（project + agent + cron trigger） |
| agent-compose guest | `ghcr.io/chaitin/agent-compose-guest` | Agent 运行沙箱（内置 opencode CLI） |
| OctoBus daemon | `github.com/chaitin/OctoBus`<br>`ghcr.io/chaitin/octobus` | `setup-octobus.sh`（三层链路配置） |
| 能力服务包 | Node.js gRPC 包（官方 `@chaitin-ai/octobus-sdk`） | `octobus-service/bid-audit/` |
| 审核规则 / 词表 | 自建（审核规则清单，不脱敏） | 仓库与服务器 `skills/bidding-tendering/rules/*.json`（同源同版本）与 `references/` 审核判据；服务器 OctoBus 另注入私有词表 `/opt/bid-audit-private/private.json`（不入库） |
| 样例与调用脚本 | 自建 | `workspace/sample_bid.txt`、`workspace/octobus_call.py` |
| 源文件自动清理 | 宿主机 cron + Python 脚本 | `ops/cleanup_sources.py`、`ops/setup_cleanup_cron.sh` |

**端口（只绑 127.0.0.1，不对公网）**：

- agent-compose：`127.0.0.1:7410`（Bearer Token 鉴权）
- OctoBus：`127.0.0.1:9000`（admin/gRPC/Connect/MCP）
- 安全组只开放 SSH 22 给指定来源

**模型接入（来自官方 README）**：

- daemon 环境变量一次性配置模型凭据（真实 Key 只在 daemon，绝不进 guest）：`LLM_API_ENDPOINT=https://api.deepseek.com`、`LLM_API_PROTOCOL=chat_completions`、`LLM_API_KEY=...`、`LLM_MODEL=deepseek-flash`
- 设置 `AGENT_COMPOSE_RUNTIME_BASE_URL=http://agent-compose-daemon:7410`，guest 经 Runtime LLM Facade 取 scoped token
- Agent 使用 `provider: opencode` + `model: deepseek/deepseek-flash`（OpenCode 走自定义 provider 的 `chat_completions` 直通路径，bash 工具调用闭环正常）

## 三、部署步骤（已在服务器实测）

### 前置

1. 云服务器：2核4G 及以上 / 40G+ / Ubuntu 22.04 或 24.04 / Docker + docker compose / 公网出站
2. 官方镜像：`ghcr.io/chaitin/agent-compose`、`ghcr.io/chaitin/agent-compose-guest`、`ghcr.io/chaitin/octobus`
3. 模型 API Key（DeepSeek）
4. 考官 SSH 公钥写入 `~/.ssh/authorized_keys`（`chmod 600`；登录信息见文首）

### 0) 凭据与环境变量（全部以环境变量占位，真实值不入库）

仓库只提供 `.env.example` 模板（占位值），复制为 `.env` 并填入真实值后执行 `set -a; . ./.env; set +a` 再运行下方 `docker run`；`.env` 已被 `.gitignore` 排除，**仓库内不存在任何明文密钥**。

| 变量（`.env.example`） | 用途 | 传递到容器 |
|---|---|---|
| `MODEL_PROVIDER` / `MODEL_API_KEY` / `MODEL_BASE_URL` | 模型服务商、Key、端点（DeepSeek） | 仅 daemon：`LLM_API_ENDPOINT` / `LLM_API_PROTOCOL` / `LLM_API_KEY`（由 `.env` 的 `MODEL_*` 传入），真实 Key 不进 guest |
| `AGENT_COMPOSE_AUTH_TOKEN` | agent-compose 控制面 Bearer Token | `docker run -e AGENT_COMPOSE_AUTH_TOKEN` |
| `OCTOBUS_ADMIN_TOKEN` | OctoBus 管理令牌（`setup-octobus.sh` 读取） | 容器内变量名 `OCTOBUS_BOOTSTRAP_ADMIN_TOKEN`（用于 `octobus` CLI） |
| `OCTOBUS_ADDR` | OctoBus 地址（默认 `http://127.0.0.1:9000`） | daemon Settings API / 宿主机 CLI |
| `HTTP_LISTEN` | daemon 容器内监听地址（`0.0.0.0:7410`，仅绑定宿主机回环） | `docker run -e HTTP_LISTEN` |
| `BID_AUDIT_PRIVATE_CONFIG` | OctoBus 私有词表路径（`/opt/private/private.json`） | `docker run -e BID_AUDIT_PRIVATE_CONFIG` |

### 1) 启动 agent-compose daemon（restart:always，控制面鉴权）

```bash
docker network create bid-audit-net
docker run -d --name agent-compose-daemon --restart always \
  --network bid-audit-net \
  -p 127.0.0.1:7410:7410 \
  -e AGENT_COMPOSE_AUTH_TOKEN="$AGENT_COMPOSE_AUTH_TOKEN" \
  -e HTTP_LISTEN=0.0.0.0:7410 \
  -e AGENT_COMPOSE_RUNTIME_BASE_URL=http://agent-compose-daemon:7410 \
  -e LLM_API_ENDPOINT="${MODEL_BASE_URL:-https://api.deepseek.com}" \
  -e LLM_API_PROTOCOL=chat_completions \
  -e LLM_API_KEY="$MODEL_API_KEY" \
  -e LLM_MODEL=deepseek-flash \
  -e CAP_GRPC_LISTEN=0.0.0.0:7411 \
  -e CAP_GRPC_TARGET=agent-compose-daemon:7411 \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v /opt/agent-compose-data:/data \
  ghcr.io/chaitin/agent-compose:latest
```

在 daemon 容器内配置 CLI 登录：`agent-compose --host http://127.0.0.1:7410 auth login --token "$AGENT_COMPOSE_AUTH_TOKEN"`。

### 2) 启动 OctoBus daemon（127.0.0.1:9000，数据卷挂 `/var/lib/octobus`）

```bash
mkdir -p /opt/octobus-data /opt/bid-audit-private
# 数据目录需属主为容器内 octobus 用户（镜像 uid=999）
chown -R 999:999 /opt/octobus-data

docker run -d --name octobus --restart always \
  --network bid-audit-net \
  -p 127.0.0.1:9000:9000 \
  -e OCTOBUS_BOOTSTRAP_ADMIN_TOKEN="$OCTOBUS_ADMIN_TOKEN" \
  -e OCTOBUS_ADDR=0.0.0.0:9000 \
  -e OCTOBUS_DATA_DIR=/var/lib/octobus \
  -e BID_AUDIT_PRIVATE_CONFIG=/opt/private/private.json \
  -v /opt/octobus-data:/var/lib/octobus \
  -v /opt/bid-audit-private:/opt/private:ro \
  ghcr.io/chaitin/octobus:latest
```

### 3) 配置 OctoBus 三层链路（service → instance → capset → 显式选方法）

```bash
export OCTOBUS_ADMIN_TOKEN=...
bash setup-octobus.sh ./octobus-service/bid-audit
```

### 4) 配置 daemon-wide Capability Gateway（连接 daemon 与 OctoBus）

通过 Settings API（Connect RPC）：

```bash
POST http://127.0.0.1:7410/agentcompose.v2.SettingsService/UpdateCapabilityGatewayConfig
Authorization: Bearer $AGENT_COMPOSE_AUTH_TOKEN
{"addr":"http://octobus:9000","token":"$OCTOBUS_ADMIN_TOKEN"}
```

### 5) 应用项目 + 触发运行

```bash
agent-compose --host http://127.0.0.1:7410 -f /data/bid-audit-agent/agent-compose.yml up
# 手动触发一次完整审核
agent-compose --host http://127.0.0.1:7410 -f /data/bid-audit-agent/agent-compose.yml \
  run bid_auditor -d --prompt "请按工作区里的样例标书执行完整标书审核流程，输出 Markdown 审核报告。"
# 或手动触发定时任务
agent-compose --host http://127.0.0.1:7410 -f /data/bid-audit-agent/agent-compose.yml \
  scheduler trigger bid_auditor daily-bid-audit
```

### 6) 安装源文件自动清理定时任务

```bash
# 在仓库目录执行（安装脚本到 /opt/bid-audit/cleanup_sources.py 并写入 root crontab）
sudo bash ops/setup_cleanup_cron.sh
```

会在 root crontab 增加一条任务（幂等，可重复执行）：每天 00:00 清理已审核源文件，调用 `/usr/bin/python3 /opt/bid-audit/cleanup_sources.py --apply --only-reviewed`，日志 `/opt/bid-audit/cleanup.log`。全量审核可能持续超过 10 分钟，因此不做高频定时；审核中的新文件不会被删（只删早于最近一次成功审核完成的文件），需要立即清理可手动执行 §8.10 的命令。

> skill 目录说明：`agent-compose.yml` 配置 `skills: ./skills/bidding-tendering`，目录名必须与 `SKILL.md` frontmatter `name: bidding-tendering` 一致（否则触发报 `skill name mismatch`）。仓库与服务器使用同一份 `skills/bidding-tendering/`（**完整审核子集**，46 文件 = `SKILL.md` + 27 scripts + 9 references + 5 rules + 3 assets + `engine/upload-server.js`，md5 逐字节一致）；`rules/*.json` 为真实审核规则词表（不脱敏）。**服务器与仓库均不包含写标书/需求书/立项等写链文件**；原完整 `bidding-tendering` skill（68 文件）只保留在本机开发环境，不部署、不入库。
>
> 沙箱挂载：`agent-compose.yml` 另挂 `./skills:/opt/skill:ro`（只读）——`/opt/skill/bidding-tendering/scripts/` 是 27 个审核脚本（`review_bid.py` 唯一入口等），`/opt/skill/bidding-tendering/engine/upload-server.js` 是 S2 确定性引擎（沙箱自带 `/usr/bin/node` 运行），`/opt/skill/docx-safe-edit/`、`/opt/skill/docx-toolkit/` 是 S9（docx 结构/排版体检）依赖的两个体检工具目录。`review_bid.py` 的 S9 按「兄弟 skill」路径查找（`SKILLS = HERE.parent.parent`），缺这两个目录时 S9 判 FAIL、渲染闸门拒绝出报告——全量审核在服务器上必须补齐，详见 §8.13.5。

完整逐条验证命令、预期输出、报告查看/下载、清理机制见 **第八章**；部署验证记录见 `docs/部署状态-服务器实测.md`，样例报告与审计日志见 `docs/evidence/`。

## 四、设计说明

### 模型 + 脚本分工

- **脚本 / 能力服务包**做确定性计算：关键词命中、字符位置、命中上下文、错别字/衍字/标点、正偏离待核、无出处表述、文字冗余、应答口吻、证据是否在原文里、截止时间是否已过——每次结果一致。
- **模型**做语境判断：命中项是真风险还是误报、风险等级、是否需人工确认、整合成审核报告与整改建议。
- **证据链**：模型不得直接生成未经核验的结论——每条关键结论经 `VerifyEvidence` 回原文校验并带 ledgerId。
- 实测例子：样例标书中“示例客户甲”命中 CheckClientName，但服务包按语境界面判为业绩语境 → 降级 WARN；模型确认为误报并建议脱敏；“未按规定密封/未加盖公章”判为真实废标风险；“投标截止时间 2026-12-10”经日期计算判为已过期。
- **输入支持**：`text` 纯文本或 `docx_base64`（服务包内 `docx_to_text.py` 用标准库提取段落+表格行，无需 python-docx）。

### 知识与判据（对应考核说明 §5.2 知识实质性口径）

> 口径：**词表是配置（标识清单/字段映射），不构成方法论**；构成实质经验的是下面这些「可执行判据 + 失效/误判经验 + 真实数据提炼 + 非显然取舍」，以及它们在代码流程中的实际消费点。每条判据都标出所在文件/函数/规则 ID，便于直接核对代码。

#### 1) 具体可执行判据（阈值 / 特征串 / 可判别条件）

| 判据 | 可执行条件（代码事实） | 代码消费点 |
|---|---|---|
| A1 竞品/他厂名 | 90 家词表；命中行含 `业绩`、`案例`、`项目经验`、`合同名称`、`甲方`、`乙方`、`授权`、`代理`、`联合体`、`分包`、`竞品`、`友商`、`对比`、`对标`、`集成商`、`原厂` 等语境词 → 豁免；表格行命中单元格落在「合同名称/业绩/甲方」列 → 豁免；**被豁免命中逐条进报告，不静默丢弃** | `scripts/audit_bid_template.py`（A1 段 `A1_EXEMPT_CTX` / `exempt_table_cells`）；`octobus-service/bid-audit/bin/bid-audit.js` `CheckCompetitor` |
| A2 其他客户名 | 合并词表 `rules/clients.json`（行业精选 77 + 简称扩展 4 + 全量 254，合并去重 393 条）；命中行含 `业绩`、`案例`、`项目经验`、`职务` 等语境 → 豁免；一行 `项目` ≥2 次视为业绩/简历表 → 豁免；自身品牌/授权客户豁免 | `scripts/audit_bid_template.py`（A2 段）；`bin/bid-audit.js` `CheckClientName`（服务端私有词表 395 条，业绩语境降级 WARN） |
| 截止时间过期 | 支持 `投标/响应/递交/提交/报价截止时间` 或 `截止日期` + `2026年12月10日` / `2026-12-10` / `2026/12/10` 三种日期写法；**按北京时间 UTC+8 显式换算** `Date.UTC(y, mo-1, d, hh-8, mm, 59)`，早于当前时间 → BLOCK；非法日期（如 2 月 31 日）不误报 | `bin/bid-audit.js` `CheckFatalRisk`（日期解析段） |
| 错别字/文字硬伤 | ① `TYPO_VACCINE` 34 对高置信单向「错误形态」；② `TYPO_WHITE` 67 个叠词白名单；③ `TYPO_BOUNDARY_FP` 130 个 PDF 换行词边界噪声字；④ `rules/typo.json` 17 条正则（探针 E：句号错位/标点混排/缺谓语，双标点/占位符/衍字等）；⑤ `X→X` 恒等条目一律过滤 | `scripts/check_typos.py`（`TYPO_VACCINE`、`TYPO_WHITE`、`TYPO_BOUNDARY_FP`、`load_typo_rules()`）；`engine/upload-server.js` `typoLib`（同源 17 条，S0 自检校验一致） |
| 正偏离 | 只认**偏离表行**中判定列命中「正偏离」且不含「不满足/无偏离/负偏离」的行；解析招标/投标参数项并拆分，输出 `extra_params` 待核，不把正文宣传语「优于」当正偏离 | `scripts/check_positive_deviation.py`（`rows` 解析）；OctoBus `CheckPositiveDeviation` |
| 无出处表述 | 从投标文本抽承诺性/指标性表述，逐项在招标文本中做包含核验；**未提供 `tender_text` 返回 `Skipped INFO` 跳过，不臆造结论** | `scripts/check_unsourced_terms.py`；OctoBus `CheckUnsourcedTerms` |
| 文字冗余/改稿 diff | 单稿：叠字/词重复/残句/符号失配；双稿：段级增删/整段删除；正文重复按阈值输出候选 | `scripts/check_revision_diff.py`；OctoBus `CheckRedundancy` |
| 应答口吻/举证悬空 | T1 义务动词正则（主体错位；白名单 `所[需]`、`需求`、`需要`、`必[需须]` 按命中前 2 字~后 1 字窗口判定）；T2「证明材料如下」辖域内 0 图；聚合为 INFO，不逐条刷屏 | `scripts/check_response_tone.py`（`TONE_WHITELIST`、`CLAIM_KW`）；`bin/bid-audit.js` `CheckResponseTone` |
| 结论证据链 | `VerifyEvidence`：claim 必须逐字出现在 `source_text`（忽略空白差异）；claim 为空 → `INFO` 未执行；`source_text` 为空 → `BLOCK/NoSource` 缺证据；不命中 → 提示回原文摘逐字片段 | `bin/bid-audit.js` `VerifyEvidence`（JS 原生） |
| 空输入 | 所有文本类方法与 `RunFullReview` 在 `text`/`docx_base64` 为空或提取为空时返回 `Input/Empty` INFO 与 summary「输入为空，未执行检查」；不返回 0 命中假装「通过」 | `bin/bid-audit.js`（统一入口守卫） |

#### 2) 失效与误判经验（真实踩过并已修复）

- **竞品名在业绩/合同语境误报**：一次真实审核报出 8 条「奇安信」，全部是业绩表里的合同甲方/乙方（判例 `C-20261103-06`，用户当场判误报）。修复：命中先看语境，业绩/合同/授权语境豁免并列入「已豁免 N 处」清单；只有方案正文、宣传对比、无关章节才算串稿。
- **客户名在简历/业绩表连列误报**：国开行实测 19 条误报——团队简历表一行连列多个项目是正当的。修复：一行 `项目` ≥2 次视为业绩表豁免；`EXEMPT_CTX` 增加 `职务`。
- **错别字疫苗恒等条目**：`TYPO_VACCINE` 曾同时存在 `增殖税→增值税` 与 `增值税→增值税`，导致所有正常「增值税」命中；修复：删除恒等条目 + 服务层 `X→X` 过滤 + 回归用例。
- **口吻白名单作用域**：`TONE_WHITELIST` 只对命中片段本身 search，导致「我司需要提供」「系统必须支持」误报；修复：看命中前 2 字~后 1 字窗口再匹配白名单。
- **截止时间时区漏报（漏报级）**：容器 UTC 把北京时间截止时间晚算 8 小时（北京时间 09:00 截止、10:00 审核仍判未到期）；修复：显式 UTC+8 换算 + 日期合法性校验（2 月 31 日不报）。
- **PDF 抽取叠字假阳性**：PDF 按行切分后相邻词同字（符合+合规、执行+行为等）被 `(.)\1` 误判；三份投标 PDF 实测叠字探针命中 100% 落在 `TYPO_BOUNDARY_FP` 集合 → 整体豁免。
- **VerifyEvidence 空输入误判**：claim 为空直接判「疑似凭空生成」，把参数缺失当模型造假；修复：空 claim → INFO，无 source → BLOCK/NoSource，原文包含忽略空白差异。
- **空输入 fail-open**：文本为空时返回 0 命中被误读为「检查通过」；修复：统一 `Input/Empty` INFO + summary 明示未执行。

#### 3) 源自真实数据的提炼（不是拍脑袋权重）

- 规则词表来自真实审核台账与客户清单：客户 77（行业精选）+ 4（简称扩展）+ 254（全量客户名单），合并去重 393 个关键词；他厂/竞品 90 家（含我方品牌排除表 6 个）；我司产品线 8 组；无关品类 23 类；文字硬伤 17 条正则 + 疫苗 34 对。**这些是候选检查清单（配置）**，真正决定质量的是上面的判据与误报抑制。
- 错别字疫苗与边界噪声来自真实投标文档样本：疫苗只收「错误形态几乎必错」的单向对（明确不收「权利/权力」「化装/化妆」这类语境歧义词）；`TYPO_BOUNDARY_FP` 来自三份投标 PDF 实测（叠字探针命中 100% 落入该集合）。
- 全量审核流程统计来自真实 888 页标书：`review_bid.py` 18/19 步完成（S8 因缺历史稿按声明跳过）、S2d 分块通读 129/129 块产出候选 150 条；最终报告 42,428 字节、整改清单 11 条（开发阶段）；2026-12-16 端到端复跑：结论 17 节、整改清单 13 条（P0 2 / P1 4 / 提示 3 / 合规 4）、报告 53,346 字节。
- 能力调用频次用于验证网关确实被真实调用而非摆设：审计日志中 `VerifyEvidence` 192 次、`RunFullReview` 4 次、各 `Check*` 1 次以上（随运行次数增长），全部 `grpc_code: OK`。

#### 4) 存在非显然的取舍

- **业绩语境的客户/竞品名不是直接放过，也不是一律 BLOCK**：降级 WARN + 逐条列出「已豁免」让复核可推翻；原因是这类命中在真实标书里绝大多数是合法业绩举证（实测 8 条/19 条误报），一律废标会淹没真问题。
- **正偏离只认偏离表行**：正文「优于/领先」等宣传语误报率过高，宁可漏掉宣传语，也不把非偏离表表述当正偏离结论；输出「待核」而非直接判定成立。
- **缺招标文件时无出处检查显式跳过**：`CheckUnsourcedTerms` 没有 `tender_text` 返回 `Skipped INFO`，宁可不判定，也不凭空生成「无出处」结论。
- **视觉/版式与文字层分开**：图片/截图/证书水印/逐张看图属人工或视觉专项，文本层只给「视觉/原件复核待人工」；模型提示词明确禁止写「已看图」。原因是文本层无法验证图像内容，混在一起会制造无法核验的结论。
- **空输入返回「未执行」而不是「0 命中通过」**：把 fail-open 改成显式 INFO，避免空文件/提取失败被当成合规。
- **模型不直接产出未核验结论**：模型只做语境研判与整合建议，关键结论必须带 `ledgerId` 并经 `VerifyEvidence` 回原文校验；这是「结论有证据支撑」的硬闸门。
- **词表（配置）与方法论（判据）的边界**：字段映射、枚举转换、客户/厂商名称清单属于配置；误报语境豁免、截止时间换算、正偏离只认偏离表行、空输入/缺证据处理、定级与人工确认边界才是知识。仓库把两者分开：`rules/*.json` 是配置真源，判据逻辑在 `scripts/` 与 `bin/bid-audit.js`。

#### 5) 声明的规则 → 代码实际消费点（对应「声明的规则未被实际使用」扣分项）

| 规则/知识文件 | 代码消费点（可核对） |
|---|---|
| `rules/vendors.json`（90 家） | `scripts/audit_bid_template.py` `_load_rules_vendors()` 直接读取 → A1 检查；`engine/upload-server.js` `SERVER_VENDORS` 由 S0 自检校验一致 |
| `rules/clients.json`（77+4+254） | `scripts/audit_bid_template.py` `_load_rules_clients()` 合并 393 词直接读取 → A2 检查；`SERVER_CLIENT_SALES` 由自检校验一致 |
| `rules/products.json`（8 组） | `engine/upload-server.js` `SERVER_PRODUCTS` → `detectProducts()`；自检校验一致 |
| `rules/categories.json`（23 类） | `engine/upload-server.js` `PRODUCT_CATEGORIES` → 材料混用 A3 检测（品类词 + 产品化后缀才算，能力词不报）；自检校验一致 |
| `rules/typo.json`（17 条正则） | `scripts/check_typos.py` `load_typo_rules()` 直接读取；`engine/upload-server.js` `typoLib`（同源），自检校验一致 |
| `rules/*.json` 全部 5 份 | `scripts/server_selfcheck.py`（S0，审核前必跑）：校验解析/非空 + 与引擎内联表逐项一致，实测「规则 5/5 可解析｜引擎内联表同步 5/5」，不一致 EXIT 1 |
| `references/*.md` 审核判据 | `skills/bidding-tendering/SKILL.md` 流程步骤引用；全量审核由 `review_bid.py` 编排到 S0–S12，渲染闸门 `render_review_report.py` 强制覆盖表/人工专项/台账对账 |
| OctoBus 私有词表 `/opt/bid-audit-private/private.json`（395/92/6/3） | `octobus-service/bid-audit/bin/bid-audit.js` 通过 `BID_AUDIT_PRIVATE_CONFIG` 读取，10 个 RPC 实际使用 |

**自检方式（移除该知识后输出是否变化）**：移除词表 → `CheckClientName`/`CheckCompetitor` 命中归零；移除语境豁免 → 真实标书重新出现 8 条/19 条误报；移除 `TYPO_BOUNDARY_FP` → PDF 叠字探针 100% 变成误报；移除 UTC+8 换算 → 截止时间过期漏报 8 小时；移除 `VerifyEvidence` → 模型结论无法回原文校验。每项判据都会改变输出，不是装饰性文档。

### 为什么经 OctoBus 网关

不经网关直调后端会绕过鉴权与审计：谁调的、何时调的、调了什么都追不到；后端端口暴露还会扩大攻击面，且缺少统一限流与白名单。  
**网关 = 可配置的能力白名单**：capset `bid-audit-agent` 用 `--no-all-methods` + 显式选择 10 个方法，未暴露的方法无法调用；每次调用写审计日志。

### 能力清单与边界（10 个 gRPC 方法，全部实现并显式暴露）

| 方法 | 类型 | 判据/实现 |
|---|---|---|
| `CheckClientName` | JS 原生 | 私有客户名词表 + 业绩/案例语境降级（命中在“曾为/服务过/验收/合作伙伴”语境 → WARN 并说明疑似合理提及） |
| `CheckCompetitor` | JS 原生 | 私有竞品/他厂词表 + 合作/生态语境说明（建议删除或中性化） |
| `CheckFatalRisk` | JS 原生 | 废标词表（未按规定密封/未加盖公章/逾期送达等）+ **投标截止日期计算**（早于当前时间 → BLOCK） |
| `VerifyEvidence` | JS 原生 | 原文包含性校验（忽略空白差异）：claim 不在 source_text 中 → BLOCK「疑似模型凭空生成」；claim 为空 → INFO 跳过；source_text 为空 → BLOCK/NoSource 无证据支撑 |
| `CheckTypos` | 原脚本接入 | 容器内 python3 执行 `skills/bidding-tendering/scripts/check_typos.py`（同音误用/衍字/双标点/符号不配平/标点混排） |
| `CheckPositiveDeviation` | 原脚本接入 | `skills/bidding-tendering/scripts/check_positive_deviation.py`：只认偏离表「正偏离」行，输出待核参数与材料线索 |
| `CheckUnsourcedTerms` | 原脚本接入 | `skills/bidding-tendering/scripts/check_unsourced_terms.py`：需同时给 `tender_text`，否则明确返回 INFO 跳过而不臆造 |
| `CheckRedundancy` | 原脚本接入 | `skills/bidding-tendering/scripts/check_revision_diff.py`：单稿叠字/词重复/残句/符号失配；给 `prev_text` 时做新旧稿 diff |
| `CheckResponseTone` | JS 复用判据 | 复用 `check_response_tone.py` 的 T1 口吻正则（`所需/需求/需要/必须` 按上下文窗口白名单豁免）+ T2「证明材料如下」举证悬空提示（文本层，聚合为 1 条 INFO） |
| `RunFullReview` | 聚合 | 一次执行以上 8 类确定性检查并汇总 `findings`（含 severity/rule/detail/ledgerId） |

**关于“未上线脚本”的口径**：上述 10 个 OctoBus 方法全部已实现并实测，没有尚未实现的 RPC。原 skill 中其余审核脚本**并非未实现**，而是**不适合作为无状态 RPC 暴露**，仍保留在 `skills/bidding-tendering/scripts/`（仓库与服务器同源，共 27 个审核脚本（含新增 `server_selfcheck.py`）；写标书等 10 个写链脚本不部署、不入库）：

- 需 `.docx` 表格/图片/模板/历史的审核脚本：`review_bid`（流程总引擎）、`bid_checklist`、`audit_bid_template`、`pdf_to_review_proxy`、`contact_sheet`、`extract_ole_images`、`check_personnel`、`check_response_mapping`、`check_screenshot_evidence`、`check_table_signature`、`person_cert_matrix`、`scan_reuse_contamination`；线上 `RunFullReview --docx` 只提取段落+表格文本做文本层检查，图片/版式仍需人工或视觉核查。
- 编排/报告渲染/自检工具：`render_review_report`、`report_style_check`、`read_through_check`、`check_star_consistency`、`check_report_toolchain` 等。这些在全量审核流程中按需执行，不是单次确定性审核能力。

不暴露：文件读写、删除——Agent 不该有这些权限（源文件清理由宿主机 cron 完成，见 §8.10）。OctoBus 服务端私有词表由 `BID_AUDIT_PRIVATE_CONFIG` 注入（`/opt/bid-audit-private/private.json`，不入库）；skill 内 `rules/*.json` 是审核规则词表，与服务器同源保留、不脱敏，但不含任何标书正文或审核报告内容。

## 五、实施问题记录

1. **规则词表口径（2026-12-16 最终确认）**：客户/友商/废标标识清单是审核规则、不是标书/报告内容，**不脱敏**——仓库与服务器 `skills/bidding-tendering/` 的审核文件同源逐字节一致；真正敏感的是标书正文与审核报告，已移出仓库/服务器。OctoBus 服务端另注入私有词表 `private.json`（环境变量 `BID_AUDIT_PRIVATE_CONFIG`，不入库）。
2. **检测误命中**：客户名在“业绩描述”里不算串稿 → 判据看上下文（字段位置），不能只看关键词。
3. **服务器装 Docker：官方脚本被重置**：`curl get.docker.com` 连接被重置 → 改用 Ubuntu 系统 apt 源装 `docker.io` + `docker-compose`（环境只要求安装 Docker 与 docker compose，组件镜像仍严格走 `ghcr.io/chaitin/` 官方地址，无第三方源）。
4. **ghcr.io 拉取慢但可达**：`curl https://ghcr.io/v2/` 返回 401（正常鉴权响应，网络通），guest 镜像体积大、拉取慢；使用服务器端心跳脚本 `pull_watch.sh`（每 60 秒检查、缺失自动重拉）保证不中断，全程官方源。
5. **`docker compose` 插件缺失**：Ubuntu apt 源版本只有独立 `docker-compose 1.29.2`，满足 Docker 与 docker compose 要求，不私装第三方插件。
6. **OctoBus service import 三连坑**（官方 README/示例解决）：
   - `package.json bin is required` → 按官方 `examples/calculator-js` 补 `bin` + `type:module` + `@chaitin-ai/octobus-sdk`
   - `--build always requires scripts.build` → 用默认 `--build auto`
   - `fork/exec ... permission denied` → `chmod +x` runtime 下入口脚本
7. **服务包路径**：OctoBus 在容器内，宿主机路径不可见 → `docker cp` 进容器 + `--source-mode upload`。
8. **字段映射**：MCP/JSON 字段 snake_case↔camelCase 差异 → handler 同时兼容 `source_text / sourceText / SourceText`，实测复测通过。
9. **大镜像拉取中断**：6GB guest 镜像拉取中断 → 心跳守护自动重拉（见 4）。
10. **模型配置弯路（最重要）**：
    - 曾把 LLM Key 放进 GlobalEnv / agent env，实际应按官方 README 配在 **daemon 环境**，由 Runtime LLM Facade 发 scoped token，真实 Key 不进 guest；
    - 需 `AGENT_COMPOSE_RUNTIME_BASE_URL` 让 guest 访问 facade；
    - **codex + DeepSeek 不通**：codex 0.144 强制 Responses API，经跨协议桥转 chat_completions 时工具调用流缺少 `response.output_item.done`，模型发出 tool_call 但 codex 丢弃（表现为运行成功但无工具调用/usage=0）。**解决**：改用 `provider: opencode` + `model: deepseek/deepseek-flash`，daemon 走自定义 provider 的 `chat_completions` 直通路径，模型自主用 bash 调 grpcurl 经 OctoBus 成功（审计日志有 grpc OK）。
11. **OctoBus 数据卷路径错误**：最初把卷挂到 `/app/.octobus`，但实际数据目录是 `/var/lib/octobus`（镜像内 `OCTOBUS_DATA_DIR`）；容器重启看似正常，**重建容器后状态全丢**。修正为挂 `/opt/octobus-data:/var/lib/octobus`，并修正宿主机目录属主（容器以 uid 999 运行，权限不对会 `permission denied` 循环重启）。
12. **v2607.10.0 字段差异**：`octobus_servers`、scheduler `timezone` 等字段是更新版才有，当前镜像会报 unknown field → 按 v2607.10.0 yaml manual 使用 `capset_ids` + `scheduler.triggers`，网关配置走 Settings API。
13. **第一版能力只有 4 个方法 → 补齐到 10 个**：先保最小闭环；随后把原仓库纯文本可执行的 4 个审核脚本以**原脚本 + 容器内 python3 执行**方式接入（不重写规则），并补 JS 语境判据、截止日期计算、应答口吻检查、统一 `RunFullReview`、docx 纯标准库文本提取。实测：错别字命中 `布署→部署/帐号为→账号/签定→签订`；正偏离待核 1 行；口吻+举证悬空命中 5 条；冗余 1 条；`RunFullReview` 6 条 findings（BLOCK 3/WARN 2/INFO 1）。
14. **迁移 skill 目录后定时触发全部失败**：现象 `scheduler trigger` 立即 failed，报 `skill name mismatch: configured "bid-audit", SKILL.md "bidding-tendering"`。原因：迁移完整 skill 时目录命名为 `skills/bid-audit`，而 skill 内 `SKILL.md` frontmatter `name` 是 `bidding-tendering`，agent-compose 加载器强制目录名与 skill name 一致。解决：服务器 `mv skills/bid-audit skills/bidding-tendering`，`agent-compose.yml` 改为 `skills: - ./skills/bidding-tendering`，执行 `agent-compose up` 更新项目并复测（约 31s succeeded）。同时把 `octobus_call.py`/yml 注释里残留的「9 个能力/9 个方法」统一为 10。
15. **服务器留存上传源文件的安全与空间问题**：审核完成后 workspace 与每轮沙箱/快照仍各留一份真实标书（PDF 单份 117M，累计 2G+）。增加宿主机 `ops/cleanup_sources.py` + root cron（每天 00:00）：只清理“修改时间 ≤ 最近一次成功审核完成时间”的已审源文件，保留报告/样例/脚本，报告先归档至 `output/archived_reports/`；首次清理删除 113 个源文件，沙箱/快照/私有临时目录从约 2G 降至 ~80M，报告完好，清理后触发复测 29.5 秒成功。
16. **截止时间时区 bug（漏报级）**：审核服务运行在 UTC 时区的容器里，而标书载明的截止时间是北京时间。旧实现 `new Date(y, mo, d, hh, mm)` 按 UTC 解释，等于把截止时间**晚算 8 小时**：例如北京时间 09:00 截止、10:00 审核时，容器仍认为未到期 → 已过期 BLOCK 漏报。修复：按 UTC+8 显式换算 `Date.UTC(y, mo-1, d, hh-8, mm, 59)` 并校验日期合法性；同时扩展截止时间写法（`投标/投标文件递交/响应文件提交/递交/提交/报价截止时间|日期`，日期支持 `2026年12月10日`、`2026-12-10`、`2026/12/10`）。回归用例：北京时间 2 小时前截止 → BLOCK；48 小时后截止 → 不报；非法日期 `2月31日` → 不误报。
17. **口吻白名单作用域写错（误报级）**：`TONE_WHITELIST = 所需|需求|需要|必须` 只对匹配片段本身做 search，且服务包 JS 只判断命中前一字是否为「所」。导致「我司需要提供」「系统必须支持」被当成义务口吻误报（命中片段分别是「我司需」「须支持」，前导字不在片段里）。修复：Python 脚本与服务包统一改为看命中前后窗口（前 2 字 ~ 后 1 字）再匹配白名单；回归用例覆盖需要/必须/所需三种白名单与真实口吻命中。
18. **错别字疫苗库恒等条目（误报级）**：`TYPO_VACCINE` 里同时存在 `增殖税→增值税` 和 `"增值税": "增值税"`，后者会让所有正常写的「增值税」都命中同音误用。修复：删除恒等条目，并在服务包 `runTypos` 增加防御（`X→X` 恒等命中一律过滤）；回归用例：正常「增值税」0 命中、错误「增殖税」仍命中。
19. **VerifyEvidence 空输入与空白差异（误判级）**：旧逻辑 claim 为空直接 BLOCK「疑似凭空生成」，把调用参数缺失误判为模型造假；source_text 为空也报同一句；PDF 抽取文本带换行/空格时逐字包含失败。修复：空 claim → INFO「未执行校验」；有 claim 无 source → BLOCK/NoSource「缺少原文支撑」；原文包含匹配忽略空白差异；不命中时提示改用原文逐字片段。
20. **空输入 fail-open（可靠性）**：文本类方法在 `text`/`docx_base64` 为空或 docx 提取为空时返回 0 命中，容易被误读为“检查通过”。修复：所有文本类方法统一返回 `Input/Empty` INFO 明确说明未执行；`RunFullReview` 同样返回该提示与 summary「输入为空，未执行检查」。
21. **仓库缺报告模板与测试（完整性）**：`SKILL.md` §四与 `render_review_report.py`/`report_style_check.py` 依赖 `assets/review-conclusion-template.md`、`assets/review-report-template.html` 等，仓库此前未包含导致全量流程渲染/自检悬空；同时 `tests/` 为空。修复：补入 3 份审核报告模板到 `skills/bidding-tendering/assets/`（2026-12-16 清理仓库时删除了顶层重复副本，只保留 skill 内这一份），并新增 `tests/test_scripts.py`（本地 12 项）与 `tests/test_octobus_methods.cjs`（OctoBus 10 个方法 46 项正反向断言），实测全部通过（见 `docs/测试报告-正反向测试.md`）。
22. **服务器服务包与仓库同源（runtime 卫生）**：仓库 `octobus-service/bid-audit/` 中 `bin/bid-audit.js`（md5 `17a4e44a…`）与 `scripts/check_typos.py`（md5 `c9ac11af…`）曾与服务器暂存目录 `/opt/bid-audit-service/` 旧文件不一致，容器 `/tmp` 也留有 `bid-audit-v4..v9` 旧上传目录。修复：服务包重新 `service import` 为 `bid-audit-v10`，并把暂存目录两个文件同步为与运行时/仓库一致，实测 46/46 通过；清理 `/tmp/bid-audit-v*` 历史包（只保留 OctoBus 自身 runtime 制品）。
23. **仓库完整审核子集与服务器数据最小化（2026-12-16）**：仓库 `skills/bidding-tendering/` 重建为**完整审核子集**（46 文件：`SKILL.md` + 27 scripts + 9 references + 5 rules + 3 assets + `engine/upload-server.js`），46 个文件（含审核语义版 `SKILL.md`）与服务器部署 skill **逐字节一致**；删除仓库顶层重复的 `scripts/`、`references/`、`assets/`、`config/` 与无引用的 `docs/official/`、`deploy-on-server.sh`，测试直接跑 `skills/bidding-tendering/scripts/`，本地 12/12 通过。服务器删除 `real_final/`、历史 `archived_reports/`、历史 `sandboxes`/`workspaces`、`/opt/bid-audit-skill/`、`workspace/skill/` 副本、过期 skill 缓存快照、`/tmp` 敏感残留与 `/root/.bash_history`；`final_report.{html,md}` 替换为脱敏样例 demo 报告（9,502 / 4,489 字节）；**审核规则词表（`private.json` 与 skill `rules/*.json`）保留不动**；审核 skill 46 文件（与仓库一致）与 `private.json` 保留。`LICENSE` 补中英双语“禁止商用”。
24. **全量渲染闸门两连拦（缺节 / P0 定位锚）与 `--check-only` 不一致（2026-12-16，内容约束 + 自检可靠性）**：① 11:08 轮模型结论缺章节，被渲染器 `REQUIRED_SECTIONS`/`EXPECTED_SECTIONS` 拒绝出报告（闸门本身正确）→ 阶段二 prompt 增加「缺节＝白跑」硬约束（按 16 节模板逐节写全，缺一即 preflight 不过）；② 11:28 轮 16 节齐全，但 P0 位置写 `投标文件 L46–L141` 被 `_LOC_ANCHOR` 拦下；排查同时发现 prompt 原示例「底稿 S11」也过不了该正则，且 `--check-only` 未调用 `check_p0_traceability` 导致本地自检假通过。修复：`_LOC_ANCHOR` 增加 `L\s*\d+|S\s*\d+`；`--check-only` 与正式渲染共用全部闸门（补 `_require_scope`/`_require_images`/`check_p0_traceability`）；prompt 明确 P0 位置必须含定位锚（第 N 行 / 第 N 章(节) / N.N / P4 / 条款号 / 附件(附表)名 / 偏离表 / 表 N / 图 N），示例改为「投标文件 第 42-43 行（采购需求偏离表落款）」并禁止「全文」「详见底稿」等泛化词。验证：原稿直接渲染 exit 0、把位置改成「全文」的坏稿 `--check-only` exit 2、本地 12/12 回归通过。随后 11:45–11:56 端到端成功：引擎 run `30b05e69…` 13.4s、模型 run `bc316644…` 615.6s，结论 17 节（元信息 + 16 节）、整改清单 13 条（P0 2 / P1 4 / 提示 3 / 合规 4），报告 53,346 B，服务端留存 `full_report.{html,md,worksheet.md}`（53,346 / 37,964 / 63,781 B，见 `docs/部署状态-服务器实测.md` 第十二节）。

25. **按考核说明逐条核对与交付补强（2026-12-16，合规性 + 知识可核对性）**：对照考核说明逐条核对后修复 4 个隐患：① README 缺「场景与预期价值」与登录地址/用户名/端口醒目说明 → 文首新增「运行环境与登录信息」与「考核要求对照」表，第一章改为「场景与预期价值」；② 凭据占位变量名不一致（`.env.example` 的 `MODEL_API_KEY` / `OCTOBUS_BOOTSTRAP_ADMIN_TOKEN` 与 README / `setup-octobus.sh` 的 `$DEEPSEEK_API_KEY` / `OCTOBUS_ADMIN_TOKEN` 对不上）→ 统一为 `.env.example` 的 `MODEL_*` / `OCTOBUS_ADMIN_TOKEN`（容器内仍传为 `OCTOBUS_BOOTSTRAP_ADMIN_TOKEN`），README 增加变量映射表并改为 `$MODEL_API_KEY`；③ 规则真源存在「声明但未被脚本消费」风险：`audit_bid_template.py` 原先只读 `rules/vendors.json`，客户词回落到 16 条内置表（服务器没有本机工作台 HTML），且 `load_engine_lists()` 返回三元组第三项实为 note 被当成未使用的 `cats` → 重写为直接读取 `rules/vendors.json` + `rules/clients.json`（合并 393 词），修复解包；`check_typos.py` 接入 `rules/typo.json` 17 条正则（与内置探针按位置去重）；`server_selfcheck.py` 增加 5 份规则 JSON 与 `engine/upload-server.js` 内联表逐项一致性校验（实测「规则 5/5 可解析｜引擎内联表同步 5/5」，不一致即 EXIT 1）；④ 规则元数据含个人姓名/本机内部路径 → 中性化为项目组与仓库内消费点；根 `SKILL.md` 脚本数 26→27。另：README §四新增「知识与判据」小节，逐条列判据/失效误判经验/真实数据提炼/非显然取舍/规则→代码消费点；工作树与 git 历史全量 blob 扫描明文密钥 0 命中。验证：`tests/test_scripts.py` 12/12、`server_selfcheck.py` 通过、`node --check` 通过、skill 46 文件与服务器逐字节同步。
## 六、授权与数据边界（禁止商用）

**授权**：见 `LICENSE`（中英双语）——仅限考核评估用途，**禁止商用**、再分发、衍生作品或生产部署；未经作者事先书面授权，不得用于任何商业目的。

**仓库数据边界**：仓库与服务器 `skills/bidding-tendering/` 是同一份**完整审核子集**（46 文件，md5 逐字节一致，含审核语义版 `SKILL.md`）。`rules/*.json` 为真实审核规则词表（不脱敏，属检查规则）；`references/`、`scripts/` 中保留审核判据说明与历史案例注释（可能含少量真实项目/产品名，仅作判据上下文），但**不含真实标书正文与真实审核报告内容**；仓库内无 API Key、服务器密码或 OctoBus token；服务器公网地址仅出现在第八章可直接复制的运维/提交说明中；`.env`、`private-config/`、`private-output/`、`output/`、`*.pdf`、`*.docx` 已 gitignore。

**凭据占位口径**：仓库只提供 `.env.example` 模板，所有敏感值均为 `replace-with-...` 占位（模型 Key、agent-compose Bearer Token、OctoBus 管理令牌）；真实 `.env` 被 `.gitignore` 排除，模型 Key 只注入 daemon 环境（真实 Key 不进 guest），服务器 SSH 密码/私钥不入库。提交前对工作树跟踪文件与 git 历史全部 blob 做模式扫描（私钥头、`sk-...`、`ghp_...`、`AKIA...`、`Bearer <字面量>`）**0 命中**。

**敏感数据口径**：
- **客户名/友商名/废标词清单不是敏感数据**，而是审核用的**候选检查词表**（用于排查标书里是否引用了不该出现的客户名/竞品名，或截止/密封/盖章等废标词）；服务器 `private.json`（395 客户 / 92 友商 / 6 废标词）与 skill 的 `rules/*.json`（仓库与服务器同源）**原样保留、不脱敏**，否则审核会失效。
- 真正敏感的是**投标文件正文与审核报告内容**。服务器与仓库都不保留这类内容：开发阶段对真实 888 页 PDF 的全量审核产物（16 个文件）已移出服务器与仓库，仅存本机仓库外私有归档（按最小化只留 4 份核心 + 1 个压缩包，见 `private-output/README.md`）；服务器固定报告路径 `/opt/bid-audit/output/final_report.{html,md}` 已替换为**脱敏样例演示报告**（基于 `workspace/sample_bid.txt` 生成，标注“脱敏样例/禁止商用”）。

## 七、运行状态（2026-12-15 实测）

- 服务器部署完成（阿里云轻量 2核4G / Ubuntu 22.04，Docker 29.1.3 + docker-compose 1.29.2）
- agent-compose daemon + OctoBus daemon 均 `restart: always`、`127.0.0.1:7410/9000` 绑定、控制面 Bearer 鉴权（无 token 401）
- 项目 `bid-audit-agent` + Agent `bid_auditor`（opencode / deepseek/deepseek-flash）+ cron 触发器 `daily-bid-audit`（UTC 02:00）
- OctoBus 三层链路：service `bid-audit` → instance `bid-audit-1` → capset `bid-audit-agent`（`IncludeAllMethods: false`，显式 10 个方法）
- 模型实际调用与经 OctoBus 调用均已实测：触发约 30 秒 `succeeded`，日志输出完整审核报告；审计日志含 RunFullReview/VerifyEvidence/各 Check* 的 `grpc_code: OK` 记录
- 审核能力服务包已更新为 `client-upload:bid-audit-v10`；正反向回归测试通过：本地脚本 12/12、OctoBus 10 方法 46/46（2026-12-16）
- `--docx` 输入支持纯标准库文本提取（段落 + 表格行）
- 重启自恢复验证通过（两套 daemon 重启后状态、项目、触发器与 10 个方法持久化）
- 开发阶段已完成真实 888 页投标 PDF 全量审核（16 个报告/中间产物文件；最终 HTML 42,428 字节）；真实产物已移出服务器与仓库，仅存本机仓库外私有归档（4 份核心 + 1 个压缩包）
- 服务器数据最小化（2026-12-16）：删除 `real_final/`、历史 `archived_reports/`、历史 `sandboxes`/`workspaces`、`/opt/bid-audit-skill/`、`workspace/skill/` 副本、过期 skill 缓存快照、`/tmp` 敏感残留与 `/root/.bash_history`；保留审核 skill（46 文件，含真实词表 `rules/*.json`，与仓库一致）、`private.json`、样例与 demo 报告；`/opt/bid-audit/output/final_report.{html,md}` 替换为脱敏样例演示报告（HTML 9,502 字节 / SHA-256 `27134c43…`，禁止商用）；清理后触发样例复测 21.6 秒 `succeeded`、OctoBus 46/46、控制面 401、真实名称扫描（除 skill 规则文档与 `private.json`）0 残留
- 源文件自动清理已上线：已审源文件清理 113 个、报告归档 9 份；清理后触发复测正常
- 全量审核端到端实跑成功（2026-12-16 11:45–11:56，桌面真实标书 + 招标文件）：引擎 run `30b05e69…` 13.4s（`ENGINE_EXIT=0`，16/18 步，S6/S8 按输入缺失声明跳过）、模型 run `bc316644…` 615.6s；审核结论 17 节（元信息 + 16 节）、整改清单 13 条（P0 2 / P1 4 / 提示 3 / 合规 4），HTML 报告 53,346 B；服务端 `/opt/bid-audit/output/full_report.{html,md,worksheet.md}`（53,346 / 37,964 / 63,781 B）就地留存，workspace 源文件与沙箱已清理（复查命令见 `docs/部署状态-服务器实测.md` 第十二节）

## 八、使用说明与运维验证（2026-12-15 服务器实测）

> **说明**：服务器公网 IP `60.205.190.4` 已直接写入本章命令，复制即可执行（SSH 密码不入库）。`<项目名>`、`<RUN_ID>` 是服务器输出里的占位说明，不是命令参数；遇到尖括号说明文字不要原样粘贴进 shell（`<` 会被当成重定向）。本章命令均在服务器实测过，预期输出取自实测结果。
>
> **登录**：`ssh root@60.205.190.4`（端口 22；建议配置 SSH 公钥登录）。agent-compose（7410）和 OctoBus（9000）只监听 `127.0.0.1`，安全组只需对指定来源开放 SSH 22，**不要**开放 7410/9000。

### 8.0 验收清单（命令与实测结果）

| 验收项 | 在服务器执行的命令（或注明本机） | 实测结果 |
|---|---|---|
| 服务器环境 | `nproc; free -h; lsb_release -ds; docker --version; docker-compose --version; df -h /` | 2 核 / 3.4G 内存 / Ubuntu 22.04.5 / Docker 29.1.3 / docker-compose 1.29.2 / 49G（27G 可用） |
| daemon 常驻 + `restart:always` | `docker inspect -f '{{.Name}} {{.HostConfig.RestartPolicy.Name}}' octobus agent-compose-daemon` | `/octobus always`、`/agent-compose-daemon always` |
| 版本 / 项目列表 | `docker exec agent-compose-daemon agent-compose --host http://127.0.0.1:7410 status`；`... project ls` | `STATUS OK v2607.10.0`；项目 `bid-audit-agent`（1 个 agent、1 个 scheduler） |
| 自建项目 + 定时触发 | `... --file /data/bid-audit-agent/agent-compose.yml scheduler ls`；`... scheduler trigger bid_auditor daily-bid-audit` | 触发器 `daily-bid-audit cron declarative true`；手动触发约 31 秒返回 `Status: succeeded`（§8.4） |
| 模型凭据 + 实际调用 | 看任一次成功运行：`... logs --run <RUN_ID> \| tail -30` | 模型输出带逐条 findings 的 Markdown 审核报告（真实 Key 只在 daemon 环境，未进 guest） |
| 控制面鉴权 | `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:7410/`；`... -X POST ... ProjectService/ListProjects` | 无 token 均返回 `401`（详见 §8.7） |
| OctoBus status | `docker exec octobus sh -c 'OCTOBUS_ADMIN_TOKEN=$OCTOBUS_BOOTSTRAP_ADMIN_TOKEN OCTOBUS_ADDR=http://127.0.0.1:9000 octobus status'` | `{"services": 1, "status": "ok"}` |
| service→instance→capset 显式方法 | `octobus service list` / `instance list` / `capset list-methods bid-audit-agent \| grep -c MethodFullName` | service `bid-audit`、instance `bid-audit-1` running、capset `bid-audit-agent`，显式方法 **10 个** |
| 经 OctoBus 调用 + 审计日志 | `octobus logs --tail 200 \| grep -o '"method":"[^"]*"' \| sort \| uniq -c \| sort -rn \| head` | 实测可见 `RunFullReview` / `VerifyEvidence` / 各 `Check*` 的 `grpc_code: OK` 记录（§8.6） |
| 不对外发端口 | 在本机（不是服务器）：`nc -vz -G 4 60.205.190.4 22/7410/9000` | 22 通；7410、9000 `Operation timed out`（§8.7） |
| 仓库无明文密钥、凭据占位 | 本机：`git grep -nE 'BEGIN .*PRIVATE KEY|sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}'` + git 历史 blob 扫描；查看 `.env.example` | 0 命中；`.env.example` 仅 `replace-with-...` 占位，真实 `.env` 已 gitignore（§六） |
| 重启自恢复 | `docker restart octobus agent-compose-daemon` 后重复检查 | 两 daemon Up，`status OK`、项目/触发器仍在、`services:1 status:ok`、10 方法仍在（§8.7） |
| 业务闭环 | §8.4 手动触发/单次运行 → 查看 `scheduler runs` / `logs` | 触发→取数→能力调用→模型判断→报告→留痕全链路成功 |
| 至少一处能力经 OctoBus | §8.6 审计日志 | 每轮都有多条经 capproxy→OctoBus 的 gRPC OK 调用记录 |
| 可复现性 | §8.4 / §8.5 | 样例输入可重跑；最终报告可查看、可 scp 下载；sha256 与归档一致 |
| 已审源文件自动清理 | `crontab -l`；`python3 /opt/bid-audit/cleanup_sources.py --only-reviewed` | 每天 00:00 清理已审源文件；报告与样例保留；可手动立即清理（§8.10） |
| 正反向回归测试 | `python3 tests/test_scripts.py`；服务器 `docker cp tests/test_octobus_methods.cjs octobus:/tmp/ && docker exec octobus node /tmp/test_octobus_methods.cjs` | 本地 12/12、OctoBus 10 个方法 46/46 全通过（§8.12、`docs/测试报告-正反向测试.md`） |
| 客户端脚本端到端（快审） | `bash ops/bid-audit-quick.sh`（源目录=桌面） | 2026-12-16 实测：上传→触发→报告→下载→清理源文件全通（约 40 秒）（§8.13） |
| 客户端脚本端到端（全量） | `bash ops/bid-audit-full.sh`（源目录=桌面） | 2026-12-16 实测：引擎 `ENGINE_EXIT=0`（18 步 / 14 步已跑 + 5 项声明豁免）→ 模型写结论 → 注入 18/34/11 行机械表格 → 渲染闸门出 HTML → 下载（§8.13） |

### 8.1 登录、容器与自动恢复

```bash
ssh root@60.205.190.4

# 1) 常驻容器（正常情况下只有下面两个 Up；端口只绑 127.0.0.1）
docker ps --format "{{.Names}} {{.Status}} {{.Ports}}"
# 实测：
# octobus Up ... 127.0.0.1:9000->9000/tcp
# agent-compose-daemon Up ... 127.0.0.1:7410->7410/tcp

# 2) 自动恢复策略
docker inspect -f '{{.Name}} {{.HostConfig.RestartPolicy.Name}}' octobus agent-compose-daemon
# /octobus always
# /agent-compose-daemon always

# 3) daemon 版本与状态
docker exec agent-compose-daemon agent-compose --host http://127.0.0.1:7410 status
# STATUS  UPTIME ... VERSION
# OK      2026-12-15 ... v2607.10.0
```

> **`docker ps` 里多出来的 `agent-compose-<hash>` 是什么？**
> 那不是新项目，是每次 `run` / `scheduler trigger` 时 daemon 自动创建的**一次性沙箱容器**，运行结束会 `Exited (143)`。`agent-compose ps --all` 能看到全部历史沙箱；已停止的可以用 `agent-compose rm <SANDBOX_ID>` 清理，正在运行的任务不要 rm。服务器上**只有一个项目** `bid-audit-agent`（见 8.2），其余目录是运行副本/缓存（见 8.8）。
> 本次验证已把旧沙箱清掉，只保留最近一次成功运行的沙箱；当前 `docker ps` 只剩两个常驻容器。

### 8.2 项目 / Agent / 定时触发器与 skill 配置

```bash
H="--host http://127.0.0.1:7410"
F="--file /data/bid-audit-agent/agent-compose.yml"

# 版本与项目列表
docker exec agent-compose-daemon agent-compose $H version
# v2607.10.0
docker exec agent-compose-daemon agent-compose $H project ls
# ID            NAME             CONFIG FILE                              AGENTS  SCHEDULERS
# 01cc3895232d  bid-audit-agent  /data/bid-audit-agent/agent-compose.yml  1       1

# 项目里的 Agent
docker exec agent-compose-daemon agent-compose $H $F ls
# AGENT        PROVIDER  MODEL                    IMAGE                                       DRIVER  SCHEDULER
# bid_auditor  opencode  deepseek/deepseek-flash  ghcr.io/chaitin/agent-compose-guest:latest  docker  true

# 定时触发器（cron 使用 UTC：0 2 * * * = 北京时间每天 10:00）
docker exec agent-compose-daemon agent-compose $H $F scheduler ls
# SCHEDULER     AGENT        TRIGGER          KIND  SOURCE       ENABLED
# e966e7c7f8c5  bid_auditor  daily-bid-audit  cron  declarative  true
```

项目配置文件在宿主机：`/opt/agent-compose-data/bid-audit-agent/agent-compose.yml`（与仓库根 `agent-compose.yml` 对应，可 `cat` 查看，已排除任何密钥）。

> **skill 目录必须与 SKILL.md 的 name 一致**（本次验证实际踩到并已修复）：配置是 `skills: - ./skills/bidding-tendering`，对应目录 `/opt/agent-compose-data/bid-audit-agent/skills/bidding-tendering/`，其 `SKILL.md` frontmatter 为 `name: bidding-tendering`。若目录名/name 不一致，触发会立即失败并报 `skill name mismatch: configured "bid-audit", SKILL.md "bidding-tendering"`。修改配置后需执行 `... --file /data/bid-audit-agent/agent-compose.yml up` 使 daemon 更新项目（本次修复后复测触发 31s succeeded）。

### 8.3 OctoBus 三层链路检查

`octobus` 容器内已注入 `OCTOBUS_BOOTSTRAP_ADMIN_TOKEN`，以下命令直接自动读取 token，**不用也不应该手填占位符**（手敲 `<token>` 会被 shell 当输入重定向，报 `token: No such file or directory`）：

```bash
# 1) daemon 状态
docker exec octobus sh -c 'OCTOBUS_ADMIN_TOKEN=$OCTOBUS_BOOTSTRAP_ADMIN_TOKEN OCTOBUS_ADDR=http://127.0.0.1:9000 octobus status'
# {"services": 1, "status": "ok"}

# 2) 三层记录：service → instance → capset
docker exec octobus sh -c 'OCTOBUS_ADMIN_TOKEN=$OCTOBUS_BOOTSTRAP_ADMIN_TOKEN OCTOBUS_ADDR=http://127.0.0.1:9000 octobus service list'
docker exec octobus sh -c 'OCTOBUS_ADMIN_TOKEN=$OCTOBUS_BOOTSTRAP_ADMIN_TOKEN OCTOBUS_ADDR=http://127.0.0.1:9000 octobus instance list'
docker exec octobus sh -c 'OCTOBUS_ADMIN_TOKEN=$OCTOBUS_BOOTSTRAP_ADMIN_TOKEN OCTOBUS_ADDR=http://127.0.0.1:9000 octobus capset get bid-audit-agent'

# 3) 显式暴露的方法数量与方法名
docker exec octobus sh -c 'OCTOBUS_ADMIN_TOKEN=$OCTOBUS_BOOTSTRAP_ADMIN_TOKEN OCTOBUS_ADDR=http://127.0.0.1:9000 octobus capset list-methods bid-audit-agent' | grep -E 'MethodFullName|Enabled' 
# 实测 MethodFullName 共 10 行（CheckClientName/CheckCompetitor/CheckFatalRisk/VerifyEvidence/
# CheckTypos/CheckPositiveDeviation/CheckUnsourcedTerms/CheckRedundancy/CheckResponseTone/RunFullReview）
```

实测片段：service `ID=bid-audit`（`NodeEntry: bin/bid-audit.js`）；instance `ID=bid-audit-1`、`Status: running`、`ServiceID: bid-audit`；capset `ID=bid-audit-agent`、`Enabled: true`。

### 8.4 触发审核、查看运行与拿到报告（最常用）

#### A. 手动触发定时任务（约 30 秒）

```bash
docker exec agent-compose-daemon agent-compose --host http://127.0.0.1:7410 \
  --file /data/bid-audit-agent/agent-compose.yml \
  scheduler trigger bid_auditor daily-bid-audit \
  | grep -E '^(Run|Agent|Trigger|Status):'
```

实测输出：

```text
Run: <RUN_ID>
Agent: bid_auditor
Trigger: 71be8315...
Status: succeeded
```

> 实测耗时约 31 秒。**一次触发在 `scheduler runs` 表里会出现两条共用同一 sandbox 的记录**（触发执行记录 + Agent 运行记录），状态都会走到 `succeeded`；验收看状态即可，不需要纠结两条。日志用任一 `RUN_ID` 都能看（推荐取带 `sandbox` 的那条）。

查看历史运行：

```bash
docker exec agent-compose-daemon agent-compose --host http://127.0.0.1:7410 \
  --file /data/bid-audit-agent/agent-compose.yml scheduler runs --limit 5
# RUN ID        AGENT        TRIGGER ... STATUS     SANDBOXES     STARTED ... DURATION
# <RUN_ID>      bid_auditor  ...          succeeded  <SANDBOX_ID>  ...       31.xxx s

# 查看某次运行的完整输出（Markdown 审核报告正文就在日志里）
docker exec agent-compose-daemon agent-compose --host http://127.0.0.1:7410 \
  --file /data/bid-audit-agent/agent-compose.yml logs --run <RUN_ID> | tail -40
# 或：... scheduler logs <RUN_ID> | tail -40
```

> opencode 的日志里会有若干 `[tool:tool]` 行，这是工具调用事件占位，不影响报告正文；以 `logs` 末尾的 Markdown 报告为准。

#### B. 单次快速审核（`run`，可指定新文件/输出文件）

先放输入文件到**项目 workspace**（每次运行会自动复制进沙箱 `/workspace/`）：

```bash
# 文本标书：直接放 .txt；如为 .docx 放在同一目录，prompt 里用 --docx /workspace/<file>.docx
vi /opt/agent-compose-data/bid-audit-agent/workspace/sample_bid.txt
```

执行（把输出写到沙箱内的 `/workspace/quick_report.md`）：

```bash
docker exec agent-compose-daemon agent-compose --host http://127.0.0.1:7410 \
  --file /data/bid-audit-agent/agent-compose.yml \
  run bid_auditor -d --prompt "读取 /workspace/sample_bid.txt，用 python3 /workspace/octobus_call.py RunFullReview --text-file /workspace/sample_bid.txt 做全量检查，把 Markdown 审核报告写入 /workspace/quick_report.md，并在回复中给出 3 行摘要。"
```

实测输出（`-d` 立即返回）：

```text
Run: <RUN_ID>
Sandbox: -
Status: pending
Logs: agent-compose --host http://127.0.0.1:7410 --file /data/bid-audit-agent/agent-compose.yml logs --run <RUN_ID> --follow
```

等 25–35 秒后查看结果：

```bash
docker exec agent-compose-daemon agent-compose --host http://127.0.0.1:7410 \
  --file /data/bid-audit-agent/agent-compose.yml logs --run <RUN_ID> | tail -20
```

**生成的报告文件在哪？** Agent 写的文件落在**该次运行的沙箱副本**，不在项目模板 workspace（很容易找不到，这次验证专门确认了）：

```bash
find /opt/agent-compose-data/sandboxes -name "quick_report.md"
# 实测得到：
# /opt/agent-compose-data/sandboxes/<sandbox-id>/workspace/quick_report.md
```

本次实测生成的样例报告已拷贝保存一份到服务器 `/opt/bid-audit/output/quick_report_sample.md`（2286 字节），可用 8.5 的 `scp` 下载查看。下次重跑时用上面 `find` 找到新文件；若要做长期归档，跑完后 `cp` 到 `/opt/bid-audit/output/` 或私有目录（沙箱清理时其 workspace 会删掉）。

其他输入参数（`octobus_call.py` 已实测支持）：

```bash
python3 /workspace/octobus_call.py RunFullReview --text-file /workspace/<标书>.txt --tender-file /workspace/<招标或需求书>.txt
python3 /workspace/octobus_call.py RunFullReview --docx /workspace/<标书>.docx
python3 /workspace/octobus_call.py CheckTypos --text-file /workspace/sample_bid.txt
python3 /workspace/octobus_call.py VerifyEvidence --claim "<原文片段>" --source "<原文证据>"
```

### 8.5 查看与下载演示报告（脱敏样例 · HTML/Markdown）

> 服务器**不再保留真实审核报告**（已按数据最小化移出，见 §8.9）。当前固定路径下是**脱敏样例演示报告**：由样例标书 `workspace/sample_bid.txt` 经本仓库流程生成（BLOCK 3 废标风险 / WARN 2 人工确认 / INFO 1 跳过说明），仅用于演示「触发→取数→OctoBus 调用→模型研判→报告→下载」全链路，不含真实客户、投标文件或真实审核报告内容，**禁止商用**（仅限评估用途，见 `LICENSE`）。

**服务器固定报告路径（ASCII，可直接 scp）**：

```bash
ls -lh /opt/bid-audit/output/final_report.html /opt/bid-audit/output/final_report.md
# final_report.html  9,502 字节   脱敏样例演示报告（自包含 HTML，浏览器直接打开）
# final_report.md    4,489 字节   同内容 Markdown
```

在服务器上快速看文字版：

```bash
sed -n '1,60p' /opt/bid-audit/output/final_report.md
```

**下载到自己电脑桌面（先确认你在本机终端，不在服务器 SSH 窗口）**

> ⚠️ **看提示符分辨**：`[root@iZ…:~]#`（任何 `root@iZ...` 开头）是**服务器窗口**，在这个窗口执行会报 `/root/Desktop/final_report.html: No such file or directory`——服务器没有 `~/Desktop`。如果你刚 `ssh` 登录了服务器，先在这个窗口输入 `exit` 回车，回到本机终端（Mac 提示符通常是 `%` 或含你的电脑名；Windows 是 `PS C:\...>`）再执行下面的命令。下面的命令带自检：万一误贴到服务器窗口，只会提示你先 `exit`，不会再出现 `No such file or directory`。

**Mac（本机「终端 / Terminal」整条复制执行）**：

```bash
if [ -n "$SSH_CONNECTION" ]; then echo "❌ 你现在在服务器 SSH 窗口里：请先输入 exit 回到本机终端，再重新执行本命令"; else scp root@60.205.190.4:/opt/bid-audit/output/final_report.html ~/Desktop/final_report.html && open ~/Desktop/final_report.html; fi
```

**Windows（本机 PowerShell 整条复制执行；自动取真实桌面路径，兼容 OneDrive 桌面重定向）**：

```powershell
if ($env:SSH_CONNECTION) { Write-Host '❌ 你现在在服务器 SSH 窗口里：请先输入 exit 回到本机终端，再重新执行本命令' } else { $out = Join-Path ([Environment]::GetFolderPath('Desktop')) 'final_report.html'; scp root@60.205.190.4:/opt/bid-audit/output/final_report.html $out; Start-Process $out }
```

执行后按提示输入服务器 root 密码（输入时屏幕不显示字符），下载完成桌面即出现 `final_report.html`，并自动用默认浏览器打开。

样例快速报告（§8.4 实测产出，`/opt/bid-audit/output/quick_report_sample.md`）：

```bash
# Mac
scp root@60.205.190.4:/opt/bid-audit/output/quick_report_sample.md ~/Desktop/quick_report_sample.md
```
```powershell
# Windows PowerShell
$out = Join-Path ([Environment]::GetFolderPath('Desktop')) 'quick_report_sample.md'; scp root@60.205.190.4:/opt/bid-audit/output/quick_report_sample.md $out
```

> **真实全量审核报告去哪了**：16 份真实产物已移出服务器，只保留在本机仓库外私有归档——仓库 `private-output/` 4 份核心（`real_report_final.html`、`real_report6.md`、`real_report6.conclusion.md`、`real_report6.manual.filled.md`，SHA-256 见该目录 `README.md`）+ 仓库外压缩包 `标书审核-真实产物-其余14份-20261216.zip`（`private-output/` 已 gitignore，不会进 GitHub）。服务器 `final_report.html` 当前为脱敏样例演示版（SHA-256 `27134c43…`），后续重跑样例时可覆盖更新。

> HTML 是自包含单文件（内联 CSS），下载后离线浏览器可直接打开；不需要起 Web 服务，也没有公网访问入口。

> **更省事的做法**：不想逐条敲上面的命令，用客户端脚本 `ops/bid-audit-quick.sh`（快审 30–60 秒）或 `ops/bid-audit-full.sh`（全量审核，出 HTML 报告）——把「投标文件 + 招标文件」放桌面 → 一条命令 → 报告自动下载到本机，见 §8.13。

### 8.6 查看经 OctoBus 能力调用审计日志

```bash
# 方法调用次数统计（实测样例：VerifyEvidence 50、RunFullReview 10、各 Check* 3~4 等；随运行次数增加）
docker exec octobus sh -c 'OCTOBUS_ADMIN_TOKEN=$OCTOBUS_BOOTSTRAP_ADMIN_TOKEN OCTOBUS_ADDR=http://127.0.0.1:9000 octobus logs --tail 200' \
  | grep -o '"method":"[^"]*"' | sort | uniq -c | sort -rn | head -12

# 最近几条原始审计记录（实测字段）
docker exec octobus sh -c 'OCTOBUS_ADMIN_TOKEN=$OCTOBUS_BOOTSTRAP_ADMIN_TOKEN OCTOBUS_ADDR=http://127.0.0.1:9000 octobus logs --tail 5' | cut -c1-260
# 记录含 ts / protocol:"grpc" / capset:"bid-audit-agent" / service:"bid-audit" /
# instance:"bid-audit-1" / method:"bidaudit.v1.BidAuditService/RunFullReview" / grpc_code:"OK" / duration_ms
```

> 说明：统计里 `"method":""` 的那些是 `grpc_reflection` 探测（模型/工具发现方法时产生），不是业务能力调用；带 `method:"bidaudit.v1.BidAuditService/..."` 且 `grpc_code:"OK"` 的才是经 OctoBus 网关的真实能力调用。

### 8.7 端口、鉴权与重启自恢复验证

```bash
# 服务器上：只监听 127.0.0.1（实测）
ss -lntp | grep -E ':(7410|9000)\b'
# LISTEN ... 127.0.0.1:7410 ... docker-proxy
# LISTEN ... 127.0.0.1:9000 ... docker-proxy

# 控制面无 token 返回 401（实测）
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:7410/
# 401
curl -s -o /dev/null -w '%{http_code}\n' -X POST -H 'Content-Type: application/json' -d '{}' \
  http://127.0.0.1:7410/agentcompose.v2.ProjectService/ListProjects
# 401

# 本机（不是服务器）验证公网不可达（实测）
nc -vz -G 4 60.205.190.4 22     # succeeded
nc -vz -G 4 60.205.190.4 7410   # Operation timed out
nc -vz -G 4 60.205.190.4 9000   # Operation timed out
```

重启自恢复（实测命令与结果）：

```bash
docker restart octobus agent-compose-daemon
sleep 6
docker ps --format "{{.Names}} {{.Status}} {{.Ports}}"
# octobus Up ... 127.0.0.1:9000->9000/tcp
# agent-compose-daemon Up ... 127.0.0.1:7410->7410/tcp
docker exec agent-compose-daemon agent-compose --host http://127.0.0.1:7410 status
# STATUS OK ... v2607.10.0
docker exec agent-compose-daemon agent-compose --host http://127.0.0.1:7410 project ls
# bid-audit-agent ... 1 agent 1 scheduler（持久化成功）
docker exec agent-compose-daemon agent-compose --host http://127.0.0.1:7410 \
  --file /data/bid-audit-agent/agent-compose.yml scheduler ls
# daily-bid-audit cron declarative true
docker exec octobus sh -c 'OCTOBUS_ADMIN_TOKEN=$OCTOBUS_BOOTSTRAP_ADMIN_TOKEN OCTOBUS_ADDR=http://127.0.0.1:9000 octobus status'
# {"services": 1, "status": "ok"}
docker exec octobus sh -c 'OCTOBUS_ADMIN_TOKEN=$OCTOBUS_BOOTSTRAP_ADMIN_TOKEN OCTOBUS_ADDR=http://127.0.0.1:9000 octobus capset list-methods bid-audit-agent' | grep -c MethodFullName
# 10
```

### 8.8 服务器目录说明（哪些有用、哪些是运行副本）

> **“很多服务端 agent 项目”疑问**：服务器上通过 `agent-compose project ls` 查到的**正式项目只有 1 个**（`bid-audit-agent`），Agent 只有 1 个（`bid_auditor`），触发器只有 1 个（`daily-bid-audit`）。你看到的 `agent-compose-<12位hash>` 容器、`/opt/agent-compose-data/sandboxes/<id>/`、`/opt/agent-compose-data/workspaces/<id>/` 不是新项目，是每次运行自动生成的沙箱/工作区副本；旧的可清理。

| 路径 | 是什么 | 是否有用 / 处理 |
|---|---|---|
| `/opt/agent-compose-data/bid-audit-agent/` | 项目配置 + 完整 `skills/bidding-tendering/`（含真实词表 `rules/`）+ `workspace/` 样例 | **有用**（改输入/配置改这里；skill 必须保留） |
| `/opt/agent-compose-data/sandboxes/<id>/` | 每次运行的沙箱副本（含该次 run 写出的文件） | 历史可清（2026-12-16 已清）；需要产出先 `cp` 出来再清 |
| `/opt/agent-compose-data/workspaces/<id>/` | daemon 保存的工作区快照（每份含复制进去的输入，曾达 ~1.5G） | 历史可清，不影响项目（2026-12-16 已清） |
| `/opt/agent-compose-data/volumes/` | Docker 命名卷 `pydeps`（python-docx/lxml/pymupdf） | **有用**，只读挂载 `/opt/pydeps` |
| `/opt/agent-compose-data/bid-audit-agent/skills/` | 审核 skill（46 文件）+ `docx-safe-edit`/`docx-toolkit` 两个体检工具目录 | **有用**，只读挂载到沙箱 `/opt/skill`，全量审核的 S9 依赖它们 |
| `/opt/agent-compose-data/data.db*`、`loaders/`、`images/` | daemon 状态/运行记录/镜像元数据 | **有用**，勿删 |
| `/opt/bid-audit/output/` | demo 报告 `final_report.{html,md}`、`quick_report_sample.md`、样例审计日志 | **有用**（均为脱敏样例；真实归档已删） |
| `/opt/bid-audit-private/` | 仅 `private.json`（真实客户/友商/废标**检查词表**，只读注入 OctoBus） | **有用且必须保留**（词表是检查规则，不是标书/报告内容）；`real_final/` 真实报告已移出并删除 |
| `/opt/bid-audit-service/`、`/opt/bid-audit-pydeps/` | OctoBus 能力服务包、python 依赖源 | **有用**；原完整 skill 备份 `/opt/bid-audit-skill/` 与 `workspace/skill/` 副本已删除（项目目录只保留与仓库一致的 46 文件审核 skill） |

清理已停止沙箱（实测 `rm` 成功；不要清理 running 状态）：

```bash
# 先看 sandbox id / 状态
docker exec agent-compose-daemon agent-compose --host http://127.0.0.1:7410 \
  --file /data/bid-audit-agent/agent-compose.yml ps --all

# 删除某个已停止沙箱（示例）
docker exec agent-compose-daemon agent-compose --host http://127.0.0.1:7410 \
  --file /data/bid-audit-agent/agent-compose.yml rm <SANDBOX_ID>
```

2026-12-16 数据最小化清理：删除历史 `sandboxes`/`workspaces`、`/opt/bid-audit-skill/` 备份、`workspace/skill/` 副本、`/opt/bid-audit-private/real_final/` 与 `output/archived_reports/` 中的真实产物；服务器只保留项目配置、审核 skill（46 文件，含真实词表规则，与仓库一致）、样例输入、检查词表与 demo 报告。源文件自动清理仍按 §8.10 每天 00:00 运行（运行中跳过）。

### 8.9 正式全量审标（真实 888 页 PDF，开发阶段已执行；产物已移出服务器）

**已产出的最终报告**（仅本机离线私有归档，不在服务器/仓库）：

- 开发阶段用原完整 skill 对一份真实 888 页投标 PDF 完成全量审核：原版 `review_bid.py` 18/19 步完成（S8 跨材料复用因未提供历史参考标书、按声明 SKIP，未伪装已跑）；S0 自检全绿；S2b 命中标点问题、S2c 命中符号失配、S2d 分块通读 129/129 块（候选 150 条）；人工专项 11 项逐条填写并做视觉核查；最终产出 16 节 HTML 报告 42,428 字节、审核结论 28KB、底稿 126KB、人工专项 9KB，整改清单 11 条。
- 按数据最小化要求，16 个真实产物已移出服务器，只保存在本机仓库外私有归档：仓库 `private-output/` 4 份核心（`real_report_final.html`、`real_report6.md`、`real_report6.conclusion.md`、`real_report6.manual.filled.md`，SHA-256 见该目录 `README.md`；已于 2026-12-16 与服务器文件逐一核对一致）+ 仓库外 `标书审核-真实产物-其余14份-20261216.zip`。服务器与公开仓库均不含真实投标文件或真实审核报告内容。
- 复跑真实材料需要自行把真实 PDF/招标文本放入 workspace（仓库与服务器不提供），按原版 skill 流程执行，耗时与模型成本明显高于样例，**不作为 1 分钟验收项**；快速验证请用 §8.4 的样例触发与 §8.5 的 demo 报告。复跑步骤：① 真实 PDF/招标文本/需求书文本/PDF 原生核对 JSON 放项目 workspace；② 沙箱内执行原版 `skills/bidding-tendering/scripts/review_bid.py` 产底稿/人工待办/覆盖表（`--client` 必传；SKIP 需用户声明理由）；③ 逐条填 11 项人工专项（图片类用视觉模型/人工，S2d 用 `read_through_check.py` 分块通读后人工判断）；④ 按 16 节模板写《审核结论.md》；⑤ `render_review_report.py --draft ... --manual ... -o 审核报告.html` 通过 preflight/台账对账/P0 溯源/样式闸门（exit 0）；⑥ 真实产物另存到服务器外的离线私有位置，不留在服务器/仓库。

### 8.10 标书源文件自动清理机制（保留报告）

审核完成后，服务器上留存的**上传源文件**会自动删除，只保留审核报告、日志和运行所需样例；这样减少敏感资料留存，同时释放磁盘。实现与实测：

```bash
# 查看已安装定时任务（root crontab）
crontab -l | grep bid-audit-cleanup
# 0 0 * * *     每天 00:00 清理已审核源文件（保留报告；审核中的新上传文件不动）

# 手动预览（dry-run，不删除）
python3 /opt/bid-audit/cleanup_sources.py --only-reviewed
# 手动立即清理（正常情况用 cron 即可）
python3 /opt/bid-audit/cleanup_sources.py --apply --only-reviewed

# 清理日志
tail -20 /opt/bid-audit/cleanup.log
```

规则（`ops/cleanup_sources.py`，服务器路径 `/opt/bid-audit/cleanup_sources.py`）：

- **清理范围**：项目 workspace 顶层的上传源文件（`.pdf/.docx/.doc/.xls(x)/.ppt(x)/.txt/.csv/.json/.zip` 等）、每次运行的沙箱副本 `sandboxes/*/workspace` 顶层、工作区快照 `workspaces/*/content` 顶层、全量审核临时副本 `real_workspace*` 顶层。
- **只删已审核的**：默认 `--only-reviewed`，只删修改时间 ≤ 最近一次成功审核完成时间的源文件；最近一次成功审核之后新上传的文件先保留（避免审核前被误删）。查不到成功审核记录时一个文件都不删。
- **永久保留**：`sample_bid.txt`、`octobus_call.py`（`skill/` 目录如存在也保护）；报告类文件（`*.html`、`*.md` 含报告/结论/底稿/人工专项/quick_report/report 等关键词）永不删除；`/opt/bid-audit-private/private.json` 词表不触碰。
- **报告先归档**：沙箱副本/工作区快照/临时副本里如果发现报告文件，先复制到 `/opt/bid-audit/output/archived_reports/<来源>/`，然后再清理源文件。
- **运行保护（重要）**：清理前先查询 agent-compose 运行记录与沙箱状态；只要存在 `pending/running` 的审核任务、未结束沙箱，或宿主机有 `review_bid.py` 进程，本次直接输出 `[skip] 存在审核任务正在运行...` 并跳过，不删除任何文件；daemon 查询失败/状态无法确认时同样保守跳过（宁可不清）。`--all` 也受运行保护，审核结束后下一次定时或手动执行才清理。
- **权限边界**：清理脚本运行在宿主机 root cron，不属于 Agent 能力，也不在 OctoBus 暴露文件删除方法（Agent 本身无删除/文件系统权限）。
- **实测结果（2026-12-15）**：首次执行 `--apply --only-reviewed` 删除已审源文件 113 个、归档报告 9 份；`sandboxes` 139M→22M，`workspaces` 1.5G→41M，`/opt/bid-audit-private` 366M→16M，根分区已用 18G→17G（可用 31G）；清理后在 workspace 只剩 `sample_bid.txt`、`octobus_call.py`、`skill/`，定时触发复测 29.5 秒 `succeeded`。（2026-12-16 数据最小化后已移除 `skill/` 副本并清空历史沙箱/快照。）
- **策略实测**：在 workspace 新建未审核文件（当前时间）时 dry-run `deleted=0`（保留）；把其 mtime 改到审核完成时间之前后 dry-run 显示将删除。手动清理命令跑完 `deleted=0`（幂等）。
- **运行中保护实测（2026-12-15）**：用一个早于上次成功审核时间的测试源文件，手动 `run bid_auditor -d` 启动审核任务后执行 `cleanup_sources.py --apply --only-reviewed`，脚本输出 `[skip] 存在审核任务正在运行，本次不清理任何文件（sandboxes=919fc3bdcb99:running）`，测试文件仍在；停止任务后再次 dry-run 恢复正常扫描并 `deleted=0`。
- **全量审核残留清理**：先删除 `/opt/bid-audit-private/bids/`（`bid.txt`/`tender.txt`）与 `real_workspace2/`、`real_workspace3/`、`real_workspace_copy/` 三个工作副本；再核对真实报告哈希（最终 HTML SHA-256 `af1fee80…`，与本地 `private-output/real_report_final.html` 一致）后，将真实报告移出服务器并删除 `real_final/`。`/opt/bid-audit-private/` 现仅余 `private.json`（16K，检查词表），服务器 `/opt` 下无真实投标 PDF/DOCX、无真实审核报告残留。
- **数据最小化（2026-12-16）**：真实报告 16 份精简为本机 4 份核心 + 1 个仓库外压缩包；删除 `/opt/bid-audit-private/real_final/`、`/opt/bid-audit/output/archived_reports/`（含真实历史归档）、历史 `sandboxes`/`workspaces`、`/opt/bid-audit-skill/` 备份与 `workspace/skill/` 副本；`/opt/bid-audit/output/final_report.{html,md}` 替换为脱敏样例 demo 报告（9,502 / 4,489 字节）。保留审核 skill（46 文件，含真实词表 `rules/*.json`，与仓库一致）与 `private.json`。清理后触发样例复测 succeeded（见 `docs/部署状态-服务器实测.md` 第九节）。

> 需要强制清掉所有源文件（不检查是否审核过）时：`python3 /opt/bid-audit/cleanup_sources.py --apply --all`。

### 8.11 常见问题与排查

| 现象 | 原因 / 处理 |
|---|---|
| 执行 `octobus` 命令报 `token: No such file or directory` | 手敲了 `<token>` 占位符，shell 把 `<` 当重定向；改用 8.3 的 `sh -c 'OCTOBUS_ADMIN_TOKEN=$OCTOBUS_BOOTSTRAP_ADMIN_TOKEN ...'` 命令原样复制 |
| `scheduler trigger` 立即 failed，报 `skill name mismatch: configured "bid-audit", SKILL.md "bidding-tendering"` | skill 目录名与 `SKILL.md` frontmatter `name` 不一致；改名目录为 `skills/bidding-tendering` 并同步 `agent-compose.yml` 后执行 `agent-compose up`（本次已修复，见「五、问题复盘」第 14 条） |
| `docker ps` 看到多个 `agent-compose-xxxx` | 每次 run 的一次性沙箱容器，不是项目；正常；停止的可用 8.8 `rm` 清理 |
| 触发后 `scheduler runs` 有两条记录 | 一条触发执行记录 + 一条 Agent 运行记录（共用同一 sandbox），状态 succeeded 即可；用 `--json` 可看到 `trigger_source` 等字段差异 |
| `logs` 输出很多 `[tool:tool]` | OpenCode 工具调用事件占位；报告正文在日志后半段，用 `tail -40` 即可 |
| 触发长时间 `running`（偶发模型侧卡顿） | 先看 `scheduler runs` 与 `logs --run <RUN_ID> | tail -20`；必要时 `scheduler stop <RUN_ID>` 取消后重触发（本次验证出现过 1 次 >2 分钟卡住，取消后重触发 31 秒成功） |
| 在项目 workspace 找不到 Agent 生成的文件 | Agent 写在本次沙箱副本 `/opt/agent-compose-data/sandboxes/<sandbox-id>/workspace/`；用 `find /opt/agent-compose-data/sandboxes -name "<文件名>"` 定位后 `cp`/下载（见 8.4 B） |
| 找不到/打不开 HTML 最终报告 | 服务器固定下载路径 `/opt/bid-audit/output/final_report.html`（当前为脱敏样例演示报告，基于 `sample_bid.txt` 生成，禁止商用）；用 §8.5 的 `scp` 下载到本机再打开；真实全量审核报告只在本机仓库外私有归档（`private-output/` 4 份核心 + 压缩包） |
| 下载报 No such file or directory | 先看提示符：`root@iZ...` 是**服务器 SSH 窗口**（服务器没有 `~/Desktop`），先输入 `exit` 回到本机终端，再执行 §8.5 带 `SSH_CONNECTION` 自检的命令；使用固定 ASCII 路径 `/opt/bid-audit/output/final_report.html`；不要用带引号的远端通配符（新版 scp 默认 SFTP 不展开）；需要原文件时先 `ls` 看真实中文文件名 |
| 上传真实标书后何时删除源文件 | 每天 00:00 由 cron 自动清理已审源文件（全量审核可能超过 10 分钟，因此不做高频清理）；审核中的新上传不动；想立即清理可手动执行 `python3 /opt/bid-audit/cleanup_sources.py --apply --only-reviewed`；报告先归档到 `/opt/bid-audit/output/archived_reports/`（演示环境仅留脱敏样例产物；真实报告请另存服务器外，§8.10） |
| 定时清理时审核还在跑会不会误删 | 不会。脚本执行前检查运行记录与沙箱状态，发现 `pending/running` 任务直接 `[skip]`，不删任何文件；查询失败也保守跳过；停止/完成后的下一次执行才正常清理（§8.10） |
| `cleanup_sources.py` 会不会删报告/样例 | 不会：报告文件永不删并额外归档到 `archived_reports/`；`sample_bid.txt`、`octobus_call.py`、`skill/` 在保护名单 |

### 8.12 正反向回归测试

仓库 `tests/` 提供服务层与本地脚本两层回归测试；测试源码不硬编码真实词表（服务层在容器内从 `/opt/private/private.json` 动态取词条，输出只打印规则与计数），不包含真实标书/审核报告内容。

```bash
# 1) 本机（或服务器）脚本层：12 项，无第三方依赖
python3 tests/test_scripts.py
# 覆盖：布署→部署命中、增值税恒等条目不误报、增殖税仍命中、真叠字命中；
#       正偏离行 WARN / 负偏离/无偏离不报；无出处 SUSPECT / 有出处 OK；
#       单稿词重复 / 两版整段删除；报告模板 assets 存在。

# 2) 服务层（服务器 octobus 容器内）：OctoBus 10 个方法 46 项断言
docker cp tests/test_octobus_methods.cjs octobus:/tmp/
docker exec octobus node /tmp/test_octobus_methods.cjs
docker exec -u 0 octobus rm -f /tmp/test_octobus_methods.cjs
# 实测：===== 合计 46 项：PASS 46 / FAIL 0 =====
# 覆盖：客户名方案语境 BLOCK / 业绩语境 WARN / 本项目客户名豁免；
#       竞品普通语境与合作语境 WARN；截止时间北京时间过期 BLOCK（时区回归）、
#       ISO 日期格式、未过期不报、非法日期不误报；VerifyEvidence 原文包含（跨空白）、
#       未命中 BLOCK、空 claim INFO、无 source BLOCK/NoSource；
#       CheckTypos 正反向（布署/双标点/增殖税/真叠字/docx_base64 vs 增值税/年青/叠字跨词边界）；
#       正偏离只认正偏离行；无出处缺 tender INFO 跳过与 SUSPECT/OK；
#       冗余单稿/PDF 过滤/整段删除；口吻 T1/T2 与白名单；RunFullReview 聚合统计与空输入。
```

完整测试记录与问题对应关系见 `docs/测试报告-正反向测试.md`。

### 8.13 客户端脚本与服务方法（上传 → 审核 → 下载报告）

> 面向使用者：不需要记服务器命令。把「投标文件 + 招标文件」放到本机桌面，敲一条命令，脚本自动完成 **转文本 → 上传 → 审核 → 下载报告到本机**。脚本在仓库 `ops/`（可直接交付给任何持有服务器账号的人使用，不含口令与密钥）。

#### 8.13.1 两个脚本（快审 / 全量，按需选一个）

| 脚本 | 命令 | 做什么 | 耗时 | 产物 |
|---|---|---|---|---|
| **快审** | `bash ops/bid-audit-quick.sh` | 只跑 OctoBus 8 类确定性检查（客户名/竞品/废标与截止时间/错别字/正偏离/无出处/冗余/应答口吻） | 约 30–60 秒 | `快速报告-<时间戳>.md` |
| **全量审核** | `bash ops/bid-audit-full.sh` | 引擎全链路（18 步执行台账 + 34 项覆盖表 + 11 项人工专项）→ 模型判读写结论 → 注入机械表格 → 渲染 HTML 报告（闸门不过不出报告） | 约 5–30 分钟（随稿件体量；阶段二模型判读默认上限 2 小时，可用 `BID_AUDIT_STAGE2_TIMEOUT=秒数` 调整） | `审核报告-<时间戳>.html` + `审核结论-<时间戳>.md` + `审核底稿-<时间戳>.md` |

> **不必两个都跑**：全量审核的第 2 阶段里已经跑了同一套 8 类确定性检查并与引擎台账交叉校验，还额外覆盖人员证书、截图举证、偏离表、漏项/多写、点对点应答等全量项。快审脚本的价值是「刚改完稿 30 秒摸底」或「只想看机器能判的硬伤」；正式交付前跑全量即可。
>
> 只有技术部分、没有商务册/人员材料也能审：范围声明写在 `--scope`（默认即「本次仅技术部分：商务报价、资格文件、人员材料未提供」），未提供部分在报告里写「本次未提供-不在审查范围」，**不得臆造缺失结论**。

#### 8.13.2 两种方法

**方法 A · 本机跑脚本（推荐给使用者）**：一条命令完成上传→审核→下载，产物直接落到本机目录。

```bash
bash ops/bid-audit-quick.sh     # 快审
bash ops/bid-audit-full.sh      # 全量审核
```

**方法 B · 服务器上手动执行（给已经在服务器上的人）**：README §8.4 的 `docker exec … scheduler trigger` / `run bid_auditor -d --prompt …` 全部可用，产物在沙箱与 `/opt/bid-audit/output/`，再用 §8.5 的 `scp` 下载。方法 B 与方法 A 走的是同一套服务端链路，区别只是编排由脚本代劳。

#### 8.13.3 脚本用法

```bash
# 1) 把两个文件放到桌面，并改成固定名字（xxx 是占位符，表示任意扩展名）
#      bid.xxx     ← 投标文件（投标方写的应标文件）
#      tender.xxx  ← 招标文件（招标方发的招标书/需求书）
#    不改名也能跑：脚本按关键词自动识别（投标|应答|标书 → 投标；招标|采购|需求 → 招标），
#    并在开头打印「角色确认」，务必核对——搞反会让审核结论失效。

# 2) 本机执行（提示输入服务器 root 口令；配好 SSH 公钥可免密）
bash ops/bid-audit-full.sh
```

参数与环境变量（两个脚本通用）：

```bash
--src <目录>              # 源文件目录（默认桌面）
--out <目录>              # 报告输出目录（默认桌面）
--scope "<范围声明>"       # 审查边界（默认「本次仅技术部分…」）
--client "<客户名>"       # 本项目客户名（豁免该客户名命中）
--base-date YYYY-MM-DD    # 投标截止日（年龄/有效期重算）
--keep                    # 不自动删除服务器上的源文件
BID_AUDIT_HOST=user@1.2.3.4            # 换服务器
BID_AUDIT_SSH_KEY=~/.ssh/id_ed25519    # 用密钥登录
```

#### 8.13.4 支持格式与依赖

| 输入 | 转换方式 | 依赖 |
|---|---|---|
| `.txt` / `.md` | 直接复制；另转 docx 供引擎用 | 无 |
| `.docx` | 脚本内嵌**纯标准库**提取器（段落 + 表格行，与服务端 `docx_to_text.py` 同口径）；原 docx 直接上传给引擎 | python3 |
| `.doc` / `.rtf` / `.html` | macOS `textutil`；Linux 用 LibreOffice `soffice` | textutil 或 soffice |
| `.pdf` | `pdftotext`（poppler-utils）或 python3 的 `pymupdf`；PDF 来稿由引擎自动还原为审标中间稿 | 二者之一 |

其他依赖：bash、ssh/scp（口令交互式输入，脚本内不含任何口令）。扫描版 PDF 没有文字层，转换结果会明显偏小，需先做 OCR。

#### 8.13.5 全量审核的三阶段与产物

1. **阶段 1 · 引擎（无模型参与，确定性）**：`review_bid.py` 跑 18 步（文本提取、招标条款抽取、文字硬伤、单稿冗余、分块通读、结构体检、举证要求清单、模板体检、应答口吻、人员五件套矩阵、截图举证、docx 结构/排版体检、漏项多写、点对点应答对照…），产出**执行台账 + 检查项覆盖表 + 各步明细 + 人工待办模板**；未提供输入的步骤（S6 人员名单 / S8 历史标书 / S12 合同扫描件）必须以 `--allow-skip` 显式声明理由（不声明即判「审核未完成」，退出码非 0）。S0 与 S2 已在服务器落地：S0 走 `scripts/server_selfcheck.py`（规则 JSON + 引擎语法 + Node + 核心脚本自检），S2 用沙箱自带 `/usr/bin/node` 启动 `engine/upload-server.js` 并 POST `/api/check-text`，不再是「未部署」。
2. **阶段 2 · 模型判读**：按底稿逐条填写 11 项人工专项（文本层能判的写结论与证据位置；需看图/看原件的写明「本次为文本层判定，视觉/原件复核待人工补」，「逐张看图」如实填「否」），再跑 OctoBus `RunFullReview`（投标文件 + 招标文件一起传）与 `VerifyEvidence` 回原文校验，写 `审核结论.md`（元信息 + 整改清单 + 16 节）。阶段二在服务器**后台独立运行**（`setsid nohup`，脱离 SSH 会话；状态/日志写 `/tmp/bid_audit_stage2.state|.out`），本机每 15 秒用短连接轮询新增日志与状态：SSH 查询失败只告警重试、主连接断开自动重连（可能再输一次口令），不会把运行中的任务误判为失败；服务器端每 30 秒写一条「模型判读中… 已等待 Xs」心跳，每 60 秒用 `inspect run <RUN_ID>` 核对任务状态，任务 failed/stopped 或 succeeded 但未产出 `审核结论.md` 时立即报错退出；默认上限 7200 秒（2 小时，大文件可用 `BID_AUDIT_STAGE2_TIMEOUT=秒数` 调大）。重跑会先 kill 旧的阶段二 watcher。**阶段二沙箱只带文本**（worker 在启动 run 前删掉 `bid_original.*` / `tender_original.*`，prompt 输入清单同步不含受审文件原稿——阶段二只用文本与底稿，避免 100MB+ 大 docx 随沙箱初始化或被误读）；worker 每 15 秒读 `/proc/meminfo` 做**内存守卫**：3.5G 小内存机上**可用内存 < 350MB 且（无 swap 或 swap 余量 < 1GB）**时才 `docker rm -f` 本轮沙箱保住主机，状态写 `memory_guard`，本机轮询专门报错退出；可用内存偏低但 swap 尚有余量（如 3.64GB）时只在日志里打告警、不终止（2026-12-16 10:29 修复：旧规则「可用内存 < 350MB 或 swap 余量 < 300MB」把 93MB 可用 / 3.64GB swap 余量的正常波动误杀）。提示词另有两条硬约束（2026-12-16 11:45 实跑生效）：①「缺节＝白跑」——结论必须按 16 节模板逐节写全，缺一即 preflight 不过；② 整改清单 P0 位置的写法必须含至少一个定位锚（`第 N 行` / `第 N 章(节)` / `N.N` / `P4` / 条款号 / 附件(附表)名 / 偏离表 / 表 N / 图 N），示例「投标文件 第 42-43 行（采购需求偏离表落款）、投标文件 第 3 章 3.2 节」，不许写「全文」「详见底稿」这类泛化词。
3. **阶段 3 · 注入 + 渲染（闸门）**：`ops/inject_review_sections.py` 把底稿的台账/覆盖表与人工待办表**原样注入**结论（数字与证据一处不改，避免模型抄错）；对原样保留引擎「疑似缺失 / P0 原始计数」措辞且同行没有核销交代的行，只在说明列追加一句「（引擎原报；核销/复核见「已核销的假阳性」「人工专项判定」节）」指向（否则渲染器的「结论内部自洽闸」会以「第 2 节说没有、第 13 节说有」拒出报告）。再由 `render_review_report.py` 过闸门（底稿体检 / 覆盖表全跑 / 人工专项填满 / 台账与证据对账 / 结论内部自洽）出 HTML；闸门不过就**不出报告**，只在结论 md 上如实留痕。整改清单用圈码编号：支持 ①–⑳ + ㉑–㉟ + ㊱–㊿ 共 50 条（prompt 要求尽量 ≤20 条、同类合并为一条；2026-12-16 修复：实测模型一次给了 21 条被「圈码不够用」拒出报告，现扩到 50 条，样式检查同步兼容）。P0 溯源闸 `check_p0_traceability` 认 `第 N 行`、`L46`、`S11`、`P4`、`N.N`、章节/附件/表图号等定位锚（2026-12-16 修复：旧正则不认 `L数字`/`S数字`，且 `--check-only` 没调用该闸导致本地自检假通过；现 `--check-only` 与正式渲染调用同一套检查函数）。
4. **下载与清理**：下载前先检查/重建 SSH 主连接（`common_ssh_ready`：`ssh -O check` 不通就删 socket 重连，可能再输一次口令）；单个产物下载失败会重连后重试一次，并把 `scp` 报错打出来。三份产物齐全才 `common_cleanup`（删服务器 workspace 源文件 + `rm --force` 最近 4 个沙箱容器），任一未下载成功则保留服务器现场并提示。注意：脚本里 `$变量` 后紧跟中文处一律写 `${变量}`——macOS 自带 bash 3.2 在 UTF-8 locale 下会把紧跟的全角括号吞进变量名，`set -u` 下直接报 `unbound variable` 退出。另一个已修坑（2026-12-16 10:44）：阶段二轮询的临时输出变量绝不能叫 `OUT`（会覆盖 common_init 的输出目录，导致下载目标变成 `ST=ok/审核报告-….html`、`scp: open local "ST=ok` 三份全失败），现改名 `POLL`。

产物：`审核报告.html`（自包含单文件）、`审核结论.md`、`审核底稿.md`（含台账与覆盖表，可回查每一步）。

#### 8.13.6 S9 依赖的两个体检工具（兄弟 skill 目录）

`review_bid.py` 的 S9（docx 结构合法性 + 排版规格）按「兄弟 skill」路径查找：`SKILLS = HERE.parent.parent` → `<skills 根>/docx-safe-edit/scripts/ooxml_structure_check.py` 与 `<skills 根>/docx-toolkit/scripts/docx_audit.py`。本地开发环境这两个脚本来自同机的 `docx-safe-edit` / `docx-toolkit` 两个 Word 工具 skill；服务器端已按同构复制到仓库 `skills/` 下（**只作为体检工具，审核流程只调用只读体检模式，不启用 `--fix`**），并通过 `agent-compose.yml` 的 `./skills:/opt/skill:ro` 只读挂载进沙箱。缺失时 S9 会判 FAIL 并导致渲染闸门拒绝出报告——这也是全量审核在服务器上必须补齐这两个工具的原因。

#### 8.13.7 交给别人使用（可交付性）

- 脚本只依赖 bash / python3 / ssh / scp 与常见转换工具，**不依赖开发者本机的任何私有路径**；仓库 clone 后即可运行（服务器侧 skill 与 OctoBus 能力已部署完毕）。
- 换服务器用 `BID_AUDIT_HOST=user@host`；免密用 `BID_AUDIT_SSH_KEY=~/.ssh/id_ed25519`；口令与密钥始终由使用者自己提供，脚本与仓库均不含凭据。
- 服务器侧存放同一份副本 `/opt/agent-compose-data/bid-audit-agent/ops/`（与仓库版本 md5 一致），便于没有 GitHub 访问权限时 `scp` 取用。
- 数据边界：真实标书仅在本机与服务器之间传输，审核结束即从服务器删除（另有每天 00:00 的自动清理兜底）；报告落到使用者本机；本项目禁止商用。
