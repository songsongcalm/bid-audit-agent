#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""
docx 文本提取（供审标 / BidGuard 引擎喂料用）

场景：用 BidGuard 审标书时，若走服务模式 `/api/check-text`，需要先把招标/投标 docx
     转成纯文本。浏览器模式由前端 JSZip 解析；AI 代调服务接口时用本脚本。

特点（2026-09-10 实战固化）：
- 段落 + 表格行都提取（表格以 `[表] 单元格 | 单元格` 表示），审标不会漏表格里的偏离表/人员表
- 纯 zipfile + lxml 直读 document.xml，不依赖 python-docx，58MB 大文件秒级完成
- 输出每段一行，保留顺序，便于 grep 定位行号

用法（⚠️ 必须用带 lxml 的 venv python，系统 python3 与 managed 3.13.12 裸环境都没装 lxml，2026-09-10 实际踩过）：
    PY=/Users/liqiang/.workbuddy/binaries/python/envs/default/bin/python3
    $PY extract_docx_text.py <input.docx> [output.txt]
    # 不给 output 时打印到 stdout

配合审标流程（bidding-tendering 第二部分）：
    python extract_docx_text.py 招标.docx /tmp/rfp.txt
    python extract_docx_text.py 投标.docx /tmp/bid.txt
    # 再把两份文本 POST 到 http://127.0.0.1:8787/api/check-text
    #   payload: {"rfpText": "...", "bidText": "...", "rfpName": "...", "bidName": "..."}
"""
import sys
import zipfile
import os
import json
import subprocess
from lxml import etree

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'

# 判例锚定表（experience_index 靠这里把「文档里的判据」认成「脚本里的规则」）
RULES = {
    "D1": "拒绝 .doc 直读：必须先 textutil -convert html 再转 docx（判例 C-20261104-04）",
    "D2": "Word 自动编号必须回填（编号不在 w:t 里，纯文本会把「第十一部分 付款方式」读成无名标题 → 数错部分数，2026-11-25 漏答付款方式）",
}

HERE = os.path.dirname(os.path.abspath(__file__))
NUMBERING_PREVIEW = os.path.join(os.path.dirname(os.path.dirname(HERE)),
                                 'docx-toolkit', 'scripts', 'numbering_preview.py')


def _num_map(path):
    """text -> [number, ...]（按出现顺序），供自动编号回填。

    为什么必须回填（2026-11-25 中国银行实测）：招标「第六部分 服务质量要求」「第十一部分 付款方式」
    两个标题的「第X部分」是 Word 自动编号，`w:t` 里只有「付款方式」四个字。
    纯文本提取后当成无编号标题，数出来只剩十个部分 → 点对点应答直接漏掉付款方式。
    复用 docx-toolkit 的 numbering_preview（语义预演，已按 numbering.xml 算好真实编号），不重写第二套解析。
    """
    if not os.path.exists(NUMBERING_PREVIEW):
        return None
    try:
        out = subprocess.run([sys.executable, NUMBERING_PREVIEW, path, '--json', '--quiet'],
                             capture_output=True, text=True, timeout=180)
        if out.returncode != 0:
            return None
        items = json.loads(out.stdout)
    except Exception:
        return None
    m = {}
    for it in items:
        t = (it.get('text') or '').strip()
        n = (it.get('number') or '').strip()
        if t and n:
            m.setdefault(t, []).append(n)
    return m


def guard_doc(path):
    """.doc 一律拒绝（判例 C-20261104-04）。

    为什么硬拦：.doc 走 docx/txt 转换会整张丢表——评分表、参数表、偏离表全没了，
    后续所有基于表格的检查（★条款、举证清单、点对点应答）都变成空跑。
    实测只有 textutil -convert html 能保住表格结构。
    """
    if path.lower().endswith('.doc'):
        sys.exit(
            "❌ 拿到的是 .doc（旧二进制格式），禁止直接读。\n"
            "   必须两步转：\n"
            "   ① textutil -convert html -output /tmp/x.html '<file.doc>'   # 保住表格\n"
            "   ② 再用 html 转 docx（或用浏览器/Word 另存为 .docx）\n"
            "   txt 与 python-docx 直读都会整张丢表（判例 C-20261104-04）。")



def extract(path, out=None, numbers=True):
    guard_doc(path)
    root = etree.fromstring(zipfile.ZipFile(path).read('word/document.xml'))
    body = root[0]  # 注意：用 root[0] 取 body，勿用 find（命名空间下易得 None）
    lines = []

    def ptext(p):
        return ''.join(t.text or '' for t in p.iter(W + 't')).strip()

    nummap = _num_map(path) if numbers else None
    filled = 0

    def pnum(p, t):
        """段落带 numPr 时取回真实编号（无预演结果/无对应项则返回 None）。"""
        nonlocal filled
        if not nummap:
            return None
        pPr = p.find(W + 'pPr')
        if pPr is None or pPr.find(W + 'numPr') is None:
            return None
        lst = nummap.get(t)
        if not lst:
            return None
        filled += 1
        return lst.pop(0)

    for el in body.iter():
        if el.tag == W + 'p':
            t = ptext(el)
            if t:
                n = pnum(el, t)
                lines.append((n + ' ' + t) if n else t)
        elif el.tag == W + 'tbl':
            for tr in el.findall(W + 'tr'):
                cells = []
                for tc in tr.findall(W + 'tc'):
                    ct = ' '.join(
                        ''.join(x.text or '' for x in p.iter(W + 't')).strip()
                        for p in tc.findall(W + 'p')
                    )
                    cells.append(ct.strip())
                row = ' | '.join(cells).strip()
                if row.strip('| '):
                    lines.append('[表] ' + row)

    txt = '\n'.join(lines)
    if filled:
        sys.stderr.write("ℹ️  自动编号回填 %d 段（Word 编号不在 w:t 里，不回填会数错部分/条款）\n" % filled)
    if out:
        open(out, 'w', encoding='utf-8').write(txt)
        print(f"{os.path.basename(path)} -> {out}  {len(txt)} 字符, {len(lines)} 行")
    else:
        print(txt)
    return txt


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    if not args:
        print(__doc__)
        sys.exit(1)
    extract(args[0], args[1] if len(args) > 1 else None,
            numbers=('--no-numbers' not in sys.argv))
