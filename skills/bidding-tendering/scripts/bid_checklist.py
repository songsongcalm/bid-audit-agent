#!/usr/bin/env python3
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""bid_checklist.py — 审标执行清单「一次跑完」执行器（2026-10-26 建）

背景（用户原话）：「为什么我不告诉你，你连其他厂商名字、产品名字、竞争厂商这些你都不跑了，
我不是让你固化了吗早就」「其他的一些能力你是不是都没有复核啊，为什么感觉你越来越退化了」。

根因：审标有 12 项检查，但散在 SKILL.md 铁律表 + references/bid-review.md 的 8 个场景里，
实际执行时靠**记忆挑着跑** → 每轮漏的项都不同（嘉实项目实证：V1 漏引擎/批注三态/竞品名，
V2 漏竞品名/OCR，V3 才补上）。本脚本把清单变成**必须逐项出结论**的执行器。

设计原则：
  1. **每项必须给结论，包括"0 命中"**——跑了不报 = 没跑（用户原话的教训）。
  2. **P0 只能来自招标文件原文的废标条款**——招标文件没写"废标/作废/无效/否决"，就不许标 P0，
     只能算失分项。本脚本先抽废标条款原文，抽不到就明确输出「本项目无技术性废标条款」。
  3. 复用现有能力，不重复造轮子：A/C/D/E/F/J 走 audit_bid_template.py，本脚本补它没有的
     （废标条款溯源、竞品词表、逐章内容量、图内风险 OCR、清单汇总）。

边界（勿重复实现）：
  · 评分项逐条对照 → 走 BidGuard 引擎 /api/check-text（本脚本只做存在性提示）
  · 截图 ↔ 指标关键词匹配 → 走 check_screenshot_evidence.py
  · 跨文档雷同率 → 走 scan_reuse_contamination.py

用法：
  $PY bid_checklist.py 投标.docx --rfp 招标函.docx --client 嘉实基金 [--ocr] [--out 清单.md]
  --ocr    对 docx 内全部图片跑 macOS Vision OCR（查图内第三方公司名/内网 IP/测试痕迹），约 1 分钟/百张
"""
# ⚠️ 2026-11-04：本脚本的能力已合并进 review_bid.py（唯一审核入口）。
#    保留本文件仅为兼容旧命令；新流程请直接跑：
#      review_bid.py 投标.docx --rfp 招标.docx --source 需求书.docx --people 名单

import argparse
import os
import re
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
AUDIT = os.path.join(HERE, 'audit_bid_template.py')

# ── 竞品 / 他厂词表（容器安全 · CNAPP · 主机安全 细分；供应链/靶场/云厂商不在此列）──────────
RIVALS = {
    # 国内综合安全厂商
    '安恒': '安恒信息', '明御': '安恒·明御', '云锁': '安恒·云锁',
    '绿盟': '绿盟科技', '启明星辰': '启明星辰', '深信服': '深信服', 'Sangfor': '深信服',
    '天融信': '天融信', 'Topsec': '天融信', '奇安信': '奇安信', '椒图': '奇安信·椒图',
    '网御星云': '网御星云', '山石网科': '山石网科', '新华三': '新华三', 'H3C': 'H3C',
    '北信源': '北信源', '安天': '安天', '火绒': '火绒', '瑞星': '瑞星', '江民': '江民',
    '亚信安全': '亚信安全',
    # 容器 / 云原生安全专线
    '长亭': '长亭科技', '牧云': '长亭·牧云', '雷池': '长亭·雷池', '洞鉴': '长亭·洞鉴',
    '默安': '默安科技', '墨菲': '默安·墨菲', '哨兵云': '默安·哨兵云',
    '小佑': '小佑科技', '边界无限': '边界无限', '靖云甲': '边界无限·靖云甲',
    '悬镜': '悬镜安全', '灵脉': '悬镜·灵脉',
    # 国际 CNAPP / 容器安全
    'Aqua Security': 'Aqua', 'Sysdig': 'Sysdig', 'NeuVector': 'NeuVector(SUSE)',
    'StackRox': 'StackRox(RedHat)', 'Twistlock': 'Twistlock', 'Prisma Cloud': 'Prisma Cloud',
    'Palo Alto': 'Palo Alto', 'Trend Micro': '趋势科技', 'CrowdStrike': 'CrowdStrike',
    'Qualys': 'Qualys', 'Rapid7': 'Rapid7', 'Tenable': 'Tenable', 'Nessus': 'Nessus',
    'Snyk': 'Snyk', 'Anchore': 'Anchore', 'Trivy': 'Trivy', 'Grype': 'Grype',
    'Orca Security': 'Orca', 'Lacework': 'Lacework',
    # 移动/数据安全（本项目无关产品线）
    '梆梆': '梆梆安全', '爱加密': '爱加密', '娜迦': '娜迦',
}

# 自家品牌（不是竞品，仅作提示：正文出现需确认是否符合"不写品牌"惯例）
OWN_BRANDS = ['青藤', '藤云', '蜂巢', '万相', '无相', '天睿', '天相', '升鑫']

# 招标要求里的技术名词（正当提及，从竞品口径豁免）
LEGIT_TECH = ['Kubernetes', 'Docker', 'containerd', 'CRI-O', 'OpenShift', 'Rancher', 'Harbor',
              '华为云', '腾讯云', '阿里云', '飞腾', '鲲鹏', '兆芯', '海光', '龙芯',
              '麒麟', '统信', '欧拉', 'openEuler', 'SUSE Linux Enterprise']

# 废标条款关键词（P0 的唯一合法来源）
DISQ_PAT = re.compile(r'废标|作废|无效投标|无效报价|否决|取消投标资格|取消中标资格|不予接收|拒收|视为放弃')

# 图内风险（OCR 后）
THIRD_PARTY_HINT = re.compile(r'(有限公司|股份有限公司|科技公司|集团)')

OCR_SWIFT = r'''
import Foundation
import Vision
import AppKit
for path in CommandLine.arguments.dropFirst() {
    let url = URL(fileURLWithPath: path)
    guard let img = NSImage(contentsOf: url),
          let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
        print("=== \(url.lastPathComponent) === [读取失败]"); continue
    }
    let req = VNRecognizeTextRequest()
    req.recognitionLanguages = ["zh-Hans", "en-US"]
    req.recognitionLevel = .accurate
    req.usesLanguageCorrection = false
    do { try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req]) }
    catch { print("=== \(url.lastPathComponent) === [OCR失败]"); continue }
    print("=== \(url.lastPathComponent) ===")
    for obs in (req.results ?? []) { if let c = obs.topCandidates(1).first { print(c.string) } }
    print("")
}
'''


def read_text(path):
    """docx → 纯文本（段落 + 表格单元格），按文档顺序。"""
    try:
        import docx
    except ImportError:
        return ''
    d = docx.Document(path)
    out = [p.text for p in d.paragraphs]
    for t in d.tables:
        for r in t.rows:
            for c in r.cells:
                out.append(c.text)
    return '\n'.join(out)


def section_health(doc_path):
    """逐章内容量体检：0 字 0 图 0 表 = 真空章节。

    ⚠️ 必须按 body 顺序遍历、把 w:tbl 的内容算进当前章节——人员简历、技术偏离表都在表格里，
    只遍历 document.paragraphs 会把它们误判成"空章节"（2026-10-26 嘉实项目踩过）。
    """
    try:
        import docx
        from docx.oxml.ns import qn
    except ImportError:
        return None
    d = docx.Document(doc_path)
    ps = d.paragraphs
    pidx = {id(p._p): i for i, p in enumerate(ps)}

    nodes, stack = [], []
    for ch in list(d.element.body.iterchildren()):
        if ch.tag == qn('w:p'):
            i = pidx.get(id(ch))
            if i is None:
                continue
            p = ps[i]
            t = p.text.strip()
            lv = 0
            if p.style.name.startswith('Heading'):
                try:
                    lv = int(p.style.name.split()[-1])
                except ValueError:
                    lv = 0
            if lv and t:
                # 弹掉层级 >= 当前的，父节 children+1
                while stack and stack[-1]['level'] >= lv:
                    stack.pop()
                node = {'level': lv, 'title': t, 'chars': 0, 'imgs': 0, 'tbls': 0, 'children': 0}
                if stack:
                    stack[-1]['children'] += 1
                nodes.append(node)
                stack.append(node)
                continue
            if not stack:
                continue
            cur = stack[-1]
            cur['chars'] += len(t)
            cur['imgs'] += len(ch.findall('.//' + qn('w:drawing'))) + len(ch.findall('.//' + qn('w:pict')))
        elif ch.tag == qn('w:tbl') and stack:
            cur = stack[-1]
            txt = ''.join(t.text or '' for t in ch.iter(qn('w:t')))
            cur['chars'] += len(txt.strip())
            cur['imgs'] += len(ch.findall('.//' + qn('w:drawing'))) + len(ch.findall('.//' + qn('w:pict')))
            cur['tbls'] += 1

    return nodes


def image_stats(doc_path):
    """全量图片统计 —— 必须走 body 全量（含表格内 w:drawing）。只遍历 paragraphs 会漏表格里的证件图。"""
    try:
        import docx
        from docx.oxml.ns import qn
    except ImportError:
        return None
    d = docx.Document(doc_path)
    ps = d.paragraphs
    pidx = {id(p._p): i for i, p in enumerate(ps)}
    cur, per_sec = '(文首)', {}
    total = 0
    for ch in list(d.element.body.iterchildren()):
        if ch.tag == qn('w:p'):
            i = pidx.get(id(ch))
            if i is not None:
                p = ps[i]
                if p.style.name.startswith('Heading') and p.text.strip():
                    cur = p.text.strip()[:30]
        for tag in ('w:drawing', 'w:pict'):
            n = len(ch.findall('.//' + qn(tag)))
            if n:
                total += n
                per_sec[cur] = per_sec.get(cur, 0) + n
    try:
        media = len([n for n in zipfile.ZipFile(doc_path).namelist() if n.startswith('word/media/')])
    except Exception:
        media = -1
    return {'total': total, 'media': media, 'per_sec': per_sec}


def extract_images(doc_path, outdir):
    """按 body 顺序导出图片，文件名带章节，供 OCR。"""
    try:
        import docx
        from docx.oxml.ns import qn
    except ImportError:
        return []
    os.makedirs(outdir, exist_ok=True)
    d = docx.Document(doc_path)
    ps = d.paragraphs
    pidx = {id(p._p): i for i, p in enumerate(ps)}
    cur, n, saved = '(文首)', 0, []
    for ch in list(d.element.body.iterchildren()):
        if ch.tag == qn('w:p'):
            i = pidx.get(id(ch))
            if i is not None:
                p = ps[i]
                if p.style.name.startswith('Heading') and p.text.strip():
                    cur = p.text.strip()[:24]
        for blip in ch.iter(qn('a:blip')):
            rid = blip.get(qn('r:embed'))
            if not rid or rid not in d.part.related_parts:
                continue
            n += 1
            fn = f'{n:03d}_{cur}.jpg'.replace('/', '_').replace(' ', '')
            p = os.path.join(outdir, fn)
            open(p, 'wb').write(d.part.related_parts[rid].blob)
            saved.append((n, cur, p))
    return saved


def ocr_images(paths, workdir):
    """macOS Vision OCR（自带 Swift 源码，首次编译后缓存）。无 swiftc 返回 None。"""
    if not paths:
        return {}
    src = os.path.join(workdir, 'ocr.swift')
    exe = os.path.join(workdir, 'ocr')
    if not os.path.exists(exe):
        open(src, 'w', encoding='utf-8').write(OCR_SWIFT)
        r = subprocess.run(['swiftc', '-O', src, '-o', exe], capture_output=True)
        if r.returncode != 0:
            return None
    out = subprocess.run([exe] + paths, capture_output=True)
    txt = out.stdout.decode('utf-8', 'ignore')
    data, cur = {}, None
    for line in txt.split('\n'):
        if line.startswith('=== ') and line.endswith(' ==='):
            cur = line[4:-4]
            data[cur] = []
        elif cur and line.strip():
            data[cur].append(line.strip())
    return data



def star_clause_count(text: str) -> int:
    """统计星号实质性条款行数，兼容 ★ / ＊ / *。

    与引擎（upload-server.js isStarClauseLine）口径一致：
    · 星号在行首，或表格单元格开头（`… | *支持…`）
    · 排除 7*24 / 7＊24 这类时长写法
    """
    n = 0
    for line in str(text or "").split("\n"):
        s = line.strip()
        if not s:
            continue
        if re.search(r"[0-9]\s*[★＊*]\s*[0-9]", s):
            continue
        if re.match(r"^[★＊*]\s*\S", s) or re.search(r"\|\s*[★＊*]\s*\S", s):
            n += 1
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('docx')
    ap.add_argument('--rfp', default='', help='招标/谈判文件（.docx 或 .txt）')
    ap.add_argument('--tech', default='', help='技术需求书（星号条款常在此文件；不给则只查 --rfp）')
    ap.add_argument('--client', default='', help='本项目客户名（豁免）')
    ap.add_argument('--ocr', action='store_true', help='OCR 全部图片查图内第三方公司名/内网IP/测试痕迹')
    ap.add_argument('--out', default='', help='输出 Markdown 清单路径')
    args = ap.parse_args()

    bid_txt = read_text(args.docx)
    rfp_txt = ''
    tech_txt = ''
    if args.rfp:
        if args.rfp.lower().endswith('.docx'):
            rfp_txt = read_text(args.rfp)
        else:
            rfp_txt = open(args.rfp, encoding='utf-8', errors='ignore').read()

    L = []          # markdown 行
    verdicts = []   # (序号, 项目, 结论, 级别)

    def add(no, name, verdict, level='ok', detail=''):
        verdicts.append((no, name, verdict, level, detail))

    L.append(f'# 审标执行清单 · {os.path.basename(args.docx)}')
    L.append('')
    L.append('> 本清单由 `bid_checklist.py` 生成：**每一项都必须给结论，包括"0 命中"**。')
    L.append('')

    # ── 1 评审方式 + 废标条款（P0 的唯一合法来源）──────────────────────────
    L.append('## 1. 评审方式与废标条款（P0 判定的唯一依据）')
    L.append('')
    if args.tech:
        try:
            tech_txt = read_text(args.tech) if args.tech.lower().endswith(('.docx', '.doc')) \
                else open(args.tech, encoding='utf-8', errors='ignore').read()
        except Exception as e:
            tech_txt = ''
            sys.stderr.write(f'⚠️ 技术需求书读取失败：{e}\n')

    if rfp_txt:
        disc = []
        for line in rfp_txt.split('\n'):
            if DISQ_PAT.search(line) and line.strip():
                disc.append(line.strip()[:200])
        TIME_PAT = re.compile(r'截止|限期|逾期|送达|不予接收|拒收|作废件')
        tech_disc = [x for x in disc if not TIME_PAT.search(x)]
        time_disc = [x for x in disc if TIME_PAT.search(x)]
        # 2026-11-16（用户明示）：**询价函（询价书/比价文件/比价函）也是一类合法的招标依据**，
        # 只是要求简单、通常没有评分表。不能因为找不到评分表就判「待人工确认」，
        # 更不许反过来让用户去索要一份根本不存在的评分表。
        if re.search(r'询价函|询价书|询价文件|询价公告|询价比价|比价文件|比价函|比选文件', rfp_txt):
            mode = '询价比价'
        elif re.search(r'竞争性磋商', rfp_txt):
            mode = '竞争性磋商'
        elif re.search(r'竞争性谈判', rfp_txt):
            mode = '竞争性谈判'
        elif re.search(r'单一来源', rfp_txt):
            mode = '单一来源'
        elif re.search(r'综合评分|打分|评分标准|得分', rfp_txt):
            mode = '综合评分'
        elif re.search(r'最低评标价|最低价|经评审的最低', rfp_txt):
            mode = '最低价'
        else:
            mode = '待人工确认'
        # 星号条款统计：必须兼容 ★ / ＊ / *（国内标书常用半角 *）。
        # 2026-11-04 中央国债实测：只统计 ★ 得 0 处，而需求书有 136 行半角 *，
        # 导致「★0 处」被当成"无实质性条款"，这一项等于从未检查。
        # 星号条款：必须同时查招标文件与技术需求书。
        # 实测：中央国债项目的 136 行星号全在《第五章 技术需求书》，采购文件正文 0 处；
        # 只查 --rfp 会得出「★0 处」，把整块实质性条款判成"没有"。
        star_rfp = star_clause_count(rfp_txt)
        star_tech = star_clause_count(tech_txt) if tech_txt else 0
        star = star_rfp + star_tech
        L.append(f'- 评审方式：**{mode}**（关键词命中；最终以招标文件「评标办法」章人工确认为准）')
        if mode == '询价比价':
            L.append('- **询价（比价）类依据**：以「实质符合询价要求 + 价格比较」定标，'
                     '通常**没有评分表、没有★号条款**，这是正常形态 —— 评分对照记「不适用」，'
                     '不索取评分表、不做打分预测；技术册的作用是证明完全符合，而不是堆功能。')
        L.append(f'- ★号实质性条款：**{star} 处**（★/＊/* 三种字形合计；7*24 类时长不计）'
                 f'　明细：招标文件 {star_rfp} 处｜技术需求书 {star_tech} 处')
        L.append(f'- **技术性废标条款：{len(tech_disc)} 条**　｜　时间性作废规定：{len(time_disc)} 条')
        if disc:
            L.append('')
            L.append('| 类型 | 原文 |')
            L.append('|---|---|')
            for x in tech_disc[:12]:
                L.append(f'| 🔴 技术性 | {x} |')
            for x in time_disc[:6]:
                L.append(f'| ⏰ 时间性 | {x} |')
            L.append('')
            if tech_disc:
                L.append('> ⚠️ **P0 只能从「技术性」那几条推出来**；不在表里的问题一律算"失分"。')
            else:
                L.append('> ✅ **技术性废标条款 = 0**：本项目所有技术问题都只是「失分项」，不许标 P0。')
                L.append('> 唯一 P0 级风险是时间性的——逾期送达直接作废件，务必盯截止时间。')
        else:
            L.append('')
            L.append('> ✅ **本项目招标文件没有废标/作废条款 → 技术层面废标项 = 0**。')
            L.append('> 所有问题只能是「失分项」，不能标 P0。唯一例外是时间性硬约束（逾期递交），见下方提示。')
        add('1', '评审方式+废标条款', f'{mode} / ★{star} 处 / 技术性废标 {len(tech_disc)} 条 / 时间性 {len(time_disc)} 条',
            'danger' if tech_disc else 'ok')
    else:
        L.append('- ⚠️ 未提供招标文件（`--rfp`），**无法判定废标条款 → 本次不得输出任何 P0 结论**。')
        add('1', '评审方式+废标条款', '未提供招标文件，P0 判定不可用', 'warn')
    L.append('')

    # ── 2 竞品 / 他厂名（必须报结论，含 0 命中）────────────────────────────
    L.append('## 2. 竞品 / 他厂名扫描（必报结论，0 命中也要写）')
    L.append('')
    hits = []
    for kw, name in RIVALS.items():
        if kw in bid_txt:
            ctx = ''
            i = bid_txt.find(kw)
            ctx = bid_txt[max(0, i - 30):i + len(kw) + 30].replace('\n', ' ')
            hits.append((kw, name, bid_txt.count(kw), ctx))
    if hits:
        L.append('| 命中词 | 厂商 | 次数 | 上下文 |')
        L.append('|---|---|---|---|')
        for kw, name, n, ctx in hits:
            L.append(f'| {kw} | {name} | {n} | …{ctx}… |')
        L.append('')
        L.append('> ⚠️ 逐条判断：出现在"兼容性/技术方案"里且招标明确要求该技术名词 → 可豁免；出现在宣传/对比/案例语境 → 必须删。')
        add('2', '竞品/他厂名', f'{len(hits)} 个命中，需逐条判断', 'danger')
    else:
        L.append(f'- ✅ **竞品/他厂名 0 命中**（词表 {len(RIVALS)} 个，覆盖国内综合安全厂商 + 容器/CNAPP 专线 + 国际 CNAPP）')
        add('2', '竞品/他厂名', '0 命中（已扫 %d 个词）' % len(RIVALS), 'ok')
    own = [b for b in OWN_BRANDS if b in bid_txt]
    if own:
        L.append(f'- 自家品牌名出现：{"、".join(own)}（不是竞品；确认是否符合"投标文件不写品牌"惯例）')
    L.append('')

    # ── 3 调 audit_bid_template 拿 A/C/D/E/F/J ────────────────────────────
    L.append('## 3. 结构 / 材料混用 / 批注三态 / 隐私 / 时效 / 承诺口径（引擎底稿）')
    L.append('')
    if os.path.exists(AUDIT):
        cmd = [sys.executable, AUDIT, args.docx]
        if args.client:
            cmd += ['--client', args.client]
        if args.rfp and args.rfp.lower().endswith('.docx'):
            cmd += ['--rfp', args.rfp]
        r = subprocess.run(cmd, capture_output=True)
        out = r.stdout.decode('utf-8', 'ignore')
        keep = [x for x in out.split('\n')
                if re.match(r'^\| (P0|P1|P2) \|', x) or x.startswith('## 结论')]
        L.append('```')
        L.extend(keep[:30] if keep else ['（引擎无 P0/P1/P2 项）'])
        L.append('```')
        L.append('')
        L.append('> ⚠️ 引擎的 **P0 不等于本项目废标项**。引擎按内置规则判（如把项目识别成"竞争性询价"然后'
                 '判"我方自述误用招标"为 P0），须回第 1 项核对：本项目若无该废标条款，'
                 '**引擎报的 P0 一律降级为 P2 提示**。常见误判：采购方式术语、整段重复（引用招标原文）、'
                 '关键词命中即判"已提供"。')
        c_cnt = sum(1 for x in keep if 'C批注-已过期' in x)
        c_pend = sum(1 for x in keep if 'C待补' in x)
        e_p0 = sum(1 for x in keep if re.match(r'^\| P0 \|', x))
        add('3', '引擎底稿(A/C/D/E/F/J)',
            f'引擎 P0 {e_p0} 条(须按第1项降级核验)；批注 过期{c_cnt}/待补{c_pend}', 'warn')
    else:
        L.append('⚠️ 未找到 audit_bid_template.py')
        add('3', '引擎底稿', '脚本缺失', 'warn')
    L.append('')

    # ── 4 逐章内容量体检 ─────────────────────────────────────────────────
    L.append('## 4. 逐章内容量体检（0 字 0 图 = 真空章节）')
    L.append('')
    secs = section_health(args.docx)
    if secs:
        # ⚠️ 只报「叶子节」为空：父节自身无正文但有子节属正常（如「技术方案」内容都在子节里）
        blanks = [s for s in secs
                  if s['children'] == 0 and s['chars'] == 0 and s['imgs'] == 0 and s['tbls'] == 0]
        L.append(f'- 标题总数 {len(secs)}；**真空叶子节 {len(blanks)} 个**')
        if blanks:
            L.append('')
            L.append('| 层级 | 空章节 |')
            L.append('|---|---|')
            for s in blanks[:25]:
                L.append(f'| H{s["level"]} | {s["title"][:50]} |')
            L.append('')
            L.append('> 真空章节必须区分：批注覆盖的（待补）vs 无批注的（真漏项）——见第 3 项 C 检查。')
        add('4', '逐章内容量', f'{len(secs)} 章 / 真空叶子节 {len(blanks)} 个',
            'warn' if blanks else 'ok')
    else:
        add('4', '逐章内容量', '不可用（缺 python-docx）', 'warn')
    L.append('')

    # ── 5 图片统计（含表格内）────────────────────────────────────────────
    L.append('## 5. 图片统计（**必须含表格内 drawing**）')
    L.append('')
    st = image_stats(args.docx)
    if st:
        L.append(f'- body 全量图片 **{st["total"]} 张**；zip 内 media 文件 {st["media"]} 个（两者应接近）')
        L.append('- 按章节分布：')
        for k, v in st['per_sec'].items():
            L.append(f'  - {v:3d} 张 | {k}')
        add('5', '图片统计(含表格)', f'{st["total"]} 张 / media {st["media"]}', 'ok')
    L.append('')

    # ── 6 图内风险 OCR ───────────────────────────────────────────────────
    L.append('## 6. 图内风险（OCR：第三方公司名 / 内网 IP / 测试痕迹）')
    L.append('')
    if args.ocr:
        work = os.path.join(os.path.dirname(os.path.abspath(args.docx)), '_bidcheck_ocr')
        imgs = extract_images(args.docx, work)
        data = ocr_images([p for _, _, p in imgs], work)
        if data is None:
            L.append('- ⚠️ 无 swiftc，跳过 OCR')
            add('6', '图内风险OCR', '不可用（无 swiftc）', 'warn')
        else:
            third, ipr, trace = [], [], []
            for fn, lines in data.items():
                t = ''.join(lines)
                names = [x for x in re.findall(r'[\u4e00-\u9fa5A-Za-z()（）]{2,20}(?:有限公司|股份有限公司)', t)]
                if names:
                    third.append((fn, sorted(set(names))[:3]))
                ips = sorted(set(re.findall(r'\b(?:10|172|192)\.\d{1,3}\.\d{1,3}\.\d{1,3}\b', t)))
                if ips:
                    ipr.append((fn, ips[:3]))
                low = t.lower()
                marks = [w for w in ('demo', 'test', 'localhost', '开发环境', '测试环境') if w in low]
                if marks:
                    trace.append((fn, marks))
            L.append(f'- OCR 覆盖 **{len(data)} 张**')
            L.append(f'- **图内含第三方公司名：{len(third)} 张**')
            for fn, ns in third[:15]:
                L.append(f'  - {fn} → {"、".join(ns)}')
            L.append(f'- 图内含内网 IP：{len(ipr)} 张')
            for fn, ips in ipr[:10]:
                L.append(f'  - {fn} → {"/".join(ips)}')
            L.append(f'- 图内含 demo/test/localhost 痕迹：{len(trace)} 张')
            # 2026-11-04：只报总数会虚报——demo/test 是子串匹配，证书上的 IN TESTIMONY WHEREOF、
            # DEMONSTRATED 都会命中。给明细并提示分拣，报告才能直接引用，不必重跑 OCR。
            for fn, ms in trace[:12]:
                L.append(f'  - {fn} → {"/".join(ms)}')
            L.append('  - ⚠️ 上行为**宽匹配总数，不可直接当结论**：须按图内上下文分拣为'
                     '「证书英文误报 / 证书用语 / 界面租户名 demo（真问题）/ 主机名 test（可接受）」，'
                     '口径见 references/bid-review-checks.md Step 3.18')
            lvl = 'danger' if third else ('warn' if (ipr or trace) else 'ok')
            add('6', '图内风险OCR', f'第三方公司名 {len(third)} / 内网IP {len(ipr)} / 测试痕迹 {len(trace)}', lvl)
    else:
        L.append('- ⏭ 未启用（加 `--ocr` 才跑）。**docx 里的第三方公司名/内网 IP 只存在于图片中，不 OCR 查不到。**')
        add('6', '图内风险OCR', '未启用（建议加 --ocr）', 'warn')
    L.append('')

    # ── 7 评分项对照提示 ─────────────────────────────────────────────────
    L.append('## 7. 评分项对照（走引擎，不在本脚本重复实现）')
    L.append('')
    if rfp_txt and re.search(r'满分|分值|\d+\s*分', rfp_txt):
        L.append('- 招标文件含分值表述 → 跑 `POST /api/check-text`（rfpText 里须拼上评分表原文）做逐项对照。')
        add('7', '评分项对照', '待跑 BidGuard /api/check-text', 'warn')
    elif mode == '询价比价':
        L.append('- **询价比价项目，没有评分表属正常形态** → 评分对照记「不适用」，不做打分预测；'
                 '不要向用户索取评分表，也不要把「无评分表」写成缺陷。')
        add('7', '评分项对照', '询价比价项目，无评分表（不适用）', 'ok')
    else:
        L.append('- 招标文件未检出评分表 → 若为综合评分法，**先向用户索取评分表**，不要自行判定"无评分表"。')
        add('7', '评分项对照', '招标文件无评分表，须索取', 'warn')
    L.append('')

    # ── 汇总 ─────────────────────────────────────────────────────────────
    L.append('## 汇总')
    L.append('')
    L.append('| # | 检查项 | 结论 | 级别 |')
    L.append('|---|---|---|---|')
    icon = {'ok': '✅', 'warn': '⚠️', 'danger': '🔴'}
    for no, name, verdict, level, _ in verdicts:
        L.append(f'| {no} | {name} | {verdict} | {icon.get(level, "")} |')
    L.append('')
    L.append('> **P0 判定纪律**：只有第 1 项列出的废标条款才能产出 P0。没有废标条款的项目，'
             '所有问题只能记「失分」——把失分说成废标，会让用户分不清"少拿 10 分"和"直接出局"。')

    text = '\n'.join(L)
    if args.out:
        open(args.out, 'w', encoding='utf-8').write(text)
        print(f'已写入: {args.out}')
    print(text)


if __name__ == '__main__':
    main()
