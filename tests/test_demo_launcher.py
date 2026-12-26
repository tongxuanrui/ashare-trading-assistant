"""Exercise the small offline demo from a fresh source directory."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]


class DemoLauncherTests(unittest.TestCase):
    def setUp(self):
        self.parent = Path(self.enterContext(TemporaryDirectory()))
        self.project = self.parent / "A 股 & sample"
        for package in ("ashare_assistant", "trade_review"):
            (self.project / package).mkdir(parents=True)
            for module in (ROOT / package).glob("*.py"):
                shutil.copyfile(module, self.project / package / module.name)
        stylesheet = Path("ashare_assistant/report.css")
        shutil.copyfile(ROOT / stylesheet, self.project / stylesheet)
        (self.project / "examples").mkdir()
        for name in ("signals.csv", "receipts.csv"):
            shutil.copyfile(ROOT / "examples" / name, self.project / "examples" / name)
        self.output = self.project / "var" / "sample-review.html"

    def check_report(self):
        content = self.output.read_text(encoding="utf-8")
        for expected in ("内置虚构数据", "+27.50", "缺少成交回执"):
            self.assertIn(expected, content)
        self.assertNotIn("历史信号回看", content)

    def test_review_only_without_site_packages_or_market_files(self):
        subprocess.run(
            [sys.executable, "-E", "-S", "-B", "-X", "utf8", "-m", "ashare_assistant",
             "demo", "--review-only", "--html", "var/sample-review.html"],
            cwd=self.project, check=True, timeout=20, capture_output=True,
        )
        self.check_report()

    @unittest.skipUnless(os.name == "nt", "Windows batch launcher")
    def test_windows_launcher_from_outside_project_and_failed_rerun(self):
        launcher = self.project / "start-demo.cmd"
        shutil.copyfile(ROOT / launcher.name, launcher)

        def launch():
            return subprocess.run(
                [str(launcher), "--no-browser"], cwd=self.parent, stdin=subprocess.DEVNULL,
                capture_output=True, timeout=25,
            )

        result = launch()
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        self.check_report()
        self.assertFalse((self.parent / "var").exists())

        previous = self.output.read_bytes()
        (self.project / "examples" / "signals.csv").write_text("bad header\n", encoding="utf-8")
        failed = launch()
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn(b"Could not create", failed.stdout)
        self.assertEqual(self.output.read_bytes(), previous)
