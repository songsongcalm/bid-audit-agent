#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""人员材料五件套矩阵 —— 逐人落位，输出缺件清单，并按人名导出证件图。

为什么需要它
------------
招标通常要求「主要人员应附身份证、社保证明材料、学历证、从业资质证书、经验证明材料（复印件）」。
审计时最常踩的两个坑，都是没法靠 OCR 解决的：

  1. 图落不到人头上：证件图多挂在「主要人员简历表」等小节下，按叶子标题聚合会把 10 个人的
     身份证合并成一堆数字（"身份证 16 张" 到底是 10 个人的还是 16 个人的？）。
  2. 空小节不会报错：某人「社保证明材料」标题在、正文 0 图 0 文，脚本不数就永远发现不了。

本脚本只做「结构层」判定（数图、数文字、判空缺），不做 OCR、不做有效期判定。
有效期必须看图确认——见 references/bid-review-checks.md Step 3.17「视觉确认优先」。

用法
----
    python person_cert_matrix.py 技术册.docx
    python person_cert_matrix.py 技术册.docx 商务册.docx --export /tmp/certs
    python person_cert_matrix.py 技术册.docx --cutoff 2026-11-06 --json out.json

输出
----
每人 × 五件套的图数与空缺标记；末尾给出「缺件清单」，空缺项直接列成待补事项。
--export 时按 <册>-<序号>_<人名>_<证件类>.jpg 导出，文件名带人名，供逐张看图或 OCR 定位。

退出码：0=五件套齐备；1=有缺件/空小节（或未识别到人员章）；>=2=脚本失败。
语义与 review_bid.py 的 classify() 对齐，S6.5 是审核必经步骤，不返回 0 就不会被静默放过。
"""
import argparse
import json
import os
import re
import sys

try:
    import docx
    from docx.oxml.ns import qn
except ImportError:  # pragma: no cover
    sys.exit('需要 python-docx：用 ~/.workbuddy/binaries/python/envs/default/bin/python3 运行')

# 五件套 + 常见变体。命中即归入对应件，顺序即输出顺序。
KINDS = [
    ('身份证', r'身份证'),
    ('社保', r'社保|社会保险|参保|缴纳'),
    ('学历', r'学历|毕业证|学位'),
    ('资质', r'从业资质|资质证书|职业资格|职称|认证'),
    ('经验', r'经验证明|业绩证明|项目经历'),
    ('简历', r'简历'),
]
# 人员章判定：路径任一层命中即视为人员材料分支
PERSON_SECTION = r'人员|简历|团队'
# 人员节点判定：其直接子标题里至少出现一个证件类（不靠人名猜，避免误伤）
HEADING_RE = re.compile(r'Heading (\d)')


def _kind_of(text):
    for name, pat in KINDS:
        if re.search(pat, text):
            return name
    return None


# ── 人名提取（2026-11-05 加固）───────────────────────────────────────
# 旧实现把「人员章路径下的任意新标题」直接当人名。PDF 中间稿的标题层级一旦有
# 噪声（正文行「3 年」「2023 年」被误标 Heading），就会得到假人名，后果是整块
# 五件套矩阵失效 + 假缺件（中债三份实测：迪云假缺 1 项、极密假缺 4 项、联恒人名
# 全错）。人名必须能通过校验才建节点——宁缺勿错，抽不到由「姓名」字段兜底回填。
ROLE_WORDS = re.compile(
    r"项目负责人|技术总监|总监|工程师|专家|经理|组长|主管|顾问|架构师|负责人|"
    r"原厂|代理商|团队|简历|人员|名单|配置|职责|说明")
_NUM_PREFIX = re.compile(r"^\s*\d{1,3}(?:\.\d{1,3}){0,2}[\.、:：\s]*")
_NAME_SPLIT = re.compile(r"[\s：:\-－—_/|（）()\[\]【】]+")
_NAME_FIELD = re.compile(r"姓\s*名[：:\s]*([\u4e00-\u9fa5]{2,4})")


def _person_name(txt):
    """从人员节点标题抽 2-4 字中文人名；抽不到返回 ''（不做猜测）。"""
    t = _NUM_PREFIX.sub("", (txt or "")).strip()
    if not t or re.search(r"\d", t):
        return ""
    cands = []
    for seg in _NAME_SPLIT.split(t):
        seg = seg.strip()
        if not seg or ROLE_WORDS.search(seg):
            continue
        if re.fullmatch(r"[\u4e00-\u9fa5]{2,4}", seg):
            cands.append(seg)
    return cands[0] if cands else ""


def scan(doc_path):
    """返回 [(册名, 人员节点, {证件类: {'imgs': n, 'text': [..]}})]，按文档顺序。"""
    d = docx.Document(doc_path)
    ps = d.paragraphs
    pidx = {id(p._p): i for i, p in enumerate(ps)}

    stack = {}          # level -> heading text
    person = None       # 当前人员节点
    bucket = None       # 当前证件类
    bucket_level = 99   # 证件类标题所在层级，用于识别其下的子标题（如经验证明下的项目名）
    nodes = []          # [(path, person, kinds_dict)]
    cur_node = None
    in_person_section = False

    for ch in list(d.element.body.iterchildren()):
        if ch.tag == qn('w:p'):
            i = pidx.get(id(ch))
            if i is not None:
                para = ps[i]
                m = HEADING_RE.match(para.style.name)
                if m and para.text.strip():
                    lv = int(m.group(1))
                    txt = para.text.strip()
                    stack[lv] = txt
                    for k in list(stack):
                        if k > lv:
                            del stack[k]
                    path = [stack[k] for k in sorted(stack)]
                    if re.search(PERSON_SECTION, ' / '.join(path)):
                        in_person_section = True
                    kind = _kind_of(txt)
                    if kind == '简历':
                        # 「主要人员简历表」是容器标题，其下才是各证件类
                        continue
                    if kind:
                        # 证件类标题：归属到最近的上级人员节点
                        if cur_node is not None:
                            bucket = kind
                            bucket_level = lv
                            cur_node[2].setdefault(kind, {'imgs': 0, 'text': []})
                        continue
                    if bucket is not None and lv > bucket_level:
                        # 证件类标题下的子标题（如「经验证明 / 中粮期货项目」），不是新的人员
                        continue
                    if in_person_section:
                        # 新的人员节点：父路径里含人员章，且不是证件类标题。
                        # 人名过校验才建节点；抽不到人名先建空名节点，靠下面的
                        # 「姓名 X」字段回填，回填不到的最后会被过滤掉。
                        person = _person_name(txt)
                        cur_node = [path, person, {}, txt]
                        nodes.append(cur_node)
                        bucket = None
                elif para.text.strip() and bucket and cur_node is not None:
                    cur_node[2].setdefault(bucket, {'imgs': 0, 'text': []})['text'].append(
                        para.text.strip()[:80])
                # 姓名兜底：标题里没人名（如「13.2 后台技术团队负责人」）时，
                # 从正文/表格拍平行的「姓名 张三」把名字补回来
                if cur_node is not None and not cur_node[1] and para.text.strip():
                    _mm = _NAME_FIELD.search(para.text)
                    if _mm:
                        cur_node[1] = _mm.group(1)

        n = len(ch.findall('.//' + qn('w:drawing'))) + len(ch.findall('.//' + qn('w:pict')))
        if n and bucket and cur_node is not None:
            cur_node[2].setdefault(bucket, {'imgs': 0, 'text': []})['imgs'] += n

    # 只保留真的人员节点：人名必须识别出来（宁缺勿错），且子证件类 ≥2 个
    out = []
    n_unnamed = 0
    for path, name, kinds, _title in nodes:
        if not name:
            n_unnamed += 1
            continue
        if len(kinds) >= 2 or any(k in ('社保', '经验') for k in kinds):
            out.append((path, name, kinds))
    return out, n_unnamed


def report(vol, nodes, export=None, cutoff=None):
    lines = [f'\n===== {vol} · {len(nodes)} 人 =====']
    gaps = []
    for path, name, kinds in nodes:
        cells = []
        for kname, _ in KINDS:
            if kname == '简历':
                continue
            v = kinds.get(kname)
            if not v:
                cells.append(f'{kname} ✗缺')
                gaps.append((name, kname, '无对应小节'))
            elif v['imgs'] == 0 and not v['text']:
                cells.append(f'{kname} ⚠空')
                gaps.append((name, kname, '小节存在但 0 图 0 文'))
            else:
                mark = f"{v['imgs']}图" if v['imgs'] else ''
                # 中间稿里证件小节下的文本常是 PDF 页码（纯数字）——直接显示页码，
                # 供「逐张看图」按页定位，别只写个「文」等于没说在哪。
                pages = [x.strip() for x in v['text'] if re.fullmatch(r"\d{1,4}", x.strip())]
                if pages:
                    tx = 'P' + ','.join(pages[:6]) + ('…' if len(pages) > 6 else '')
                else:
                    tx = '文' if v['text'] else ''
                cells.append(f"{kname} {mark}{tx}".strip())
        lines.append(f'  {name}')
        lines.append('    ' + ' | '.join(cells))
    if gaps:
        lines.append(f'\n  —— 缺件清单（{len(gaps)} 项）——')
        for name, kname, why in gaps:
            lines.append(f'    · {name} / {kname}：{why}')
    if cutoff:
        lines.append(f'\n  投标截止日 {cutoff}：有效期须逐张看图确认，'
                     '不得用 OCR 文本判定（学历证无有效期、身份证仅国徽面有期限、'
                     '社保日期是缴费月份）')
    return '\n'.join(lines), gaps


def export_images(doc_path, vol, outdir):
    """按人名导出证件图，文件名 <册>-<序号>_<人名>_<证件类>.jpg。"""
    import docx
    from docx.oxml.ns import qn
    d = docx.Document(doc_path)
    ps = d.paragraphs
    pidx = {id(p._p): i for i, p in enumerate(ps)}
    stack, person, bucket, n = {}, None, None, 0
    os.makedirs(outdir, exist_ok=True)
    saved = []
    for ch in list(d.element.body.iterchildren()):
        if ch.tag == qn('w:p'):
            i = pidx.get(id(ch))
            if i is not None:
                para = ps[i]
                m = HEADING_RE.match(para.style.name)
                if m and para.text.strip():
                    lv = int(m.group(1))
                    txt = para.text.strip()
                    stack[lv] = txt
                    for k in list(stack):
                        if k > lv:
                            del stack[k]
                    kind = _kind_of(txt)
                    if kind and kind != '简历':
                        bucket = kind
                    elif re.search(PERSON_SECTION, ' / '.join(stack[k] for k in sorted(stack))):
                        person, bucket = txt, None
        for blip in ch.iter(qn('a:blip')):
            rid = blip.get(qn('r:embed'))
            if not rid or rid not in d.part.related_parts:
                continue
            n += 1
            nm = re.sub(r'[:：/\\\s]', '_', person or '未归属')[:20]
            fn = f'{vol[:3]}-{n:03d}_{nm}_{bucket or "未分类"}.jpg'
            p = os.path.join(outdir, fn)
            with open(p, 'wb') as f:
                f.write(d.part.related_parts[rid].blob)
            saved.append(p)
    return saved


def main():
    ap = argparse.ArgumentParser(description='人员材料五件套矩阵（结构层，不做 OCR）')
    ap.add_argument('docx', nargs='+', help='投标文件 docx，可多份')
    ap.add_argument('--export', metavar='DIR', help='按人名导出证件图到目录')
    ap.add_argument('--cutoff', help='投标截止日 YYYY-MM-DD，仅用于提示有效期需看图')
    ap.add_argument('--json', metavar='FILE', help='结果写 JSON')
    a = ap.parse_args()

    alld = {}
    for path in a.docx:
        if not os.path.exists(path):
            # 文件读不了必须给「脚本失败」而不是「查出问题」——否则缺一个文件会被
            # 误记成人员材料有缺件（classify 只认 0/1/>=2 三档）
            print(f'\n❌ 读不了 {path}：文件不存在或不是 .docx')
            return 2
        vol = os.path.splitext(os.path.basename(path))[0][-12:]
        try:
            nodes, n_unnamed = scan(path)
        except Exception as e:  # 坏包/加密/非 docx
            print(f'\n❌ 读不了 {os.path.basename(path)}：{type(e).__name__}: {e}')
            return 2
        text, gaps = report(vol, nodes, a.export, a.cutoff)
        print(text)
        if n_unnamed:
            print(f'  ⚠️ 另有 {n_unnamed} 个人员小节标题未能提取到人名（已跳过，'
                  '须人工确认是否为人员小节；人名乱填比漏报更有害）')
        alld[os.path.basename(path)] = [
            {'person': name, 'path': ' / '.join(p), 'kinds': kinds} for p, name, kinds in nodes]
        if a.export:
            got = export_images(path, vol, a.export)
            print(f'\n  已导出 {len(got)} 张 → {a.export}')

    if a.json:
        with open(a.json, 'w', encoding='utf-8') as f:
            json.dump(alld, f, ensure_ascii=False, indent=1)
        print('\nJSON →', a.json)

    # 退出码语义对齐审核引擎的 classify()：0=齐备 / 1=查出缺件 / >=2=脚本失败。
    # 原先恒返回 0 —— 接进 review_bid 后会被记成「✅ 无问题」，就是 check_personnel 踩过的假绿坑。
    five = [k for k, _ in KINDS if k != '简历']
    n_person = sum(len(doc) for doc in alld.values())
    total_missing = sum(
        1 for doc in alld.values() for p in doc for k in five
        if not p['kinds'].get(k) or (not p['kinds'][k]['imgs'] and not p['kinds'][k]['text']))
    total_empty = sum(1 for doc in alld.values() for p in doc
                      for k in five if p['kinds'].get(k)
                      and p['kinds'][k]['imgs'] == 0 and not p['kinds'][k]['text'])

    if n_person == 0:
        print('\n⚠️ 未识别到人员材料章节（人员证照可能在另一册/附件）'
              '——本步无从判定，不能当作齐备')
        return 1
    if total_missing:
        print(f'\n[P0 人员材料] {total_missing} 项（{n_person} 人 × 5 件）')
        print(f'小结：{n_person} 人，缺件/空小节 {total_missing} 项，'
              f'其中 0 图 0 文空小节 {total_empty} 项')
        return 1
    print(f'\n✅ 五件套齐备：{n_person} 人 × 5 件，无缺件无空小节'
          '（有效期仍须逐张看图，不得用 OCR 文本判定）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
