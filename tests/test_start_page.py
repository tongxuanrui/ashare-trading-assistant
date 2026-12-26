"""The browser's fictional stock list must match the Python screen."""

from html.parser import HTMLParser
from pathlib import Path

from ashare_assistant.stock import build_stock_report
from examples.team_screen import sample_inputs, team_screen


ROOT = Path(__file__).resolve().parents[1]


class OfflinePage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.rows = []
        self.current = None
        self.ids = set()
        self.resources = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a":
            self.links.append(attrs["href"])
        if "id" in attrs:
            assert attrs["id"] not in self.ids
            self.ids.add(attrs["id"])
        if tag == "script":
            self.resources.append(attrs["src"])
        if tag == "link":
            self.resources.append(attrs["href"])
        if "data-selected" in attrs:
            self.current = []
            self.rows.append((attrs["data-selected"], self.current))

    def handle_data(self, data):
        if self.current is not None and data.strip():
            self.current.append(data.strip())

    def handle_endtag(self, tag):
        if tag == "div":
            self.current = None


def test_offline_page_and_python_screen_agree():
    page = OfflinePage()
    page.feed((ROOT / "start.html").read_text(encoding="utf-8"))
    anchors = {link[1:] for link in page.links if link.startswith("#")}
    assert anchors == {"personal", "research", "team"} and anchors <= page.ids
    files = sorted(link for link in page.links if not link.startswith("#"))
    assert files == [
        "examples/closing.csv",
        "examples/reports/flow.html", "examples/reports/opening.html",
        "examples/reports/review.html", "examples/reports/stock.html",
        "examples/watchlist.csv",
    ]
    assert page.resources == [
        "examples/start.css", "examples/watchlist.js", "examples/closing.js", "examples/start.js"
    ]
    assert all((ROOT / link).is_file() for link in files + page.resources)
    assert len(page.rows) == 3
    for (selected, cells), (snapshot, sector) in zip(page.rows, sample_inputs(), strict=True):
        report = build_stock_report(snapshot)
        result = team_screen(report, {(snapshot["date"], snapshot["code"]): sector})
        assert report["selection"]["status"] == "candidate"
        net = report["flow"]["net_10m"] / 10_000
        assert cells[:4] == [
            snapshot["name"], f'{snapshot["change_pct"]:+g}%', f"{sector:+g}%",
            f"{net:+g} 万元".replace("-", "−"),
        ]
        if result["team_result"] == "进入团队名单":
            assert selected == "yes" and cells[4].startswith("入选")
        else:
            reason = "没跑赢行业" if not result["checks"]["跑赢所属行业"] else "尾盘净卖出"
            assert selected == "no" and reason in cells[4]
