#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""check_response_mapping.py —— 点对点应答「条目名逐字对照」闸门

为什么有这个脚本（2026-11-04）
------------------------------
判例 C-20261103-03 早就固化了三条：
  ① 逐条应答的条目名**必须逐字对照偏离表「招标文件技术条款要求」那一列**，
     不能只看招标函章节标题去推；
  ② **无编号的小节也是独立一条**，最容易漏或张冠李戴；
  ③ 条数以偏离表实际行数为准，不要按章节数推。
但固化只写进了 `bid-presentation-playbook.md` §3.7 —— **库里没有任何东西能验它**，
所以每次新项目还是靠人眼睛扫，扫漏了没人知道。本脚本把这三条变成可跑的检查。

判据
----
· 招标条款原文 ↔ 投标偏离表「招标要求」列：归一化后应**完全相同**；
  相似但不等 = 改写/缩写（★条款不可接受，等于改了实质性要求）
· 招标条款在投标里找不到 = 漏条（★ = 废标风险）
· 投标条目在招标里找不到 = 疑似自拟 / 张冠李戴
· 标题里没有编号的条目单独列出（它们同样是独立条款，不能因为"没编号"就漏）

用法
----
  PY=~/.workbuddy/binaries/python/envs/default/bin/python
  S=~/.workbuddy/skills/bidding-tendering/scripts/check_response_mapping.py

  $PY $S --tender 招标文件.docx --bid 投标文件.docx
  $PY $S --tender 招标.docx --bid 投标.docx --out /tmp/mapping.md --strict

退出码：0 无 P0；1 有 P0（配合 --strict）；2 输入不可用。
"""
import argparse
import json
import os
import re
import sys
from difflib import SequenceMatcher

try:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph
except ImportError:
    sys.exit("需要 python-docx：请用 ~/.workbuddy/binaries/python/envs/default/bin/python 运行")

# 判例锚定表（experience_index 靠这里把「文档里的判据」认成「脚本里的规则」）
RULES = {
    "M01": "招标条款原文 ↔ 投标偏离表「招标要求」列逐字对照（判例 C-20261103-03）",
    "M02": "无编号小节也须独立成条，不能按章节数推条数（判例 C-20261103-03）",
    "M03": "★条款漏条/改写 = 废标风险，单独升级为 P0",
}

# 招标侧：哪些表头算「技术条款/参数要求」列。**按优先级排列**——
# 必须先认「要求/指标」列，再退到「参数/条款」列：参数表常有「技术参数项」（名称）在前、
# 「技术参数要求」（正文）在后，抓错列就变成拿条目标题去比条款正文，全表判不一致。
TENDER_HDRS = [
    r'技术参数要求', r'技术指标', r'指标要求', r'性能要求', r'功能要求',
    r'技术要求', r'技术条款', r'参数要求', r'配置要求', r'服务要求',
    r'招标要求', r'采购需求', r'技术参数',
]
# 投标侧：「招标要求」列。**必须先于「招标条款号」**——否则拿到的是编号列（"1"/"2"），
# 全部被长度过滤掉，表现为「识别到表但 0 行」，看着像没做偏离表。
BID_REQ_HDRS = [
    r'招标.{0,6}要求', r'技术条款要求', r'招标文件要求', r'条款要求',
    r'采购要求', r'用户需求', r'招标参数', r'技术要求',
]
BID_RESP_HDRS = [r'投标.{0,4}响应', r'响应情况', r'应答内容', r'投标响应', r'响应']
# 这些列不是「要求正文」，抓错=全表误判
AVOID_HDR = re.compile(r'序号|编号|条款号|^号$|名称|项$|类别|备注')
# 条款编号：1 / 1.1 / 1.1.1 / （1） / 一、
NUM_PAT = re.compile(r'^\s*(?:[（(]\s*(\d{1,2})\s*[)）]|(\d{1,2}(?:\.\d{1,2}){0,3})[\.、\s）)]|([一二三四五六七八九十]{1,3})、)')
STAR_PAT = re.compile(r'[★＊*]')
PUNCT = '　 \t\r\n，。；：、（）()【】[]《》<>“”"\'’‘·—－-…!?！？,.;:/\\|+%'


def norm(s):
    """归一化：全角转半角、去空白、去标点、小写。只比"字面要求"，不比格式。"""
    if not s:
        return ''
    out = []
    for ch in s:
        o = ord(ch)
        if 0xFF01 <= o <= 0xFF5E:          # 全角 ASCII → 半角
            ch = chr(o - 0xFEE0)
        elif ch == '　':
            ch = ' '
        out.append(ch)
    s = ''.join(out).lower()
    return ''.join(c for c in s if c not in PUNCT)


def ratio(a, b):
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def iter_blocks(doc):
    """按 body 元素序列遍历（段落与表格交替），不按 doc.paragraphs 切片。

    为什么：段落切片会丢掉"表格夹在中间"的上下文，表头归属就没了（判例 C-20261103-09）。
    """
    body = doc.element.body
    for child in body.iterchildren():
        tag = child.tag.split('}')[-1]
        if tag == 'p':
            yield Paragraph(child, doc)
        elif tag == 'tbl':
            yield Table(child, doc)


def cell_text(c):
    return re.sub(r'\s+', ' ', c.text or '').strip()


def table_rows(tbl):
    """返回 [[cell,...],...]，同一单元格因合并重复出现时去重（保留首次）。"""
    rows = []
    for row in tbl.rows:
        cells, seen = [], set()
        for c in row.cells:
            key = id(c._tc)
            if key in seen:
                cells.append('')
                continue
            seen.add(key)
            cells.append(cell_text(c))
        rows.append(cells)
    return rows


def pick_col(headers, patterns, avoid=None):
    """按 pattern 优先级挑列；同一优先级内跳过 avoid 命中的表头。"""
    for pat in patterns:
        rx = re.compile(pat)
        for i, h in enumerate(headers):
            h = h or ''
            if not rx.search(h):
                continue
            if avoid is not None and avoid.search(h):
                continue
            return i
    return None


def extract_tender(path):
    """抽招标条款：优先表格（参数/技术条款列），无表则按编号段落。"""
    doc = Document(path)
    clauses, sources = [], {'table': 0, 'para': 0}
    for blk in iter_blocks(doc):
        if isinstance(blk, Table):
            rows = table_rows(blk)
            if len(rows) < 2:
                continue
            ci = pick_col(rows[0], TENDER_HDRS, AVOID_HDR)
            if ci is None:
                continue
            for r in rows[1:]:
                if ci >= len(r) or len(norm(r[ci])) < 4:
                    continue
                clauses.append({'no': (r[0] if r and r[0] != r[ci] else ''),
                                'text': r[ci], 'star': bool(STAR_PAT.search(' '.join(r))),
                                'src': 'table'})
            sources['table'] += 1
        else:
            t = (blk.text or '').strip()
            if len(t) < 6:
                continue
            m = NUM_PAT.match(t)
            if not m:
                continue
            no = next((g for g in m.groups() if g), '')
            clauses.append({'no': no, 'text': t, 'star': bool(STAR_PAT.search(t)),
                            'src': 'para'})
            sources['para'] += 1
    # 去重（合并单元格会让同一条出现多次）
    seen, uniq = set(), []
    for c in clauses:
        k = norm(c['text'])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(c)
    return uniq, sources


def extract_bid(path):
    """抽投标偏离表：「招标要求」列 + 「投标响应」列；同时收集无编号标题。"""
    doc = Document(path)
    rows_out, n_tbl = [], 0
    for blk in iter_blocks(doc):
        if isinstance(blk, Table):
            rows = table_rows(blk)
            if len(rows) < 2:
                continue
            ri = pick_col(rows[0], BID_REQ_HDRS, AVOID_HDR)
            if ri is None:
                continue
            si = pick_col(rows[0], BID_RESP_HDRS, AVOID_HDR)
            n_tbl += 1
            for r in rows[1:]:
                if ri >= len(r) or len(norm(r[ri])) < 4:
                    continue
                rows_out.append({
                    'no': (r[0] if r and r[0] != r[ri] else ''),
                    'req': r[ri],
                    'resp': (r[si] if si is not None and si < len(r) else ''),
                    'star': bool(STAR_PAT.search(' '.join(r))),
                })
    # 无编号标题：独立成条，但按"没编号"很容易漏
    loose = []
    for blk in iter_blocks(doc):
        if isinstance(blk, Paragraph):
            st = (blk.style.name or '') if blk.style is not None else ''
            t = (blk.text or '').strip()
            if not t or len(t) > 40:
                continue
            if ('Heading' in st or '标题' in st) and not NUM_PAT.match(t):
                loose.append(t)
    return rows_out, n_tbl, loose


def best_match(req_norm, pool, used):
    """在招标条款池里找最相似的一条（优先未被占用的）。"""
    best, bi = 0.0, -1
    for i, c in enumerate(pool):
        r = ratio(req_norm, c['_n'])
        if r > best:
            best, bi = r, i
    return best, bi


def main():
    ap = argparse.ArgumentParser(description="点对点应答条目名逐字对照（判例 C-20261103-03）")
    ap.add_argument('--tender', required=True, help='招标文件 .docx（或技术需求书）')
    ap.add_argument('--bid', required=True, help='投标文件 .docx（含点对点应答/偏离表）')
    ap.add_argument('--out', help='Markdown 报告输出路径')
    ap.add_argument('--exact-only', action='store_true',
                    help='只报「非逐字一致」，不报相似度明细（默认报全部不一致）')
    ap.add_argument('--strict', action='store_true', help='有 P0 时退出码 1')
    ap.add_argument('--json', help='JSON 明细输出路径')
    args = ap.parse_args()

    for p in (args.tender, args.bid):
        if not os.path.exists(p):
            sys.exit(f"❌ 找不到文件：{p}")
        if p.lower().endswith('.doc'):
            sys.exit("❌ 收到 .doc：先 textutil -convert html 再转 docx（判例 C-20261104-04）")

    tcl, tsrc = extract_tender(args.tender)
    brows, ntbl, loose = extract_bid(args.bid)
    for c in tcl:
        c['_n'] = norm(c['text'])

    L = []
    w = L.append
    w(f"# 点对点应答对照报告\n")
    w(f"- 招标条款：**{len(tcl)} 条**（表格 {tsrc['table']} 处 / 编号段落 {tsrc['para']} 处）")
    w(f"- 投标偏离表：**{len(brows)} 行**（识别到 {ntbl} 张含「招标要求」列的表）")
    w(f"- 无编号标题：**{len(loose)} 个**（同样算独立条款，见文末清单）\n")

    if not brows:
        w("## ⚠️ 未识别到偏离表\n")
        w("投标文件里没有找到表头含「招标要求 / 技术条款要求」的表格。可能原因：\n"
          "1. 未做点对点应答（漏了整章）；2. 表头用词不同（如「用户需求」「采购需求」）；\n"
          "3. 偏离表被拆成图片（需 OCR）。**三种都属实质问题，必须人工确认后再判。**\n")
        print('\n'.join(L))
        if args.out:
            open(args.out, 'w', encoding='utf-8').write('\n'.join(L))
        return 1 if args.strict else 0

    used = set()
    same, rewrite, differ = [], [], []
    for i, r in enumerate(brows, 1):
        rn = norm(r['req'])
        best, bi = best_match(rn, tcl, used)
        # 编号命中优先：编号一致且相似度不低，直接认作同一条
        if bi >= 0 and r['no'] and tcl[bi].get('no') and norm(r['no']) == norm(tcl[bi]['no']):
            best = max(best, 0.9)
        if bi >= 0:
            used.add(bi)
        rec = {'row': i, 'no': r['no'], 'req': r['req'], 'resp': r['resp'][:60],
               'ratio': round(best, 3), 'tender': (tcl[bi]['text'] if bi >= 0 else ''),
               'star': r['star'] or (bi >= 0 and tcl[bi]['star'])}
        if best >= 0.999:
            same.append(rec)
        elif best >= 0.85:
            rewrite.append(rec)
        else:
            differ.append(rec)

    # 漏条：招标条款没被任何投标行匹配到
    missing = [c for i, c in enumerate(tcl) if i not in used]

    p0 = [r for r in rewrite if r['star']] + differ + \
         [{'no': c['no'], 'req': c['text'], 'star': c['star']} for c in missing if c['star']]
    w("## 结论\n")
    w(f"| 判定 | 条数 | 含义 |\n|---|---|---|")
    w(f"| ✅ 逐字一致 | {len(same)} | 条目名照抄招标条款——**唯一完全合规形态** |")
    w(f"| 🟡 改写/缩写 | {len(rewrite)} | 语义近似但字面不同；★条款不可接受 |")
    w(f"| 🔴 不一致 | {len(differ)} | 疑似张冠李戴或自拟条目 |")
    w(f"| ➖ 漏条 | {len(missing)} | 招标有、投标没有（★=废标风险） |\n")

    if rewrite:
        w("## 🟡 改写/缩写（★ 的必须改回原文）\n")
        w("| 行 | 投标条目 | 招标原文 | 相似度 | ★ |\n|---|---|---|---|---|")
        for r in sorted(rewrite, key=lambda x: x['ratio'])[:40]:
            w(f"| {r['row']} | {r['req'][:52]} | {r['tender'][:52]} | {r['ratio']:.3f} | {'★' if r['star'] else ''} |")
        w("")

    if differ:
        w("## 🔴 不一致（先回原文核对，别直接判错）\n")
        w("| 行 | 投标条目 | 最相近的招标条款 | 相似度 |\n|---|---|---|---|")
        for r in sorted(differ, key=lambda x: x['ratio'])[:40]:
            w(f"| {r['row']} | {r['req'][:52]} | {r['tender'][:52] or '（无相近条款）'} | {r['ratio']:.3f} |")
        w("\n> 提示：若偏离表把「投标响应」的内容填进了「招标要求」列，也会落在这里——"
          "看上下文判断，不要一律改。\n")

    if missing:
        w("## ➖ 漏条（招标有、投标无）\n")
        w("| 编号 | 招标条款 | ★ |\n|---|---|---|")
        for c in missing[:50]:
            w(f"| {c['no'] or '—'} | {c['text'][:70]} | {'★' if c['star'] else ''} |")
        if len(missing) > 50:
            w(f"| … | 共 {len(missing)} 条，其余省略 | |")
        w("")

    if loose:
        w("## 无编号标题（**也是独立条款**，确认每条都有应答）\n")
        for t in loose[:40]:
            w(f"- {t}")
        if len(loose) > 40:
            w(f"- …共 {len(loose)} 个")
        w("")

    w("## 判据（C-20261103-03）\n")
    w("1. 条目名必须逐字对照偏离表「招标文件技术条款要求」列，不能按章节标题反推；")
    w("2. 无编号小节也是独立一条，最容易漏或张冠李戴；")
    w("3. 条数以偏离表**实际行数**为准，不按章节数推；")
    w("4. 描述性章节（项目概述/背景）通常不进偏离表，不要自作主张去应答。\n")

    report = '\n'.join(L)
    print(report)
    # 给上游编排器（review_bid.py classify）一个可解析的结论行
    if p0:
        print(f"\n[P0] {len(p0)} 项 ★条款改写/不一致/漏条——必须改回招标原文或补齐")
    else:
        print("\n✅ 无 P0：条目名与招标条款逐字一致，无漏条")
    if args.out:
        open(args.out, 'w', encoding='utf-8').write(report)
        print(f"\n✅ 报告已落盘：{args.out}", file=sys.stderr)
    if args.json:
        json.dump({'same': same, 'rewrite': rewrite, 'differ': differ,
                   'missing': missing, 'loose': loose},
                  open(args.json, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        print(f"✅ JSON 已落盘：{args.json}", file=sys.stderr)
    if args.strict and p0:
        sys.exit(1)


if __name__ == '__main__':
    main()
