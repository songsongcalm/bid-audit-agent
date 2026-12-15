#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""
点对点应答「口吻 + 举证」检查器

本脚本只做两件确定性的事，其余不越界：
  ① 口吻残留：应答句（`响应应答`开头）里残留招标原文的义务动词「需/须」等 → 病句
  ② 举证悬空：条款辖域内写了「证明材料如下」但一张图都没有 → 自我加码风险

不做的事（走别的脚本）：
  - 截图对不对题、图里有没有敏感信息 → check_screenshot_evidence.py
  - 星号条款条数/内容量/竞品名/批注三态 → bid_checklist.py / audit_bid_template.py
  - 全文材料混用/他客他厂名 → scan_reuse_contamination.py

用法：
  $PY check_response_tone.py 投标.docx
  $PY check_response_tone.py 投标.docx --out 报告.md --json 明细.json
  $PY check_response_tone.py 投标.docx --strict     # 发现问题退出码 1（当闸门用）

判定口径（为什么「无图」要报）：见
  references/bid-tech-response-pattern.md 二·补、应答口吻与举证纪律
"""
import argparse
import json
import re
import sys

try:
    import docx
    from docx.oxml.ns import qn
except ImportError:
    sys.exit("缺少 python-docx：请用 ~/.workbuddy/binaries/python/envs/default/bin/python 运行")

# 应答句里不允许出现的义务动词搭配（主语已是"我司/所供产品"，再加义务词即主体错位）
TONE_PATTERNS = [
    (r"(所供产品|所提供服务|所提供产品|所供产品和服务|本公司|我司)(需|须)", "主语+需/须"),
    (r"需(兼容|支持|提供|具备|满足|直接|通过|包含|覆盖)", "需+动词"),
    (r"(维度|范围|内容|功能)需", "名词+需"),
    (r"应(支持|具备|提供|满足|包含|覆盖)", "应+动词"),
    (r"须(支持|具备|提供|满足|包含|覆盖)", "须+动词"),
]
# 合法保留：所需/需求/需要/必须（描述流程或承诺，非照抄口吻）
TONE_WHITELIST = re.compile(r"所[需]|需求|需要|必[需须]")

# 规则代码：供 experience_index.py 挂验证锚点（格式 脚本.py#代码）。
# 改代码名会让判例的验证引用失效，非必要不要动。
RULES = {
    "T1": "口吻残留：应答句残留招标义务动词（需/须/应+动词，主体错位）",
    "T2": "举证悬空：写了「证明材料如下」但辖域内 0 张图",
}

CLAIM_KW = "证明材料如下"
CHAPTER_EXCLUDE = ("采购标的", "实施及原厂维保服务", "服务人员管理要求")


def iter_blocks(doc):
    """按 `*` 开头的条款段切块，返回 [{idx,end,req,resp_idx,resp_text,nimg}]"""
    paras = []
    for i, p in enumerate(doc.paragraphs):
        paras.append({
            "i": i,
            "t": p.text.strip(),
            "img": len(p._p.findall('.//' + qn('w:drawing'))),
        })
    # 章节切块标记：ASCII `*` 与中文标书常用的 `★` 都要认
    # （2026-11-04 实测：只认 `*` 会让真实标书的 ★ 条款全部漏判 → T1/T2 恒为 0，闸门假绿）
    stars = [k for k, x in enumerate(paras) if x["t"].startswith(("*", "★", "＊"))]
    n = len(paras)
    blocks = []
    for k, st in enumerate(stars):
        en = stars[k + 1] if k + 1 < len(stars) else n
        seg = paras[st:en]
        blocks.append({
            "idx": st,
            "end": en,
            "req": paras[st]["t"],
            "resp_idx": next((x["i"] for x in seg if x["t"].startswith("响应应答")), None),
            "resp_text": next((x["t"] for x in seg if x["t"].startswith("响应应答")), ""),
            "nimg": sum(x["img"] for x in seg),
            "claim": any(CLAIM_KW in x["t"] for x in seg),
        })
    return paras, blocks


def check_tone(blocks):
    """口吻残留：应答句里的义务动词"""
    hits = []
    for b in blocks:
        txt = b["resp_text"]
        if not txt:
            continue
        for pat, label in TONE_PATTERNS:
            for m in re.finditer(pat, txt):
                seg = txt[m.start():m.end()]
                # 豁免：命中片段及其前后各 2/1 字内含 所需/需求/需要/必须
                # （原实现只查 seg 本身：如「我司需要提供」命中「我司需」、「必须支持」命中「须支持」，
                #   因前导字不在 seg 里而被误报；改为看上下文窗口）
                win = txt[max(0, m.start() - 2):min(len(txt), m.end() + 1)]
                if TONE_WHITELIST.search(win):
                    continue
                s = max(0, m.start() - 22)
                e = min(len(txt), m.end() + 22)
                hits.append({
                    "code": "T1",
                    "para": b["resp_idx"],
                    "kind": label,
                    "hit": seg,
                    "context": txt[s:e],
                    "full": txt,
                })
                break  # 每段每类只报一次
    return hits


def check_claim(blocks):
    """举证悬空：说了证明材料如下，辖域内 0 图"""
    out = []
    for b in blocks:
        if b["claim"] and b["nimg"] == 0:
            out.append({
                "code": "T2",
                "para": b["idx"],
                "resp_para": b["resp_idx"],
                "req": b["req"],
                "is_chapter": any(k in b["req"] for k in CHAPTER_EXCLUDE),
            })
    return out


def main():
    ap = argparse.ArgumentParser(description="点对点应答口吻+举证检查")
    ap.add_argument("docx", help="投标技术文件 .docx")
    ap.add_argument("--out", help="输出 Markdown 报告路径")
    ap.add_argument("--json", help="输出 JSON 明细路径")
    ap.add_argument("--strict", action="store_true", help="有问题时退出码 1")
    args = ap.parse_args()

    doc = docx.Document(args.docx)
    paras, blocks = iter_blocks(doc)
    clauses = [b for b in blocks if not any(k in b["req"] for k in CHAPTER_EXCLUDE)]
    tone = check_tone(blocks)
    claim = check_claim(blocks)
    claim_clause = [c for c in claim if not c["is_chapter"]]
    claim_chapter = [c for c in claim if c["is_chapter"]]

    L = []
    L.append("# 点对点应答检查报告")
    L.append("")
    L.append(f"- 文件：`{args.docx}`")
    L.append(f"- 段落 {len(paras)} 段；以 `*` 开头 {len(blocks)} 段"
             f"（技术条款 {len(clauses)} 条 + 章标题 {len(blocks) - len(clauses)} 个）")
    L.append(f"- 有配图的条款 {sum(1 for b in clauses if b['nimg'] > 0)} 条"
             f" / 无配图 {sum(1 for b in clauses if b['nimg'] == 0)} 条")
    L.append("")

    L.append(f"## ① 口吻残留 [T1]：{len(tone)} 处")
    L.append("")
    if tone:
        L.append("应答句照抄了招标原文的义务动词，主语已是「我司/所供产品」再加「需」＝主体错位（病句）。")
        L.append("")
        L.append("| 应答段 | 类型 | 命中 | 上下文 |")
        L.append("|---|---|---|---|")
        for h in tone:
            L.append(f"| 段{h['para']} | {h['kind']} | `{h['hit']}` | …{h['context']}… |")
    else:
        L.append("✅ 未发现。")
    L.append("")

    L.append(f"## ② 举证悬空 [T2]：{len(claim_clause)} 条")
    L.append("")
    if claim_clause:
        L.append("这些条款写了「证明材料如下」但辖域内 0 张图。**先查招标是否强制举证**：")
        L.append("未强制的（多数，判定轴是负偏离）→ 只应答即合规，删掉该半句；")
        L.append("强制举证的 → 必须补图。")
        L.append("")
        L.append("| 条款段 | 应答段 | 条款原文 |")
        L.append("|---|---|---|")
        for c in claim_clause:
            L.append(f"| 段{c['para']} | 段{c['resp_para'] or '—'} | {c['req'][:78]} |")
    else:
        L.append("✅ 未发现。")
    L.append("")
    if claim_chapter:
        L.append(f"（另有 {len(claim_chapter)} 个章标题块含该声明，非条款级，可忽略）")
        L.append("")

    report = "\n".join(L)
    print(report)

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(report)
        print(f"\n报告已写：{args.out}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump({"rules": RULES, "tone": tone, "claim": claim}, f,
                      ensure_ascii=False, indent=1)
        print(f"明细已写：{args.json}")

    if args.strict and (tone or claim_clause):
        sys.exit(1)


if __name__ == "__main__":
    main()
