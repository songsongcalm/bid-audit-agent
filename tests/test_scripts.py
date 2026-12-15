#!/usr/bin/env python3
"""本地正反向测试：只依赖标准库，直接跑 skill 内确定性审核脚本。

运行：python3 tests/test_scripts.py
覆盖：错别字/标点（含疫苗库恒等条目回归）、正偏离（只认正偏离行）、
      无出处（OK/SUSPECT）、冗余（单稿/两版 diff）、报告模板 assets 存在性。
被测脚本位于 skills/bidding-tendering/scripts/（仓库不再冗余存放顶层副本）。
服务层（OctoBus 10 个方法）的端到端测试见 tests/test_octobus_methods.cjs。
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "bidding-tendering"
PY = sys.executable


def run_script(script, *args):
    return subprocess.run(
        [PY, str(SKILL / "scripts" / script), *map(str, args)],
        capture_output=True, text=True, encoding="utf-8",
    )


class CheckTyposTest(unittest.TestCase):
    def _scan(self, text):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "bid.txt"
            out = Path(d) / "out.json"
            src.write_text(text, encoding="utf-8")
            r = run_script("check_typos.py", src, "--out", out)
            data = json.loads(out.read_text(encoding="utf-8"))
            return r.returncode, data

    def test_positive_vaccine_and_punctuation(self):
        code, data = self._scan("本次投标采用布署方案，，请核对。")
        self.assertEqual(code, 1)
        hits = [f["hit"] for f in data["findings"]]
        self.assertIn("布署→部署", hits)
        self.assertIn("，，", hits)
        self.assertGreaterEqual(data["total"], 2)

    def test_negative_identity_vaccine_removed(self):
        """回归：疫苗库曾有 “增值税→增值税” 恒等条目，会把所有正常 “增值税” 误报。"""
        code, data = self._scan("报价包含增值税，税率按国家规定执行。")
        self.assertEqual(code, 0)
        self.assertEqual(data["total"], 0, data["findings"])

    def test_positive_wrong_variant_still_caught(self):
        code, data = self._scan("请开具增殖税专用发票。")
        self.assertEqual(code, 1)
        self.assertTrue(any(f["hit"] == "增殖税→增值税" for f in data["findings"]))

    def test_positive_duplicate_char(self):
        code, data = self._scan("提供了完整方案案，请审阅。")
        self.assertEqual(code, 1)
        self.assertTrue(any(f["type"] == "①衍字" and f["hit"] == "案案"
                            for f in data["findings"]))


class PositiveDeviationTest(unittest.TestCase):
    def _scan(self, text):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "bid.txt"
            out = Path(d) / "pos.json"
            src.write_text(text, encoding="utf-8")
            r = run_script("check_positive_deviation.py", src, "--json", out)
            return r.returncode, json.loads(out.read_text(encoding="utf-8"))

    def test_positive_positive_deviation_row(self):
        line = "1 | 并发连接数、吞吐量 | 并发连接数、吞吐量、响应时延 | 正偏离"
        code, data = self._scan(line)
        self.assertEqual(code, 1)
        self.assertEqual(len(data["rows"]), 1)
        row = data["rows"][0]
        self.assertEqual(row["rfp_n"], 2)
        self.assertEqual(row["bid_n"], 3)
        self.assertEqual(row["extra_params"], ["响应时延"])

    def test_negative_negative_or_no_deviation_rows(self):
        text = "\n".join([
            "1 | 并发连接数、吞吐量 | 并发连接数 | 负偏离",
            "2 | 并发连接数 | 并发连接数 | 无偏离",
            "3 | 并发连接数 | 并发连接数 | 不满足（正偏离）",
            "我方技术指标优于招标要求。",
        ])
        code, data = self._scan(text)
        self.assertEqual(code, 0)
        self.assertEqual(data["rows"], [])


class UnsourcedTermsTest(unittest.TestCase):
    def _scan(self, doc_text, tender_text):
        with tempfile.TemporaryDirectory() as d:
            doc = Path(d) / "doc.txt"
            tender = Path(d) / "tender.txt"
            doc.write_text(doc_text, encoding="utf-8")
            tender.write_text(tender_text, encoding="utf-8")
            r = run_script("check_unsourced_terms.py", "--doc", doc, "--tender", tender, "--json")
            data = json.loads(r.stdout)
            return r.returncode, data

    def test_positive_suspect_terms(self):
        code, data = self._scan(
            "建立台账机制，故障响应及时率不低于99%。",
            "招标要求：提供运维服务，响应及时。",
        )
        self.assertEqual(code, 2)
        sus = [r["word"] for r in data["rows"] if r["verdict"] == "SUSPECT"]
        self.assertIn("台账", sus)
        self.assertIn("机制", sus)
        self.assertIn("及时率", sus)

    def test_negative_terms_found_in_tender(self):
        code, data = self._scan(
            "建立台账机制，承诺响应及时率不低于99%。",
            "招标要求：提供台账，建立机制，考核响应及时率。",
        )
        self.assertEqual(code, 0)
        self.assertEqual(data["suspect"], 0)
        self.assertTrue(all(r["verdict"] == "OK" for r in data["rows"]))


class RevisionDiffTest(unittest.TestCase):
    def _run(self, *args):
        with tempfile.TemporaryDirectory() as d:
            cur = Path(d) / "cur.txt"
            out = Path(d) / "out.json"
            argv = list(args)
            if "--cur" in argv:
                cur.write_text(argv[argv.index("--cur") + 1], encoding="utf-8")
                argv[argv.index("--cur") + 1] = str(cur)
            if "--prev" in argv:
                prev = Path(d) / "prev.txt"
                prev.write_text(argv[argv.index("--prev") + 1], encoding="utf-8")
                argv[argv.index("--prev") + 1] = str(prev)
            argv += ["--json", str(out)]
            r = run_script("check_revision_diff.py", *argv)
            return r.returncode, json.loads(out.read_text(encoding="utf-8"))

    def test_positive_solo_duplicate_word(self):
        code, data = self._run("--cur", "本项目将提供完整方案方案。", "--solo")
        self.assertEqual(code, 1)
        self.assertTrue(any(h["kind"] == "词重复" for h in data["hits"]))

    def test_negative_short_sentence_unchanged(self):
        code, data = self._run("--cur", "本项目将提供完整方案。", "--solo")
        self.assertEqual(code, 0)
        self.assertEqual(data["hits"], [])

    def test_diff_paragraph_delete(self):
        prev = "第一章 项目概述与总体实施方案说明。\n第二章 服务承诺与响应方案说明。"
        cur = "第二章 服务承诺与响应方案说明。"
        code, data = self._run("--prev", prev, "--cur", cur)
        self.assertEqual(code, 1)
        self.assertTrue(any(h["kind"] == "整段删除" for h in data["hits"]))


class AssetsTest(unittest.TestCase):
    def test_report_templates_exist(self):
        for name in ("review-conclusion-template.md",
                     "review-report-template.html",
                     "review-report-baseline-20261109.html"):
            self.assertTrue((SKILL / "assets" / name).is_file(),
                            f"缺少模板 {SKILL / 'assets' / name}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
