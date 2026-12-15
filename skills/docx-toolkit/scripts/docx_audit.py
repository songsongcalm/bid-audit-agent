#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:docx-toolkit
# ⛔ 归属 skill：`docx-toolkit`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(docx-toolkit)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""docx 文档处理全链路体检 / 基线对比 / 一键修（通用，不限招投标）

定位：**任何 docx 任务的三步闸门** —— 动手前跑基线，改完跑体检，有 P0 不许交付。
坑写进文档靠自觉是靠不住的（2026-09-08/09 国开行投标三轮返工血泪），必须变成可执行闸门。

用法:
    python docx_audit.py <docx>                          # 体检（只读）
    python docx_audit.py <docx> --baseline b.json        # 存基线快照（改之前必跑）
    python docx_audit.py <docx> --diff b.json            # 与基线对比（改之后必跑）
    python docx_audit.py <docx> --fix out.docx           # 体检 + 自动修（默认只修安全项）
    python docx_audit.py <docx> --fix out.docx --demote --fix-indent   # 连"危险项"一起修（须先 --diff 确认）
    python docx_audit.py <docx> --brand 友商A,客户B      # 附加品牌/客户名残留扫描

--fix 默认只做安全项：多级编号 / 表格黑线 / 空标题号 / 连续空段压缩。
⚠️ 会动到用户原有风格的两项默认关闭，须先用 --diff 确认是本次引入的再开：
   --demote      >40 字的长标题降级为正文（批量套样式时正文误套成标题）
   --fix-indent  去掉标题段首行缩进（用户原文档标题本就缩进时千万别开）

检测项（P0=必须修 / P1=建议 / P2=可选）:
  文件健康
    H1 zip 损坏或 XML 无法解析                                     P0
    H2 根命名空间/关键 part 缺失（Word「无法读取的内容」根因）      P0
  资源
    R1 图片野引用（rels 指向不存在的 media → Word 显示红叉）        P0
       图片冗余（media 存在但无任何部件引用 → 仅体积变大）           P1
    R2 分节符 sectPr 数量（基线对比看有没有被吞）                   info
    R3 页脚无 PAGE 域（无页码）                                     P1
  标题
    A1 标题段无 pStyle（只直设 outlineLvl）                         P0
    A2 空标题段（有 heading 样式但无文字）→ 空白编号/空白页         P0
    A5 空编号段（有自动编号但无文字，样式多为 Normal）             P1/P0
       ⚠️ A2 只看 heading 样式，`Normal + numPr + 空文字` 会渲染成「一.」「11.3.10.1」
          一片空编号却全漏（2026-10-21 中信建投第三分册实测 28 处、A2 仅报 1）。
          **连续 ≥3 个 → 升 P0**（整块结构塌了）；孤立单个 → P1。
    A3 标题文本 >40 字（疑似正文被误套标题样式）                    P1
    A4 标题段带首行缩进（**可能就是用户原有风格，Δ 判断后再动**）   P2
  编号
    B1 abstractNum 只定义 ilvl0 → 二三级标题出不了 1.1/1.1.1        P0
    B2 abstractNum 缺该标题所需 ilvl 定义                           P0
    B3 lvlText 占位符个数 ≠ ilvl+1（整级编号错位）                  P0
    B4 标题未挂任何 numId 且无手写编号（不会出编号）                 P1
       ⚠️ 手写编号（一./1./（一）/第一章/①）已写进文字 → 放行，不报（2026-09-17 修）
  表格
    C1 无 tblBorders/tcBorders（Word 里看不见线）                   P0
    C2 边框浅灰（CBCDD1 等，打印近乎没线）                          P0
    C3 宽度非 pct 占满（不撑满版心）                                P1
       ⚠️ dxa 宽度 = 版心宽（误差 2% 内）视为占满 → 放行，不报（2026-09-17 修）
    C4 单元格未水平+垂直居中                                        P2
  版面
    D1 连续空段 ≥3（空白页风险）                                    P1
    D2 空白标题段残留（同 A2，计入版面风险）                        P0
  空白字符（2026-09-16 新增）
    E1 全文含全角空格 U+3000（Word 显示编辑标记下呈方框 □）         P1
    E2 含 NBSP / 零宽 / EN·EM·THIN SPACE 等非常规空白               P2
    E3 正文残留 markdown 加粗标记 `**` / `__`（md 直出未转换）      P1
  编号细节（2026-11-04 新增，坑台账 P-07/P-08）
    F1 `w:suff` 值不在 tab/space/nothing 内（Word 忽略 → 编号与文字间距异常） P1
    F2 悬挂缩进 hanging > left（首行为负 → 编号跑出左边距/被裁）    P1
    F3 表格单元格内存留「无文字且无 rPr」的空 run（多为清空残留）   P2
  表格补充（2026-11-04 新增）
    C5 各表列宽合计不一致（新插入表未与全文对齐）                   P2
    C6 行数 ≥8 的表首行未设 tblHeader（跨页表头不重复）             P1
  版面补充（2026-11-04 新增）
    D3 图片显示宽 > 版心宽（超出版心，右侧被裁或挤压页边距）        P1
"""

# ── 依赖契约（勿破坏）── normalize_inserted_format.py 是 fix() 的底层修复引擎 ──
# fix() 通过 subprocess 调用：python normalize_inserted_format.py <src> <dst> [--gray X] [--head-numid Y]
#   契约：src/dst 为位置参数；--gray 指定要改成黑线的浅灰值（默认 CBCDD1）；--head-numid 指定 heading 的 numId（None=自动解析）。
#   改 normalize_inserted_format.py 的 CLI 接口必须同步改这里，否则 --fix 静默失败（隐式耦合不文档化 = 迟早断）。
#   更稳方向（待做）：改为 import 其 fix_numbering/fix_tbl/strip_empty_headings；当前 regex 跨函数复用，重构需整体验证，暂不破坏可用行为。
import argparse, json, os, re, subprocess, sys, zipfile
from xml.etree import ElementTree as ET

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
WP = '{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}'
GRAY = {"CBCDD1", "D9D9D9", "D0D0D0", "DCDCDC", "E0E0E0", "C0C0C0", "BFBFBF", "F2F2F2", "EDEDED"}
NEED_PARTS = ['word/document.xml', 'word/styles.xml', '[Content_Types].xml']

# 标题文字里的**手写编号**（一. / （一） / 1. / 1.1 / 第一章 / ① 等）。
# ⚠️ 2026-09-17 修复 B4 系统性误报：typeset_docx.py 等生成器把编号**直接写成文字**，
#    这类标题当然没有 numId —— 但编号**已经显示出来了**，B4 的前提（"不会出编号"）不成立。
#    实测：用户已认可的《华夏久盈监管政策依据》被 B4 刷 7 条、C3 刷 6 条，共 13 条假警报；
#    若不放行，每一份经 typeset_docx.py 产出的文档都会背上十几条噪声，闸门必被忽略。
_HAND_NUM_RE = re.compile(
    r'^\s*(?:'
    r'第[一二三四五六七八九十百零〇\d]{1,4}[章节条部分篇]'      # 第一章 / 第2节
    r'|[（(][一二三四五六七八九十百零〇\d]{1,3}[）)]'           # （一）/（1）
    r'|[一二三四五六七八九十]{1,3}[、.．]'                      # 一. / 一、
    r'|\d{1,3}(?:[.．]\d{1,3})*[、.．)）]'                      # 1. / 1.1、
    r'|\d{1,3}(?:[.．]\d{1,3})+\s'                             # 1.1 概述
    r'|\d{1,3}\s'                                              # 1 概述
    r'|[①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳]'
    r'|\S{1,6}\s+\d{1,3}\b'                                    # 编号在中间：测试项 1 / 案例 3（2026-09-17 补）
    r')')


def _content_widths(body):
    """各分节版心宽（dxa）= 页面宽 − 左右页边距。

    ⚠️ 2026-09-17 修复 C3 系统性误报：C3 原先只看 tblW/@type，凡非 pct 就报
      「不撑满版心」。但 typeset_docx.py 写的是 tblW=dxa 8311 —— 8311 dxa 恰等于
      14.66cm 版心宽（A4 21cm − 左右各 3.17cm），**实际就是占满的**，只是用绝对单位表示。
      故改为：dxa 宽度与版心宽差值在容差内即视为占满。
    """
    outs = []
    for sp in body.iter(W + 'sectPr'):
        sz = sp.find(W + 'pgSz')
        if sz is None:
            continue
        try:
            pw = int(sz.get(W + 'w'))
        except (TypeError, ValueError):
            continue
        left = right = 0
        mar = sp.find(W + 'pgMar')
        if mar is not None:
            try:
                left = int(mar.get(W + 'left') or 0)
            except (TypeError, ValueError):
                left = 0
            try:
                right = int(mar.get(W + 'right') or 0)
            except (TypeError, ValueError):
                right = 0
        if pw:
            outs.append(pw - left - right)
    return outs


def _txt(p):
    return ''.join(t.text or '' for t in p.iter(W + 't')).strip()


def _media(p):
    return any(True for _ in p.iter(W + 'drawing')) or any(True for _ in p.iter(W + 'pict'))


def _empty(p):
    if _txt(p) or _media(p):
        return False
    for br in p.iter(W + 'br'):
        if (br.get(W + 'type') or '') == 'page':
            return False
    ppr = p.find(W + 'pPr')
    if ppr is not None and ppr.find(W + 'sectPr') is not None:
        return False
    return True


def _ppr(p):
    return p.find(W + 'pPr')


def parse_styles(root):
    out = {}
    for s in root.findall(W + 'style'):
        sid = s.get(W + 'styleId')
        nm = s.find(W + 'name')
        name = (nm.get(W + 'val') if nm is not None else '') or ''
        ppr = s.find(W + 'pPr')
        lvl, num = None, None
        if ppr is not None:
            o = ppr.find(W + 'outlineLvl')
            if o is not None:
                lvl = int(o.get(W + 'val'))
            np_ = ppr.find(W + 'numPr')
            if np_ is not None:
                ni = np_.find(W + 'numId')
                if ni is not None:
                    num = ni.get(W + 'val')
        is_h = name.lower().startswith('heading') or bool(re.match(r'^\s*标题\s*\d', name))
        if is_h and lvl is None:
            m = re.search(r'(\d+)', name)
            lvl = (int(m.group(1)) - 1) if m else 0
        out[sid] = dict(name=name, is_heading=is_h, level=lvl, num_id=num)
    return out


def parse_numbering(root):
    n2a, abs_lvls = {}, {}
    if root is None:
        return n2a, abs_lvls
    for n in root.findall(W + 'num'):
        a = n.find(W + 'abstractNumId')
        if a is not None:
            n2a[n.get(W + 'numId')] = a.get(W + 'val')
    for ab in root.findall(W + 'abstractNum'):
        d = {}
        for l in ab.findall(W + 'lvl'):
            lt = l.find(W + 'lvlText')
            d[int(l.get(W + 'ilvl'))] = (lt.get(W + 'val') if lt is not None else '')
        abs_lvls[ab.get(W + 'abstractNumId')] = d
    return n2a, abs_lvls


def _is_light(c):
    if not c or c.lower() == 'auto':
        return False
    c = c.upper()
    if c in GRAY:
        return True
    if re.fullmatch(r'[0-9A-Fa-f]{6}', c):
        return (int(c[0:2], 16) + int(c[2:4], 16) + int(c[4:6], 16)) / 3 > 200
    return False


def collect(path, brand=None):
    res = dict(P0=[], P1=[], P2=[], stats={}, brand={})
    add = lambda lv, code, msg: res[lv].append((code, msg))
    try:
        z = zipfile.ZipFile(path)
        if z.testzip() is not None:
            add('P0', 'H1', 'zip 校验失败（文件已损坏）')
            return res
    except Exception as e:
        add('P0', 'H1', f'无法作为 docx 打开：{e}')
        return res

    names = z.namelist()
    miss = [p for p in NEED_PARTS if p not in names]
    if miss:
        add('P0', 'H2', f'关键部件缺失：{miss}')
        return res
    try:
        doc = ET.fromstring(z.read('word/document.xml'))
        styles = ET.fromstring(z.read('word/styles.xml'))
    except Exception as e:
        add('P0', 'H1', f'document.xml/styles.xml 解析失败：{e}')
        return res
    try:
        numbering = ET.fromstring(z.read('word/numbering.xml'))
    except KeyError:
        numbering = None

    # R1 图片对账（口径必须覆盖**全部** .rels 部件，且双向下结论）
    # 为什么不能只查 document.xml.rels：页眉/页脚也能嵌图（公司 logo、页眉标），
    # 只查正文会把页眉图误判成「野引用」→ 假 P0（2026-10-10 国开证券实测：
    # media=111 vs document.xml.rels=110，差的那张 image1.jpeg 由三个页眉引用）。
    # 另：原实现用 'Type="[^"]*/image"' 假设 Type 在 Target 之前 —— rels 属性
    # 顺序不保证，故改为先切出整条 <Relationship/> 再逐条判。
    media_set = {os.path.basename(n) for n in names if n.startswith('word/media/')}
    rel_img_set = set()
    for _n in names:
        if not _n.endswith('.rels'):
            continue
        try:
            _rels_txt = z.read(_n).decode('utf-8', 'ignore')
        except Exception:
            continue
        for _tag in re.findall(r'<Relationship\b[^>]*/?>', _rels_txt):
            if '/image' not in _tag:
                continue
            _tm = re.search(r'Target="([^"]+)"', _tag)
            if _tm:
                rel_img_set.add(os.path.basename(_tm.group(1)))
    wild = sorted(rel_img_set - media_set)
    orphan = sorted(media_set - rel_img_set)
    if wild:
        add('P0', 'R1', f'图片野引用：{len(wild)} 个 rels 指向不存在的 media → '
                        f'{wild[:3]}（该处 Word 显示红叉，必须修）')
    if orphan:
        add('P1', 'R1', f'冗余图：{len(orphan)} 个 media 未被任何部件引用 → '
                        f'{orphan[:3]}（不影响打开，仅增大体积）')

    # R3 页码
    has_page = False
    for n in names:
        if n.startswith('word/footer'):
            try:
                if 'PAGE' in z.read(n).decode('utf-8', 'ignore'):
                    has_page = True
            except Exception:
                pass
    if not has_page and any(n.startswith('word/footer') for n in names):
        res['P1'].append(('R3', '页脚未发现 PAGE 域（可能无页码）'))

    z.close()
    sty = parse_styles(styles)
    # ⚠️ 2026-09-17 修 B4 样式继承误报（第2类）：OOXML 样式编号可经 basedOn 链继承——
    #    子样式 numPr 只写 ilvl、numId 挂在祖先样式（BJYH 系模版即此写法：heading2/3
    #    只有 ilvl，numId 在 heading1）。parse_styles 只看本级 → num=None → B4 误报。
    #    此处沿 basedOn 链回填 num_id（显式 numId=0 视为取消，优先于祖先）。
    _BASED_ON = {}
    for s in styles.findall(W + 'style'):
        b = s.find(W + 'basedOn')
        if b is not None:
            _BASED_ON[s.get(W + 'styleId')] = b.get(W + 'val')
    def _resolve_inherit(sid, attr, seen=None):
        seen = seen or set()
        if sid in seen or sid not in sty:
            return None
        seen.add(sid)
        v = sty[sid].get(attr)
        if v is not None:
            return v
        return _resolve_inherit(_BASED_ON.get(sid), attr, seen)
    for sid, m in sty.items():
        if m.get('num_id') is None:
            m['num_id'] = _resolve_inherit(sid, 'num_id')
    # ⚠️ 2026-09-17 修 C1 表样式边框误报：边框可由 w:tblStyle 指向的表样式提供
    #    （Table Grid 即此），表自身无 tblBorders 不等于无边框。沿 basedOn 链解析。
    _TBL_STY = {}          # styleId -> has_border(bool)
    for s in styles.findall(W + 'style'):
        if s.get(W + 'type') == 'table' or s.find(W + 'tblPr') is not None:
            stbl = s.find(W + 'tblPr')
            has = False
            if stbl is not None:
                bs = stbl.find(W + 'tblBorders')
                has = bs is not None and any(e.get(W + 'val') not in ('none', 'nil') for e in bs)
            _TBL_STY[s.get(W + 'styleId')] = has
    def _tbl_has_border(sid, seen=None):
        seen = seen or set()
        if not sid or sid in seen or sid not in _TBL_STY:
            return False
        seen.add(sid)
        if _TBL_STY[sid]:
            return True
        return _tbl_has_border(_BASED_ON.get(sid), seen)
    n2a, abs_lvls = parse_numbering(numbering)
    body = doc.find(W + 'body')

    heads, empties, ti = [], [], 0
    blank_nums = []          # A5：有自动编号但无文字的段落（2026-10-21 新增）
    idx = 0
    for child in body:
        if child.tag == W + 'tbl':
            # ⚠️ 2026-09-17 修 D1 误报：表格是内容分隔物，隔断空段连续性。
            # 否则"每张表后 1 个空段"（Word 防表格相邻合并的必需空段）会被
            # 跨表累计成「连续 3-4 空段」假阳性（测试用例类多表文档必踩）。
            empties.append(-1)   # -1 = 屏障哨兵，D1 统计时清零 run
            ti += 1
            continue
        if child.tag != W + 'p':
            continue
        idx += 1
        ppr = _ppr(child)
        sid = outline = pnum = pilvl = None
        if ppr is not None:
            ps = ppr.find(W + 'pStyle')
            sid = ps.get(W + 'val') if ps is not None else None
            o = ppr.find(W + 'outlineLvl')
            outline = int(o.get(W + 'val')) if o is not None else None
            np_ = ppr.find(W + 'numPr')
            if np_ is not None:
                ni, il = np_.find(W + 'numId'), np_.find(W + 'ilvl')
                pnum = ni.get(W + 'val') if ni is not None else None
                pilvl = int(il.get(W + 'val')) if il is not None else None
        meta = sty.get(sid, {})
        is_head = bool(sid and meta.get('is_heading')) or outline is not None
        text = _txt(child)

        if is_head:
            heads.append((idx, text, sid, pnum, pilvl))
            if not sid:
                add('P0', 'A1', f'段#{idx} 是标题但无 pStyle（只直设 outlineLvl）：{text[:24]}')
            if not text and not _media(child):
                add('P0', 'A2', f'段#{idx} 空标题段（样式={sid}）→ 显示空白编号/留白')
            if text and len(text) > 40:
                add('P1', 'A3', f'段#{idx} 标题 {len(text)} 字，疑似正文误套标题样式：{text[:30]}…')
            if ppr is not None:
                ind = ppr.find(W + 'ind')
                if ind is not None and (ind.get(W + 'firstLine') not in (None, '0')
                                        or ind.get(W + 'firstLineChars') not in (None, '0')):
                    add('P2', 'A4', f'段#{idx} 标题带首行缩进（若为文档原有风格则勿改，看 --diff 是否本次新增）：{text[:24]}')
            num = pnum or meta.get('num_id')
            if num == '0':
                # w:numId=0 是 OOXML 规定的「显式取消编号」写法（Word 自身对“无编号”就这么写），
                # 不是悬空引用。附录标题等主动去编号的段落走这里，不应报 P0。
                pass
            elif not num:
                # 手写编号（一./1./（一）/第一章…）已把编号写进文字，视觉上有编号 →
                # B4「不出编号」的前提不成立。仅当**既无 numId 又无手写编号**时才报。
                if not _HAND_NUM_RE.match(text):
                    add('P1', 'B4', f'段#{idx} 标题未挂 numId 且无手写编号 → 不出编号：{text[:24]}')
            else:
                aid = n2a.get(num)
                lv = abs_lvls.get(aid, {})
                ilvl = pilvl if pilvl is not None else (meta.get('level') or 0)
                if not lv:
                    add('P0', 'B2', f'段#{idx} numId={num}→abstract={aid} 无 lvl 定义')
                elif ilvl not in lv:
                    add('P0', 'B2', f'段#{idx} 需 ilvl={ilvl}，abstract={aid} 只有 {sorted(lv)} → 无编号：{text[:24]}')
                else:
                    lt = lv[ilvl]
                    mx = max([int(x) for x in re.findall(r'%(\d+)', lt)] or [0])
                    if mx != ilvl + 1:
                        add('P0', 'B3', f'abstract={aid} ilvl={ilvl} lvlText="{lt}" 占位符最大={mx}，应为{ilvl+1} → 编号错位')
                    if ilvl > 0 and len(lv) == 1:
                        add('P0', 'B1', f'abstract={aid} 只有 ilvl0 → 二三级标题出不了 1.1/1.1.1：{text[:24]}')
        elif _empty(child):
            empties.append(idx)
            # A5（2026-10-21 新增）：有自动编号但文字为空 → Word 里渲染成「一.」「11.3.10.1」
            # 一片空编号。⚠️ A2 只查 heading 样式，这类 `Normal + numPr + 空文字` 全漏
            # （中信建投第三分册实测 28 处，其中 22 个连续，A2 仅报出 1 处）。
            if pnum and pnum != '0':
                blank_nums.append(idx)

    # ---------- A5 空编号段（2026-10-21 新增）----------
    # 判据：段落挂了自动编号、却一个字都没有 → 屏幕上就是「一.」「二.」…一排空号。
    # 单个属排版残留；**连续 ≥3 个说明整块结构塌了**（标题文字被删、编号样式还在），按 P0。
    if blank_nums:
        runs, cur = [], [blank_nums[0]]
        for x in blank_nums[1:]:
            if x == cur[-1] + 1:
                cur.append(x)
            else:
                runs.append(cur)
                cur = [x]
        runs.append(cur)
        for run in runs:
            if len(run) >= 3:
                add('P0', 'A5', f'段#{run[0]}~#{run[-1]} 连续 {len(run)} 个空编号段'
                                 f'（有自动编号但无文字）→ 渲染成一片空编号，评标会读成「这里内容缺失」；'
                                 f'多为删掉列表文字后遗留的空编号项，从第一个空编号起整段删到下一处有字段落即可')
            else:
                for x in run:
                    add('P1', 'A5', f'段#{x} 空编号段（有自动编号但无文字）→ 出现孤立空编号')

    used = {}
    for (i, t, sid, pnum, pilvl) in heads:
        num = pnum or sty.get(sid, {}).get('num_id')
        if num:
            used[num] = used.get(num, 0) + 1
    for num, cnt in used.items():
        aid = n2a.get(num)
        lv = abs_lvls.get(aid, {})
        if lv and len(lv) == 1 and 0 in lv:
            add('P0', 'B1', f'【汇总】numId={num}→abstract={aid} 只定义 ilvl0（{cnt} 个标题引用）→ 二三级没编号')
            break

    _CONTENT_W = _content_widths(body)      # 各分节版心宽，供 C3 判定 dxa 宽是否占满
    _GRID_SUMS = []                         # C5：各表列宽合计（2026-11-04 新增）
    for tbl in body.iter(W + 'tbl'):
        ti += 1
        pr = tbl.find(W + 'tblPr')
        edges = []
        tw = None
        if pr is not None:
            bs = pr.find(W + 'tblBorders')
            if bs is not None:
                edges += [(e.tag.split('}')[1], e.get(W + 'color')) for e in bs]
            w = pr.find(W + 'tblW')
            tw = (w.get(W + 'type'), w.get(W + 'w')) if w is not None else None
        tc0 = next(tbl.iter(W + 'tc'), None)
        if tc0 is not None:
            tcpr = tc0.find(W + 'tcPr')
            if tcpr is not None:
                bs = tcpr.find(W + 'tcBorders')
                if bs is not None:
                    edges += [('tc.' + e.tag.split('}')[1], e.get(W + 'color')) for e in bs]
        if not edges:
            # 2026-09-17 修：边框可能由表样式（w:tblStyle，如 Table Grid）提供
            tsid = None
            if pr is not None:
                ts = pr.find(W + 'tblStyle')
                tsid = ts.get(W + 'val') if ts is not None else None
            if tsid and _tbl_has_border(tsid):
                pass                                    # 样式带边框 → 有线，放行
            else:
                add('P0', 'C1', f'表#{ti} 无边框定义 → Word 里看不见线')
        else:
            light = sorted({c for _, c in edges if _is_light(c)})
            if light:
                add('P0', 'C2', f'表#{ti} 边框浅色 {light} → 打印近乎没线')
        if tw is None:
            add('P1', 'C3', f'表#{ti} 无 tblW 宽度定义')
        elif tw[0] == 'pct':
            pass                                  # 百分比宽度：天然占满版心
        elif tw[0] == 'dxa' and _CONTENT_W and tw[1]:
            try:
                wv = int(tw[1])
            except (TypeError, ValueError):
                wv = 0
            if not any(abs(wv - cw) <= max(40, int(cw * 0.02)) for cw in _CONTENT_W):
                add('P1', 'C3', f'表#{ti} 宽度 dxa={wv}，未达版心宽 {_CONTENT_W}（不撑满）')
        else:
            add('P1', 'C3', f'表#{ti} 宽度 type={tw[0]}（非 pct/dxa 占满）')
        centered = False
        if tc0 is not None:
            tcpr = tc0.find(W + 'tcPr')
            p0 = tc0.find(W + 'p')
            v = tcpr is not None and tcpr.find(W + 'vAlign') is not None
            j = False
            if p0 is not None:
                pp = _ppr(p0)
                j = pp is not None and pp.find(W + 'jc') is not None
            centered = v and j
        if not centered:
            add('P2', 'C4', f'表#{ti} 单元格未设水平+垂直居中')

        # ── C5 列宽合计（2026-11-04 新增 / 坑台账 P-08、判例 C-20260916-08）──
        # 判据：全文既有表都是按同一个版心宽排的，新插入的表若没跟齐，
        # 打印出来就是「有的表撑满、有的表缩一块」。只看 tblGrid 的 gridCol 求和，
        # 不看 tblW（tblW 可能是 pct，单位不可比）。
        _grid = tbl.find(W + 'tblGrid')
        if _grid is not None:
            _gs = 0
            for _gc in _grid.findall(W + 'gridCol'):
                try:
                    _gs += int(_gc.get(W + 'w') or 0)
                except (TypeError, ValueError):
                    pass
            if _gs:
                _GRID_SUMS.append((ti, _gs))

        # ── C6 长表表头（2026-11-04 新增 / 坑台账 P-27）──
        # 判据：行数 ≥8 的表必然跨页。首行未标 tblHeader → 第二页开始就是无表头裸数据，
        # 评审翻页看不到列名。短表（<8 行）不判，避免把「本来就一页」的表刷成噪声。
        _rows = tbl.findall(W + 'tr')
        if len(_rows) >= 8:
            _tr0pr = _rows[0].find(W + 'trPr')
            if _tr0pr is None or _tr0pr.find(W + 'tblHeader') is None:
                add('P1', 'C6', f'表#{ti} 有 {len(_rows)} 行但首行未设 tblHeader → '
                                 f'跨页后表头不重复，翻到第二页只剩数据没有列名')

    # C5 结论（循环外判定：单一值才合规）
    # ⚠️ 必须容差聚类：cm→dxa 换算会留下 8304/8305/8306 这种 1~2dxa 的换算尾数，
    #    裸比字典键会把同一套排版刷成「3 种列宽」（实测 POC 方案 62 张表全中）。
    #    按 10dxa 取整聚类，只报真实差异。
    if len(_GRID_SUMS) >= 2:
        _by = {}
        for _t, _s in _GRID_SUMS:
            _by.setdefault(int(round(_s / 10.0)) * 10, []).append(_t)
        if len(_by) > 1:
            _desc = '；'.join(f'≈{s}dxa×{len(ts)}表(表{",".join(map(str, ts[:4]))})'
                             for s, ts in sorted(_by.items(), key=lambda kv: -len(kv[1])))
            add('P2', 'C5', f'各表列宽合计有 {len(_by)} 种：{_desc} → '
                            f'列宽合计必须全文唯一，新插入的表按既有值对齐')

    run, start = 0, 0
    for i in empties:
        if i == -1:                       # 表格屏障：隔断空段连续性（2026-09-17 修）
            if run >= 3:
                add('P1', 'D1', f'段#{start}~#{start+run-1} 连续 {run} 个空段 → 空白页风险')
            run, start = 0, 0
            continue
        if run and i == start + run:
            run += 1
        else:
            if run >= 3:
                add('P1', 'D1', f'段#{start}~#{start+run-1} 连续 {run} 个空段 → 空白页风险')
            run, start = 1, i
    if run >= 3:
        add('P1', 'D1', f'段#{start}~#{start+run-1} 连续 {run} 个空段 → 空白页风险')

    # ── E 组：空白字符（2026-09-16 新增）────────────────────────────────
    # 背景：中文排版里手写全角空格 U+3000 很常见，平时看不见，但 Word 打开
    #      「显示编辑标记」后每个全角空格会渲染成一个小方框 □，被误判成"文档损坏/乱码"。
    #      交付前必须扫掉。零宽/NBSP 多为网页复制粘贴残留，同样清理。
    _SUS = {'\u3000': ('E1', 'P1', '全角空格 U+3000（Word 显示编辑标记下呈方框 □）'),
            '\u00a0': ('E2', 'P2', '不换行空格 NBSP U+00A0'),
            '\u200b': ('E2', 'P2', '零宽空格 U+200B'),
            '\ufeff': ('E2', 'P2', 'BOM/零宽不换行 U+FEFF'),
            '\u2002': ('E2', 'P2', 'EN SPACE U+2002'),
            '\u2003': ('E2', 'P2', 'EM SPACE U+2003'),
            '\u2009': ('E2', 'P2', 'THIN SPACE U+2009')}
    _counts = {}
    for t in body.iter(W + 't'):
        if not t.text:
            continue
        for ch in t.text:
            if ch in _SUS:
                _counts[ch] = _counts.get(ch, 0) + 1
    for ch, n in sorted(_counts.items(), key=lambda kv: -kv[1]):
        code, lvl, name = _SUS[ch]
        add(lvl, code, f'全文含 {name} × {n} —— 交付前清成普通空格')

    # ── E3 markdown 加粗标记残留（2026-11-04 新增 / 判例 C-20260916-06）──
    # 背景：md 直出 docx 时 `**` 若没被转换器吃掉，正文就会出现字面的星号。
    # 这类残留在屏幕上不显眼，但交付物里就是「排版没做完」的铁证。
    _md_marks = 0
    for _t in body.iter(W + 't'):
        if _t.text and '**' in _t.text:
            _md_marks += _t.text.count('**')
    if _md_marks:
        add('P1', 'E3', f'正文残留 markdown 加粗标记 `**` × {_md_marks} —— '
                        f'md 直出未转换，交付前必须为 0（代码段内属正常，需人工确认）')

    # ── F1 w:suff 合法性（2026-11-04 新增 / 坑台账 P-07）──
    # 判据：suff 只认 tab / space / nothing。写了别的值 Word 直接忽略该属性，
    # 表现是「编号和正文之间距离忽大忽小」，肉眼极难归因。
    _bad_suff = []
    for _root in (numbering, doc):
        if _root is None:
            continue
        for _sf in _root.iter(W + 'suff'):
            _v = _sf.get(W + 'val')
            if _v and _v not in ('tab', 'space', 'nothing'):
                _bad_suff.append(_v)
    if _bad_suff:
        add('P1', 'F1', f'w:suff 出现非法值 {sorted(set(_bad_suff))} × {len(_bad_suff)} → '
                        f'Word 忽略该属性，编号与正文间距不可控；只允许 tab/space/nothing')

    # ── F2 悬挂缩进越界（2026-11-04 新增 / 坑台账 P-08）──
    # 判据：首行位置 = left − hanging。hanging > left 时首行落在负坐标，
    # 编号被推出左边距（打印裁切 / 贴边）。hanging == left 才是首行落 0。
    _hang_bad = []
    for _p in body.iter(W + 'p'):
        _pp = _ppr(_p)
        if _pp is None or _pp.find(W + 'numPr') is None:
            continue
        _ind = _pp.find(W + 'ind')
        if _ind is None:
            continue
        try:
            _h = int(_ind.get(W + 'hanging') or 0)
            _l = int(_ind.get(W + 'left') or 0)
        except (TypeError, ValueError):
            continue
        if _h and _h > _l + 1:
            _hang_bad.append((_h, _l, _txt(_p)[:18]))
    if _hang_bad:
        _h, _l, _s = _hang_bad[0]
        add('P1', 'F2', f'{len(_hang_bad)} 段悬挂缩进 hanging={_h} > left={_l} → '
                        f'首行位置为负，编号跑出左边距（首段：{_s}）；'
                        f'hanging 必须 ≥ 编号实际宽度且 ≤ left')

    # ── F3 表格空 run 残留（2026-11-04 新增 / 坑台账 P-26）──
    # 判据：清空单元格（cell.text=''）会留一个「无文字 + 无 rPr」的 run。
    # 该 run 没有字体属性，后续 set 字号/字体时容易改错对象或继承到默认样式。
    # 只数不带 rPr 的空 run：真空白单元格（压根没 run）不算，避免噪声。
    _empty_runs = 0
    for _tc in body.iter(W + 'tc'):
        for _p in _tc.findall(W + 'p'):
            for _r in _p.findall(W + 'r'):
                if _r.find(W + 'rPr') is not None:
                    continue
                if _r.find(W + 'drawing') is not None or _r.find(W + 'pict') is not None:
                    continue
                if ''.join(_t.text or '' for _t in _r.iter(W + 't')).strip():
                    continue
                _empty_runs += 1
    if _empty_runs:
        add('P2', 'F3', f'表格内残留 {_empty_runs} 个「无文字且无 rPr」的空 run → '
                        f'多为 cell.text=\'\' 清空后遗留，连空 run 一起删才干净')

    # ── D3 图片超出版心（2026-11-04 新增 / 坑台账 P-29）──
    # 只判「宽度溢出」这一半：cx 换算成 dxa 后超过版心宽 2% 以上即为真缺陷
    # （右缘被裁 / 挤掉页边距）。「图片过小、两边留白不一致」不自动判——
    # 图标、小logo 天然窄，自动判必刷一屏假警报，留给人工看成品。
    if _CONTENT_W:
        _cw = max(_CONTENT_W)
        _over = []
        for _dr in body.iter(W + 'drawing'):
            _ext = _dr.find('.//' + WP + 'extent')
            if _ext is None:
                continue
            try:
                _cx = int(_ext.get('cx') or 0)
            except (TypeError, ValueError):
                continue
            _dxa = _cx / 635.0
            if _dxa > _cw * 1.02:
                _over.append(int(_dxa))
        if _over:
            add('P1', 'D3', f'{len(_over)} 张图片宽度超过版心（最大 {max(_over)}dxa > 版心 {_cw}dxa）→ '
                            f'右缘被裁或挤压页边距，按版心宽与 300DPI 归一')

    if brand:
        full = ''.join(_txt(p) for p in body.iter(W + 'p'))
        for b in [x for x in brand if x.strip()]:
            c = full.count(b)
            if c:
                res['brand'][b] = c

    res['stats'] = dict(
        段落=idx, 标题=len(heads), 表格=ti, 图片=len(media_set),
        分节符=len(list(body.iter(W + 'sectPr'))),
        P0=len(res['P0']), P1=len(res['P1']), P2=len(res['P2']))
    return res


def report(path, r, diff_base=None):
    print('=' * 66)
    print('docx 全链路体检  ·', os.path.basename(path))
    s = r['stats']
    print('统计: ' + '  '.join(f'{k}={v}' for k, v in s.items() if k not in ('P0', 'P1', 'P2')))
    if diff_base:
        b = diff_base['stats']
        for k in ('段落', '标题', '表格', '图片', '分节符'):
            if k in b and b[k] != s.get(k):
                flag = '!!' if k in ('图片', '分节符') else '  '
                print(f'{flag} 变化: {k} {b[k]} → {s.get(k)}')
        def cnt(d, lv):
            c = {}
            for code, _ in d.get(lv, []):
                c[code] = c.get(code, 0) + 1
            return c
        print('  -- 问题项 Δ（本次改动引入/消除）--')
        any_d = False
        for lv in ('P0', 'P1', 'P2'):
            bb, aa = cnt(diff_base, lv), cnt(r, lv)
            for code in sorted(set(bb) | set(aa)):
                if bb.get(code, 0) != aa.get(code, 0):
                    any_d = True
                    mark = '新增→需修' if aa.get(code, 0) > bb.get(code, 0) else '减少→已修'
                    print(f'   Δ {lv}/{code}: {bb.get(code,0)} → {aa.get(code,0)}  {mark}')
        if not any_d:
            print('   （无变化）')
    print('=' * 66)
    for lv, name in (('P0', 'P0 阻断（必须修）'), ('P1', 'P1 建议修'), ('P2', 'P2 可选')):
        items = r[lv]
        if not items:
            continue
        dist = {}
        for code, _ in items:
            dist[code] = dist.get(code, 0) + 1
        print(f'\n[{name}] {len(items)} 项   ' + ', '.join(f'{k}×{v}' for k, v in sorted(dist.items())))
        for code, msg in items[:15]:
            print(f'   [{code}] {msg}')
        if len(items) > 15:
            print(f'   …另有 {len(items)-15} 条同类')
    if r['brand']:
        print('\n[品牌词命中] ' + ', '.join(f'{k}×{v}' for k, v in r['brand'].items()))
    ok = not r['P0']
    print('\n' + '=' * 66)
    print('结论: ' + ('无 P0，可交付' if ok else f'存在 {len(r["P0"])} 项 P0 —— 交付前必须修'))
    if not ok:
        here = os.path.dirname(os.path.abspath(__file__))
        h_codes = [c for c, _ in r['P0'] if c.startswith('H')]
        other_codes = [c for c, _ in r['P0'] if not c.startswith('H')]
        if h_codes:
            print('⚠️ 文件健康问题（H1/H2：打不开/损坏/命名空间）—— 不在此修，转 docx-safe-edit：')
            print('   ~/.workbuddy/skills/docx-safe-edit/scripts/repair_docx.py <in.docx> <out.docx>')
        if other_codes:
            print('可一键修（安全项）：')
            print('   ' + os.path.join(here, 'docx_audit.py') + ' <in.docx> --fix <out.docx>')
    print('=' * 66)
    return 0 if ok else 1


def fix(inp, outp, demote=False, fix_indent=False):
    """自动修：先跑 normalize（编号/表格线/空标题号），再压缩连续空段。
       默认只做「安全项」；会动到用户原有风格的两项（长标题降级 / 去标题首行缩进）必须显式开关。
       ⚠️ Δ 判断铁律：体检报的问题可能是文档原有的（如原文档标题本就首行缩进），
       用 --diff 确认是本次新增的再开 --demote / --fix-indent，别一刀切改原内容。
    """
    from lxml import etree
    here = os.path.dirname(os.path.abspath(__file__))
    tmp = outp + '.norm.docx'
    cmd = [sys.executable, os.path.join(here, 'normalize_inserted_format.py'), inp, tmp]
    print('>> ' + ' '.join(cmd))
    subprocess.run(cmd, check=True)
    src = tmp

    zin = zipfile.ZipFile(src)
    doc = etree.fromstring(zin.read('word/document.xml'))
    sty = parse_styles(ET.fromstring(zin.read('word/styles.xml')))
    body = doc.find(W + 'body')
    head_ids = {sid for sid, m in sty.items() if m['is_heading']}

    n_ind = n_demote = 0
    ps = [c for c in body if c.tag == W + 'p']
    for p in ps:
        ppr = _ppr(p)
        if ppr is None:
            continue
        ps_el = ppr.find(W + 'pStyle')
        sid = ps_el.get(W + 'val') if ps_el is not None else None
        text = _txt(p)
        if sid in head_ids:
            if fix_indent:                         # ⚠️ 危险项：可能是用户原有风格
                ind = ppr.find(W + 'ind')
                if ind is not None:
                    for a in (W + 'firstLine', W + 'firstLineChars'):
                        if a in ind.attrib:
                            del ind.attrib[a]
                            n_ind += 1
            if demote and len(text) > 40:          # ⚠️ 危险项：需 --diff 确认是本次误套
                ppr.remove(ps_el)
                np_ = ppr.find(W + 'numPr')
                if np_ is not None:
                    ppr.remove(np_)
                n_demote += 1
                print(f'   降级为正文: {text[:30]}…')

    # 压缩连续空段（保留 1 个）
    n_empty = 0
    run = []
    def flush(run):
        nonlocal n_empty
        if len(run) >= 3:
            for p in run[1:]:
                body.remove(p)
                n_empty += 1
    for p in [c for c in body if c.tag == W + 'p']:
        if _empty(p):
            run.append(p)
        else:
            flush(run)
            run = []
    flush(run)

    tmp2 = outp + '.work'
    with zipfile.ZipFile(tmp2, 'w', zipfile.ZIP_DEFLATED) as zo:
        for it in zin.infolist():
            data = zin.read(it.filename)
            if it.filename == 'word/document.xml':
                data = etree.tostring(doc, xml_declaration=True, encoding='UTF-8', standalone=True)
            zo.writestr(it, data)
    zin.close()
    os.replace(tmp2, outp)
    for f in (tmp,):
        if os.path.exists(f):
            os.remove(f)
    assert zipfile.ZipFile(outp).testzip() is None
    print(f'修复完成: 去标题首行缩进={n_ind} 长标题降级={n_demote} 删除多余空段={n_empty}')
    return outp


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('docx')
    ap.add_argument('--fix', default='')
    ap.add_argument('--brand', default='')
    ap.add_argument('--baseline', default='')       # 存快照
    ap.add_argument('--diff', default='')           # 与快照比对
    ap.add_argument('--demote', action='store_true',
                    help='>40 字的长标题降级为正文（须先用 --diff 确认是本次误套）')
    ap.add_argument('--fix-indent', action='store_true',
                    help='去掉标题段首行缩进（慎：可能是用户原有风格，确认后再开）')
    a = ap.parse_args()

    if not os.path.exists(a.docx):
        print('FATAL 文件不存在: ' + a.docx)
        return 2
    target, code = a.docx, 0
    if a.fix:
        target = fix(a.docx, a.fix, demote=a.demote, fix_indent=a.fix_indent)

    brand = [x.strip() for x in a.brand.split(',') if x.strip()]
    r = collect(target, brand)

    base = None
    if a.diff and os.path.exists(a.diff):
        base = json.load(open(a.diff, encoding='utf-8'))
    if a.baseline:
        json.dump(r, open(a.baseline, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        print(f'基线已存: {a.baseline}')

    if a.fix:
        print('\n[以下为修复后的体检结果]')
    c = report(target, r, base)
    return c


if __name__ == '__main__':
    sys.exit(main())
