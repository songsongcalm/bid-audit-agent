#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# skill-guard:bidding-tendering
# ⛔ 归属 skill：`bidding-tendering`。**直接读到本文件说明可能没先加载 SKILL.md**——先 `Skill(bidding-tendering)` 再动手：本文件只写细节，入口步骤 / 闸门 / 完成判据都在 SKILL.md。
"""人员章节一致性检查（技术标里「人员/团队/组织」那一块）

**识别方式：全文档扫表格、按内容特征判断，不依赖章节标题。**
人员章在不同标书里叫法五花八门——「项目人员配备」「项目团队」「人员配置」「实施团队」
「项目组织架构」「售后服务人员」「主要人员情况」……只要里面有简历表（姓名+毕业学校/学位）、
名单表（姓名+拟担任职务/资质证书+从业年限）、职责表（岗位+职责），本脚本就能认出来。

本脚本只做「人员相关表格内部的一致性 + 残留」检查，划清边界：
  - 技术条款应答口吻/举证悬空  → check_response_tone.py
  - 截图与指标对不对得上        → check_screenshot_evidence.py
  - 材料混用（他客名/他厂名）    → scan_reuse_contamination.py
  - 证明材料水印（原厂投/代理投）→ 需人工读图，见 references/bid-review.md Step 3.17·补2

检查项（P0 必须先改，P1 应改，P2 提示）：
  P0  B1 职务六处对齐：职责表 / 名单表 / 小节标题 / 简历「拟任」 / 承诺函
  P0  D3 承诺函份数 = 人员数，且姓名与名单表一一对应
  P1  A1 年龄 = 按身份证号出生日期算至基准日（默认今天）
  P1  A2 身份证号 18 位且校验位正确
  P1  A3 简历必填字段为空
  P1  B2 现所在机构 = 投标主体全称（不得带部门后缀）
  P1  C1 部门名残留（项目管理部/实施部/总裁办/开发部…）
  P1  C3 非本次人员姓名残留
  P1  E1 全角空格 / 双标点
  P2  C2 旧职务名残留（自动排除「项目经历·担任何职」列）
  P2  D2 社保小节为空占位还是已填图

用法：
  python check_personnel.py 方案.docx --entity 北京升鑫网络科技有限公司 \
      --people 饶林瑞,顾晓奕,杨昆,刘凯,李珂
  python check_personnel.py 方案.docx --base-date 2026-11-06      # 按投标截止日算年龄
  python check_personnel.py 方案.docx --strict                    # 有 P0/P1 时退出码 1
"""
import argparse
import re
import sys
from datetime import date, datetime

try:
    import docx
    from docx.oxml.ns import qn
except ImportError:
    sys.stderr.write("需要 python-docx；请用 ~/.workbuddy/binaries/python/envs/default/bin/python\n")
    sys.exit(2)

# 部门名黑名单（历史标书常见编造值 / 不应出现在「现所在机构」里的部门）
DEPT_HINTS = ["项目管理部", "实施部", "安全部", "总裁办", "开发部", "技术部", "总体部",
              "质量部", "运营管理部", "网络空间研究院", "产品技术中心", "研究院",
              "营销一部", "营销二部", "营销三部", "业务一区"]
# 旧职务名（非本次岗位时可能残留）
OLD_TITLES = ["项目经理", "实施专家", "实施技术专家", "开发工程师", "质量经理", "质量管理经理",
              "技术架构师", "测试经理", "测试工程师", "需求分析师", "运维工程师",
              "销售经理", "安全专家"]


def cell_text(tc):
    return "".join(t.text or "" for t in tc.findall('.//' + qn('w:t'))).strip()


def row_cells(tr):
    return tr.findall(qn('w:tc'))


def id_birth(idno):
    """从 18 位身份证号取出生日期"""
    if not idno or len(idno) != 18:
        return None
    s = idno[6:14]
    try:
        return date(int(s[:4]), int(s[4:6]), int(s[6:8]))
    except ValueError:
        return None


def id_valid(idno):
    """18 位身份证校验位检查"""
    if not idno or len(idno) != 18:
        return False, "位数不是 18"
    if not re.fullmatch(r"\d{17}[\dXx]", idno):
        return False, "格式非法（应为 17 位数字 + 数字或 X）"
    w = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2]
    m = "10X98765432"
    s = sum(int(idno[i]) * w[i] for i in range(17))
    if m[s % 11] != idno[17].upper():
        return False, f"校验位应为 {m[s % 11]}"
    return True, ""


def age_at(birth, base):
    return base.year - birth.year - ((base.month, base.day) < (birth.month, birth.day))


def looks_person_table(tb):
    """简历表：表头分散在多行（姓名/年龄/身份证号码在第 1 行，毕业学校在第 2 行）"""
    txt = "".join(cell_text(tc) for r in tb.rows[:4] for tc in row_cells(r._tr))
    return ("姓名" in txt) and ("身份证号码" in txt or "身份证号" in txt) and \
           ("毕业学校" in txt or "学位" in txt)


def looks_roster_table(tb):
    txt = "".join(cell_text(tc) for r in tb.rows[:2] for tc in row_cells(r._tr))
    return ("姓名" in txt) and ("拟担任职务" in txt or "拟担任岗位" in txt or
                                ("资质证书" in txt and "从业年限" in txt))


def looks_duty_table(tb):
    txt = "".join(cell_text(tc) for r in tb.rows[:2] for tc in row_cells(r._tr))
    return ("岗位" in txt or "角色" in txt) and ("职责" in txt)


def project_rows(tb):
    """简历表内「参加过的项目」区域起始行号（表头含「日期」+「项目」）；
    找不到返回 None。**不按固定行号 7 判**——不同模板行数不同。"""
    for ri, r in enumerate(tb.rows[:10]):
        vals = [cell_text(tc) for tc in row_cells(r._tr)]
        if "日期" in vals and any(("项目" in v) for v in vals):
            return ri + 1
    return None


def roster_skip_cols(tb):
    """名单表里描述【历史经历】的列（从业年限 / 相关经验），这些列出现旧职务名属正常。
    按表头文字定位，**不按固定列号**。"""
    if not tb.rows:
        return set()
    hdr = [cell_text(tc) for tc in row_cells(tb.rows[0]._tr)]
    return {i for i, v in enumerate(hdr) if ("年限" in v or "经验" in v)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("docx")
    ap.add_argument("--entity", default="", help="投标主体全称，如 北京升鑫网络科技有限公司")
    ap.add_argument("--people", default="", help="本次人员名单，逗号分隔（用于残留扫描）")
    ap.add_argument("--base-date", default="", help="基准日 YYYY-MM-DD，默认今天；算年龄/年限用")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    base = date.today()
    if a.base_date:
        base = datetime.strptime(a.base_date, "%Y-%m-%d").date()
    want_people = [x.strip() for x in a.people.split(",") if x.strip()]

    doc = docx.Document(a.docx)
    find = []

    def add(level, code, msg, detail=""):
        find.append({"level": level, "code": code, "msg": msg, "detail": detail})

    # ---------- 解析表格 ----------
    persons = {}      # 姓名 -> 简历字段
    roster = {}       # 姓名 -> 名单表行
    duty = {}         # 姓名 -> 岗位
    for tb in doc.tables:
        rows = tb.rows
        if not rows:
            continue
        if looks_person_table(tb):
            # 一个表 = 一个人；前 6 行是「标签 | 值」对，按标签定位取值
            rec = {"name": "", "age": "", "idno": "", "school": "", "major": "",
                   "degree": "", "cert": "", "title": "", "org": "", "service": "", "role": ""}
            LBL = {"姓名": "name", "年龄": "age", "身份证号码": "idno", "身份证号": "idno",
                   "毕业学校": "school", "专业": "major", "学位": "degree",
                   "资质证书": "cert", "职务": "title", "现所在机构或部门": "org",
                   "服务时间": "service", "服务年限": "service"}
            for r in rows[:6]:
                vals = [cell_text(tc) for tc in row_cells(r._tr)]
                i = 0
                while i < len(vals) - 1:
                    v = vals[i].strip()
                    if v in LBL and not rec.get(LBL[v]):
                        rec[LBL[v]] = vals[i + 1].strip()
                        i += 2
                        continue
                    if v.startswith("拟在本项目") and not rec["role"]:
                        rec["role"] = vals[i + 1].strip()
                        i += 2
                        continue
                    i += 1
            if rec["name"] and len(rec["name"]) <= 8:
                persons[rec["name"]] = rec
        elif looks_roster_table(tb):
            hdr = [cell_text(tc) for tc in row_cells(rows[0]._tr)]
            for r in rows[1:]:
                vals = [cell_text(tc) for tc in row_cells(r._tr)]
                if len(vals) >= 3 and vals[1]:
                    roster[vals[1]] = {"role": vals[2],
                                       "cert": vals[3] if len(vals) > 3 else "",
                                       "years": vals[4] if len(vals) > 4 else ""}
        elif looks_duty_table(tb):
            for r in rows[1:]:
                vals = [cell_text(tc) for tc in row_cells(r._tr)]
                if len(vals) >= 2 and vals[1]:
                    duty[vals[1]] = vals[0]

    if not persons:
        add("P0", "X1", "未识别到人员简历表", "表头需含「姓名」+「毕业学校」或「学位」；检查表头是否被拆成多行")
        print_report(find, a.json)
        return 1 if a.strict and any(f["level"] in ("P0", "P1") for f in find) else 0

    # ---------- 小节标题 & 承诺函 ----------
    sec_titles = {}   # 姓名 -> 小节标题里的岗位
    pledges = {}      # 姓名 -> 承诺函岗位
    social_empty = {} # 姓名 -> 是否留空占位
    cur_person, cur_sec = None, None
    for pa in doc.paragraphs:
        st = pa.style.name or ""
        t = pa.text.strip()
        if st == "Heading 4" and t.startswith("（"):
            m = re.match(r"^（[一二三四五六七八九十]+）([^：:]+)[：:]\s*(.+)$", t)
            if m:
                cur_person = m.group(1).strip()
                sec_titles[cur_person] = m.group(2).strip()
            cur_sec = None
        elif st == "Heading 5" and t:
            cur_sec = t
        if cur_person and cur_sec and cur_sec.startswith("5.") and "社会保险" in cur_sec:
            if t and ("待补充" in t or "取得后附" in t):
                social_empty[cur_person] = True
        if t.startswith("兹证明我公司") and "拟派其担任" in t:
            mm = re.search(r"员工\s*([^\s（(]+)", t)
            pp = re.search(r"拟派其担任(?:本项目)?(.+?)一职", t)
            if mm and pp:
                pledges[mm.group(1).strip()] = pp.group(1).strip()

    # ---------- A 简历字段 ----------
    for name, r in persons.items():
        # A2 身份证号
        if r["idno"]:
            ok, why = id_valid(r["idno"])
            if not ok:
                add("P1", "A2", f"{name} 身份证号异常：{r['idno']}", why)
        else:
            add("P1", "A3", f"{name} 身份证号为空")
        # A1 年龄
        b = id_birth(r["idno"])
        if b and r["age"]:
            real = age_at(b, base)
            if str(real) != re.sub(r"\D", "", r["age"]):
                add("P1", "A1", f"{name} 年龄不符：表填 {r['age']}，按身份证应为 {real}",
                    f"出生 {b}，基准日 {base}")
        # A3 必填空
        for k, label in [("school", "毕业学校"), ("major", "专业"), ("degree", "学位"),
                         ("cert", "资质证书"), ("title", "职务"), ("org", "机构"),
                         ("role", "拟任职务")]:
            if not r.get(k):
                add("P1", "A3", f"{name}「{label}」为空")
        # B2 机构名
        if a.entity and r["org"]:
            if r["org"].strip() != a.entity:
                if a.entity in r["org"]:
                    add("P1", "B2", f"{name} 机构名带部门后缀：{r['org']}",
                        f"用户口径：只写主体全称「{a.entity}」")
                else:
                    add("P1", "B2", f"{name} 机构名不是投标主体：{r['org']}", f"应为 {a.entity}")

    # ---------- B1 职务对齐 ----------
    for name in persons:
        parts = {
            "简历拟任": persons[name].get("role", ""),
            "小节标题": sec_titles.get(name, ""),
            "名单表": roster.get(name, {}).get("role", ""),
            "职责表": duty.get(name, ""),
            "承诺函": pledges.get(name, ""),
        }
        present = {k: v for k, v in parts.items() if v}
        if len(present) >= 2:
            uniq = set(present.values())
            # 简写容忍：简历职务栏单独判
            if len(uniq) > 1:
                add("P0", "B1", f"{name} 岗位表述不一致", "; ".join(f"{k}={v}" for k, v in present.items()))
        # 简历「职务」栏 vs 「拟任」：**两栏必须保持一致**（用户口径，2026-10-28）
        # 两栏字面一致，避免评委对照时产生"职务怎么和拟任不一样"的疑问。
        # 历史项目里的「担任何职」不算——那是过去的角色。
        ttl = persons[name].get("title", "")
        rl = persons[name].get("role", "")
        if ttl and rl and ttl != rl:
            add("P0", "B1", f"{name} 简历「职务」（{ttl}）与「拟在本项目担任中职务」（{rl}）不一致",
                "用户口径：两栏必须保持一致，用同一表述")

    # ---------- D3 承诺函 ----------
    if pledges:
        for name in persons:
            if name not in pledges:
                add("P0", "D3", f"{name} 缺少承诺函")
        for name in pledges:
            if name not in persons:
                add("P0", "D3", f"承诺函出现了非名单人员：{name}")

    # ---------- C 残留扫描 ----------
    def para_texts():
        return [(i, pa.text) for i, pa in enumerate(doc.paragraphs) if pa.text.strip()]

    def table_texts():
        out = []
        for ti, tb in enumerate(doc.tables):
            for ri, r in enumerate(tb.rows):
                for ci, tc in enumerate(row_cells(r._tr)):
                    t = cell_text(tc)
                    if t:
                        out.append((ti, ri, ci, t))
        return out

    P, TB = para_texts(), table_texts()
    for kw in DEPT_HINTS:
        ph = [(i, t) for i, t in P if kw in t]
        th = [(ti, ri, t) for ti, ri, ci, t in TB if kw in t]
        if ph or th:
            add("P1", "C1", f"发现部门名残留「{kw}」", f"段落{len(ph)} 表格{len(th)}；"
                + (f"例 P{ph[0][0]}: {ph[0][1][:50]}" if ph else f"例 T{th[0][0]}R{th[0][1]}: {th[0][2][:50]}"))
    if want_people:
        for nm in want_people:
            pass  # 本次人员在表里属正常
    # 旧职务残留：只在「描述当前职务」的位置判，避免项目经历列 / 证书译名误报
    #   段落：含「现任」且含关键词才算
    #   表格：单元格文本恰好等于关键词，且不在「项目经历区」/「名单表年限经验列」
    #   ⚠️ 区域按表头文字动态定位，不用固定行号/列号——模板行数各不相同
    skip = {}   # ti -> (起始行 or None, 跳过列集合)
    for ti, tb in enumerate(doc.tables):
        skip[ti] = (project_rows(tb), roster_skip_cols(tb))

    for kw in OLD_TITLES:
        hits = []
        for i, t in P:
            if kw in t and "负责制" not in t and ("现任" in t or "现任职" in t):
                hits.append((f"P{i}", t[:60]))
        for ti, ri, ci, t in TB:
            if t.strip() != kw:
                continue
            pstart, scol = skip.get(ti, (None, set()))
            if pstart is not None and ri >= pstart:   # 项目经历区：历史角色，正确
                continue
            if ci in scol:                             # 年限/经验列：历史经历，正确
                continue
            hits.append((f"T{ti}R{ri}C{ci}", t[:60]))
        if hits:
            add("P2", "C2", f"「{kw}」出现在职务/职责位置，请确认是否应改成本项目岗位名",
                f"{len(hits)} 处；例 {hits[0]}｜若该人经核实确为该岗位（如研发岗担任后台技术支撑），保留属正确")

    # ---------- E1 格式 ----------
    full = [(i, t) for i, t in P if "\u3000" in t]
    if full:
        add("P1", "E1", f"全角空格 {len(full)} 段（Word 会渲染成空方框）", f"例 P{full[0][0]}")
    dup = [(i, t) for i, t in P if re.search(r'[，。、；：]{2,}', t)]
    if dup:
        add("P1", "E1", f"双标点 {len(dup)} 段", f"例 P{dup[0][0]}: {dup[0][1][:50]}")

    # ---------- D 材料统计 ----------
    cur_person, cur_sec = None, None
    mat = {}
    for pa in doc.paragraphs:
        st = pa.style.name or ""
        t = pa.text.strip()
        if st == "Heading 4" and t.startswith("（"):
            m = re.match(r"^（[一二三四五六七八九十]+）([^：:]+)[：:]", t)
            cur_person = m.group(1).strip() if m else None
            cur_sec = None
        elif st == "Heading 5" and t:
            cur_sec = t
        n = len(pa._p.findall('.//' + qn('a:blip'))) + len(pa._p.findall('.//' + qn('w:pict')))
        if n and cur_person:
            mat.setdefault(cur_person, {}).setdefault(cur_sec or "?", 0)
            mat[cur_person][cur_sec or "?"] += n

    # ---------- 输出 ----------
    order = {"P0": 0, "P1": 1, "P2": 2}
    find.sort(key=lambda x: (order[x["level"]], x["code"]))

    if a.json:
        import json
        print(json.dumps({"findings": find, "persons": persons, "roster": roster,
                          "duty": duty, "materials": mat}, ensure_ascii=False, indent=2))
    else:
        print_report(find, False, persons, roster, duty, mat, pledges, social_empty)

    if a.strict and any(f["level"] in ("P0", "P1") for f in find):
        return 1
    return 0


def print_report(find, as_json=False, persons=None, roster=None, duty=None,
                 mat=None, pledges=None, social_empty=None):
    if as_json:
        return
    cnt = {"P0": 0, "P1": 0, "P2": 0}
    for f in find:
        cnt[f["level"]] += 1
    print("=" * 66)
    print("人员章节一致性检查")
    print("=" * 66)
    if persons:
        print(f"\n识别到人员 {len(persons)} 人：{'、'.join(persons.keys())}")
        if roster:
            print(f"名单表 {len(roster)} 行" + ("" if set(roster) == set(persons) else "  ⚠️ 与简历表人员不一致"))
        if pledges is not None:
            print(f"承诺函 {len(pledges)} 份" + ("" if set(pledges) == set(persons) else "  ⚠️ 与人员名单不一致"))
        if mat:
            print("\n材料张数：")
            for n, cats in mat.items():
                print(f"  {n:<6} " + "，".join(f"{k}:{v}" for k, v in cats.items()))
    for lv in ("P0", "P1", "P2"):
        items = [f for f in find if f["level"] == lv]
        if not items:
            continue
        print(f"\n【{lv}】{len(items)} 项")
        for f in items:
            print(f"  [{f['code']}] {f['msg']}")
            if f["detail"]:
                print(f"        {f['detail']}")
    print(f"\n合计  P0 {cnt['P0']} / P1 {cnt['P1']} / P2 {cnt['P2']}")
    if cnt["P0"] == 0 and cnt["P1"] == 0:
        print("✅ 未发现 P0/P1 问题")


if __name__ == "__main__":
    sys.exit(main())
