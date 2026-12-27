"""The browser's fictional stock list must match the Python screen."""

from html.parser import HTMLParser
from pathlib import Path
import shutil
import subprocess

import pytest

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


def test_browser_import_messages_thresholds_and_restored_filters():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is optional for the browser checks")
    script = r"""
        const assert = require("node:assert/strict");
        const nodes = new Map();
        class Element {
          children = [];
          checked = true;
          classList = {toggle() {}};
          addEventListener(event, fn) { this[event] = fn; }
          append(...items) { this.children.push(...items); }
          after(item) { nodes.set(item.id, item); }
          replaceChildren() { this.children = []; }
          setAttribute(name, value) { this[name] = value; }
          scrollTo() {}
        }
        function get(id) {
          if (!nodes.has(id)) nodes.set(id, new Element());
          return nodes.get(id);
        }
        global.window = new Element();
        global.location = {hash: "#personal"};
        global.document = {
          querySelector: get, querySelectorAll: () => [], getElementById: get,
          createElement: () => new Element(), createElementNS: () => new Element()
        };
        Date.now = () => Date.parse("2026-01-29T16:00:00Z");
        require("./examples/watchlist.js");
        require("./examples/closing.js");
        require("./examples/start.js");
        function load(prefix, csv) {
          const input = get(prefix + "File");
          input.files = [{text: async () => csv, size: csv.length}];
          return input.change();
        }
        (async () => {
          assert.match(get("dailyCount").value, /入选 1 只/);
          function chartPoints() {
            const graph = get("dailyResults").children[1].children[0].children[1];
            return graph.children[0].children[0].points.split(" ");
          }
          const full = chartPoints();
          assert.equal(full.length, 20);
          assert.match(full[0], /^2,/);
          assert.match(full.at(-1), /^114,/);
          window.pageshow();
          get("breakout").checked = false;
          await new Promise(resolve => setTimeout(resolve, 0));
          assert.match(get("dailyCount").value, /入选 2 只/);
          get("trend").checked = false;
          get("breakout").checked = true;
          const history = "code,date,close,volume\n" + [23,26,27,28,29].map(d =>
            "000001,2026-01-" + d + ",10,100\n").join("");
          for (const [last, expected] of [
            ["10.200001,150.000001", [">2.00%", ">1.50 倍", "入选"]],
            ["10.2,150", ["+2.00%", "1.50 倍", "放量上涨未过"]],
            ["10.199999,149.999999", ["<2.00%", "<1.50 倍", "放量上涨未过"]]
          ]) {
            await load("daily", history + "000001,2026-01-30," + last);
            const summary = get("dailyResults").children[1].children[0];
            assert.deepEqual(summary.children.slice(3).map(n => n.textContent), expected);
            const short = chartPoints();
            assert.equal(short.length, 6);
            assert.equal(short[0].split(",")[0], full[14].split(",")[0]);
            assert.match(short.at(-1), /^114,/);
            assert.ok(get("dailyDateHint").hidden);
          }
          for (const [prefix, csv] of [
            ["daily", history + "000001,2026-02-02,10,120"],
            ["flow", Closing.sample.replaceAll("2026-01-08", "2026-02-02")]
          ]) {
            await load(prefix, csv);
            const hint = get(prefix + "DateHint");
            assert.ok(!hint.hidden && get(prefix + "Error").hidden);
            assert.match(hint.textContent, /2026-02-02 晚于北京时间当天（2026-01-30）/);
            assert.ok(get(prefix + "Results").children.length);
            get(prefix + "Reset").click();
            assert.ok(hint.hidden);
          }
        })().catch(err => {console.error(err); process.exitCode = 1;});
    """
    result = subprocess.run(
        [node, "-e", script], cwd=ROOT, capture_output=True, encoding="utf-8", timeout=15,
    )
    assert result.returncode == 0, result.stderr
