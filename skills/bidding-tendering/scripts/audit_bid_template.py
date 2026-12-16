#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""
audit_bid_template.py —— 投标文件 / 投标模板「单文件通用体检」

适用场景（新场景，2026-09-10 从《标书模版-2024》实战固化）：
  ✅ 用户只给一份投标文件（或投标模板），**没有招标文件** → 不做★条款响应和评分对照，
     只做「模板级通用问题」体检。
  ❌ 有招标文件 → 走 BidGuard 工作台 / /api/check（变出现有主线），不用本脚本。

核心方法论（本脚本的设计原点）：
  **模板类文件的病灶不在「占位符没填」，而在「真值写死」。**
  占位符是模板的天性；真正的废标风险是上一家的真实客户名、他厂整章材料、
  真实自然人简历被固进了文档里。所以本脚本的扫描重心 = 挖已写死的「真值」。

检查项（本脚本实际执行）：
  A1 他厂厂商名 / A2 其他客户名（A3 无关产品线由 S2 引擎 engine/upload-server.js 的 PRODUCT_CATEGORIES 覆盖）
  B  占位符体系统计（多套并存 / 指代错位）
  C  Word 批注残留（导出 PDF 会暴露模板来源）
  D  真实个人信息（姓名/生日/手机/身份证/他域邮箱）
  E  时效与过时表述（年份、已关停平台、陈旧 OS）
  F  承诺口径（同一事项多版本打架 / 承诺降调副词）
  H  文字硬伤五探针（衍字 / 同音误用 / 双标点 / 符号配平 / 语法搭配）
  I  文件体量与格式（体积、图数、目录页码、体检网关）
  （G 产品线维度统计由 S2 引擎 SERVER_PRODUCTS / detectProducts 输出，不在本脚本重复实现）
  J  深度一致性七项（2026-09-10 新增，与审核引擎两端 deepConsistencyScan 同源）：
     J1 他单位建制口吻残留 / J2 采购方式术语错误（需 --rfp）/ J3 采购人口吻照抄 /
     J4 关键参数数值漂移 / J5 整段重复 / J6 内部罚则制度注水 / J7 表单字段值域异常

用法：
  python3 audit_bid_template.py <file.docx> [--out report.md] [--client 本项目客户名]
                                [--rfp 招标文件.docx] [--lines /tmp/xx.txt] [--no-engine-list]
词表优先读取 skill 内 rules/*.json 真源（vendors/clients），取不到才回落到本机审核工作台（可选，经环境变量
BID_AUDIT_WORKSPACE_HTML 指定路径）或内置精简表，
保证换机不崩；任何回落都会打印警告并把词表口径写进报告。
"""
import sys, os, re, zipfile, argparse, collections
from lxml import etree

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
WORKSPACE_HTML = os.environ.get("BID_AUDIT_WORKSPACE_HTML", "")  # 可选：本机工作台 HTML（不在仓库内）

# ---------- 判例锚定表（experience_index 靠这里把「文档里的判据」认成「脚本里的规则」） ----------
# 只写代码号 → 判例 ID 的映射，代码本体在下方各处；新增检查项时必须同步登记，
# 否则判例库里这条经验永远是「只能人工」，执行时不会有人跑它。
RULES = {
    "A1": "他厂厂商名（业绩/合同/授权语境豁免）· C-20261103-06",
    "A2": "其他客户名（业绩/简历语境豁免）· C-20260910 系列",
    "C1": "批注残留 / 已过期 / 锚点游离 / 漏项三态",
    "D1": "真实个人信息（姓名/生日/手机/身份证/他域邮箱）",
    "E1": "过时表述（年份/已关停平台/陈旧 OS）",
    "F1": "承诺口径打架 / 承诺降调副词",
    "H1": "文字硬伤五探针",
    "J1": "他单位建制口吻残留",
    "J4": "关键参数数值漂移",
    "J5": "整段重复（内容重复率）",
    "K1": "空章节三查（字数+图数+表内单元格三项皆空才算空）· C-20261103-07",
    "L1": "表格空壳（只有表头、数据行全空）· C-20261010-02",
    "L2": "关键列整列为空（含合并单元格）/ C-20261010-02",
}

# ---------- J 组常量（2026-09-10 新增；与审核引擎两端 deepConsistencyScan 同源，改一处须同步三处） ----------
INST_WORDS = {              # ① 他单位建制口吻：出现即说明整套复制了别的单位模板
    '科研院所': ['所领导', '所领导小组', '所长办公', '课题组', '科研处'],
    '院校': ['校长', '教务处', '班主任', '教研组', '学生处'],
    '医院': ['院长办公', '科室主任', '病患', '门诊', '护士长'],
    '部队/公安': ['支队', '大队', '中队', '首长', '官兵'],
    '政府机关': ['局长办公', '厅长', '市政府', '省政府', '本级财政'],
}
MODE_TERM_PAIRS = [         # ② 采购方式术语：竞争性谈判/磋商项目里误用"招标"体系用词
    ('招标文件', '谈判文件'), ('招标人', '采购人'), ('投标人', '供应商'),
    ('评标委员会', '谈判小组'), ('中标通知书', '成交通知书'), ('投标文件', '响应文件'),
    ('开标', '开启响应文件'), ('废标', '响应无效'),
]
PARAM_ANCHORS = [           # ④ 关键参数数值漂移（第三项=排除语境，防同名不同事项误报）
    ('授权点数', r'(\d[\d,]{3,})\s*点(?!击|位|评)', None),
    ('维保/质保年限', r'(\d)\s*年[^。；]{0,4}(?:维保|保修|质保|服务期)', None),
    ('原厂专家人天', r'(\d+)\s*人天', r'培训|课程|课时|课件'),
    ('驻场人数', r'驻场[^。；]{0,10}?(\d+)\s*人(?!天)', None),
    ('故障到场时限', r'(\d+)\s*小时内?[^。；]{0,6}(?:到场|到达|抵达)', None),
    ('备件更换时限', r'(\d+)\s*小时内?[^。；]{0,10}(?:更换|替换)', None),
    ('服务时间窗', r'(\d\s*[×xX*]\s*\d{1,2})', None),
    ('Agent 内存占用', r'内存[^。；]{0,12}?(\d+)\s*[MG]B?', None),
    ('CPU 占用', r'CPU[^。；]{0,10}?(\d+)\s*[%％]', None),
]
HR_CORE = ['罚款', '扣款', '全勤', '早退', '矿工', '记过', '记大过', '解雇', '员工转正', '员工手册', '警告（']
YEAR_FIELDS = ['参加工作时间', '出生年月', '入职时间', '毕业时间', '取得时间', '发证时间']

# ---------- 内置回落词表（引擎词表取不到时用，宁少勿多，避免误报） ----------
VENDORS_FALLBACK = ['奇安信','深信服','天融信','启明星辰','绿盟科技','山石网科','安恒信息','亚信安全',
    '三六零','360安全','华为安全','新华三','H3C','迪普科技','安博通','盛邦安全','长亭科技','默安科技',
    '知其安','亿格云','中孚信息','北信源','卫士通','格尔软件','信安世纪','江南天安','竹云','芯盾时代',
    '明朝万达','派拉软件','中电福富','赛门铁克','迈克菲','趋势科技','卡巴斯基',
    'FireEye','PaloAlto','CrowdStrike']
CLIENTS_FALLBACK = ['中信银行','浦发银行','人保财险','华夏银行','光大证券','建信人寿','中华联合','平安科技',
    '农信银','黄河财险','出口信保','招银云创','兴业数金','工银科技','建信金科','新华人寿']

PLACEHOLDER_PAT = r'【[^】]{0,40}】|《[^》]*(?:修改|待定|待补充|客户名称)[^》]*》|XXX(?:（客户名称）)?|XX-XXXX|待补充|待完善'
PRIVACY_PAT = r'1[3-9]\d{9}|\b\d{17}[\dXx]\b|[\w.\-]+@[\w.\-]+\.(?:com|cn|net|com\.cn)'
SOFTWORD_PAT = r'不定期|视情况|尽量|原则上|一般情况下|另行商定'
STALE_PAT = r'乌云漏洞|漏洞盒子|360的补天|补天漏洞平台|WindowsVista|Windows\s*Vista|Windows\s*7\b|WindowsXP|截至20[0-2]\d年末'
UPGRADE_COMMIT_PAT = r'[^。；\n]{0,25}(?:向用户提供免费产品升级服务|产品版本升级)[^。；\n]{0,25}'

TYPO_WHITE = set('时时 一一 渐渐 常常 往往 刚刚 仅仅 逐步 层层 点点 种种 件件 次次 纷纷 轻轻 紧紧 牢牢 '
                 '默默 明明 白白 整整 处处 面面 年年 月月 天天 恰恰 断断 续续'.split())


# ---------- 词表唯一真源（rules/*.json） ----------
# 历史问题：竞品/客户词表曾分散在 HTML、upload-server.js 与脚本内置表三处，
# 且脚本靠正则去 2.2MB HTML 里捞，捞不到就静默退回内置表（比真源少很多），
# 审核结果会悄悄变松。现在本脚本直接读 skill 内 rules/*.json；
# 引擎 engine/upload-server.js 的内联表由 S0 自检 server_selfcheck.py 校验与真源一致。
# 任何回落都会打印警告并把词表口径写进报告，不再静默降级。
RULES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'rules')
RULES_VENDORS = os.path.join(RULES_DIR, 'vendors.json')
_LIST_NOTE = ''
_LIST_FROM = ''

def _load_rules_data(fname):
    """读 rules/<fname>；不存在或损坏返回 None。"""
    try:
        p = os.path.join(RULES_DIR, fname)
        if os.path.exists(p):
            import json as _json
            with open(p, encoding='utf-8') as fh:
                data = _json.load(fh)
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return None

def _load_rules_vendors():
    """读 rules/vendors.json；不存在或损坏返回 None。"""
    d = _load_rules_data('vendors.json')
    vs = (d or {}).get('vendors') or []
    return list(dict.fromkeys(vs)) if vs else None

def _load_rules_clients():
    """读 rules/clients.json，合并 industry(kws+full) + aliases_ext + sales 为扫描词表。"""
    d = _load_rules_data('clients.json')
    if not d:
        return None
    kws = []
    for item in d.get('industry') or []:
        if isinstance(item, dict):
            kws += [x for x in (item.get('kws') or []) if x]
            if item.get('full'):
                kws.append(item['full'])
        elif item:
            kws.append(str(item))
    aliases = d.get('aliases_ext') or {}
    if isinstance(aliases, dict):
        for arr in aliases.values():
            if isinstance(arr, list):
                kws += [x for x in arr if x]
    elif isinstance(aliases, list):
        kws += [x for x in aliases if x]
    kws += [x for x in (d.get('sales') or []) if x]
    kws = list(dict.fromkeys(kws))
    return kws or None

def _load_clients_from_html():
    """从工作台 HTML 抽客户词表（BG_CLIENTS 的 kws）；失败回落内置表。"""
    if not os.path.exists(WORKSPACE_HTML):
        return CLIENTS_FALLBACK, '内置'
    try:
        h = open(WORKSPACE_HTML, encoding='utf-8').read()
        m2 = re.search(r"const BG_CLIENTS = \[([\s\S]*?)\n\];", h)
        clients = []
        if m2:
            for kw in re.findall(r"kws:\[([^\]]+)\]", m2.group(1)):
                ls = [x.strip().strip("'") for x in kw.split(',')]
                clients += [x for x in ls if x]
        return (clients or CLIENTS_FALLBACK), ('HTML' if clients else '内置')
    except Exception:
        return CLIENTS_FALLBACK, '内置'


def list_source_note():
    """本次审核实际用的词表来源与条数（供报告/排查显示，避免"用了哪份"说不清）。"""
    return _LIST_NOTE or load_engine_lists()[2] or ''

def load_engine_lists():
    """载入词表。返回 (vendors, clients_kw, note)。顺序：rules/*.json → 工作台 HTML → 内置表(告警)。"""
    global _LIST_NOTE, _LIST_FROM
    rv = _load_rules_vendors()
    rc = _load_rules_clients()
    if rv and rc:
        _LIST_FROM = 'rules/*.json 真源'
        _LIST_NOTE = f'词表真源 rules/vendors.json（{len(rv)} 家）｜rules/clients.json（客户词 {len(rc)} 条）'
        return rv, rc, _LIST_NOTE

    # 真源不全 → 尝试工作台 HTML；再不行用内置表，并明确指出缺哪份
    vend_src = 'rules/vendors.json' if rv else None
    cli_src = 'rules/clients.json' if rc else None
    if not vend_src:
        print('⚠️ 词表降级：未读到 rules/vendors.json，尝试工作台 HTML / 内置表', file=sys.stderr)
    if not cli_src:
        print('⚠️ 词表降级：未读到 rules/clients.json，尝试工作台 HTML / 内置表', file=sys.stderr)
    if os.path.exists(WORKSPACE_HTML):
        try:
            h = open(WORKSPACE_HTML, encoding='utf-8').read()
            if not rv:
                m = re.search(r"const BG_VENDORS = \[([\s\S]*?)\n\];", h)
                vs = re.findall(r"'([^']+)'", m.group(1)) if m else []
                rv = list(dict.fromkeys(vs)) if vs else None
            if not rc:
                cv, _ = _load_clients_from_html()
                rc = cv if cv and cv != CLIENTS_FALLBACK else None
        except Exception:
            pass
    if not rv:
        rv = VENDORS_FALLBACK
        vend_src = f'⚠️ 内置回落表（{len(rv)} 家）'
    if not rc:
        rc = CLIENTS_FALLBACK
        cli_src = f'⚠️ 内置回落表（{len(rc)} 条）'
    _LIST_FROM = f'{vend_src} + {cli_src}'
    _LIST_NOTE = f'{_LIST_FROM}｜竞品 {len(rv)} 家｜客户词 {len(rc)} 条'
    return rv, rc, _LIST_NOTE

def extract_text(path):
    """zipfile+lxml 直读，返回(lines, ni_pages_hint)。表格行会被渲染两遍（计数须回 XML 层复核，见 SKILL Step 3.7①）"""
    z = zipfile.ZipFile(path)
    root = etree.fromstring(z.read('word/document.xml'))
    out = []
    for blk in root.find(W + 'body'):
        tag = blk.tag.split('}')[1]
        if tag == 'p':
            t = ''.join(x.text or '' for x in blk.iter(W + 't')).strip()
            if t:
                out.append(t)
        elif tag == 'tbl':
            for row in blk.iter('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}tr'):
                cells = [' '.join(x.text or '' for x in c.iter(W + 't')).strip()
                         for c in row.iter(W + 'tc')]
                line = '[表] ' + ' | '.join(cells)
                if line.strip() != '[表] ':
                    out.append(line)
    return out


TBL_EXEMPT_HDR = re.compile(
    r'合同|业绩|案例|项目名称|甲方|乙方|客户名称|采购人|用户单位|授权|代理|集成商')


def exempt_table_cells(path):
    """返回「表头属业绩/合同/授权类列」里的单元格文本（去空白）。

    为什么需要它（2026-11-04）：文本层把表格渲染成 `[表] a | b | c`，**丢了表头归属**，
    所以「合同名称列里写着竞品名」这种正当业务会被 A1 报成 P0（一次审核 8 条奇安信全是这类）。
    只有回到表格结构才知道这一格属于哪一列。
    """
    z = zipfile.ZipFile(path)
    root = etree.fromstring(z.read('word/document.xml'))
    cells = set()
    for tbl in root.iter(W + 'tbl'):
        rows = list(tbl.iter(W + 'tr'))
        if len(rows) < 2:
            continue
        hdr = [' '.join(x.text or '' for x in c.iter(W + 't')).strip() for c in rows[0].iter(W + 'tc')]
        idx = [i for i, h in enumerate(hdr) if TBL_EXEMPT_HDR.search(h)]
        if not idx:
            continue
        for row in rows[1:]:
            rcs = [' '.join(x.text or '' for x in c.iter(W + 't')).strip() for c in row.iter(W + 'tc')]
            for i in idx:
                if i < len(rcs) and rcs[i]:
                    cells.add(re.sub(r'\s+', '', rcs[i]))
    return cells


def doc_stats(path):
    z = zipfile.ZipFile(path)
    xml = z.read('word/document.xml').decode('utf-8')
    st = {'_paras': len(re.findall(r'<w:p[ >]', xml)), 'tables': xml.count('<w:tbl>'), 'drawings': xml.count('<w:drawing>'),
          'sectPr': xml.count('<w:sectPr'), 'ins': xml.count('<w:ins '), 'del': xml.count('<w:del ')}
    medias = set(n.split('/')[-1] for n in z.namelist() if n.startswith('word/media/'))
    rels = z.read('word/_rels/document.xml.rels').decode('utf-8')
    refs = set(re.findall(r'Target="media/([^"]+)"', rels))
    st['media'] = len(medias); st['img_ref'] = len(refs)
    st['img_missing'] = sorted(r for r in refs if r not in medias)
    # 批注
    try:
        c = etree.fromstring(z.read('word/comments.xml'))
        cs = c.findall(W + 'comment')
        st['comments'] = len(cs)
        st['comment_sample'] = [''.join(x.text or '' for x in cc.iter(W + 't'))[:30] for cc in cs[:5]]
    except KeyError:
        st['comments'] = 0; st['comment_sample'] = []
    try:
        core = z.read('docProps/core.xml').decode('utf-8')
        st['created'] = re.search(r'<dcterms:created[^>]*>([^<]+)', core).group(1)
    except Exception:
        st['created'] = '?'
    st['size_mb'] = round(os.path.getsize(path) / 1024 / 1024, 1)
    return st


def longest_only(hits):
    """子串去重，只保留最长命中（'绿盟科技' 命中后不再报 '绿盟'）"""
    out = []
    for w in sorted(hits, key=len, reverse=True):
        if any(w in o for o in out):
            continue
        out.append(w)
    return out


def comment_closure(path):
    """批注 × 缺失 三态闭环（2026-10-20 新增，用户口径见 references/bid-review.md Step 3.15）。

    把「批注残留」从一律报问题，升级为三种状态：
      pending 待补：批注对应的章节**确实还是空的** → 这是用户自己留的待办提醒，**不算问题**
      stale   过期：批注对应的章节**已经有内容了** → 批注没删，属残留，会暴露内部流程 → 必须清
      leaks   漏项：章节是空的、**且没有任何批注覆盖** → 这才是真遗漏 → 报问题
    「覆盖」按子树算：批注打在父节上（如「产品资质」），其下所有空子节都算已知待补。

    返回 dict；取不到 python-docx 时返回 None（调用方回落到旧的「只报批注条数」行为）。
    """
    try:
        from docx import Document
        from docx.oxml.ns import qn
    except ImportError:
        return None

    # 1) 批注 id → 文本
    z = zipfile.ZipFile(path)
    comments = {}
    try:
        cx = z.read('word/comments.xml').decode('utf-8')
        for m in re.finditer(r'<w:comment [^>]*w:id="(\d+)"[^>]*>(.*?)</w:comment>', cx, re.S):
            comments[m.group(1)] = ''.join(re.findall(r'<w:t[^>]*>([^<]*)</w:t>', m.group(2))).strip()
    except KeyError:
        pass        # 没有批注也要往下走：否则「空章节无批注」这条漏项永远不会被报

    d = Document(path)
    body = d.element.body
    paras = {p._element: p for p in d.paragraphs}
    plist = list(d.paragraphs)          # 段落顺序表（供 anchor_unfilled 看锚点后文）

    def anchor_unfilled(para_idx):
        """锚点落在「空白待填栏」上？（2026-10-26 嘉实项目补）

        场景：批注打在「投标人名称：」「投标人授权代表签字：」这类**标签型待填栏**上，
        所属章节整体有内容（≥201 字），旧判据会判 stale「已过期须删」——
        但锚点那格本来就是空的，批注是**有效待办**，删了就把待办抹掉了。
        判据：锚点段落以「：/」结尾、长度 ≤25 字（排除正文长段），且其后到下一个标题前没有内容。
        """
        if para_idx < 0 or para_idx >= len(plist):
            return False
        t = plist[para_idx].text.strip()
        if not t or len(t) > 25:
            return False
        is_label = bool(re.search(r'[：:]\s*$', t))
        # 空日期模板「日期：  年 月 日」也是待填栏，但它不以冒号结尾
        is_blank_date = bool(re.search(r'年\s*月\s*日', t)) and not re.search(r'\d{4}', t)
        if not (is_label or is_blank_date):
            return False
        for k in range(para_idx + 1, min(para_idx + 6, len(plist))):
            nxt = plist[k]
            if nxt.style.name.startswith('Heading'):
                break
            nt = nxt.text.strip()
            if not nt:
                continue
            if re.match(r'^(注解|说明|注)[：:]', nt):
                break           # 表格/表单的说明文字，不算"已填"
            # 同区块里的其他标签（「投标人盖章：」）与空日期模板（「日期：  年 月 日」）都不算"已填"
            if len(nt) <= 25 and re.search(r'[：:]\s*$', nt):
                continue
            if re.search(r'年\s*月\s*日', nt) and not re.search(r'\d{4}', nt):
                continue
            return False        # 后面确有实际内容 → 不是待填栏
        return True

    # 2) 按文档顺序建节：标题 + 自身内容量 + 子节数；同时记录批注锚点
    nodes, stack, anchors = [], [], []
    pi = -1
    for ch in body.iterchildren():
        if ch.tag == qn('w:p'):
            pi += 1
            o = paras.get(ch)
            if o is None:
                continue
            t = o.text.strip()
            st = o.style.name if o.style is not None else ''
            ids = [r.get(qn('w:id')) for r in ch.findall('.//' + qn('w:commentReference'))]
            if ids:
                anchors.extend((int(i), pi) for i in ids if i is not None)
            if st.startswith('Heading') and t:
                try:
                    lv = int(st.split()[-1])
                except ValueError:
                    continue
                while stack and stack[-1]['level'] >= lv:
                    stack.pop()
                node = {'pi': pi, 'level': lv, 'title': t, 'p': 0, 'img': 0, 'tbl': 0, 'children': 0}
                nodes.append(node)
                if stack:
                    stack[-1]['children'] += 1
                stack.append(node)
                continue
            if stack:
                n_img = len(ch.findall('.//' + qn('w:drawing')))
                if n_img:
                    stack[-1]['img'] += n_img
                elif t:
                    stack[-1]['p'] += 1
        elif ch.tag == qn('w:tbl') and stack:
            stack[-1]['tbl'] += 1

    def is_empty(n):
        return n['p'] == 0 and n['img'] == 0 and n['tbl'] == 0

    def subtree(nodes, i):
        """节点 i 的子树节点下标（按层级区间）"""
        out, lv = [], nodes[i]['level']
        for j in range(i + 1, len(nodes)):
            if nodes[j]['level'] <= lv:
                break
            out.append(j)
        return out

    def node_of(para_idx):
        """批注所在段落 → 所属最近的哪一个标题节"""
        best = None
        for i, n in enumerate(nodes):
            if n['pi'] <= para_idx:
                best = i
            else:
                break
        return best

    pending, stale, orphan, covered = [], [], [], set()
    for cid, para_idx in anchors:
        i = node_of(para_idx)
        if i is None:
            orphan.append(cid)
            continue
        covered.add(i)
        covered.update(subtree(nodes, i))
        n = nodes[i]
        # 该节自身空、或子树里有空叶子节 → 批注仍有效（待补）；否则说明内容已补、批注过期
        # 2026-10-26 补：锚点落在空白待填栏（「投标人名称：」这类）时，即使章节有内容也判待补
        empty_in_subtree = is_empty(n) or any(is_empty(nodes[j]) for j in subtree(nodes, i))
        unfilled_anchor = anchor_unfilled(para_idx)
        item = (cid, comments.get(str(cid), ''), n['title'], n['level'])
        (pending if (empty_in_subtree or unfilled_anchor) else stale).append(item)

    leaks = [(nodes[i]['level'], nodes[i]['title'])
             for i in range(len(nodes))
             if nodes[i]['children'] == 0 and is_empty(nodes[i]) and i not in covered]

    return {'pending': pending, 'stale': stale, 'orphan': orphan,
            'leaks': leaks, 'total': len(comments)}



def empty_section_scan(path):
    """空章节三查：标题子树内「字数 / 图数 / 表内非空单元格数」三项全为 0 才算空节。

    判例 C-20261103-07（用户否定"缺章节"误报）：
      · 不能只看标题名，也不能只看字数——含表章节必须看到**单元格实际内容**；
      · 不能因为"标题下没字"就判缺——内容可能整段挂在别的标题下
        （实测 4.7 万字实施保障方案藏在「投标人认为有必要提供的其他内容」标题下）。
    所以这里只判"三项皆空"，并且输出"本文件最大叶子节"，供人工判断内容是否错位挂载。
    """
    z = zipfile.ZipFile(path)
    root = etree.fromstring(z.read('word/document.xml'))
    body = root.find(W + 'body')
    if body is None:
        return [], []

    # styleId → 样式显示名（技术册 Heading 的 pStyle val 是 "21" 这类自定义 ID，
    # 不查 styles.xml 就一个标题都认不出来——2026-11-04 实测踩过）
    style_name = {}
    try:
        sroot = etree.fromstring(z.read('word/styles.xml'))
        for st in sroot.iter(W + 'style'):
            sid = st.get(W + 'styleId')
            nm = st.find(W + 'name')
            if sid and nm is not None:
                style_name[sid] = (nm.get(W + 'val') or '')
    except Exception:
        pass

    def heading_level(val):
        nm = (style_name.get(val) or val or '').strip()
        m = re.match(r'(?i)heading\s*(\d)', nm)
        if m:
            return int(m.group(1))
        m = re.match(r'标题\s*(\d)', nm)
        return int(m.group(1)) if m else 0

    seq = []          # (kind, level, text, has_img, nonempty_cells)
    for blk in body:
        tag = blk.tag.split('}')[1]
        if tag == 'p':
            t = ''.join(x.text or '' for x in blk.iter(W + 't')).strip()
            lvl = 0
            ppr = blk.find(W + 'pPr')
            if ppr is not None:
                ps = ppr.find(W + 'pStyle')
                if ps is not None:
                    lvl = heading_level(ps.get(W + 'val'))
            img = (blk.find('.//' + W + 'drawing') is not None
                   or blk.find('.//' + W + 'pict') is not None)
            seq.append(('p', lvl, t, img, 0))
        elif tag == 'tbl':
            cells = [''.join(x.text or '' for x in c.iter(W + 't')).strip()
                     for row in blk.iter(W + 'tr') for c in row.iter(W + 'tc')]
            img = blk.find('.//' + W + 'drawing') is not None
            seq.append(('t', 0, '', img, sum(1 for c in cells if c)))

    empty, leaf = [], []
    for i, (k, lvl, t, img, cl) in enumerate(seq):
        if k != 'p' or lvl == 0 or not t:
            continue
        chars = imgs = cells = 0
        for j in range(i + 1, len(seq)):
            k2, lvl2, t2, img2, cl2 = seq[j]
            if k2 == 'p' and lvl2 and lvl2 <= lvl:
                break
            if k2 == 'p':
                chars += len(t2)
                imgs += 1 if img2 else 0
            else:
                cells += cl2
                imgs += 1 if img2 else 0
        if chars == 0 and imgs == 0 and cells == 0:
            empty.append((lvl, t[:44]))
        leaf.append((chars + cells * 6, lvl, t[:44]))   # 单元格按 6 字估权
    leaf.sort(reverse=True)
    return empty, leaf[:3]



def table_fill_scan(path):
    """关键列非空计数（判例 C-20261010-02）。

    背景：投标文件里常见「表头齐全、数据行全空」的表格——字数不为 0、行数不为 0，
    但实质是空壳（业绩汇总表 11 行只剩表头就是这么漏掉的）。
    做法：逐表算「有效数据行」与「整列为空的关键列」：
      · 有效数据行 = 该行非空单元格 ≥ 2（只有序号填了不算有内容）
      · 关键列 = 除「序号 / 备注」外的各列
      · 某关键列在全部数据行里非空数为 0 → 整列为空，作为「实质为空」的证据
    """
    z = zipfile.ZipFile(path)
    root = etree.fromstring(z.read('word/document.xml'))
    body = root.find(W + 'body')
    if body is None:
        return []

    empty_tables, hollow_cols = [], []
    ti = 0
    for blk in body:
        if blk.tag.split('}')[1] != 'tbl':
            continue
        rows = []
        for tr in blk.iter(W + 'tr'):
            cells = []
            for c in tr.iter(W + 'tc'):
                t = ''.join(x.text or '' for x in c.iter(W + 't')).strip()
                # 单元格里是图片（身份证/证书扫描件）也算"有内容"，
                # 否则「身份证表」会被判成空壳——2026-11-04 实测踩过
                if not t and (c.find('.//' + W + 'drawing') is not None
                              or c.find('.//' + W + 'pict') is not None):
                    t = '[图]'
                cells.append(t)
            rows.append(cells)
        ti += 1
        if len(rows) < 2:
            continue
        header, data = rows[0], rows[1:]
        valid = [r for r in data if sum(1 for c in r if c) >= 2]
        if not valid:
            empty_tables.append((ti, len(rows), ' | '.join(header)[:40]))
            continue
        for ci, hname in enumerate(header):
            if not hname or hname in ('序号', '备注'):
                continue
            col = [r[ci] for r in data if ci < len(r)]
            if col and not any(c for c in col):
                hollow_cols.append((ti, hname))
    return empty_tables, hollow_cols


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('docx')
    ap.add_argument('--out', help='输出 Markdown 报告路径')
    ap.add_argument('--client', default='', help='本项目客户名（含别称，逗号分隔）→ 豁免该类客户命中')
    ap.add_argument('--rfp', default='', help='招标文件 docx（可选）：提供后才启用 J2 采购方式术语检查')
    ap.add_argument('--no-engine-list', action='store_true', help='强制使用内置回落词表')
    args = ap.parse_args()

    if args.no_engine_list:
        vendors, clients = VENDORS_FALLBACK, CLIENTS_FALLBACK
        globals()['_LIST_NOTE'] = f'⚠️ 手动指定内置回落表（{len(VENDORS_FALLBACK)} 家，仅供对照）'
        globals()['_LIST_FROM'] = '内置回落表（--no-engine-list）'
    else:
        vendors, clients, _note = load_engine_lists()

    exempt_clients = [c.strip() for c in args.client.split(',') if c.strip()]
    lines = extract_text(args.docx)
    text = '\n'.join(lines)
    st = doc_stats(args.docx)

    R = []          # (级别, 类别, 词, 命中行号列表, 说明)
    def push(level, cat, kw, hits, note):
        if hits:
            R.append((level, cat, kw, hits, note))

    # ---------- A1 他厂厂商名（业绩/合同/授权语境豁免） ----------
    # 判例 C-20261103-06：竞品名出现在业绩表/合同名称列＝真实业务，不报串稿；
    # 只有出现在方案正文、宣传对比、无关章节才算。此前 A1 无语境判断，
    # 一次审核报出 8 条「奇安信」全是业绩表里的真实合同甲方/乙方（用户当场判定误报）。
    A1_EXEMPT_CTX = re.compile(
        r'业绩|案例|项目经验|类似项目|实施经历|既往|承担过|中标|验收|'
        r'合同名称|合同编号|合同金额|合同签订|甲方|乙方|采购人|招标人|用户单位|'
        r'授权|代理|联合体|分包|竞品|友商|对比|对标|集成商|原厂')
    suppressed_a1 = []          # 被语境豁免的命中：必须进报告，不许静默丢
    exempt_cells = exempt_table_cells(args.docx)
    for i, l in enumerate(lines, 1):
        if not l:
            continue
        hs = longest_only([v for v in vendors if v in l])
        if not hs:
            continue
        hit_ctx = A1_EXEMPT_CTX.search(l)
        if l.startswith('[表] '):
            # 表格行：命中格若落在「合同名称/业绩/甲方」这类列里，属真实业务（判例 C-20261103-06）
            for p in (re.sub(r'\s+', '', x) for x in l[4:].split(' | ')):
                if p in exempt_cells and any(v in p for v in hs):
                    hit_ctx = True
                    break
        if hit_ctx:
            suppressed_a1.append((i, '/'.join(hs), l.strip()[:110]))
            continue
        push('P0', 'A1他厂厂商名', '/'.join(hs), [i], l.strip()[:110])

    # ---------- A2 其他客户名（业绩/简历语境豁免） ----------
    EXEMPT_CTX = r'业绩|案例|项目经验|类似项目|实施经历|既往|承担过|中标|验收|职务[:：]'
    ORG_CTX = r'银行|保险|证券|期货|基金|资管|信托|贵行|客户|采购人|招标人|领导小组'
    for i, l in enumerate(lines, 1):
        if not l or any(c in l for c in exempt_clients):
            continue
        hs = longest_only([c for c in clients if c in l])
        if not hs:
            continue
        kw = hs[0]
        if re.search(EXEMPT_CTX, l):
            continue                                   # 业绩/简历列举属正当
        # 业绩表行豁免（2026-09-10 补）：简历/业绩表里连列多个项目是正当的，
        # 缺了这两条会把整张团队简历表误报成"材料混用"（国开行实测 19 条误报）。
        if l.count('项目') >= 2:                       # 一行连列多个项目 → 必是业绩表
            continue
        if re.search(r'有限公司[^。；]{0,20}项目', l):  # 「XX有限公司XXX项目」典型业绩写法
            continue
        if re.search(r'(19|20)\d{2}\s*[.\-/年]', l) and '项目' in l:
            continue                                   # 带起止年月的业绩行（如「2023.9-2025.9 …项目」）
        if len(kw) <= 2:
            # ⚠️ 窗口必须取命中词 ±12 字，不能取整行判定 —— 整行判定会把「构建行之有效」误判成客户「建行」
            _p = l.find(kw)
            if not re.search(ORG_CTX, l[max(0, _p - 12):_p + len(kw) + 12]):
                continue                               # 防「员工行为」命中「工行」/「构建行之有效」命中「建行」
        push('P0', 'A2无关客户名', kw, [i], l.strip()[:110])

    # ---------- B 占位符体系 ----------
    ph = collections.defaultdict(list)
    for i, l in enumerate(lines, 1):
        for m in re.finditer(PLACEHOLDER_PAT, l):
            ph[m.group(0)].append(i)
    # ---------- C 批注 × 缺失 三态闭环（2026-10-20 升级，见 comment_closure 与 Step 3.15） ----------
    cc = comment_closure(args.docx)
    if cc is None:
        # 回落：没有 python-docx 时只报条数（旧行为）
        if st['comments']:
            R.append(('P1', 'C批注残留', f"{st['comments']}条", [], ' / '.join(x for x in st['comment_sample'] if x)))
    else:
        if cc['stale']:
            R.append(('P1', 'C批注-已过期须删', f"{len(cc['stale'])} 条", [],
                      '批注对应的章节**已经有内容**、批注却没删 → 属残留（导出 PDF 或对方用 Word 打开都能看到内部批注）'
                      '，必须删除：' + '；'.join(f"[{c}]{x or '(空)'}@{sec}" for c, x, sec, _ in cc['stale'][:5])))
        if cc['orphan']:
            R.append(('P1', 'C批注-锚点游离', f"{len(cc['orphan'])} 条", [],
                      '批注没挂在任何标题节上，定位不到对应内容 → 打开文档确认后删除'))
        if cc['leaks']:
            R.append(('P1', 'C漏项-空章节且无批注', f"{len(cc['leaks'])} 处", [],
                      '这些章节是空的、**且没有任何批注覆盖** → 真遗漏（不是"已知待补"，是忘了写）：'
                      + '；'.join(f"H{lv} {t}" for lv, t in cc['leaks'][:8])))
        if cc['pending']:
            R.append(('P2', 'C待补项（已知，非问题）', f"{len(cc['pending'])} 条", [],
                      '批注对应的章节确实还空着，属用户自己留的待办提醒 → 只登记提醒、不计问题：'
                      + '；'.join(f"[{c}]{x or '(空)'}@{sec}" for c, x, sec, _ in cc['pending'][:6])))

    # ---------- D 真实个人信息（技术报文/示例域名语境豁免：渗透测试章节常有 HTTP 报文样例） ----------
    TECH_CTX = r'example\.(com|org|cn)|HTTP/|POST |GET |Cookie|User-Agent|请求报文|响应头|漏洞验证|示例'
    for i, l in enumerate(lines, 1):
        for m in re.finditer(PRIVACY_PAT, l):
            if re.search(TECH_CTX, l):
                continue                                # 技术报文里的 Cookie/SessionID/示例域名，不是真人隐私
            # 拟派人员证件语境降级（2026-09-10 补）：投标文件提供本方员工身份证号是招标要求的
            # 必备材料（核对用），与"模板里写死了别人的信息"性质完全不同，不能一律判废标。
            if re.search(r'身份证|证件号|证件编号', l) and re.search(r'所在机构|部门|姓名|职务|学历|毕业', l):
                R.append(('P2', 'D人员证件信息', m.group(0), [i],
                          '拟派人员证件号（投标必需），需核对与本人/证书一致，无需删除：' + l.strip()[:80]))
                continue
            R.append(('P0', 'D真实个人信息', m.group(0), [i], l.strip()[:110]))

    # ---------- E 时效 / 过时表述 ----------
    for i, l in enumerate(lines, 1):
        for m in re.finditer(STALE_PAT, l):
            push('P1', 'E过时表述', m.group(0), [i], l.strip()[:110])

    # ---------- F 承诺口径 ----------
    commits = collections.defaultdict(set)
    for i, l in enumerate(lines, 1):
        for m in re.finditer(UPGRADE_COMMIT_PAT, l):
            commits['产品版本升级'].add((m.group(0).strip(), i))
    soft = collections.defaultdict(list)
    for i, l in enumerate(lines, 1):
        for m in re.finditer(SOFTWORD_PAT, l):
            soft[m.group(0)].append(i)
    for k, vs in commits.items():
        if len(vs) > 1:
            marks = sorted(vs, key=lambda x: x[1])
            kinds = {('半年' in v[0] and '半年') or ('不定期' in v[0] and '不定期') or '其他' for v in marks}
            if len(kinds) > 1:
                R.append(('P1', 'F口径打架', k, [v[1] for v in marks],
                          ' ⚔️ '.join(v[0][:45] for v in marks)))
    for k, v in soft.items():
        push('P1', 'F承诺降调', k, v[:3], f'共 {len(v)} 处')

    # ---------- H 文字硬伤五探针 ----------
    typo = []
    for i, l in enumerate(lines, 1):
        for m in re.finditer(r'([\u4e00-\u9fa5])\1', l):       # ①衍字
            if m.group(0) not in TYPO_WHITE:
                typo.append(('①衍字', m.group(0), i, l[max(0, m.start()-25):m.start()+25]))
    for i, l in enumerate(lines, 1):                            # ③双标点
        for m in re.finditer(r'，，|。。|、、|；；|：：', l):
            typo.append(('③双标点', m.group(0), i, l[max(0, m.start()-25):m.start()+25]))
    for i, l in enumerate(lines, 1):                            # ④符号配平
        core = re.sub(r'（[\d一二三四五六七八九十]+）', '', l)
        core = re.sub(r'(^|[；;：:。、\s])[\d一二三四五六七八九十]+）', r'\1', core)
        for m in re.finditer(r'（[^（）]*））|（（|））|【】|“”', core):
            typo.append(('④符号不配平', m.group(0), i, l[max(0, m.start()-25):m.start()+25]))
    for i, l in enumerate(lines, 1):                            # ⑤语法搭配
        for m in re.finditer(r'(?:满足|具备|符合|达到|涵盖|包括|适应|覆盖|支持|提供|实现|保证|保障|完成)。[\u4e00-\u9fa5]{2,6}[，,；;]', l):
            typo.append(('⑤句号错位', m.group(0), i, l[max(0, m.start()-25):m.start()+25]))
        for m in re.finditer(r'[。，、；：][,;]|[,;][。，、；：]', l):
            typo.append(('⑤标点混排', m.group(0), i, l[max(0, m.start()-25):m.start()+25]))

    # ---------- J 深度一致性七项（2026-09-10 新增；与审核引擎两端 deepConsistencyScan 同源） ----------
    # 定位：材料混用（A 组）查"说了不该说的名字"，本组查"文件自己跟自己打架 / 抄了谁的模板"。
    # 全部为文本层可判定项。来源：对标外部 bid-tech-review 报告补的四个能力空白。
    rfp_text = (args.rfp or '').strip()
    if args.rfp and os.path.exists(args.rfp):
        try:
            rfp_text = '\n'.join(extract_text(args.rfp))
        except Exception:
            rfp_text = ''

    # J1 他单位建制口吻残留（非本项目行业的单位体制称谓 → 整套模板未清理）
    for sector, ws in INST_WORDS.items():
        for wd in ws:
            ls = [i for i, l in enumerate(lines, 1) if wd in l]
            if ls:
                ctx = lines[ls[0] - 1].strip()[:60]
                R.append(('P0', 'J1他单位模板残留', f'「{wd}」×{len(ls)}处（{sector}口吻）', ls[:8],
                          f'整套复制自{sector}模板未清理，评标现场肉眼可见 → 改为本项目甲方称谓。例：…{ctx}…'))

    # J2 采购方式术语错误（竞争性谈判/磋商项目用了"招标"体系用词）
    mode = ''
    for kw, md in (('竞争性谈判', '谈判'), ('竞争性磋商', '磋商'), ('单一来源', '单一来源'), ('询价', '询价'), ('公开招标', '招标')):
        if kw in rfp_text:
            mode = md; break
    if mode in ('谈判', '磋商', '单一来源', '询价'):
        for bad, good in MODE_TERM_PAIRS:
            ls = [i for i, l in enumerate(lines, 1) if bad in l]
            if not ls:
                continue
            in_rfp = bad in rfp_text
            R.append((('P1' if in_rfp else 'P0'), 'J2采购方式术语', f'「{bad}」×{len(ls)}处→应作「{good}」', ls[:6],
                      f'本项目为竞争性{mode}，规范用词「{good}」。' + ('（采购文件亦出现该词，引用原文可保留，自述须统一）' if in_rfp else '')))
        ls = [i for i, l in enumerate(lines, 1)
              if re.search(r'(?:我司|我方|本公司|我公司|投标人)[^。；]{0,12}招标(?!代理|编号|方式)', l)]
        if ls:
            R.append(('P0', 'J2采购方式术语', f'我方自述误用「招标」×{len(ls)}处', ls[:6],
                      f'竞争性{mode}项目中应称「谈判文件要求/响应文件」'))

    # J3 采购人口吻残留（照抄采购文件原文未改成投标人称）
    for wd, good in (('我行', '贵行'), ('我局', '贵局'), ('我委', '贵委'), ('我所', '贵所'), ('我校', '贵校')):
        ls = [i for i, l in enumerate(lines, 1) if wd in l]
        if ls:
            R.append(('P1', 'J3采购人口吻', f'「{wd}」×{len(ls)}处→应作「{good}」', ls[:8],
                      f'以投标人身份陈述不应出现采购人自称，多为照抄采购文件原文。例：…{lines[ls[0]-1].strip()[:55]}…'))

    # J4 关键参数数值漂移（同一指标多种口径 = 自相矛盾）
    for name, pat, excl in PARAM_ANCHORS:
        vals = collections.defaultdict(lambda: {'n': 0, 'first': 0, 'ctx': ''})
        for i, l in enumerate(lines, 1):
            if excl and re.search(excl, (lines[i - 2] if i > 1 else '') + l + (lines[i] if i < len(lines) else '')):
                continue
            for m in re.finditer(pat, l):
                v = m.group(1).replace(',', '').replace(' ', '').replace('x', '×').replace('X', '×').replace('*', '×')
                d = vals[v]; d['n'] += 1
                if not d['first']:
                    d['first'] = i; d['ctx'] = l.strip()[max(0, m.start() - 20):m.start() + 30]
        if len(vals) > 1:
            desc = ' vs '.join(f"【{v}】×{d['n']}处(行{d['first']})" for v, d in vals.items())
            ev = ' ｜ '.join(f"「{v}」…{d['ctx']}…" for v, d in vals.items())
            R.append(('P1', 'J4指标自相矛盾', f'{name}：{len(vals)}种口径（{" / ".join(vals)}）',
                      [d['first'] for d in vals.values()], f'{desc}。→ 统一为同一口径。证据：{ev}'))

    # J5 文档内整段重复（表格注脚等正当重复已豁免）
    # 2026-11-16 补：**表格表头不算重复**。三张人员表各有「日期 | 参加过的项目名称 |
    # 担任何职 | 备注」表头，长度 29 字，原先被当「跨章节整段重复」报成 P1，
    # 嘉实万相扩容实测误报（三人项目经历其实完全不同）。表头重复是表结构决定的，
    # 有其修一处不同步的风险也远低于正文重复，不该占 P1。
    def _is_tbl_header(x: str) -> bool:
        if not x.startswith('[表] '):
            return False
        cells = [c.strip() for c in x[4:].split('|') if c.strip()]
        return bool(cells) and all(len(c) <= 10 and not re.search(r'\d', c) for c in cells)

    seen = collections.defaultdict(list)
    for i, l in enumerate(lines, 1):
        s = l.strip()
        if len(s) < 25 or re.match(r'^(注|说明|备注)', s) or re.match(r'^[\d\s．.、|｜\-—=*＊]+$', s):
            continue
        if _is_tbl_header(s):
            continue
        seen[s].append(i)
    dups = sorted((k for k, v in seen.items() if len(v) > 1), key=len, reverse=True)[:8]
    if dups:
        R.append(('P1', 'J5内容重复', f'整段重复 {len(dups)} 组（最长 {len(dups[0])} 字）',
                  seen[dups[0]][:4],
                  '跨章节复制粘贴；一旦一处修订另一处不同步即形成自相矛盾 → 逐组核对：'
                  + '；'.join(f'「{k[:26]}…」(行{"/".join(map(str, seen[k]))})' for k in dups[:5])))

    # J6 内部管理制度/罚则残留（公司 HR 制度大段粘贴 = 注水）
    hr = [(i, [w for w in HR_CORE if w in l], l.strip()[:50]) for i, l in enumerate(lines, 1)
          if len([w for w in HR_CORE if w in l]) >= 2]
    if hr:
        R.append(('P1', 'J6内部制度注水', f'公司罚则/HR 制度残留 {len(hr)} 处', [x[0] for x in hr[:6]],
                  f'与履约无关、篇幅注水且观感差，暴露内部制度整段粘贴。例：行{hr[0][0]}「{hr[0][2]}」'))

    # J7 表单字段值域异常（时间/年份字段填了非年份）
    badf = []
    for i, l in enumerate(lines, 1):
        for f in YEAR_FIELDS:
            at = l.find(f)
            if at < 0:
                continue
            tail = re.sub(r'[\s|｜]', '', l[at + len(f):at + len(f) + 24])
            if tail and not re.search(r'(19|20)\d{2}', tail):
                badf.append((i, f, tail[:12]))
    if badf:
        R.append(('P1', 'J7表单字段异常', f'时间类字段值域异常 {len(badf)} 处', [x[0] for x in badf[:6]],
                  '应填年份却填了其他值：' + '、'.join(f'行{i}「{f}={t}」' for i, f, t in badf[:6])))

    # K 空章节三查（判例 C-20261103-07：字数/图数/表内单元格三项全 0 才算空节）
    try:
        _empty, _leaf = empty_section_scan(args.docx)
    except Exception:
        _empty, _leaf = [], []
    if _empty:
        # ⚠️ 分册投标时技术册常只留标题位、材料放在商务册（判据「分册复核纪律」第 1 条），
        #    直接判 P1 就是误报——这里只作 P2 提示，要求人工先核另一册。
        R.append(('P2', 'K空章节三查', f'三项皆空的叶子节 {len(_empty)} 个',
                  [f'H{l}「{t}」' for l, t in _empty[:6]],
                  '标题下无文字、无图、表格也无内容。**分册投标请先到另一册同一章节核对**（技术册常只留标题位）；'
                  '合并成单册时才是真缺。另见下行「内容最厚 Top3」：某节体量异常大而对应章节为空 → 多半是内容挂错位置'))
    if _leaf:
        R.append(('P2', 'K内容分布', '体量最大的叶子节 Top3',
                  [f'{n} 字 H{l}「{t}」' for n, l, t in _leaf],
                  '用于识别"内容错位挂载"：某节特别厚而对应章节为空时，先怀疑挂错位置，不要直接判缺'))

    # L 关键列非空计数（判例 C-20261010-02：表头齐全但数据行全空 = 空壳表）
    try:
        _et, _hc = table_fill_scan(args.docx)
    except Exception:
        _et, _hc = [], []
    if _et:
        R.append(('P1', 'L表格空壳', f'只有表头、数据行全空的表格 {len(_et)} 张',
                  [f'表{t}（{n}行）『{h}』' for t, n, h in _et[:5]],
                  '行数与字数都不为 0，但没有任何一行填了内容——评委按"未提供"处理。'
                  '典型：业绩汇总表只剩表头。'))
    if _hc:
        R.append(('P2', 'L关键列为空', f'整列为空的关键列 {len(_hc)} 处',
                  [f'表{t}列「{h}」' for t, h in _hc[:6]],
                  '该列在全部数据行里都没有填值。若招标要求该字段（如合同金额、甲方），属实质缺失；'
                  '若本就是选填项可忽略——**逐列回招标要求确认后再定性**。'))

    # ---------- 输出 ----------
    lines_out = []
    w = lines_out.append
    name = os.path.basename(args.docx)
    w(f"# {name} · 投标模板通用体检报告\n")
    # 词表来源必须写进报告：审核结论会因「用了几家词表」而不同，不写就说不清
    w(f"> 词表口径：{list_source_note()}\n")
    w(f"- 体量：{st['size_mb']} MB ／ 段落 {st['_paras']} ／ 表格 {st['tables']} ／ 图 {st['media']} ／ 分节符 {st['sectPr']}")
    w(f"- 创建时间：{st['created']}　修订痕迹：插入 {st['ins']} / 删除 {st['del']}（非 0 说明留有修订未接受）")
    w(f"- 图片对账：media {st['media']} vs rels 引用 {st['img_ref']}（缺失 {len(st['img_missing'])}）")
    w(f"- 词表来源：{_LIST_FROM}\n")
    w("> 说明：无招标文件，本报告**不含★条款响应与评分对照**；" \
      "发现问题的重心是**已写死的真值**（他厂资料 / 他客名称 / 真人简历），而不是占位符本身。\n")

    order = {'P0': 0, 'P1': 1, 'P2': 2}
    rows = sorted(R, key=lambda r: (order[r[0]], r[1]))
    p0n = sum(1 for r in rows if r[0] == 'P0')
    w(f"## 结论：🔴 必清 {p0n} 项 ／ 🟡 建议 {sum(1 for r in rows if r[0]=='P1')} 项 ／ 文字硬伤 {len(typo)} 处\n")
    w("| 级别 | 类别 | 命中词 | 位置(行) | 上下文 |")
    w("|---|---|---|---|---|")
    for lv, cat, kw, hits, note in rows:
        pos = ','.join(str(x) for x in hits[:8]) + ('…' if len(hits) > 8 else '')
        note = re.sub(r'\|', '/', note)
        w(f"| {lv} | {cat} | `{kw}` | {pos} | {note} |")

    if suppressed_a1:
        w(f"\n## A1 他厂名：已豁免 {len(suppressed_a1)} 处（业绩／合同／授权语境，须逐条复核）\n")
        w("> 判据（C-20261103-06）：竞品名出现在业绩表、合同名称列、授权/代理关系里属真实业务，"
          "**不报串稿**；只有出现在方案正文、宣传对比、无关章节才算问题。下面逐处列出，确认语境确属业绩/合同即可放过。\n")
        w("| 行 | 命中厂名 | 上下文 |")
        w("|---|---|---|")
        for i, kw, ctx in suppressed_a1[:40]:
            w(f"| {i} | `{kw}` | {ctx.replace('|', '/')} |")
        if len(suppressed_a1) > 40:
            w(f"| … | 共 {len(suppressed_a1)} 处，其余省略 | |")

    if ph:
        w("\n## 占位符体系（模板天性，但多套并存=替换风险）\n")
        w("| 占位符写法 | 出现段数 |")
        w("|---|---|")
        for k, v in sorted(ph.items(), key=lambda x: -len(x[1]))[:20]:
            w(f"| `{k}` | {len(v)} |")

    if typo:
        w("\n## 文字硬伤（命中后必须人工过一遍，误报率高）\n")
        w("| 探针 | 命中 | 行 | 上下文 |")
        w("|---|---|---|---|")
        seen = set()
        for t, k, i, ctx in typo:
            if (t, k, ctx) in seen:
                continue
            seen.add((t, k, ctx))
            w(f"| {t} | `{k}` | {i} | {re.sub(chr(124),'/',ctx)} |")

    w("\n## 处理顺序（三步）\n")
    w("1. **删藏**：删他厂整章材料 / 清空批注 / 替换他客名与真实个人信息。")
    w("2. **归一**：占位符统一成一套再全局替换；补齐商务标章节；产品线按本项目裁剪；统一承诺口径。")
    w("3. **排版与复查**：Ctrl+A F9 刷新目录 → 跑 docx_audit.py --fix 修空段/表格线 → 压缩图片 → "
      "Ctrl+F 复搜本报告命中词确认为 0。\n")
    w("> 注：本脚本行号来自把表格行渲染出来的纯文本，**精确计数请回 XML 层复核**"
      "（同一处改动在文本层可能出现 2 次）。\n")

    report = '\n'.join(lines_out)
    print(report)
    if args.out:
        open(args.out, 'w', encoding='utf-8').write(report)
        print(f"\n✅ 报告已落盘：{args.out}（务必 ls 核验）", file=sys.stderr)


if __name__ == '__main__':
    main()
