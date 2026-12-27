"use strict";

const industry = document.querySelector("#industry");
const buying = document.querySelector("#buying");
const rows = document.querySelectorAll("[data-selected]");

function screenSamples() {
  const names = [];
  for (const row of rows) {
    const [name, change, sector, closing, verdict] = row.children;
    const pct = cell => Number.parseFloat(cell.textContent);
    const beatsIndustry = pct(change) > pct(sector);
    const netBuying = closing.textContent.startsWith("+");
    const excluded = industry.checked && !beatsIndustry ? "没跑赢行业"
      : buying.checked && !netBuying ? "尾盘净卖出" : "";
    const passed = industry.checked && buying.checked ? "两项都符合"
      : industry.checked ? "跑赢行业" : buying.checked ? "尾盘净买入" : "通过初筛";
    row.dataset.selected = excluded ? "no" : "yes";
    verdict.textContent = excluded ? "排除 · " + excluded : "入选 · " + passed;
    if (!excluded) names.push(name.textContent);
  }
  document.querySelector("#team output").value = "入选 " + names.length + " 只　" + names.join("、");
}
industry.addEventListener("change", screenSamples);
buying.addEventListener("change", screenSamples);
document.querySelector("#restore").addEventListener("click", () => {
  industry.checked = buying.checked = true;
  screenSamples();
});

const byId = id => document.getElementById(id);

function showSection() {
  const section = ["#personal", "#research", "#team"].includes(location.hash) ? location.hash : "#personal";
  for (const article of document.querySelectorAll("article")) article.hidden = "#" + article.id !== section;
  for (const link of document.querySelectorAll("nav a")) {
    if (link.hash === section) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", showSection);
showSection();

function element(tag, text, className = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = className;
  return node;
}

function sparkline(values) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 116 36");
  svg.setAttribute("aria-hidden", "true");
  const min = Math.min(...values);
  const scale = Math.max(...values) - min;
  // Align the latest close on the right of the same 20-session axis for every stock.
  const offset = 20 - values.length;
  const points = values.map((v, i) => [
    2 + (offset + i) * 112 / 19, scale ? 32 - (v - min) * 28 / scale : 18
  ].join(","));
  const line = document.createElementNS(svg.namespaceURI, "polyline");
  line.setAttribute("points", points.join(" "));
  svg.append(line);
  return svg;
}

const sign = n => n > 0 ? "+" : "";
function thresholdText(value, comparison, limit, suffix, prefix = "") {
  if (value == null) return "—";
  const rounded = value.toFixed(2);
  if (rounded === limit && comparison) prefix = comparison > 0 ? ">" : "<";
  return prefix + rounded + suffix;
}
const price = new Intl.NumberFormat("zh-CN", {minimumFractionDigits:2, maximumFractionDigits:6});
const trend = byId("trend");
const breakout = byId("breakout");
let daily = null;

function drawDaily() {
  const results = byId("dailyResults");
  results.replaceChildren();
  byId("dailyCount").value = "";
  if (!daily) return;
  const columns = element("div", "", "quotes columns");
  for (const title of ["股票", "近 20 日收盘", "收盘价", "当日涨幅", "成交量 / 前 5 日均量", "筛选结果"]) {
    columns.append(element("span", title));
  }
  const chosen = trend.checked || breakout.checked;
  const sorted = daily.rows.map(row => {
    const tests = [];
    if (breakout.checked) tests.push([row.breakout.passed, "放量上涨"]);
    if (trend.checked) tests.push([row.trend.passed, "均线"]);
    const missing = tests.some(([passed]) => passed === null);
    const failed = tests.filter(([passed]) => passed === false).map(([, label]) => label);
    const status = !chosen ? "未筛选" : missing ? "数据不足" : failed.length === 2 ? "两项未过"
      : failed.length ? failed[0] + "未过" : "入选";
    return {row, status};
  }).sort((a, b) => Number(b.status === "入选") - Number(a.status === "入选"));
  const matches = sorted.filter(item => item.status === "入选").length;
  byId("dailyCount").value = (chosen ? "入选 " + matches + " 只  /  " : "") + "共 " + sorted.length + " 只";
  results.append(columns);
  for (const {row, status} of sorted) {
    const item = element("details", "", "stock");
    const brief = element("summary", "", "quotes");
    const label = element("b", row.name || row.code);
    label.append(element("small", row.name ? row.code : row.date));
    const graph = element("span", "", "spark");
    if (row.prices.length > 1) graph.append(sparkline(row.prices));
    const latest = row.date === daily.date;
    brief.append(label, graph, element("span", latest ? price.format(row.close) : "—", "close"),
      element("span", thresholdText(row.changePct, row.changeVsLimit, "2.00", "%", sign(row.changePct)), "pct"),
      element("span", thresholdText(row.volumeRatio, row.volumeVsLimit, "1.50", " 倍"), "ratio"),
      element("b", status, "status"));
    const averages = row.averages.map(value => value ?? "—").join(" / ");
    item.classList.toggle("match", status === "入选");
    item.append(brief, element("p", "最近记录 " + row.date + "　5 / 10 / 20 日均价　" + averages),
      element("p", "放量上涨　" + row.breakout.reason), element("p", "均线多头　" + row.trend.reason));
    results.append(item);
  }
}

for (const input of [breakout, trend]) input.addEventListener("change", drawDaily);
function displayDaily(data, source) {
  daily = data;
  byId("dailySource").textContent = data ? source + "　·　截至 " + data.date : "";
  byId("hint").textContent = !data ? "" : source === "虚构日线" ?
    "试试取消「放量上涨」，看哪只股票重新入选。点开任意一行可查看两项判断依据。" :
    "点开每只股票查看具体原因。比较基于文件中的记录，请核实日期连续、价格口径一致。";
  drawDaily();
}

function money(n) {
  if (n == null) return "数据不足";
  const large = Math.abs(n) >= 10000 && Number.isInteger(n / 100);
  return sign(n) + (large ? n / 10000 : n).toLocaleString("zh-CN", {maximumFractionDigits:2}) + (large ? " 万元" : " 元");
}

function displayFlow(data, source) {
  const results = byId("flowResults");
  results.replaceChildren();
  byId("flowSource").textContent = data ? [source, data.code, data.date, data.count + " 笔"].join("　·　") : "";
  if (!data) return;
  const stats = element("div", "", "metrics");
  for (const [key, title] of [["net", "全部记录净额"], ["big", "其中单笔 ≥ 30 万元"],
                                ["prev", "14:50 至 14:55 前"], ["last", "14:55 至 15:00"]]) {
    const cell = element("div", title);
    cell.append(element("strong", money(data[key])));
    stats.append(cell);
  }
  let note;
  if (data.tail == null) note = "两个时段的记录不全，无法核对尾盘买卖力量。";
  else if (data.prev < 0 && data.last > 0 && data.tail < 0) note = "最后五分钟转为净买入，仍未抵消前五分钟的净卖出。";
  else note = data.tail < 0 ? "这十分钟主动卖出更多。" : data.tail > 0 ? "这十分钟主动买入更多。" : "这十分钟主动买卖金额相等。";
  results.append(stats, element("h2", "尾盘十分钟净额　" + money(data.tail)), element("p", note));
}

// Forget the previous result immediately, including when a later file fails validation.
function wireImport(prefix, api, render, sampleLabel, fileLabel) {
  const input = byId(prefix + "File");
  const error = byId(prefix + "Error");
  const dateHint = element("p", "", "error");
  dateHint.id = prefix + "DateHint";
  dateHint.setAttribute("role", "status");
  error.after(dateHint);
  let serial = 0;
  function reset() {
    serial++;
    error.hidden = dateHint.hidden = true;
    input.value = "";
    render(api.screen(api.sample), sampleLabel);
  }
  byId(prefix + "Reset").addEventListener("click", () => {
    if (prefix === "daily") trend.checked = breakout.checked = true;
    reset();
  });
  input.addEventListener("change", async () => {
    const file = input.files[0];
    if (!file) return;
    input.value = "";
    const current = ++serial;
    render(null);
    error.hidden = dateHint.hidden = true;
    try {
      if (file.size > Watchlist.maxBytes) throw new Error("文件超过 2 MiB，请拆分后重试。");
      const text = await file.text();
      if (current !== serial) return;
      const data = api.screen(text);
      render(data, fileLabel);
      const today = new Date(Date.now() + 8 * 60 * 60 * 1000).toISOString().slice(0, 10);
      if (data.date > today) {
        dateHint.textContent = "文件日期 " + data.date + " 晚于北京时间当天（" + today
          + "）。已按文件计算，请核对日期或确认这是模拟数据。";
        dateHint.hidden = false;
      }
    } catch (err) {
      if (current !== serial) return;
      render(null);
      error.textContent = "导入失败。" + err.message;
      error.hidden = false;
    }
  });
  reset();
}
wireImport("daily", Watchlist, displayDaily, "虚构日线", "导入的日线");
wireImport("flow", Closing, displayFlow, "虚构逐笔", "导入的逐笔");

// Browsers can restore checkbox state just after pageshow.
window.addEventListener("pageshow", () => {
  setTimeout(() => {
    screenSamples();
    drawDaily();
  }, 0);
});
