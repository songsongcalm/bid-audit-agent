# 标书审核 Agent · 说明

> 本文件为项目架构与能力说明，不是 agent-compose 挂载的 skill 文件；实际挂载的 skill 位于 `skills/bidding-tendering/SKILL.md`（frontmatter `name: bidding-tendering`，目录名与 name 一致）。
>
> 本项目的审核能力来源于内部 `bidding-tendering` skill 的**完整审核子集**：包含全部审核脚本（27 个）、审核判据/参考文档（9 份）、审核报告模板（3 份）与真实规则词表（`rules/*.json` 5 份），与服务器审核部分同源同版本；**不包含**写标书、写技术需求书、立项报告、点对点应答生成、材料入库等能力（这些只保留在本机完整 skill，不部署、不入库）。
>
> 授权：仅限考核评估用途，**禁止商用**、再分发或生产部署（见 `LICENSE`）。客户/友商/品类/错别字检查词表（`rules/*.json` 与服务器 `private.json`）属于审核规则，**保留不脱敏**（否则无法按真实词表审核）；服务器与仓库不保留真实投标文件与真实审核报告内容。

## 一、定位

解决投标文件提交前的**废标风险、客户/竞品名残留、正偏离/无出处/冗余/口吻问题、结论证据链**问题。

**核心分工**：模型负责“该不该报、报什么级别、如何整合建议”，脚本/能力服务包负责“有没有、在哪一行、数值是否过期、证据是否在原文”。

## 二、架构

```
定时触发（cron: 0 2 * * *，UTC）/ 手动触发
    ↓
Agent（agent-compose guest 沙箱，provider: opencode，model: deepseek/deepseek-flash）
    ↓ ① 模型经 Runtime LLM Facade 调用（真实 Key 只在 daemon）
    ↓ ② bash 执行 workspace/octobus_call.py，经 capproxy → OctoBus 网关调能力
OctoBus 网关（127.0.0.1:9000，不对公网）
    service bid-audit → instance bid-audit-1 → capset bid-audit-agent → 显式 10 方法
    ↓
能力服务包（octobus-service/bid-audit，gRPC，官方 @chaitin-ai/octobus-sdk）
    ↓
输出：Markdown/HTML 审核报告（每条结论附原文证据 + ledgerId）
      + agent-compose 运行记录 + OctoBus 调用审计日志
      + 宿主机 cron 清理已审核源文件（保留报告）
```

不使用 codex 的原因：codex 强制 Responses API，跨协议桥转 chat_completions 时工具调用流缺少 `response.output_item.done`，模型发出的 tool_call 会被丢弃；OpenCode 走自定义 provider 的 chat_completions 直通，bash 工具调用闭环正常。

## 三、模型与脚本分工

| 谁 | 做什么 | 原因 |
|---|---|---|
| 脚本 / 能力服务包 | 关键词命中、字符位置、语境降级、截止日期计算、错别字、正偏离、无出处、冗余、应答口吻、原文包含性校验 | 确定性计算，每次结果一致 |
| 模型 | 在确定性 findings 基础上做语境研判：真风险/误报、定级、人工确认项、整合整改建议 | 语境判断没有硬规则 |

**边界**：模型不得直接生成“未核验的数据或结论”——每条关键结论必须能回到原文证据并带 ledgerId。

## 四、知识实质（可执行判据与误报经验）

- 客户名/竞品名残留看语境：业绩描述中提及客户名是正常案例不是串稿（降级 WARN），竞品名出现在合作/生态语境仍建议删除或中性化；自身品牌名豁免。
- 常见误报抑制：`响应/应答`、`会议议题`、`年青`等按上下文豁免。
- 投标截止时间必须与当前时间计算比较，早于当前时间 → BLOCK。
- `VerifyEvidence` 是字面包含校验：claim 必须是原文中的逐字片段；语义转述长句会被判“未找到结论”，这是调用写法问题，不是新风险。
- `CheckUnsourcedTerms` 缺少 `tender_text` 时明确返回 INFO 跳过，不臆造结论。
- `CheckPositiveDeviation` 只认偏离表“正偏离”行。
- 图片/版式/证书水印/截图证据属于视觉/人工专项，与文字层结论分开标注。

## 五、数据安全与授权边界

- `LICENSE`（中英双语）：仅限评估用途，**禁止商用**、再分发、衍生作品或生产部署。
- `skills/bidding-tendering/rules/*.json`：5 份真实审核规则词表（客户 77/4/254、友商 90、产品线 8、无关品类、错别字/标点），仓库与服务器**同源保留、不脱敏**；消费点可核对代码：`audit_bid_template.py` 直读 `vendors.json`/`clients.json`，`check_typos.py` 直读 `typo.json`，`server_selfcheck.py`（S0）校验全部 5 份与 `engine/upload-server.js` 内联表逐项一致（实测「规则 5/5｜引擎内联表同步 5/5」）；服务端另通过 `BID_AUDIT_PRIVATE_CONFIG` 读取 `/opt/bid-audit-private/private.json`（395 客户 / 92 友商 / 6 废标词 / 3 豁免，不入库、不经 Agent 传递）。**客户/友商名称清单是审核用候选检查词表，不是敏感数据；脱敏会导致无法审核**。
- `.gitignore` 排除 `.env`、`private-config/`、`*.pdf`、`*.docx`、`private-output/`、`output/`；真正敏感的投标文件正文与审核报告内容不入库、不上服务器（仅本机离线私有归档）。
- 仓库内无明文密钥、无服务器密码、无真实投标文件/真实审核报告内容；服务器公网地址仅出现在第八章可直接复制的运维/提交说明中。
- 审核完成后由宿主机 cron 清理已审核源文件，只保留报告（详见 README §8.10）。

## 六、部署与验证清单

- [x] agent-compose daemon、OctoBus daemon `restart: always`，端口仅绑定 127.0.0.1
- [x] `agent-compose status` 正常；`project ls` 可见 `bid-audit-agent`；`scheduler ls` 可见 `daily-bid-audit`
- [x] `skills/bidding-tendering` 目录名与 `SKILL.md` 的 `name: bidding-tendering` 一致
- [x] 模型凭据只在 daemon；模型真实调用并产出报告
- [x] OctoBus `status` 正常；service → instance → capset 完整；`capset list-methods` 为 10 个显式方法
- [x] 经 OctoBus 调用有 `grpc_code: OK` 审计日志
- [x] 控制面无 token 返回 401，公网无法访问 7410/9000
- [x] daemon 重启后状态、项目、触发器、能力集持久化
- [x] 源文件清理 cron 已安装并实测（运行中跳过）；真实报告已移出服务器，服务器仅保留脱敏样例与 demo 报告
- [x] 仓库无密钥/密码/真实投标文件/真实审核报告；`rules/*.json` 为真实审核词表（按口径不脱敏）；工作区干净（公网地址仅见部署/使用说明）
- [x] 正反向回归测试通过（`tests/`：本地 12 项 + OctoBus 10 方法 46 项）
