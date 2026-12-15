#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""
check_unsourced_terms.py · 方案正文「无出处表述」筛查器（内容库红线⑤ 的机器判据）

为什么需要它（2026-11-26 某国有大行万相维保，同一册同一章被否三轮）
    ① 验收方案 → 「半年度服务记录 / 签收记录作结算依据 / 验收不合格整改返工不另计费」
       招标第七部分 7.1/7.2 + 合同验收条款全文搜不到，全部是凭经验补的流程与凭据。
    ② 服务章节 → 「服务方法论五阶段 / 《服务启动确认单》《环境信息确认表》/ 风险管理 / 季度四维评分」
       招标对维保 8 项、人天 3 项**只有名称**，没有任何流程步骤与交付物清单。
    ③ 质量指标 → 「故障响应及时率 / 人员到场及时率 / 恢复达标率 / 交付物按时提交率 / 人天偏差率」
       招标质量条款只有 6.1 四级时限、6.2 可用性、6.3 解决率，这 5 个指标名一个都没有。
    共同根因：**写"管理感"句子时凭经验补细节**。判据只能是机器的：写完回招标检索，搜不到就删。

判定两态（只允许 OK 交付）
    OK       该词在招标原文中出现 → 有出处（仍需人工确认语境一致）
    SUSPECT  ⛔ 招标全文搜不到该词 → 自创，删掉或改用招标原文的措辞

两类命中
    A 指标名   以「率」结尾的词（响应及时率 / 达标率 / 偏差率 …）——招标没有这个指标名即自创
    B 管理词   台账 / 机制 / 闭环 / 考核 / 整改 / 通报 / 纸质 / 光盘 / 不推诿 … ——出现即须回招标检索

用法
    PY=~/.workbuddy/binaries/python/envs/default/bin/python
    $PY check_unsourced_terms.py --doc 技术标.docx --tender 招标文件.txt
    $PY check_unsourced_terms.py --doc a.docx --tender b.docx --json
    $PY check_unsourced_terms.py --doc a.docx --tender b.txt --ignore "台账=6.3 要求提供问题解决记录"
    --only A|B 只查一类  ｜  --quiet 只打 SUSPECT

退出码
    0 = 无 SUSPECT        2 = 有 SUSPECT（可当闸门）        1 = 用法/读文件错误

⛔ 本脚本给的是**线索**不是判定：SUSPECT 逐条人工核招标原文，OK 也要看语境是否一致。
⛔ 招标 .doc 先用 docx-toolkit 的 extract 工具 `-convert txt`（表格类先转 html，本脚本只需全文文本）。
"""

import argparse
import json
import os
import re
import sys

# ---------------------------------------------------------------- 词表
# A 类：以「率」结尾的指标名。这些是通用词，不算自创指标
GENERIC_RATE = {"效率", "概率", "频率", "速率", "比率", "利率", "汇率", "斜率", "税率"}

# A 类主力：指标名词表（按后缀匹配，避免「故障响应及时率」被正则截成「障响应及时率」）
RATE_TOKENS = [
    "及时率", "达标率", "提交率", "偏差率", "解决率", "完成率", "成功率", "可用率",
    "覆盖率", "准确率", "命中率", "召回率", "恢复率", "响应率", "合格率", "到位率",
    "使用率", "增长率", "降低率", "满意率", "满意度", "履约率", "到位及时率",
    "解决及时率", "故障率", "中断率", "中断时长率", "超时率", "违规率",
]

# B 类：管理感词语。出现即须回招标检索（词 → 提示语）
MANAGE_WORDS = {
    "台账": "招标要点名的记录/报告名称，不写自造台账",
    "机制": "机制类表述须指到招标条款",
    "闭环": "闭环/闭环率须指到招标条款",
    "考核": "考核办法须指到招标条款",
    "整改": "整改流程须指到招标条款",
    "通报": "通报机制须指到招标条款",
    "纸质": "载体形式（纸质/光盘）招标未要求时不写",
    "光盘": "载体形式（纸质/光盘）招标未要求时不写",
    "不推诿": "表态句，招标无此要求",
    "不隐瞒": "表态句，招标无此要求",
    "越级": "越级上报属自创流程",
    "周例会": "例会机制属自创流程",
    "知识转移": "招标未点名时不写",
    "方法论": "方法论/阶段划分须招标有对应要求",
}



# ---------------------------------------------------------------- 读文本
def read_text(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".doc":
        sys.exit(f"❌ {path}：.doc 不支持，先 `-convert txt` 转成 .txt 再跑")
    if ext in (".txt", ".md"):
        with open(path, encoding="utf-8", errors="ignore") as f:
            return f.read()
    if ext == ".docx":
        try:
            from docx import Document
        except ImportError:
            sys.exit("❌ 缺 python-docx，用 PY=~/.workbuddy/binaries/python/envs/default/bin/python 跑")
        d = Document(path)
        parts = [p.text for p in d.paragraphs]
        for t in d.tables:
            for row in t.rows:
                for c in row.cells:
                    parts.append(c.text)
        return "\n".join(parts)
    sys.exit(f"❌ 不支持的文件类型：{ext}（只吃 .docx/.txt/.md）")


def norm(s):
    """去掉所有空白（含全角空格/不换行空格），用于「某词是否出现过」的判断。"""
    if s is None:
        return ""
    return re.sub(r"[\s\u3000\u00a0]+", "", s)


def ctx(text, word, width=28):
    """取首次出现的上下文片段（原文，不压缩空白）。"""
    i = text.find(word)
    if i < 0:
        nt = norm(text)
        j = nt.find(word)
        if j < 0:
            return ""
        # 归一化后位置 → 粗略回原文（够用即可）
        return nt[max(0, j - width): j + len(word) + width]
    return text[max(0, i - width): i + len(word) + width].replace("\n", " ")


# ---------------------------------------------------------------- 主流程
def scan(doc_text, tender_norm, only=None, ignore=None):
    ignore = ignore or {}
    hits = {}

    def add(word, kind):
        if word in ignore:
            hits.setdefault(word, {"word": word, "kind": kind, "count": 0,
                                   "verdict": "IGNORED", "reason": ignore[word]})
            hits[word]["count"] += 1
            return
        h = hits.get(word)
        if h is None:
            h = {"word": word, "kind": kind, "count": 0}
            h["verdict"] = "OK" if word in tender_norm else "SUSPECT"
            hits[word] = h
        h["count"] += 1

    if only in (None, "A", "a"):
        nn = norm(doc_text)
        covered = set()
        for tok in sorted(RATE_TOKENS, key=len, reverse=True):
            start = 0
            while True:
                i = nn.find(tok, start)
                if i < 0:
                    break
                covered.update(range(i, i + len(tok)))
                add(tok, "A 指标名")
                start = i + len(tok)
        # 词表没覆盖到的「率」——可能是自造的新指标名，报出来人工看
        for i, ch in enumerate(nn):
            if ch != "率" or i in covered or i == 0:
                continue
            tok = nn[max(0, i - 2): i + 1]
            if tok in GENERIC_RATE:
                continue
            add(tok, "A 指标名?")

    if only in (None, "B", "b"):
        nn = norm(doc_text)
        for w in MANAGE_WORDS:
            if w in nn:
                n = nn.count(w)
                for _ in range(n):
                    add(w, "B 管理词")
                hits[w]["hint"] = MANAGE_WORDS[w]
                hits[w]["sample"] = ctx(doc_text, w)

    for h in hits.values():
        if "sample" not in h:
            h["sample"] = ctx(doc_text, h["word"])
    return sorted(hits.values(), key=lambda x: (x["verdict"] != "SUSPECT", x["kind"], -x["count"]))


def main():
    ap = argparse.ArgumentParser(description="方案正文无出处表述筛查（红线⑤）")
    ap.add_argument("--doc", required=True, help="方案/技术标（.docx/.txt）")
    ap.add_argument("--tender", required=True, help="招标/采购文件全文（.docx/.txt）")
    ap.add_argument("--only", choices=["A", "B", "a", "b"], help="只查一类")
    ap.add_argument("--ignore", action="append", default=[], help='例外 "词=理由"，可多次')
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--quiet", action="store_true", help="只打 SUSPECT")
    a = ap.parse_args()

    ignore = {}
    for kv in a.ignore:
        if "=" not in kv:
            sys.exit(f'❌ --ignore 要写成 "词=理由"：{kv}')
        k, v = kv.split("=", 1)
        ignore[k.strip()] = v.strip()

    doc_text = read_text(a.doc)
    tender_norm = norm(read_text(a.tender))
    if not tender_norm:
        sys.exit("❌ 招标文本为空，检查是否转错文件")

    rows = scan(doc_text, tender_norm, a.only, ignore)
    sus = [r for r in rows if r["verdict"] == "SUSPECT"]
    ok = [r for r in rows if r["verdict"] != "SUSPECT"]

    if a.json:
        print(json.dumps({"doc": a.doc, "tender": a.tender,
                          "suspect": len(sus), "ok": len(ok), "rows": rows},
                         ensure_ascii=False, indent=2))
    else:
        print("═" * 66)
        print(f"无出处表述筛查 · 方案={os.path.basename(a.doc)} · 招标={os.path.basename(a.tender)}")
        print("═" * 66)
        if sus:
            print(f"\n⛔ SUSPECT {len(sus)} 个（招标全文搜不到 → 删掉或改用招标原文措辞）")
            for r in sus:
                print(f"  [{r['kind']}] {r['word']}  ×{r['count']}")
                if r.get("sample"):
                    print(f"      …{r['sample']}…")
                if r.get("hint"):
                    print(f"      → {r['hint']}")
        else:
            print("\n✅ 无 SUSPECT")
        if ok and not a.quiet:
            print(f"\n✅ 有出处 {len(ok)} 个（仍需人工确认语境一致）")
            for r in ok:
                tag = "IGNORED" if r["verdict"] == "IGNORED" else "OK"
                print(f"  [{tag}][{r['kind']}] {r['word']} ×{r['count']}"
                      + (f"  （{r['reason']}）" if r["verdict"] == "IGNORED" else ""))
        print("\n⛔ 线索不是结论：SUSPECT 逐条回招标原文核，OK 也要看语境是否一致。")
        print("═" * 66)

    return 2 if sus else 0


if __name__ == "__main__":
    sys.exit(main())
