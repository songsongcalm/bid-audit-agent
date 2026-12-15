#!/usr/bin/env python3
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""跨材料污染扫描：与历史标书雷同比对 + 实体抽取 + 语境词频。

用途：审标时回答三个问题——
  ① 这份标书有多少内容是从别的项目标书搬来的（雷同率，按章节摊开）；
  ② 搬来的段落里有没有夹带他客名 / 他厂名 / 他项目名（这一项**只提示不实现**，
     真正的 A1/A2/A3 扫描走 audit_bid_template.py，避免词表与豁免逻辑两套并存）；
  ③ 全文语境是否贴合本项目（靠品类词词频佐证，比如容器安全项目里
     「网络设备/机房/PC」应当接近 0）。

设计原则（踩过的坑）：
  * 一律全量 finditer 逐处定位，**禁止「命中即 break」**——曾用 break 写法规，
    5 处「甲方」只报了 1 处，用户当场指出。
  * 词表只是下限，先用正则实体抽取兜一遍（本脚本只做兜底，不做完整词表扫描）。
  * 雷同率只作线索不定性：通用管理章节复用是常态，只有夹带他项目语境才算问题。

用法：
  python3 scan_reuse_contamination.py <target.docx> \
      [--ref <ref1.docx> <ref2.docx> ...] \
      [--client 嘉实基金,嘉实] \
      [--out 报告.md]

退出码：0 正常；2 参数错误。
"""
import argparse
import re
import sys
from collections import Counter, defaultdict

try:
    from docx import Document
except ImportError:
    sys.exit("需要 python-docx：请用 skill 自带 venv 的 python 运行")

# ---------- 词表 ----------
CLIENT_KWS = (
    "工商银行,建设银行,农业银行,中国银行,交通银行,邮储银行,邮政储蓄,招商银行,中信银行,浦发银行,"
    "民生银行,兴业银行,光大银行,华夏银行,广发银行,平安银行,浙商银行,渤海银行,恒丰银行,北京银行,"
    "上海银行,江苏银行,南京银行,宁波银行,杭州银行,徽商银行,长沙银行,成都银行,重庆银行,天津银行,"
    "青岛银行,郑州银行,西安银行,苏州银行,"
    "中邮保险,中邮资管,中国人寿,人保,太平洋保险,平安保险,泰康,新华保险,太平人寿,阳光保险,"
    "华夏人寿,富德生命,国寿,友邦,中银保险,工银安盛,建信人寿,农银人寿,招商信诺,中信保诚,"
    "中意人寿,同方全球,光大永明,民生保险,英大泰和,中华联合,众安,华夏久盈,"
    "中信证券,国泰君安,海通证券,华泰证券,广发证券,招商证券,中金公司,中信建投,银河证券,"
    "国信证券,东方证券,光大证券,申万宏源,兴业证券,方正证券,国开证券,中泰证券,长江证券,"
    "东吴证券,浙商证券,财通证券,华西证券,天风证券,国金证券,"
    "华夏基金,易方达,南方基金,博时基金,广发基金,招商基金,富国基金,汇添富,工银瑞信,建信基金,"
    "中银基金,交银施罗德,银华基金,兴证全球,鹏华基金,国泰基金,华安基金,大成基金,景顺长城,"
    "中央国债登记,中国证券登记,上海清算所,外汇交易中心,中证信息,期货市场监控,"
)
VENDOR_KWS = (
    "奇安信,绿盟,深信服,启明星辰,天融信,安恒信息,亚信安全,三六零,瑞数,梆梆,爱加密,顶象,"
    "默安,长亭科技,知道创宇,山石网科,迪普科技,新华三,H3C,锐捷,思科,Palo Alto,Fortinet,"
    "Imperva,Cloudflare,Aqua,Sysdig,NeuVector,Prisma Cloud,Twistlock,StackRox"
)
# 语境佐证词：左边是「本项目应有」，右边是「别的项目才有」
CTX_HIT = ["容器", "镜像", "集群", "Kubernetes", "编排", "Pod"]
CTX_MISS = ["网络设备", "安全设备", "机房", "PC", "桌面", "主机安全", "终端"]

# 只认「机构后缀」，不放 科技/网络/信息/软件——否则「敏感信息」「基础信息」
# 「不改变业务网络」会全部命中，嘉实实测 64 个候选里 63 个是噪声。
ENTITY_RE = re.compile(
    r"([\u4e00-\u9fa5]{2,12}(?:银行|保险|人寿|财险|证券|基金|信托|期货|"
    r"资产管理|集团|交易所|研究院|有限公司|股份有限公司))"
)


def load(path):
    """返回(拼接后的去空白全文, [(段号/表位, 原文)])"""
    d = Document(path)
    items = []
    for i, p in enumerate(d.paragraphs):
        t = p.text.strip()
        if t:
            items.append((f"P{i}", t, p.style.name if p.style is not None else ""))
    for ti, tb in enumerate(d.tables):
        for ri, row in enumerate(tb.rows):
            for ci, c in enumerate(row.cells):
                s = c.text.strip()
                if s:
                    items.append((f"T{ti+1}r{ri}c{ci}", s, ""))
    full = "".join(re.sub(r"\s+", "", it[1]) for it in items)
    return full, items


def hit_all(items, kw):
    """全量定位（禁止 break）"""
    out = []
    for loc, t, _ in items:
        for m in re.finditer(re.escape(kw), t):
            out.append((loc, t[max(0, m.start() - 24): m.end() + 24]))
    return out


def section_stats(doc_path, ref_grams, n=18):
    """按 H2›H3 统计雷同占比"""
    d = Document(doc_path)
    cur2 = cur3 = "(文首)"
    agg = defaultdict(lambda: [0, 0])
    for p in d.paragraphs:
        st = p.style.name if p.style is not None else ""
        t = p.text.strip()
        if st == "Heading 2" and t:
            cur2, cur3 = t, ""
            continue
        if st == "Heading 3" and t:
            cur3 = t
            continue
        if not t or st.startswith("Heading"):
            continue
        norm = re.sub(r"\s+", "", t)
        key = cur2 if not cur3 else f"{cur2} › {cur3}"
        agg[key][0] += len(norm)
        if len(norm) < n:
            continue
        gs = [norm[i:i + n] for i in range(len(norm) - n + 1)]
        agg[key][1] += int(len(norm) * sum(1 for g in gs if g in ref_grams) / len(gs))
    return agg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("docx")
    ap.add_argument("--ref", nargs="*", default=[], help="历史标书 docx，可多个")
    ap.add_argument("--client", default="", help="本项目客户名，逗号分隔（豁免）")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    exempt = [x.strip() for x in args.client.split(",") if x.strip()]
    full, items = load(args.docx)

    L = []
    L.append(f"# 跨材料污染扫描报告\n")
    L.append(f"- 受审文件：`{args.docx}`")
    L.append(f"- 正文字符数：{len(full)}（段/单元格 {len(items)} 个）")
    if args.ref:
        L.append(f"- 参考标书：{len(args.ref)} 份")
    L.append("")

    # ---- A. 实体抽取 ----
    L.append("## A. 机构类实体抽取（先看全文到底出现了哪些机构名）\n")
    cnt = Counter()
    first = {}
    for loc, t, _ in items:
        for m in ENTITY_RE.finditer(t):
            w = m.group(1)
            cnt[w] += 1
            first.setdefault(w, loc)
    L.append("| 命中词 | 次数 | 首次位置 |")
    L.append("|---|---|---|")
    for w, c in cnt.most_common(30):
        L.append(f"| {w} | {c} | {first[w]} |")
    L.append(f"\n> 共 {len(cnt)} 个候选（已收紧为只认机构后缀，噪声极低）；"
             f"逐个判归属即可。完整他客名/他厂名清单走 audit_bid_template.py 的 A1/A2。\n")

    # ---- B. 他客名/他厂名：不重复实现，指向引擎 ----
    L.append("## B. 他客名 / 他厂名\n")
    L.append("> **本段不做重复实现**。他厂厂商名（A1）、其他客户名（A2，含飞书 254 家全量名单与三重豁免）、"
             "无关产品线（A3）已由 `scripts/audit_bid_template.py` 覆盖，且其词表更全、豁免更细。")
    L.append("> 本脚本只负责该引擎**没有**的三件事：实体抽取兜底（A）、语境词频（C）、跨文档雷同率（D）。\n")

    # ---- C. 语境词频 ----
    L.append("## C. 语境佐证（词频）\n")
    L.append("| 词 | 次数 | 归属 |")
    L.append("|---|---|---|")
    for k in CTX_HIT:
        L.append(f"| {k} | {full.count(k)} | 本项目应有 |")
    for k in CTX_MISS:
        L.append(f"| {k} | {full.count(k)} | 别的项目才有，应为 0 或极低 |")
    L.append("")

    # ---- D. 雷同 ----
    if args.ref:
        L.append("## D. 与历史标书雷同率（18 字 n-gram）\n")
        grams = set()
        for r in args.ref:
            rf, _ = load(r)
            grams |= {rf[i:i + 18] for i in range(max(0, len(rf) - 17))}
        agg = section_stats(args.docx, grams)
        tot = sum(v[0] for v in agg.values())
        dup = sum(v[1] for v in agg.values())
        L.append("| 章节 | 雷同率 | 字数 |")
        L.append("|---|---|---|")
        for k, (t, d) in sorted(agg.items(), key=lambda x: -x[1][1] / max(x[1][0], 1)):
            if t < 50:
                continue
            L.append(f"| {k} | {d / t * 100:.1f}% | {d}/{t} |")
        L.append(f"\n> 全书雷同 {dup}/{tot} = {dup / max(tot, 1) * 100:.1f}%。"
                 f"通用管理章节复用属常态，**只有夹带他项目语境才算问题**。\n")

    out = "\n".join(L)
    if args.out:
        open(args.out, "w", encoding="utf-8").write(out)
        print("已写入:", args.out)
    else:
        print(out)


if __name__ == "__main__":
    main()
