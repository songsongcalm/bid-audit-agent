# 正反向测试

本目录是标书审核能力的回归测试：测试源码不硬编码真实词表，本地脚本用例使用合成/脱敏文本与规则断言；服务层用例在容器内从 `/opt/private/private.json` 动态读取词条，输出只打印用例名与规则断言、不打印词表。测试不包含真实标书正文或真实审核报告内容。

## 1. 本地脚本测试（无需第三方依赖）

```bash
python3 tests/test_scripts.py
```

覆盖：错别字/标点（含 `增值税` 恒等条目回归）、正偏离（只认偏离表「正偏离」行）、无出处表述（OK/SUSPECT 两态）、冗余/新旧稿 diff（单稿/整段删除）、报告模板 `assets/` 存在性。脚本从 `skills/bidding-tendering/scripts/` 读取（仓库只保留 skill 这一份，无顶层重复副本）。

## 2. OctoBus 10 个方法端到端测试（在服务器 octobus 容器内运行）

测试脚本直连 `bid-audit-1` 实例 gRPC，从容器内私有配置动态取词条（断言只输出规则与计数，不打印词表）：

```bash
# 服务器上（仓库目录或把脚本 scp 到 /tmp 均可）
docker cp tests/test_octobus_methods.cjs octobus:/tmp/
docker exec octobus node /tmp/test_octobus_methods.cjs
docker exec -u 0 octobus rm -f /tmp/test_octobus_methods.cjs
```

覆盖 10 个方法共 46 项断言，含正向命中与反向/边界：

| 方法 | 正向 | 反向 / 边界 |
|---|---|---|
| CheckClientName | 方案语境 BLOCK、业绩语境 WARN | 干净文本 0 命中、本项目客户名豁免、空输入 INFO |
| CheckCompetitor | 普通语境 WARN、合作/生态语境 WARN 且说明独立性风险 | 干净文本 0 命中 |
| CheckFatalRisk | 废标关键词 BLOCK、北京时间已过期（含 ISO 日期格式）BLOCK | 未过期不报、非法日期不误报 |
| VerifyEvidence | 原文包含（跨空白）0 命中、原文没有 BLOCK | 空 claim → INFO、无 source_text → BLOCK/NoSource |
| CheckTypos | 布署/双标点 WARN、增殖税、真叠字、docx_base64 输入 | 增值税正常用法不报、年青边界上下文过滤、叠字跨词边界过滤、空输入 INFO |
| CheckPositiveDeviation | 正偏离行 WARN + 参数数/加码参数 | 负偏离/无偏离/口头优于招标不报 |
| CheckUnsourcedTerms | 缺 tender_text → INFO 跳过；有 tender 且无出处 → SUSPECT WARN | 招标有出处不报 |
| CheckRedundancy | 单稿词重复 WARN、非 PDF 语句残缺 WARN、新旧稿整段删除 WARN | 响应应答固定栏目不误报、PDF 文本层语句残缺过滤 |
| CheckResponseTone | T1 口吻 WARN（我司需/需支持）、T2 举证待看图 INFO 聚合 | 需要/必须/所需白名单不误报、有截图线索不报 T2 |
| RunFullReview | 聚合统计与分项一致、规则类型齐全、ledger_id 前缀 | 空输入 INFO 提示 |

> 修改服务包或脚本后，需重新执行 `octobus service import bid-audit <包目录> --source-mode upload` 使实例加载新版本，再跑上述测试。
