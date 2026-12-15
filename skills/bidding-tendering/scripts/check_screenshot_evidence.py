#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""check_screenshot_evidence.py —— 投标文件「截图举证核查」

审标的一项：检查「技术响应」章节里，每条技术指标后面**有没有配图**、**图里有没有该条的关键词**、
以及截图里有没有不该出现的字样（demo / 测试 / localhost / 内网IP …）。

用途边界（别和邻居搞混）：
  - `extract_bid_screenshots.py` = **抽图入库**（把截图按功能点归并进公共举证图库，给应答库用）
  - `build_public_shots.py`      = **公共图库去重归并**
  - **本脚本 = 核查**（图 ↔ 指标是否对得上，只出报告，不动素材、不入库）

OCR 走 macOS 自带的 Vision 框架（Swift 调用），**不需要 tesseract**：
  首次运行会用 swiftc 就地编译一个小工具并缓存，之后直接复用。
  没有 swiftc（非 macOS / 未装 Xcode CLT）时自动降级为「只统计图数 + 风险字样（无 OCR）」。

用法：
  python3 check_screenshot_evidence.py <投标.docx> \
      [--start 技术要求应答] [--end 交付要求应答] \
      [--rfp 第五章技术需求书.docx] [--proof none|star|all|auto] \
      [--kw-file kw.json] [--out 报告.md] [--shots-dir /tmp/shots] [--no-ocr]

  `--proof` 是**第一层判据**，别跳过：auto 会扫需求书里「证明材料/截图/复印件」等措辞自动判，
  判出 none 就说明招标只要求应答，此时缺图不构成废标或扣分，报告里会明写「不用补」。

强烈建议给 `--rfp`：它会从**招标需求书**里自动抽参数（表格逐条 + `*` 段落），
再拿每条参数去图内找证据，输出「缺证 / 已举证 / 无法判定 / 附加材料」四段。
不给 `--rfp` 就只能做图数统计 + 水印/IP 检查，答不出「哪条指标没有图」。

--kw-file 格式（可选，人工精调用；与 --rfp 二选一即可，都给则两节都出）：
  {
    "核心技术要求（二）资产清点": [
      [8,  "基本信息清点(进程/端口/启动项)", ["启动项","计划任务","环境变量"]],
      [9,  "Web信息清点",                     ["站点","Web框架"]]
    ],
    "安全需求": [ [5, "HTTPS访问", ["HTTPS"]] ]
  }
  键 = 投标文件里的一级/二级标题原文（小节名）；值 = [[序号, 指标名, [关键词...]], ...]

判据（2026-10-29 两次重写，**顺序**是核心）：
  第 0 层（最要紧，判错后面全错）：**招标要不要证明材料**——先读需求书/采购文件：
    · 只要应答（`*` 条款「不满足才废标」+ 偏离表「未列出的视为无偏离」）→ 缺图不算缺证
    · 明确要举证（点名「需提供证明材料/截图/复印件」）→ 才轮到下面的缺图清单说话
  第 1 层：我方每条到底有没有配图（条款段 → 响应应答段 → 紧跟的图，相邻绑定）
    A 声明「证明材料如下」+ 有图 = 已举证 ／ B 声明了却没图 = 自我加码（任何口径都要改）
    C 无图也未声明 = 仅应答 ／ D 未声明却有图 = 附加材料
  第 2 层（OCR）：图里读不读得出关键词 → ✅命中 / 🔴0次 / 🟠未对位 / ⚪通用词
反向禁止：招标没要求举证时，不许把「缺图」「图里没这几个字」写成缺陷；
         也不许把「多给的图」写成缺陷。
"""
import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from collections import Counter, defaultdict

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
A_BLIP = '{http://schemas.openxmlformats.org/drawingml/2006/main}blip'
R_EMBED = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed'
W_PICT = W + 'pict'

SWIFT_SRC = r'''
import Foundation
import Vision
import AppKit

for path in CommandLine.arguments.dropFirst() {
    print("=== \(path) ===")
    guard let img = NSImage(contentsOfFile: path),
          let tiff = img.tiffRepresentation,
          let rep = NSBitmapImageRep(data: tiff),
          let cg = rep.cgImage else {
        print("[LOAD_FAIL]"); continue
    }
    let req = VNRecognizeTextRequest()
    req.recognitionLevel = .accurate
    req.recognitionLanguages = ["zh-Hans", "en-US"]
    req.usesLanguageCorrection = true
    do {
        try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req])
        for o in (req.results ?? []) {
            if let c = o.topCandidates(1).first { print(c.string) }
        }
    } catch { print("[OCR_FAIL] \(error)") }
}
'''


# ── 规则代码（供 experience_index.py 挂验证锚点，格式 `脚本.py#代码`）──
# 只做标注：每段报告标题带上代码，判据逻辑不变。改代码名会让判例引用失效，非必要不要动。
RULES = {
    'S1': '举证口径判定：招标要不要证明材料（none|star|all），判错后面全错',
    'S2': '条款→应答→图 相邻绑定三态（命中/弱命中/无法判定/查不到）',
    'S3': '后果映射：会废标/可能废标/扣分/不影响（按举证口径与星号条款）',
    'S4': '同图复用：同一张图被多次引用的合理性判定',
    'S5': '核查范围：只核技术应答章，章标题块不计缺陷',
    'S6': '图内敏感信息：内网 IP / 客户环境痕迹',
    'S7': '水印/环境标识：平铺姓名工号、跨图重复串',
    'S8': '零图小节：某小节一张图都没有（无举证信号）',
}

def ocr_bin():
    """编译并缓存 Vision OCR 小工具；不可用返回 None。"""
    if not shutil.which('swiftc'):
        return None
    cache = os.path.expanduser('~/.cache/bid-ocr')
    os.makedirs(cache, exist_ok=True)
    exe = os.path.join(cache, 'ocr')
    if os.path.exists(exe):
        return exe
    src = os.path.join(cache, 'ocr.swift')
    open(src, 'w', encoding='utf-8').write(SWIFT_SRC)
    r = subprocess.run(['swiftc', '-O', src, '-o', exe],
                       capture_output=True, text=True)
    return exe if r.returncode == 0 and os.path.exists(exe) else None


def extract_images(docx, start_kw, end_kw, shots_dir):
    """按文档顺序抽图，绑定最近标题(小节) + 上文摘要。"""
    from docx import Document
    d = Document(docx)
    ps = d.paragraphs

    def hdr_pos(kw):
        if not kw:
            return None
        for i, p in enumerate(ps):
            if p.text.strip() == kw and p.style and p.style.name.startswith('Heading'):
                return i
        return None

    i1 = hdr_pos(start_kw) or 0
    i2 = hdr_pos(end_kw) or len(ps)
    i1, i2 = min(i1, i2), max(i1, i2)

    z = zipfile.ZipFile(docx)
    rels = {}
    rx = z.read('word/_rels/document.xml.rels').decode('utf-8')
    for m in re.finditer(r'Id="([^"]+)"[^>]*Target="([^"]+)"', rx):
        rels[m.group(1)] = m.group(2)

    os.makedirs(shots_dir, exist_ok=True)
    rows, cur, ctx, n = [], '', '', 0
    for i in range(i1, i2):
        p = ps[i]
        st = p.style.name if p.style is not None else ''
        t = p.text.strip()
        if st.startswith('Heading') and t:
            cur = t
        elif t:
            ctx = t
        for blip in p._element.iter(A_BLIP):
            rid = blip.get(R_EMBED)
            if not rid or rid not in rels:
                continue
            media = 'word/' + rels[rid].replace('../', '')
            if not media.startswith('word/media/'):
                continue
            ext = os.path.splitext(media)[1].lower()
            n += 1
            fn = f'{n:03d}{ext}'
            try:
                open(os.path.join(shots_dir, fn), 'wb').write(z.read(media))
            except KeyError:
                continue
            rows.append({'no': n, 'section': cur, 'ctx': ctx[:60],
                         'file': fn, 'ext': ext})
    return rows, (i1, i2)


def run_ocr(exe, files):
    """批量 OCR，返回 {文件名: 文本}"""
    out = {}
    for i in range(0, len(files), 40):
        batch = files[i:i + 40]
        r = subprocess.run([exe] + batch, capture_output=True, text=True)
        cur = None
        for line in r.stdout.split('\n'):
            if line.startswith('=== '):
                cur = os.path.basename(line.strip().strip('=').strip())
                out[cur] = []
            elif cur:
                out[cur].append(line)
    return {k: '\n'.join(v) for k, v in out.items()}


def norm(s):
    return re.sub(r'\s+', '', s)


# ══════════════════════════════════════════════════════════════════════
#  第一层判据：招标到底要不要「证明材料」（2026-10-29 用户纠正，最要紧）
#  ---------------------------------------------------------------------
#  用户原话：「可能招标文件本身没有要求废标项提供任何的证明材料，只是应答就可以，
#  这种情况提供了任意的截图本身也没问题，**但是反之就不行**。」
#  → 顺序不能反：**先判招标要不要举证，再判我方缺什么**。
#     招标没要求举证 → 只应答就合规，缺图/图对不上都不构成废标或扣分；
#     招标要求举证   → 缺图才算缺证。
#  跳过这一层直接报「★条款缺可视证据 = 可能废标」，是**逻辑错**，不是口径严。
# ══════════════════════════════════════════════════════════════════════

# 招标文本里「要求提供举证」的典型措辞。**只认举证名词，不认「需提供」这种动词**——
# 「需提供4万条漏洞情报」是产品规格，不是要求投标人交证明材料；按动词判会全线误报。
PROOF_HINT = re.compile(r'证明材料|证明文件|截图|图样|复印件|扫描件|演示|附图|加盖公章')
# 投标件里「自我声明要交证明」的措辞（说了交不出＝自我加码，任何口径都是问题）
CLAIM_RE = re.compile(r'证明材料如下|证明材料见|证明文件如下|截图如下|详见附图|如下图所示')


def detect_proof_requirement(rfp_path, params=None):
    """扫招标需求书，判「技术参数是否被要求提供证明材料」。

    返回 (mode, hits)：
      mode = 'none'  → 需求书里没有一处要求参数举证 → 只应答即可
      mode = 'star'  → 仅个别条款提到举证，需人工确认是否仅限 `*`
      mode = 'all'   → 多处要求，按逐条举证处理
    hits = 命中的条款原文（供报告引用，别概括）
    """
    from docx import Document
    texts = []
    if params:
        texts = [p['text'] for p in params]
    else:
        try:
            d = Document(rfp_path)
            texts = [p.text.strip() for p in d.paragraphs if p.text.strip()]
            for tb in d.tables:
                for r in tb.rows:
                    for c in r.cells:
                        if c.text.strip():
                            texts.append(c.text.strip())
        except Exception:
            texts = []
    hits = [t for t in texts if PROOF_HINT.search(t)]
    if not hits:
        return 'none', []
    if len(hits) >= 5:
        return 'all', hits
    return 'star', hits


def survey_clause_proof(docx, start_kw, end_kw):
    """按「条款段 → 响应应答段 → 紧跟的图」相邻关系，判每条条款的举证状态。

    这是**事实层**：我方到底哪条配了图、哪条只有文字。与「招标要不要举证」分开，
    否则会出现用户点出的那个错——「我本身就没提供截图，谈不上图里缺什么」。

    四态：
      A 声明了「证明材料如下」+ 有图  → 已举证
      B 声明了「证明材料如下」+ 0 图  → **自我加码**：说了交不出，任何口径都要处理
      C 未声明 + 0 图                → **仅应答**：招标不要求举证时完全合规
      D 未声明 + 有图                → 附加材料
    """
    from docx import Document
    d = Document(docx)
    ps = d.paragraphs

    def hdr_pos(kw):
        if not kw:
            return None
        for i, p in enumerate(ps):
            if p.text.strip() == kw and p.style and p.style.name.startswith('Heading'):
                return i
        return None

    i1 = hdr_pos(start_kw) or 0
    i2 = hdr_pos(end_kw) or len(ps)
    i1, i2 = min(i1, i2), max(i1, i2)

    def nimg(p):
        return len(p._element.findall('.//' + A_BLIP)) + len(p._element.findall('.//' + W_PICT))

    units = []
    for i in range(i1, i2 - 1):
        t = ps[i].text.strip()
        nxt = ps[i + 1].text.strip()
        if not t or not nxt.startswith('响应应答'):
            continue
        imgs, j = 0, i + 2
        while j < i2:
            if ps[j].text.strip() and j + 1 < i2 and ps[j + 1].text.strip().startswith('响应应答'):
                break
            imgs += nimg(ps[j])
            j += 1
        units.append({'clause': t, 'ans': nxt, 'imgs': imgs,
                      'star': t.lstrip().startswith(('*', '★')),
                      'claim': bool(CLAIM_RE.search(nxt))})
    st = {'A': [], 'B': [], 'C': [], 'D': []}
    for u in units:
        key = ('A' if u['imgs'] else 'C') if u['claim'] else ('D' if u['imgs'] else 'C')
        if u['claim'] and not u['imgs']:
            key = 'B'
        st[key].append(u)
    return units, st


# ══════════════════════════════════════════════════════════════════════
#  参数 × 证明材料 · 双向验证（2026-10-29 新增）
#  ---------------------------------------------------------------------
#  核心口径（用户当面定）：**一切以招标要求本身为基准**，分三个方向判：
#    ① 招标要求 + 有证据           → ✅ 通过
#    ② 招标要求 + 无证据 / 图对不上 → 🔴 必进报告（这是问题）
#    ③ 招标未要求 + 有证据         → ⚪ 附加材料，**标出来但不计问题**
#  第 ③ 条最容易被写错：多给了截图不是缺陷，是我方加码；把它当问题会误导用户白改。
# ══════════════════════════════════════════════════════════════════════

# 强证据探针：英文术语（协议/标准/组件/产品名）
TERM_RE = re.compile(r'[A-Za-z][A-Za-z0-9\.\+/_#-]{1,18}')
# 数值指标：8种 / 99% / 5w / 25种以上 / 2万条
NUM_RE = re.compile(
    r'\d+(?:\.\d+)?\s*(?:种|类|条|项|个|万|千|百|%|倍|台|套|天|小时|分钟|秒|年|月|级|层|w\+?|W\+?|w以上|万条|种以上|条以上)'
    r'|上万|数十|数百|上千|万余|百万',
    re.I)
# 引号/书名号内容（多为指标名词）
QUOTE_RE = re.compile(r'[“"「『《]([^”"」』》]{2,30})[”"」』》]')
# 中文切块
SPLIT_RE = re.compile(r'[、，；。：！？（）()\[\]【】“”"\'’‘《》/\s]+')
# 优先保留常见安全检测对象，避免长句截断把「逃逸行为」变成「逃逸行」。
DOMAIN_PROBE_RE = re.compile(r'容器逃逸|逃逸行为|特权容器|敏感挂载|高权导致的逃逸|反弹shell|弱口令|暴力破解')
# 动词/介词前缀：长词在前（正则同一位置按顺序尝试，短词先命中会把长词拆坏）
ZH_HEAD = re.compile(
    r'^(?:需支持|需兼容|需适配|需要|支持|具备|提供|实现|能够|可以|兼容|适配|遵循|符合'
    r'|通过|包括|包含|覆盖|集成|对接|联动|采用|使用|允许|禁止|管理|监控|检测|识别'
    r'|发现|扫描|采集|展示|输出|导入|导出|统计|分析|记录|阻断|拦截|隔离|恢复'
    r'|需|应|须|对|在|可|能|并|且|同时|含)+')
ZH_TAIL = re.compile(r'(?:等要求|等信息|等功能|等内容|的能力|要求|需求|方式|情况|等|的|了)+$')


LAT = r'A-Za-z0-9\.\+_/#%\-'
LAT_HEAD = re.compile(r'^[' + LAT + r']+')
LAT_TAIL = re.compile(r'[' + LAT + r']+$')
ZH_EDGE = '等和及与或对的、为以及'
# 长块二次切分：按连接词/泛动词切开，才能切出「虚拟化平台镜像」这种真探针。
# 直接取头 10 字/尾 10 字切出来的串（「以模版机的方式嵌」）在界面上永远不可能出现，
# 那是 2026-10-29 实测 50 条假缺证的主要来源之一。
LONG_SPLIT = re.compile(
    r'(?:的方式|方式进行|方式|进行|通过|以及|并且|同时|能够|可以|实现|从而'
    r'|用来|用于|对于|针对|按照|根据|采用|使用|包括|不限于|行为|能力|检测|的|地|得|和|与|及|或'
    r'|为|在|对|可|并|以|等)')


def _clean_chunk(p):
    """一个标点块 → 干净的中文探针候选。

    「需兼容飞腾」→ 去前缀 →「飞腾」；「海光等x86」→ 去拉丁尾 + 去「等」→「海光」。
    纯拉丁块（Debian/Redhat）直接丢——它们已经在强探针里，再来一遍只会重复计数。
    """
    p = ZH_HEAD.sub('', p.strip())
    p = ZH_TAIL.sub('', p)
    p = LAT_HEAD.sub('', p)
    p = LAT_TAIL.sub('', p)
    p = ZH_TAIL.sub('', p).strip(ZH_EDGE)
    return norm(p)


def zh_probes(text, lo=2, hi=10, limit=10):
    """从一条招标参数里切出中文探针（用于图内关键词匹配）。

    做法：按标点切块 → 中英分离 + 去动词性前缀/助词尾 → 过长的块再按连接词二次切分
    → 取长度 lo..hi 的块；仍超长的补「头 hi 字」一个探针。

    `lo=2` 是 2026-10-29 实测后下调的：国产化参数的核心信息常是 2 字词
    （飞腾 / 鲲鹏 / 海光 / 统信 / 麒麟 / 勒索 / 挖矿 / 逃逸），lo=3 会把它们全丢掉，
    导致「兼容飞腾鲲鹏」这类条款永远匹配不上兼容性认证书 → 假缺证。
    2 字探针的噪声由后面的 df 过滤（出现率 > 50% 的词判为通用词剔除）兜住。
    """
    out = []

    def feed(x):
        x = x.strip(ZH_EDGE)
        if lo <= len(x) <= hi:
            out.append(x)
        elif len(x) > hi:
            y = LAT_TAIL.sub('', x[:hi]).strip(ZH_EDGE)     # 截断后可能留下半个英文词
            if len(y) >= lo:
                out.append(y)

    for p in DOMAIN_PROBE_RE.findall(text or ''):
        if lo <= len(p) <= hi:
            out.append(norm(p))
    for p in SPLIT_RE.split(text or ''):
        p = _clean_chunk(p)
        if not p or re.fullmatch(r'[\d\.%]+', p):
            continue
        if len(p) <= hi:
            feed(p)
            continue
        for q in LONG_SPLIT.split(p):
            q = _clean_chunk(q)
            if q and not re.fullmatch(r'[\d\.%]+', q):
                feed(q)
    seen, res = set(), []
    for x in out:
        if len(x) >= lo and x not in seen:
            seen.add(x)
            res.append(x)
    return res[:limit]


def derive_probes(text):
    """一条招标参数 → (强探针列表, 数值探针列表, 中文探针列表)。"""
    terms = [t for t in TERM_RE.findall(text or '')
             if not re.fullmatch(r'[a-zA-Z]{1,2}', t)]          # 丢掉 a/an/of 这类
    nums = [norm(n).lower() for n in NUM_RE.findall(text or '')]
    quoted = [norm(q) for q in QUOTE_RE.findall(text or '') if len(norm(q)) >= 2]
    strong, seen = [], set()
    for t in terms + quoted:
        k = t.lower()
        if k not in seen:
            seen.add(k)
            strong.append(k)
    return strong, nums, zh_probes(text)


def extract_rfp_params(rfp_path):
    """从招标需求书抽参数清单 → [{sec, no, text, strong, nums, zh}]

    支持两类载体（国内标书就这两种）：
      · 表格：取每行**最后一个非空单元格**作为指标文本（前面是「章节/子项/序号」）
      · 段落：以 * / ＊ / ★ 开头的行（刚性条款的常见写法）
    段落模式会把上面最近一个非空短行当作小节名，用于报告分组。
    """
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    d = Document(rfp_path)
    out, sec, no = [], '', 0

    def add(txt, sec_name, strict=False):
        nonlocal no
        raw = txt.strip()
        # `*` / ★ 是刚性条款标记：招标文件常写「* 条款为刚性条件，不满足则视为废标」。
        # 必须单独留一个布尔位——缺证项一旦是刚性条款，性质就从「扣分」变成「废标风险」。
        star = bool(raw) and raw[0] in '*＊★'
        txt = re.sub(r'^[\*＊★]+\s*', '', raw)
        if len(norm(txt)) < 6:
            return
        strong, nums, zh = derive_probes(txt)
        if not (strong or nums or zh):
            return
        # strict 只用于**段落模式**：过滤「*实施及原厂维保服务」这类章标题（无术语无数值），
        # 它们抽进来会变成假「缺证项」。表格里的行都是真参数，一律收（纯中文参数也得举证）。
        if strict and not strong and not nums:
            return
        no += 1
        out.append({'sec': sec_name, 'no': no, 'text': txt, 'star': star,
                    'strong': strong, 'nums': nums, 'zh': zh})

    for child in d.element.body.iterchildren():
        tag = child.tag.split('}')[1]
        if tag == 'p':
            t = Paragraph(child, d).text.strip()
            if not t:
                continue
            if t[0] in '*＊★' and len(norm(t)) >= 15:
                add(t, sec, strict=True)
            elif len(t) <= 30 and not t.endswith(('。', '；', ';', '，', ',')):
                sec = t                      # 短行当小节名
        elif tag == 'tbl':
            tb = Table(child, d)
            # 只认「指标表」：行数够多才是逐条参数表，否则是采购标的/服务级别那种清单表，
            # 抽进来会把备注当参数（2026-10-29 实测：4 行 × 4 列的采购标的表会污染清单）。
            if len(tb.rows) < 10:
                continue
            for row in tb.rows:
                cells, prev = [], None
                for c in row.cells:          # 去合并重复
                    v = c.text.strip()
                    if v != prev:
                        cells.append(v)
                    prev = v
                if not cells:
                    continue
                txt = cells[-1]
                if txt and len(norm(txt)) >= 6:
                    add(txt, sec)
    return out


# 通用英文词：任何界面截图里都可能出现，单靠它命中没有证明力
STOP_TERM = {
    'os', 'ip', 'id', 'ui', 'ux', 'db', 'pc', 'vm', 'io', 'ok', 'no', 'on', 'off',
    'web', 'app', 'api', 'url', 'http', 'https', 'html', 'json', 'xml', 'tcp', 'udp',
    'yes', 'new', 'add', 'edit', 'del', 'log', 'sys', 'cfg', 'cmd', 'doc', 'pdf',
    'and', 'for', 'the', 'with', 'from', 'not', 'all', 'any', 'set', 'get', 'list',
}
COMMON_RATIO = 0.50        # 探针出现在 >50% 的图里 → 判为通用词，不作证据
NUM_WEIGHT_MIN = 1         # 数值命中即算强证据（"8种""99%"这类不会到处都有）


def compute_df(rows, params):
    """探针 → 命中图数（document frequency）。只统计 OCR 成功的图。"""
    live = [r for r in rows if r['n']]
    probes = set()
    for p in params:
        probes.update(p['strong'])
        probes.update(p['nums'])
        probes.update(p['zh'])
    df = {}
    for s in probes:
        df[s] = sum(1 for r in live if s in r['n'])
    return df, len(live)


def pick_probes(param, df, n_live):
    """剔掉「到处都是」的通用探针 → (强, 数值, 中文, 是否被剔空)"""
    def keep(s):
        if s in STOP_TERM:
            return False
        c = df.get(s, 0)
        if c == 0:
            return True                    # 没出现过：留着，命中不了自然不误报
        return c / max(1, n_live) <= COMMON_RATIO

    strong = [s for s in param['strong'] if keep(s)]
    nums = [u for u in param['nums'] if keep(u)]
    zh = [z for z in param['zh'] if keep(z)]
    dropped = (param['strong'] or param['nums'] or param['zh']) and not (strong or nums or zh)
    return strong, nums, zh, dropped


def match_param(param, rows, df, n_live):
    """一条参数 × 全部图 → (状态, 命中图号, 说明, 零出现标志)

    状态：'hit' 强命中 / 'weak' 弱命中（须人看）/ 'unclear' 探针全为通用词无法判定
          / 'nomatch' 查不到证据

    零出现标志（zero）：本条所有保留探针在**全文档 294 张图里一次都没 OCR 到**。
       True  → 高置信缺证：要么真没截图，要么图里根本没有这几个字，必须处理；
       False → 待核：这些字在别处图里出现过，只是没有任何一张同时对上本条 —
               多为同义词差异（口令/密码）、探针切片与界面用词不一致，通常看图能确认。

    判据（2026-10-29 重写，召回优先）：
      · 强命中：同一张图里出现 ≥ 半数「有辨识度的英文术语」，或命中任一数值指标。
        —— 旧版要求 strong[:4] **全部**同图出现，对兼容性认证书（一证只写一个厂商）
           这类场景必然判缺证，实测 187 条参数报了 97 条假缺证，故废弃。
      · 弱命中：中文探针命中，且命中探针累计长度 ≥3（一个 3 字词，或两个 2 字词）。
        —— 长度加权是为了压掉「加固」「巡检」这类单命中 2 字词带来的假阳性。
    """
    strong, nums, zh, dropped = pick_probes(param, df, n_live)
    if dropped:
        return 'unclear', [], '本条探针全部为通用词（过半图里都有），OCR 无法判定', False

    zero = all(df.get(x, 0) == 0 for x in strong + nums + zh)
    need = max(1, (len(strong) + 1) // 2) if strong else 99
    strong_hit, num_hit, zh_hit = [], [], []
    for r in rows:
        n = r['n']
        if not n:
            continue
        if strong and sum(1 for s in strong if s in n) >= need:
            strong_hit.append(r['no'])
        if nums and any(u in n for u in nums):
            num_hit.append(r['no'])
        got = [z for z in zh if z in n]
        if got and sum(len(z) for z in got) >= 3:
            zh_hit.append(r['no'])

    if strong_hit:
        return 'hit', strong_hit, '英文术语命中（≥%d/%d）' % (need, len(strong)), zero
    if num_hit:
        return 'hit', num_hit, '数值指标命中', zero
    if zh_hit:
        return 'weak', zh_hit, '中文关键词命中（%d 张）' % len(zh_hit), zero
    return 'nomatch', [], '图里查不到本条任何术语/数值/关键词', zero


# ── 水印 / 戳记 ────────────────────────────────────────────────────────
# 三种形态，分别判（2026-10-29 补齐；此前只判了平铺一种）：
#   ① 平铺水印：单图内同一短串 ≥5 次（导出人姓名+工号）
#   ② 单点水印：界面角落/标题位出现演示环境、内部资料、样张等标识
#   ③ 跨图共现：同一短串出现在 ≥25% 的图里 → 系统性环境标识（如租户名 demo）
WM_WORDS = [
    ('demo', r'(?<![a-z0-9])demo(?![a-z0-9])', 'demo 标识（演示/测试租户，削弱真实环境说服力）'),
    ('演示', r'演示(?:环境|版|系统|模式)?', '“演示”字样'),
    ('内部', r'内部(?:资料|使用|文档|专用)', '“内部资料/内部使用”字样'),
    ('样张', r'样[张例]|示例数据|测试数据', '“样张/示例数据”字样'),
    ('试用', r'试用(?:版|期)?|trial', '“试用”字样'),
    ('保密', r'机密|confidential|严禁外传|禁止外传', '保密/禁传标识'),
    ('占位', r'TODO|FIXME|XXX+|\?\?\?', '占位符残留'),
    ('本地', r'localhost|127\.0\.0\.1', 'localhost 痕迹'),
]


# 出水印专用判据（2026-10-29 实测校准）：
# 第一版用「任一短串重复 ≥5 次」判平铺水印，在 294 张图上炸出 60+ 条假阳性，
# 全是表格列的重复值（正常/启用/xfs/2024-12-24/查看详情）——这些是界面固有内容，不是水印。
# 真正的平铺水印是「导出人姓名+工号」，形如 董思奇7223，OCR 会在同一张图里读它 3+ 次。
# 加这两条正则后，294 张图里只剩 3 张命中，且正好是同一批导出的图。
WM_ID = re.compile(r'^[\u4e00-\u9fa5·]{2,5}[\s\-_()（）]{0,2}\d{3,8}$')      # 姓名+工号
WM_TXT = re.compile(r'内部|资料|保密|机密|严禁|禁止|复制|样张|演示|试用|水印')
ZH_ONLY = re.compile(r'^[\u4e00-\u9fa5·，。、：；！？]{4,20}$')


def scan_watermark(texts, rows):
    """返回三项：平铺 [(no, 串, 次数, 类型)]、单点 [(词, [图号])]、跨图 [(串, 覆盖数, 总数)]"""
    tiled, single, noisy = [], [], 0
    df = Counter()                       # 短串被多少张图命中（document frequency）
    total = 0
    for r in rows:
        raw = texts.get(r['file'], '')
        if not raw:
            continue
        total += 1
        cnt, short = Counter(), set()
        for line in raw.split('\n'):
            t = norm(line)
            if 2 <= len(t) <= 14:
                cnt[t] += 1
                short.add(t.lower())
        hit = None
        for t, c in cnt.items():
            if c >= 2 and WM_ID.match(t):
                hit = (t, c, '姓名+工号')
                break
        if not hit:
            for t, c in cnt.items():
                if c >= 3 and ZH_ONLY.match(t) and WM_TXT.search(t):
                    hit = (t, c, '文字水印')
                    break
        if hit:
            tiled.append((r['no'], hit[0], hit[1], hit[2]))
        else:
            noisy += sum(1 for _t, c in cnt.items() if c >= 5)
        for s in short:
            df[s] += 1
        low = raw.lower()
        for key, pat, _ in WM_WORDS:
            if re.search(pat, low):
                single.append((key, r['no']))
    # 跨图共现：出现门槛 25% 且至少 5 张，排除纯数字/太短
    cross = []
    if total >= 8:
        th = max(5, int(total * 0.25))
        for s, c in df.most_common(40):
            if c >= th and len(s) >= 3 and not re.fullmatch(r'[\d\W]+', s):
                cross.append((s, c, total))
    byword = defaultdict(list)
    for k, no in single:
        byword[k].append(no)
    return tiled, byword, cross, noisy


IP_RE = re.compile(r'\b(?:\d{1,3}\.){3}\d{1,3}\b')
PRIVATE_IP = re.compile(r'^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|100\.64\.)')


def consequence(param, proof='none', star_veto=True, nonstar_veto=False):
    """一条缺证据的参数 → 后果标签。**这是评审最关心的一列**，比「缺证」本身重要。

    `proof` = 招标对「证明材料」的要求，**必须先判这个再判后果**（顺序反了结论就是错的）：
      · `none`（默认口径）招标只要应答、没要求举证 → 缺图/图对不上 **都不影响**。
        国内大量标书如此：「`*` 条款不满足则废标」判的是**不满足**，不是**无证明**；
        偏离表又写明「未列出的视为无偏离」，我方已应答满足即不构成负偏离。
      · `star` 招标明确要求 `*` 条款举证 → 缺证据判 🔴 可能废标（评委可据「无证明」疑其不满足）。
      · `all`  招标要求逐条举证 → 非 `*` 缺证据也要计 🟠 扣分风险。
    `star_veto=False` 时 🔴 降为 🟠；`nonstar_veto=True` 时非 `*` 也按 🔴 算（极少见）。
    """
    star = param.get('star')
    if proof == 'none':
        return '⚪ 不影响（只要求应答）', 'ok'
    if star:
        return ('🔴 可能废标', 'danger') if star_veto else ('🟠 扣分风险', 'warn')
    if nonstar_veto:
        return '🔴 可能废标', 'danger'
    return ('🟠 扣分风险', 'warn') if proof == 'all' else ('⚪ 不影响', 'ok')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('docx')
    ap.add_argument('--start', default='', help='章节起始标题（Heading 原文）')
    ap.add_argument('--end', default='', help='章节结束标题（不含）')
    ap.add_argument('--kw-file', default='', help='指标关键词矩阵 JSON')
    ap.add_argument('--rfp', default='',
                    help='招标需求书 .docx：自动抽参数、按「招标要求→证据」双向验证')
    ap.add_argument('--proof', choices=['auto', 'none', 'star', 'all'], default='auto',
                    help='招标是否要求提供证明材料：none=只要求应答（缺图不影响）/ '
                         'star=要求 * 条款举证 / all=逐条举证 / auto=扫需求书自动判（默认）')
    ap.add_argument('--star-veto', dest='star_veto', action='store_true', default=True,
                    help='（默认）要求举证且带 * 的条款缺证据 → 判「可能废标」')
    ap.add_argument('--no-star-veto', dest='star_veto', action='store_false',
                    help='本项目 * 条款不是废标条件时用（改为「扣分风险」）')
    ap.add_argument('--nonstar-veto', dest='nonstar_veto', action='store_true', default=False,
                    help='非 * 条款缺证据也算废标时用（极少见，默认不算）')
    ap.add_argument('--out', default='', help='输出 Markdown 报告路径')
    ap.add_argument('--shots-dir', default='/tmp/bid_shots')
    ap.add_argument('--no-ocr', action='store_true')
    args = ap.parse_args()

    L = []
    L.append('# 截图举证核查报告\n')
    L.append(f'- 受审文件：`{os.path.basename(args.docx)}`')
    scope = f'{args.start or "（文首）"} → {args.end or "（文末）"}'
    L.append(f'- 核查范围：{scope}  [S5]')

    rows, (i1, i2) = extract_images(args.docx, args.start, args.end, args.shots_dir)
    L.append(f'- 命中段落区间：#{i1}–#{i2}')
    L.append(f'- 抽出图片：**{len(rows)} 张**（{args.shots_dir}）\n')

    if not rows:
        L.append('> ⚠️ 该范围没有图片，检查 --start/--end 是否与文档标题一致。')
        _emit(L, args.out)
        return

    # ---- 小节图数 ----
    bysec = defaultdict(list)
    for r in rows:
        bysec[r['section']].append(r['no'])
    L.append('## 一、各小节配图数 [S8]\n')
    L.append('| 小节 | 图数 | 图号 |')
    L.append('|---|---|---|')
    for s, ns in bysec.items():
        L.append(f'| {s or "（标题前）"} | {len(ns)} | {ns[0]}–{ns[-1]} |')
    zero = [s for s, ns in bysec.items() if not ns]
    if zero:
        L.append('\n🔴 **0 张图的小节**：' + '、'.join(zero))

    # ---- 同图复用（同一媒体被多次引用）----
    # 口径（2026-10-28 用户当面纠正）：**参数本身重复时，配同一张图是对的**，
    # 不能一律当缺陷。真正要人看的是「跨不同小节复用」——那多半是拿一批图轮流贴。
    md5s = {}
    for r in rows:
        fp = os.path.join(args.shots_dir, r['file'])
        try:
            md5s[r['no']] = hashlib.md5(open(fp, 'rb').read()).hexdigest()
        except OSError:
            pass
    groups = defaultdict(list)
    for no, h in md5s.items():
        groups[h].append(no)
    reuse = {h: ns for h, ns in groups.items() if len(ns) > 1}
    L.append('\n## 二、同图复用（同一张图被引用多次）[S4]\n')
    if not reuse:
        L.append('无重复引用。')
    else:
        L.append(f'共 {len(reuse)} 张图被重复引用，多余引用 {sum(len(ns)-1 for ns in reuse.values())} 处。\n')
        L.append('| 图号 | 次数 | 所在小节 | 判定 |')
        L.append('|---|---|---|---|')
        for h, ns in sorted(reuse.items(), key=lambda x: -len(x[1])):
            secs = []
            for no in ns:
                sec = next((r['section'] for r in rows if r['no'] == no), '')
                if sec not in secs:
                    secs.append(sec)
            if len(secs) > 1:
                tag = '🟡 跨 %d 个小节，须确认是否同一指标' % len(secs)
            else:
                tag = '✅ 同一小节内复用（参数重复时正常）'
            L.append(f'| {",".join(map(str, ns))} | {len(ns)} | {" / ".join(x[:14] for x in secs)} | {tag} |')
        L.append('\n> 判据：**同一条指标的多处引用重复是正常的**（招标参数本身可能重复）。'
                 '只有「跨不相关小节还贴同一张图」才是配错图，须人工确认。')

    # ---- OCR ----
    texts = {}
    exe = None if args.no_ocr else ocr_bin()
    if exe:
        texts = run_ocr(exe, [os.path.join(args.shots_dir, r['file']) for r in rows])
        fail = sum(1 for v in texts.values() if '[LOAD_FAIL]' in v or '[OCR_FAIL]' in v)
        L.append(f'\n> OCR：Vision 引擎，{len(texts)} 张全部处理，失败 {fail} 张。')
    else:
        L.append('\n> ⚠️ 本机无 `swiftc`，已跳过 OCR（仅统计图数与风险字样）。')
    for r in rows:
        r['n'] = norm(texts.get(r['file'], '')).lower()

    # ---- 参数 × 证明材料 双向验证（--rfp）----
    # 方向性是本节的灵魂：招标要求→没证据 = 问题；招标没要求→有证据 = 附加，不算问题。
    if args.rfp and texts:
        params = extract_rfp_params(args.rfp)
        L.append('\n## 三、参数 × 证明材料 双向验证 [S1][S2][S3]\n')

        # ---- 3.-1 第一层：招标要不要「证明材料」----
        hint_mode, hint_hits = detect_proof_requirement(args.rfp, params)
        mode = args.proof if args.proof != 'auto' else hint_mode
        PROOF_LABEL = {
            'none': '**只要求应答，未要求提供证明材料**',
            'star': '要求 `*` 刚性条款提供证明材料',
            'all': '要求逐条提供证明材料',
        }
        L.append('### 3.-1 举证口径（先判这一层，判错后面全错）[S1]\n')
        L.append(f'- 自动扫描需求书：命中「证明材料/截图/复印件/演示」等措辞 **{len(hint_hits)} 处**'
                 f' → 建议口径 `{hint_mode}`；本次采用 `{mode}`')
        L.append(f'- 本项目口径：{PROOF_LABEL[mode]}\n')
        if mode == 'none':
            L.append('> **招标没要求举证时，缺图不是缺陷。**「`*` 条款不满足则废标」判的是**不满足**；'
                     '偏离表「未列出的视为无偏离」，我方已应答满足即不构成负偏离。'
                     '给了截图是加分展示，给了不完美的图也只是展示不佳，**不构成废标或扣分**。')
            L.append('> 「违反则不行」的情形只出现在：招标明确写了要证明材料（如人员章「需提供简历、证书、社保」），'
                     '那才轮到下面的缺证清单说话。\n')
        if hint_hits:
            L.append('| 需求书里提到举证的条款（原文） |')
            L.append('|---|')
            for t in hint_hits[:6]:
                L.append(f'| {t[:80]} |')
            L.append('')

        # ---- 3.-2 第二层（事实层）：我方每条到底有没有配图 ----
        units, stt = survey_clause_proof(args.docx, args.start, args.end)
        nC = starC = 0
        if units:
            nA, nB = len(stt['A']), len(stt['B'])
            nC, nD = len(stt['C']), len(stt['D'])
            starC = sum(1 for u in stt['C'] if u['star'])
            L.append('### 3.-2 我方举证状态（条款 → 应答 → 图 相邻绑定）[S2]\n')
            L.append(f'识别出 **{len(units)}** 个「条款 + 应答」单元，其中带 `*` '
                     f'**{sum(1 for u in units if u["star"])}** 条。\n')
            L.append('| 状态 | 条数 | 其中 `*` | 本项目后果 |')
            L.append('|---|---|---|---|')
            L.append(f'| ✅ 已举证（写了「证明材料如下」且下面有图） | {nA} | '
                     f'{sum(1 for u in stt["A"] if u["star"])} | 不影响（属加分展示） |')
            L.append(f'| ⚪ **仅应答**（无图、也没声明要交图） | **{nC}** | {starC} | '
                     + ('**不影响**——招标只要求应答；这类条目对应的写法是「只有应答，没有证明文件」，'
                        '不是「图里缺什么」 |' if mode == 'none' else
                        '招标要求举证 → 带 `*` 的这 %d 条要补；非 `*` 仍不影响 |' % starC))
            L.append(f'| 🟠 **自我加码**（写了「证明材料如下」但下面 0 图） | **{nB}** | '
                     f'{sum(1 for u in stt["B"] if u["star"])} | '
                     f'**任何口径都要处理**：自己声明交图却没交，等于给评委一个追问点 |')
            L.append(f'| ⚪ 多给图（没声明却配了图） | {nD} | 0 | 附加材料，不算问题 |')
            L.append('')
            if stt['B']:
                L.append('| # | 声明了却没图的条款 |')
                L.append('|---|---|')
                for k, u in enumerate(stt['B'], 1):
                    L.append(f'| {k} | {u["clause"][:70]} |')
                L.append('')
            if stt['C']:
                L.append('> 「仅应答」这批**不要写进缺证清单**——'
                         + ('本项目招标未要求举证，只应答即合规。'
                            if mode == 'none' else
                            '本项目要求举证，需按下面的后果列逐条补。'))
                if mode != 'none':
                    L.append('\n| # | 仅应答的 `*` 条款 |')
                    L.append('|---|---|')
                    for k, u in enumerate([x for x in stt['C'] if x['star']], 1):
                        L.append(f'| {k} | {u["clause"][:70]} |')
                L.append('')

        L.append(f'- 招标需求书：`{os.path.basename(args.rfp)}`，自动抽出参数 **{len(params)} 条**')
        L.append('- 检索方式：**全文档检索**，不做小节绑定——两份文件的小节命名体系不同'
                 '（需求书「（一）主机安全防护产品技术需求」vs 投标件「探针端-兼容性要求」），'
                 '强行对名会漏匹配、造成假缺证。\n')

        df, n_live = compute_df(rows, params)
        L.append(f'- OCR 可用图 **{n_live}/{len(rows)} 张**；'
                 f'探针去噪：出现率 >{int(COMMON_RATIO*100)}% 的词判为通用词，不作证据\n')

        # 每条参数 → 图内找证据
        claimed = set()                             # 被某条参数认领的图号（用于反向识别附加材料）
        rowsA, rowsG, rowsN, rowsU = [], [], [], []  # A=已举证 G=高置信缺证 N=待核 U=无法判定
        for p in params:
            st, hits, why, zero = match_param(p, rows, df, n_live)
            if st in ('hit', 'weak'):
                claimed.update(hits)
                rowsA.append((p, st, hits, why))
            elif st == 'unclear':
                rowsU.append((p, why))
            elif zero:
                rowsG.append((p, why))
            else:
                rowsN.append((p, why))

        tot = len(params) or 1
        n_hit = sum(1 for x in rowsA if x[1] == 'hit')
        n_wk = len(rowsA) - n_hit
        L.append('### 3.0.1 OCR 层结论分布（只说「图里读不读得出」，不是缺证结论）\n')
        L.append('| 状态 | 条数 | 占比 | 含义 |')
        L.append('|---|---|---|---|')
        L.append(f'| ✅ 图里命中（强） | {n_hit} | {n_hit*100//tot}% | 术语或数值在图里对上了 |')
        L.append(f'| 🟡 图里命中（弱） | {n_wk} | {n_wk*100//tot}% | 仅中文词对上，抽验 1–2 张即可 |')
        L.append(f'| 🟡 全文 OCR 未命中 | **{len(rowsG)}** | {len(rowsG)*100//tot}% '
                 f'| 仅表示没检出探针，不代表无图或无证明 |')
        L.append(f'| 🟠 全文有命中但未对位 | {len(rowsN)} | {len(rowsN)*100//tot}% '
                 f'| 可能是同义词/界面用词差异，人工看图确认 |')
        L.append(f'| ⚪ 探针全为通用词 | {len(rowsU)} | {len(rowsU)*100//tot}% '
                 f'| 参数太概括，OCR 无法区分 |')
        L.append(f'\n> 这一层是**检索结果**，不是判决。是否算缺证由 3.-1 的举证口径定：'
                 f'本项目 `{mode}`。')

        # 3.0.2 后果分档 —— 比"缺了几条"重要得多：用户只关心会不会废标、该改哪些
        _cq = lambda p: consequence(p, mode, args.star_veto, args.nonstar_veto)
        bad = [(p, w) for p, w in rowsG + rowsN if _cq(p)[1] == 'danger']
        mid = [(p, w) for p, w in rowsG + rowsN if _cq(p)[1] == 'warn']
        non = [(p, w) for p, w in rowsG + rowsN if _cq(p)[1] == 'ok']
        L.append('\n### 3.0.2 按后果分档（这才是要看的）\n')
        L.append('| 后果 | 条数 | 判据 |')
        L.append('|---|---|---|')
        if mode == 'none':
            L.append(f'| 🔴 可能废标 | **0** | 招标未要求技术参数举证，'
                     f'「`*` 条款不满足才废标」，我方应答无偏离 → 不构成废标 |')
            L.append(f'| ⚪ 不影响 | **{len(non)}** | '
                     f'OCR 未命中的 {len(rowsG)+len(rowsN)} 条：只有应答或图注不清，'
                     f'都属**展示优化**，不是必改项 |')
        else:
            L.append(f'| 🔴 可能废标（条款层） | **{starC}** | 带 `*` 的条款**只有应答、没有证明文件**。'
                     f'招标要求举证时，这是最硬的缺证形态 |')
            L.append(f'| 🔴 可能废标（参数层） | **{len(bad)}** | 带 `*` 的参数在图里读不出关键词'
                     f'（含已配图但对不上）。与条款层**可能有重叠，别相加** |')
            if mid:
                L.append(f'| 🟠 扣分风险 | {len(mid)} | 招标要求举证，但该条非 `*` 或已 `--no-star-veto` |')
            L.append(f'| ⚪ 不影响 | **{len(non)}** | 非 `*` 条款缺证据，且技术分不逐条打分 → **别白加班补图** |')
        L.append('\n> 口径来自 `--proof none|star|all|auto`；`--star-veto`（默认开）/ '
                 '`--no-star-veto` / `--nonstar-veto` 微调。**先读招标原文，再采信这一列。**')

        L.append(f'\n### 3.1 OCR 全文未命中清单 —— {len(rowsG)} 条'
                 + ('（仅检索提示；招标未要求举证，不代表缺证）' if mode == 'none'
                    else '（仅检索提示；须结合该条配图人工核对）') + '\n')
        if not rowsG:
            L.append('✅ 无高置信缺证项。')
        else:
            n_star = sum(1 for p, _ in rowsG if p.get('star'))
            L.append('| # | 后果 | 所属小节 | 参数（截断） | 强探针 | 数值探针 |')
            L.append('|---|---|---|---|---|---|')
            for p, why in rowsG:
                s = '、'.join(p['strong'][:3]) or '—'
                u = '、'.join(p['nums'][:3]) or '—'
                cq = consequence(p, mode, args.star_veto, args.nonstar_veto)[0]
                L.append(f"| {p['no']} | {cq} | {(p['sec'] or '—')[:18]} | {p['text'][:52]} "
                         f"| {s} | {u} |")
            L.append(f'\n> 这 {len(rowsG)} 条仅表示探针在 {n_live} 张 OCR 可用图里未识别到；'
                     '不等于该条没有配图，也不等于没有证明内容。应先核对条款相邻配图，再判断是否确有展示缺口。')
            if mode == 'none':
                L.append('**不影响结论**：招标只要应答。若图与应答内容一致，不需要补图、补图注或改应答。')
            else:
                L.append('只有在人工确认该条确实没有对应证明内容时，才按招标要求处理；'
                         '不得仅凭 OCR 未命中直接写成缺图或缺证。**不要改应答文字**，除非确认存在负偏离。')

        if rowsN:
            L.append(f'\n### 3.2 待核清单（探针在别图出现过，本条未对位）—— {len(rowsN)} 条\n')
            L.append('| # | 后果 | 所属小节 | 参数（截断） | 强探针 | 数值探针 |')
            L.append('|---|---|---|---|---|---|')
            for p, why in rowsN:
                s = '、'.join(p['strong'][:3]) or '—'
                u = '、'.join(p['nums'][:3]) or '—'
                cq = consequence(p, mode, args.star_veto, args.nonstar_veto)[0]
                L.append(f"| {p['no']} | {cq} | {(p['sec'] or '—')[:18]} | {p['text'][:52]} "
                         f"| {s} | {u} |")
            L.append('\n> 🟠 这 %d 条不是判决，是「看一眼」：词在别的图里能读到，只是没一张同时对上本条'
                     '（多是「口令 vs 密码」这类同义差异）。看图 30 秒即可定性。' % len(rowsN))

        L.append(f'\n### 3.3 已举证清单（招标要求 → 图内查到证据）—— {len(rowsA)} 条\n')
        weak = [x for x in rowsA if x[1] == 'weak']
        L.append(f'- ✅ 强命中（英文术语/数值对上）**{n_hit}** 条')
        L.append(f'- 🟡 弱命中（仅中文关键词对上，建议人工抽验）**{n_wk}** 条')
        if weak:
            L.append('\n| # | 所属小节 | 参数（截断） | 命中图号 |')
            L.append('|---|---|---|---|')
            for p, st, h, w in weak[:40]:
                L.append(f"| {p['no']} | {(p['sec'] or '—')[:18]} | {p['text'][:52]} "
                         f"| {','.join(map(str, h[:6]))} |")
            if len(weak) > 40:
                L.append(f'\n> 仅列前 40 条，余 {len(weak)-40} 条同类。')

        if rowsU:
            L.append(f'\n### 3.4 无法判定（探针全为通用词）—— {len(rowsU)} 条\n')
            L.append('| # | 所属小节 | 参数（截断） | 说明 |')
            L.append('|---|---|---|---|')
            for p, why in rowsU:
                L.append(f"| {p['no']} | {(p['sec'] or '—')[:18]} | {p['text'][:52]} | {why} |")
            L.append('\n> ⚪ 这类**不能算缺证**：参数写得太概括（如「支持策略管理」），'
                     '抽出来的词在任何界面截图里都有，OCR 无法区分。**只能人工看图**。')

        # 3.5 反向：有截图但招标没要求 → 附加材料
        extra = [r for r in rows if r['no'] not in claimed]
        L.append(f'\n### 3.5 附加证明材料（招标未要求，不计问题）—— {len(extra)} 张\n')
        if not extra:
            L.append('无：所有截图都能对回某条招标参数。')
        else:
            esec = Counter(r['section'] or '（标题前）' for r in extra)
            L.append('| 小节 | 未被参数认领的图 | 图数 |')
            L.append('|---|---|---|')
            for s, c in esec.most_common(20):
                ns = [r['no'] for r in extra if (r['section'] or '（标题前）') == s]
                L.append(f'| {s[:24]} | {",".join(map(str, ns[:8]))} | {c} |')
            L.append('\n> ⚪ **这些不算问题**——招标没提这条要求，我方多给截图属加分展示。'
                     '只需确认两件事：① 图内无客户名/内网 IP/水印；② 图内容与所答条款不自相矛盾。'
                     '反向不许：**不能因为「招标没要求」就说这些图多余**。')

    # ---- 关键词矩阵 ----
    if args.kw_file and texts:
        kw = json.load(open(args.kw_file, encoding='utf-8'))
        L.append('\n## 四、指标 × 截图关键词矩阵（人工关键词表）[S2]\n')
        L.append('| 小节 | 序 | 指标 | 该节图数 | 结论 | 命中图 |')
        L.append('|---|---|---|---|---|---|')
        ok = tot = 0
        miss = []
        for sec, items in kw.items():
            imgs = [r for r in rows if r['section'] == sec]
            for no, name, kws in items:
                tot += 1
                hits = [r['no'] for r in imgs
                        if any(norm(k).lower() in r['n'] for k in kws)]
                if not imgs:
                    tag, hit_s = '🔴 无图', '—'
                    miss.append((sec, no, name, '该小节 0 张图'))
                elif hits:
                    tag, hit_s = '✅ 命中', ','.join(map(str, hits[:6]))
                    ok += 1
                else:
                    tag, hit_s = '🟡 图不对题', '—'
                    miss.append((sec, no, name, '有图但无关键词'))
                L.append(f'| {sec[:18]} | {no} | {name[:28]} | {len(imgs)} | {tag} | {hit_s} |')
        L.append(f'\n**合计命中 {ok}/{tot}**')
        if miss:
            L.append('\n### 需人工复核\n')
            for sec, no, name, why in miss:
                L.append(f'- 🔴/🟡 `{sec}` 第 {no} 条「{name}」——{why}')

    # ---- 内网 IP ----
    # 环境标识类风险字样（demo/演示/内部资料…）统一放到下一节「水印与环境标识」，
    # 避免同一个词在两节里重复计数、也避免宽松 `in` 把 latest 当 demo（2026-10-29 修）。
    if texts:
        L.append('\n## 五、图内敏感信息（内网 IP / 客户环境痕迹）[S6]\n')
        L.append('| 项目 | 规模 | 明细 |')
        L.append('|---|---|---|')
        ips = Counter()
        for r in rows:
            for m in IP_RE.findall(texts.get(r['file'], '')):
                if PRIVATE_IP.match(m):
                    ips[m] += 1
        if ips:
            L.append(f'| 内网 IP | {sum(ips.values())} 次 / {len(ips)} 个地址 | '
                     f'Top: {", ".join(f"{k}×{v}" for k, v in ips.most_common(5))} |')
            n_ipimg = sum(1 for r in rows
                          if any(PRIVATE_IP.match(m) for m in IP_RE.findall(texts.get(r['file'], ''))))
            L.append(f'| 涉及图片 | {n_ipimg} 张 | — |')
        else:
            L.append('| 内网 IP | 0 | 未发现 |')
        L.append('\n> 判断分叉：**测试/演示环境网段**（10.x、192.168.x）属观感问题，'
                 '不影响应答有效性；若确认是**真实客户生产网段**，须先确认是否违反客户保密约定再决定打码。')

    # ---- 水印 / 环境标识（三种形态）----
    # 实战来源：2026-10-28 中央国债原厂技术材料出现「姓名+工号」平铺水印；
    # 2026-10-29 同项目又出现租户名 demo 跨 103/294 张图共现（用户明确要求补这条逻辑）。
    if texts:
        L.append('\n## 六、水印 / 环境标识 [S7]\n')
        tiled, byword, cross, noisy = scan_watermark(texts, rows)
        n_txt = sum(1 for r in rows if texts.get(r['file']))

        L.append('### 6.1 平铺水印（姓名+工号 / 内部资料，同图内重复 ≥2 次）[S7]\n')
        if tiled:
            L.append('| 图号 | 水印串 | 次数 | 形态 |')
            L.append('|---|---|---|---|')
            for no, t, c, kind in tiled:
                L.append(f'| {no} | `{t}` | {c} | {kind} |')
            # OCR 对斜置水印的字形识别不稳，同一个人会读出多个变体（思奇/董思奇/重思奇…）。
            # 按「数字工号」归并，否则报告里会出现 5 个"不同的人"，反而不专业。
            byid = defaultdict(set)
            for _n, t, _c, k in tiled:
                if k == '姓名+工号':
                    g = re.search(r'(\d{3,8})$', t)
                    if g:
                        byid[g.group(1)[-4:]].add(t)   # 取工号后 4 位归并，抗 OCR 多读一位
            who = []
            for eid, names in byid.items():
                who.append('`%s`%s' % (max(names, key=len),
                                       f'（OCR 变体 {len(names)} 种）' if len(names) > 1 else ''))
            L.append(f'\n🔴 共 **{len(tiled)} 张**带平铺水印，涉及 ' +
                     ('、'.join(who) if who else '文字水印') +
                     '。这类图**不能直接对外交**——评标会看到导出人姓名工号，'
                     '既显得素材是从别人那儿拿的，也可能牵出内部流转痕迹。'
                     '处理：换无痕图；确需复用则只去水印层（遮罩/裁切），**不动图内界面内容**。')
        else:
            L.append('✅ 未发现平铺水印（无「姓名+工号」或「内部资料」型高频重复串）。')
        if noisy:
            L.append(f'\n> 另有 {noisy} 处「表格重复值」（正常/启用/日期/查看详情 这类），'
                     '属界面固有内容，**已过滤不列明细**。第一版把它们全当水印报，是噪声源。')

        L.append('\n### 6.2 环境 / 来源标识（demo、演示、内部资料、样张…）\n')
        if byword:
            L.append('| 标识 | 命中图数 | 图号 |')
            L.append('|---|---|---|')
            for key, nos in sorted(byword.items(), key=lambda x: -len(x[1])):
                label = next((d for k, _p, d in WM_WORDS if k == key), key)
                L.append(f'| {label} | {len(nos)} | {",".join(map(str, nos[:10]))}'
                         f'{"…" if len(nos) > 10 else ""} |')
            tot_wm = len({n for nos in byword.values() for n in nos})
            L.append(f'\n🟡 共 **{tot_wm}/{n_txt} 张**带环境标识。'
                     '**判定要点是「一致性」不是「有没有」**：')
            L.append('- 全部截图同一环境 → 只加一句说明即可（如「截图为保护客户数据取自演示环境，功能与生产版本一致」）；')
            L.append('- **两种环境混用**（一部分带 demo、一部分不带）→ 观感最差，评委会认为素材是东拼西凑的，建议统一。')
        else:
            L.append('✅ 未检出 demo / 演示 / 内部资料 / 样张等标识。')

        L.append('\n### 6.3 跨图共现（≥25% 的图出现同一短串）\n')
        if cross:
            L.append('| 短串 | 覆盖图数 | 覆盖率 |')
            L.append('|---|---|---|')
            for s, c, tot in cross[:12]:
                L.append(f'| `{s}` | {c}/{tot} | {c*100//tot}% |')
            L.append('\n> 这类串不像水印，更像**截图工具的固定 UI、租户名、域名后缀**。'
                     '本身不算缺陷，但若它是客户名/内网域名，按「图内出现第三方信息」处理。')
        else:
            L.append('✅ 未发现跨图高频共现串。')

    L.append('\n## 七、判定口径（照这个写结论）[S3]\n')
    L.append('**唯一基准是招标要求本身，不是我方给了什么。**四个方向分开判：\n')
    L.append('- ✅ **招标要求 + 图里查得到** → 通过。OCR 只证明「字在图上」，强命中可直接采信，'
             '弱命中抽验 1–2 张即可。')
    L.append('- 🔴 **招标要求 + 图里查不到** → **真问题，必须进审核报告**。'
             '处理顺序：先看图（可能只是没截到该字段）→ 再补图 → 最后才改应答文字。')
    L.append('- ⚪ **招标没要求 + 我方给了截图** → 附加材料，**标出来但不算问题**。'
             '反向禁止：不能因为「招标没提」就说这些图多余或建议删除。')
    L.append('- ⚪ **参数太概括、探针全为通用词** → **也算不上缺证**，只能人工看图。'
             '把它当缺证会虚增问题数，让整份报告失去可信度。')
    L.append('\n其余三条老口径不变：')
    L.append('- 🔴 **该小节 0 张图** → 无截图举证，只有文字答「满足」，评标追问时没有落地证据。')
    L.append('- 同图跨小节复用 → 先问「这两条指标本身是不是同一件事」，是则正常，不是则配错图。')
    L.append('- 平铺水印 / 环境标识 → 交付前处理；去水印只改图片像素，不动文档正文。')
    _emit(L, args.out)


def _emit(L, out):
    md = '\n'.join(L)
    if out:
        open(out, 'w', encoding='utf-8').write(md)
        print('已写入:', out)
    else:
        print(md)


if __name__ == '__main__':
    main()
