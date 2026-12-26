"""Keep the browser-ready examples in sync with the offline commands."""

from hashlib import sha256
from pathlib import Path
import sys

import pytest

from ashare_assistant.__main__ import main
from examples import flow_review, opening_review


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.mark.parametrize("page,run,args", [
    ("opening.html", opening_review.main, []),
    ("stock.html", main, ["stock", "--input", str(EXAMPLES / "stock.json")]),
    ("flow.html", flow_review.main, []),
    ("review.html", main, ["demo", "--review-only"]),
])
def test_offline_report_matches_command(page, run, args, monkeypatch, tmp_path):
    output = tmp_path / page
    monkeypatch.setattr(sys, "argv", [run.__module__, *args, "--html", str(output)])
    assert run() in (None, 0)
    generated = output.read_text(encoding="utf-8")
    if page == "review.html":
        # The ZIP contains LF CSVs. A Windows clone may have CRLF instead.
        # Compare the actual input fingerprints after normalizing just the line endings.
        for filename in ("signals.csv", "receipts.csv"):
            data = (EXAMPLES / filename).read_bytes()
            local = sha256(data).hexdigest()
            archive = sha256(data.replace(b"\r\n", b"\n")).hexdigest()
            assert local in generated
            generated = generated.replace(local, archive)

    bundled = (EXAMPLES / "reports" / page).read_text(encoding="utf-8")
    assert bundled == generated
    assert "虚构" in bundled
    assert not any(token in bundled.lower() for token in ("<script", "http:", "https:", "file:"))
