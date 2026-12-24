"""公開している集計表・図・分析結果が、測定記録から作った値と一致することを確認する。"""
import subprocess
import unittest
from pathlib import Path

import generate_report
from scripts import paired_analysis
from src.reporting.render import csv_text

ROOT = Path(__file__).resolve().parents[1]


class PublicReportTest(unittest.TestCase):
    def test_summary_matches_raw(self):
        items = {i["id"]: i for p in (ROOT / "datasets").glob("*.jsonl") for i in generate_report.lines(p)}
        folder = ROOT / "results/runs" / paired_analysis.MAIN
        runs = list(generate_report.load(folder, generate_report.read(folder / "manifest.json"), items))
        saved = (ROOT / "results/benchmark_summary.csv").read_text(encoding="utf-8")
        self.assertEqual(csv_text(runs).splitlines(), saved.splitlines())

    def test_readme_and_figure_match(self):
        self.assertEqual(paired_analysis.outdated(), [])

    def test_incomplete_pair_is_rejected(self):
        row = {"engine": "muse_off", "profile": "speed", "suite": "speed", "status": "ok"}
        with self.assertRaises(ValueError):
            list(paired_analysis.paired({"muse_off|speed|speed|x|1": row}, "speed", "speed"))
        rows = {"muse_off|x": row, "muse_on|x": {**row, "engine": "muse_on", "status": "timeout"}}
        with self.assertRaises(ValueError):
            list(paired_analysis.paired(rows, "speed", "speed"))

    def test_code_approval_is_not_shipped(self):
        # 自分で測り直した承認記録は手元にあってよい。Git に含めないことだけを確認する。
        result = subprocess.run(["git", "ls-files", "results/runs/*/approved.json"],
                                cwd=ROOT, capture_output=True, text=True)
        if result.returncode:
            self.skipTest("Git の管理下ではありません")
        self.assertEqual(result.stdout.splitlines(), [])

    def test_no_home_path_is_staged(self):
        # 新しい測定の記録にはユーザー名入りのパスが残る。公開前に置き換える。
        result = subprocess.run(["git", "grep", "--cached", "-lE", "/(Users|home)/[A-Za-z0-9._-]+/", "--",
                                 "results", "reports"], cwd=ROOT, capture_output=True, text=True)
        if result.returncode > 1:
            self.skipTest("Git の管理下ではありません")
        self.assertEqual(result.stdout.splitlines(), [])


if __name__ == "__main__":
    unittest.main()
