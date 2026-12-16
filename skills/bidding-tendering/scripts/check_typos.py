# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""错别字 / 衍生字（形近·同音·连字衍字）核查 —— 审查必执行步骤（2026-11-04 用户明令固化）。

为什么独立成脚本：
  review_bid.py 的 S2 会调用 audit_bid_template.py，其中含「文字硬伤五探针」，
  但该步结果淹没在引擎大报告里、不进台账也不进覆盖表，导致「跑了但没展示」。
  本脚本把错别字/衍生字核查**单独抽出、可定位到页码、可直接进报告**，并作为
  一条独立 COVERAGE 项 + ledger 步骤，杜绝「漏跑 / 漏展示」。

输入：docx（原生，含表格）或 纯文本（PDF 抽取全文，须带 `===== PDF_PAGE N =====` 标记）。
输出：JSON（findings 带页码与上下文）+ 人类可读摘要；退出码 0=无命中 1=有命中（classify 视为「查出问题」非失败）。

视觉确认优先（用户铁律）：本脚本只做文本层定位；对「是否过期/证书类别/编号/日期/图内姓名」
这类需看图的信息不在此列，须逐张看图。错别字本身可由文本层判定，故直接出结论。
"""
import argparse
import json
import re
import sys
from pathlib import Path

# —— ① 衍字（连字衍字 / 叠字冗余）：(.)\1，带白名单 ——
TYPO_WHITE = set(
    "时时 一一 渐渐 常常 往往 刚刚 仅仅 逐步 层层 点点 种种 件件 次次 纷纷 轻轻 紧紧 牢牢 "
    "默默 明明 白白 整整 处处 面面 年年 月月 天天 恰恰 断断 续续 刚刚 偷偷 暗暗 缓缓 翩翩 彬彬 "
    "孜孜 津津 炯炯 井井 亭亭 楚楚 栩栩 奄奄 勃勃 洋洋 绵绵 潺潺 粼粼 皑皑 蒙蒙 隆隆 历历 "
    "翼翼 赫赫 滔滔 源源 悠悠 咄咄 鼎鼎 济济 营营 孜孜 循循 娓娓 喋喋 侃侃 凿凿 昭昭 谆谆".split()
)

# PDF 抽取文字按行切分，相邻两词同字（符合+合规、执行+行为、本地+地址、使用+用户…）
# 会被 (.)\1 误判为叠字。这些是「词边界噪声」，不是真衍字，整体豁免。
# 来源：三份投标 PDF 实测，①探针命中的叠字 100% 落在此集合（真实衍字极少）。
TYPO_BOUNDARY_FP = set(
    "合 行 地 用 为 关 事 组 试 进 国 理 结 测 谢 分 备 证 能 部 周 接 满 应 帐 户 址 "
    "下 上 中 内 外 前 后 时 间 大 小 高 低 多 少 长 短 新 旧 本 总 全 各 每 某 该 此 其 "
    "之 的 了 着 过 个 种 类 项 等 及 与 和 或 且 并 但 而 则 若 如 对 向 从 在 到 于 把 "
    "被 使 让 给 以 因 由 经 通 将 已 未 不 无 有 可 需 须 必 要 据 按 照 根 "
    "工 体 燕 现 品 牌 名 务 码 你 们 它 她 他 我 这 那 哪 谁 什 么 怎 么 为 啥 ".split()
)

# —— 同音 / 形近 错别字疫苗库（error_form → correct；仅收录「错误形态几乎必错」的高置信单向对）——
# 来源：投标文档高频误用；每对经人工核定（避免语境误报）。新增须登记理由。
# ⚠️ 不收上下文歧义词（如 权利/权力、化装/化妆 双向可通），否则会把正确用法误报。
TYPO_VACCINE = {
    "帐号为": "账号",          # 帐号→账号（央行标准用「账号」）
    "银行帐号": "银行账号",
    "帐户": "账户",
    "布署": "部署",
    "按布署": "按部署",
    "启示": "启事",            # 招标/征集用「启事」非「启示」
    "招领启示": "招领启事",
    "招聘启示": "招聘启事",
    "签定": "签订",            # 规范用「签订」非「签定」
    "增殖税": "增值税",
    "和霭": "和蔼",
    "坚強": "坚强",            # 繁体混入
    "一愁莫展": "一筹莫展",
    "走头无路": "走投无路",
    "甘败下风": "甘拜下风",
    "泊来品": "舶来品",
    "针贬": "针砭",
    "脉博": "脉搏",
    "迫不急待": "迫不及待",
    "重迭": "重叠",
    "精萃": "精粹",
    "默守成规": "墨守成规",
    "不孝之徒": "不肖之徒",
    "挺而走险": "铤而走险",
    "世外桃园": "世外桃源",
    "饮鸠止渴": "饮鸩止渴",
    "沤心沥血": "呕心沥血",
    "出奇致胜": "出奇制胜",
    "穿流不息": "川流不息",
    "再接再励": "再接再厉",
    "变本加利": "变本加厉",
    "礼上往来": "礼尚往来",
    "无尚光荣": "无上光荣",
    "年青": "年轻",
}

# 仅做单向「错误形态」命中；correct 仅供报告提示，不改写原文。
VACCINE_ERR = list(TYPO_VACCINE.keys())

# —— 规则真源 rules/typo.json（17 条高置信正则，与 S2 引擎 typoLib 同源）——
# 直接读 JSON 而不是在脚本里再抄一份：改词库只改 rules/typo.json，
# 引擎内联表由 server_selfcheck.py 校验与真源一致，避免两套规则漂移。
RULES_TYPO = Path(__file__).resolve().parent.parent / "rules" / "typo.json"

def load_typo_rules():
    """读取 rules/typo.json 并编译为 Python 正则；文件缺失/损坏返回空表。"""
    try:
        data = json.loads(RULES_TYPO.read_text(encoding="utf-8"))
        out = []
        for r in data.get("rules") or []:
            pat = r.get("pattern") or ""
            msg = r.get("msg") or ""
            if not pat:
                continue
            try:
                out.append((re.compile(pat), msg))
            except re.error:
                continue
        return out
    except Exception:
        return []


def iter_lines(text):
    """yield (page, lineno_in_page, text)。PDF 全文带 `===== PDF_PAGE N =====` 标记。"""
    page = 0
    for raw in text.split("\n"):
        m = re.match(r"===== PDF_PAGE (\d+) =====", raw)
        if m:
            page = int(m.group(1))
            continue
        yield page, raw


def scan(text: str) -> list:
    findings = []
    typo_rules = load_typo_rules()
    for page, line in iter_lines(text):
        # ① 衍字（跳过叠词白名单 + 词边界噪声字符；后者是 PDF 抽取相邻同字的假阳性）
        for m in re.finditer(r"([\u4e00-\u9fa5])\1", line):
            tok = m.group(0)
            if tok in TYPO_WHITE:
                continue
            if m.group(1) in TYPO_BOUNDARY_FP:
                continue
            findings.append(("①衍字", tok, page, line[max(0, m.start() - 25):m.start() + 25]))
        # ③ 双标点
        for m in re.finditer(r"，，|。。|、、|；；|：：", line):
            findings.append(("③双标点", m.group(0), page, line[max(0, m.start() - 25):m.start() + 25]))
        # ④ 符号配平（先剔编号避免误报）
        core = re.sub(r"（[\d一二三四五六七八九十]+）", "", line)
        core = re.sub(r"(^|[；;：:。、\s])[\d一二三四五六七八九十]+）", r"\1", core)
        for m in re.finditer(r"（[^（）]*））|（（|））|【】|“”", core):
            findings.append(("④符号不配平", m.group(0), page, line[max(0, m.start() - 25):m.start() + 25]))
        # ⑤ 标点混排 / 句号错位
        for m in re.finditer(r"[。，、；：][,;]|[,;][。，、；：]", line):
            findings.append(("⑤标点混排", m.group(0), page, line[max(0, m.start() - 25):m.start() + 25]))
        for m in re.finditer(r"(?:满足|具备|符合|达到|涵盖|包括|适应|覆盖|支持|提供|实现|保证|保障|完成)。[\u4e00-\u9fa5]{2,6}[，,；;]", line):
            findings.append(("⑤句号错位", m.group(0), page, line[max(0, m.start() - 25):m.start() + 25]))
        # ② 同音误用（疫苗库单向命中）
        for err in VACCINE_ERR:
            if err in line:
                idx = line.find(err)
                findings.append(("②同音误用", err + "→" + TYPO_VACCINE[err], page,
                                 line[max(0, idx - 25):idx + len(err) + 25]))
        # ⑥ 规则真源 rules/typo.json（17 条：衍字/同音/双标点/占位符/语法搭配）
        for rex, msg in typo_rules:
            for m in rex.finditer(line):
                ctx = line[max(0, m.start() - 25):m.start() + 25]
                findings.append(("⑥规则库", m.group(0), page,
                                 (ctx + "｜" + msg) if msg else ctx))
    # 同一位置同一命中只保留一条（例如「，，」同时命中 ③双标点 与 ⑥规则库）
    uniq, seen = [], set()
    for f in findings:
        key = (f[1], f[2], f[3].split("｜")[0])
        if key in seen:
            continue
        seen.add(key)
        uniq.append(f)
    return uniq


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src", help="docx 或 纯文本（PDF 抽取全文，带 PDF_PAGE 标记）")
    ap.add_argument("--out", default="", help="JSON 输出路径")
    ap.add_argument("--limit", type=int, default=0, help="最多展示条数（0=全部）")
    a = ap.parse_args()

    p = Path(a.src)
    if p.suffix.lower() == ".docx":
        import docx
        d = docx.Document(str(p))
        parts = [para.text for para in d.paragraphs]
        for t in d.tables:
            for row in t.rows:
                parts.append(" | ".join(c.text for c in row.cells))
        text = "\n".join(parts)
        page_tag = False
    else:
        text = p.read_text(encoding="utf-8")
        page_tag = "===== PDF_PAGE" in text

    findings = scan(text)
    # 汇总
    summ = {}
    for f in findings:
        summ[f[0]] = summ.get(f[0], 0) + 1

    if a.out:
        out = {
            "source": str(p),
            "mode": "docx" if p.suffix.lower() == ".docx" else "pdf-text",
            "total": len(findings),
            "summary": summ,
            "findings": [{"type": t, "hit": h, "page": pg, "context": ctx}
                         for t, h, pg, ctx in findings],
        }
        Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    # 人类可读摘要
    print("=== 文字硬伤核查（错别字 / 衍生字 / 标点）===")
    print("模式:", "docx" if p.suffix.lower() == ".docx" else "PDF 文字层")
    print("命中总数:", len(findings))
    print("分类:", summ)
    show = findings[:a.limit] if a.limit else findings
    for t, h, pg, ctx in show:
        loc = ("P%d" % pg) if page_tag else "line"
        print(f"  [{t}] {h}  @ {loc}  …{ctx.strip()[-50:]}…")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
