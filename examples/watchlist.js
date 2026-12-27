// Local CSV only. Keep the example inline so file:// does not require fetch.
(() => {
  "use strict";
  const maxBytes = 2 * 1024 * 1024;

  // One record per line. Accept quoted commas and escaped quotes, not multiline fields.
  function parseCSV(text, required, optional = []) {
    if (typeof text !== "string") throw new Error("请提供 CSV 文本。");
    if (text.length > maxBytes || new TextEncoder().encode(text).length > maxBytes) {
      throw new Error("CSV 文件不能超过 2 MiB。");
    }
    if (/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f\u202a-\u202e\u2066-\u2069\ufffd]/.test(text)) {
      throw new Error("CSV 有异常字符，请用 UTF-8 编码保存。");
    }
    const lines = text.trim().split(/\r\n?|\n/, 50002);
    if (lines.length > 50001) throw new Error("一次最多导入 50000 行数据。");
    const allowed = new Set([...required, ...optional]);
    function fields(line, n) {
      if (line.length > 4096) throw new Error("第 " + n + " 行超过 4096 个字符。");
      const source = line + ",";
      const field = /(?:[ \t]*"((?:[^"]|"")*)"[ \t]*|([^",]*)),/y;
      const result = [];
      while (field.lastIndex < source.length) {
        const m = field.exec(source);
        if (!m) throw new Error("第 " + n + " 行引号有误，每条记录请放在一行内。");
        result.push((m[1] === undefined ? m[2] : m[1].replace(/""/g, '"')).trim());
      }
      return result;
    }
    const columns = fields(lines[0], 1);
    if (new Set(columns).size !== columns.length || columns.some(c => !allowed.has(c))
        || required.some(c => !columns.includes(c))) {
      throw new Error("请检查表头，必需列为 " + required.join(",")
        + (optional.length ? "，可选列为 " + optional.join(",") : "") + "。列名不可重复。");
    }
    const rows = [];
    for (let i = 1; i < lines.length; i++) {
      if (!lines[i].trim()) continue;
      const values = fields(lines[i], i + 1);
      if (values.length !== columns.length) throw new Error("第 " + (i + 1) + " 行列数与表头不符。");
      rows.push(Object.fromEntries(columns.map((c, j) => [c, values[j]])));
    }
    if (!rows.length) throw new Error("CSV 中只有表头，请添加数据。");
    return rows;
  }

  // Compare exact millionths at strict thresholds, including 2.00% and 1.50x.
  function units(value, field) {
    const m = /^(\d{1,12})(?:\.(\d{1,6}))?$/.exec(value);
    if (!m || Number(value) <= 0) throw new Error(field + " 应为正数，最多 12 位整数和 6 位小数。");
    const fraction = (m[2] || "").replace(/0+$/, "");
    const canonical = String(Number(m[1])) + (fraction ? "." + fraction : "");
    if (String(Number(value)) !== canonical) throw new Error(field + " 数值精度过高，无法准确显示。");
    return BigInt(m[1] + (m[2] || "").padEnd(6, "0"));
  }

  // One value or an average over 5, 10 or 20 days. Scale before conversion
  // so large integer volumes do not acquire fractional shares in the result.
  function display(total, days = 1) {
    return Number((total * 100n / BigInt(days)) + "e-8");
  }

  // A 20-day average can need two more decimals than an input price.
  function averageText(total, days) {
    const digits = String(total * 100n / BigInt(days)).padStart(9, "0");
    return (digits.slice(0, -8) + "." + digits.slice(-8)).replace(/\.?0+$/, "");
  }

  const compare = (a, b) => a > b ? 1 : a < b ? -1 : 0;

  function summarize(code, history, dates) {
    const days = history.size;
    const bars = [...history.values()].sort((a, b) => a.date.localeCompare(b.date)).slice(-20);
    const last = bars[bars.length - 1];
    // Match each recent date against the whole file. A gap must not silently
    // turn a six-session comparison into a comparison with six arbitrary rows.
    let count = 0;
    while (count < bars.length && bars[bars.length - 1 - count].date === dates[count]) count++;
    const missing = n => count >= n ? null : ({
      passed: null,
      reason: count === 0 ? "数据只到 " + last.date + "，缺少最新日 " + dates[0] + " 的记录。"
        : "需要连续 " + n + " 日数据，最近只有 " + count + " 日"
          + (count < days ? "，缺少 " + dates[count] : "") + "。"
    });
    const sum = (rows, key) => rows.reduce((s, row) => s + row[key], 0n);
    const averages = [5, 10, 20].map(n =>
      count >= n ? averageText(sum(bars.slice(-n), "close"), n) : null);
    const [ma5, ma10, ma20] = averages.map(value => value == null ? null : Number(value));
    const result = {
      code, name: last.name, date: last.date, days,
      // Never bridge a missing session or present a stale chart as current.
      prices: bars.slice(bars.length - count).map(b => display(b.close)),
      close: display(last.close), volume: display(last.volume),
      ma5, ma10, ma20, averages,
      changePct: null, avgVolume5: null, volumeRatio: null,
      changeVsLimit: null, volumeVsLimit: null,
      trend: missing(20), breakout: missing(6)
    };
    if (count >= 20) {
      const five = sum(bars.slice(-5), "close");
      const ten = sum(bars.slice(-10), "close");
      const above10 = 2n * five > ten;
      const above20 = 2n * ten > sum(bars, "close");
      result.trend = {
        passed: above10 && above20,
        reason: !above10 ? "5 日均价未高于 10 日均价。"
          : !above20 ? "10 日均价未高于 20 日均价。" : "5 日均价高于 10 日，10 日又高于 20 日。"
      };
    }
    if (count >= 2) {
      const previous = bars[bars.length - 2].close;
      result.changePct = Number((last.close - previous) * 100n) / Number(previous);
      result.changeVsLimit = compare(last.close * 100n, previous * 102n);
      if (count >= 6) {
        const volume5 = sum(bars.slice(-6, -1), "volume");
        result.avgVolume5 = display(volume5, 5);
        result.volumeRatio = Number(last.volume * 5n) / Number(volume5);
        result.volumeVsLimit = compare(last.volume * 10n, volume5 * 3n);
        const rising = result.changeVsLimit > 0;
        const active = result.volumeVsLimit > 0;
        result.breakout = {
          passed: rising && active,
          reason: (rising ? "涨幅超过 2%" : "涨幅未超过 2%")
            + (active ? "，成交量超过" : "，成交量未超过") + "此前 5 日均量的 1.5 倍。"
        };
      }
    }
    return result;
  }

  function screen(text) {
    const records = parseCSV(text, ["code", "date", "close", "volume"], ["name"]);
    const stocks = new Map();
    const dates = new Set();
    for (const {code, date, close, volume, name = ""} of records) {
      if (!/^\d{6}$/.test(code)) throw new Error("code 应为六位数字，请保留开头的 0。");
      if (name.length > 60 || /[<>]|^[=+@-]/.test(name)) throw new Error(code + " 的名称无效。");
      const day = new Date(date + "T00:00:00Z");
      if (!/^(?!0000)\d{4}-\d{2}-\d{2}$/.test(date) || !Number.isFinite(day.getTime())
          || day.toISOString().slice(0, 10) !== date || [0, 6].includes(day.getUTCDay())) {
        throw new Error(code + " 的日期无效或为周末，请按 YYYY-MM-DD 填写交易日。");
      }
      if (!stocks.has(code)) stocks.set(code, new Map());
      if (stocks.size > 500) throw new Error("一次最多筛选 500 只股票。");
      const history = stocks.get(code);
      const label = code + " " + date;
      if (history.has(date)) throw new Error(label + " 的日线重复。");
      history.set(date, {date, name, close: units(close, label + " 收盘价"), volume: units(volume, label + " 成交量")});
      dates.add(date);
    }
    const recent = [...dates].sort().reverse().slice(0, 20);
    const rows = [...stocks.keys()].sort().map(code => summarize(code, stocks.get(code), recent));
    return {date: recent[0], rows};
  }

  const sample = `code,date,close,volume,name
980001,2026-01-05,9.45,920000,晨光样本
980001,2026-01-06,9.49,1090000,晨光样本
980001,2026-01-07,9.42,870000,晨光样本
980001,2026-01-08,9.54,770000,晨光样本
980001,2026-01-09,9.61,1010000,晨光样本
980001,2026-01-12,9.72,1050000,晨光样本
980001,2026-01-13,9.68,790000,晨光样本
980001,2026-01-14,9.81,830000,晨光样本
980001,2026-01-15,9.85,1080000,晨光样本
980001,2026-01-16,9.91,960000,晨光样本
980001,2026-01-19,9.89,750000,晨光样本
980001,2026-01-20,9.94,930000,晨光样本
980001,2026-01-21,9.88,1090000,晨光样本
980001,2026-01-22,9.96,870000,晨光样本
980001,2026-01-23,9.93,920000,晨光样本
980001,2026-01-26,10.00,1080000,晨光样本
980001,2026-01-27,10.05,960000,晨光样本
980001,2026-01-28,9.97,1020000,晨光样本
980001,2026-01-29,10.00,1020000,晨光样本
980001,2026-01-30,10.40,1800000,晨光样本
980002,2026-01-05,18.51,1060000,远山样本
980002,2026-01-06,18.53,990000,远山样本
980002,2026-01-07,18.60,760000,远山样本
980002,2026-01-08,18.75,900000,远山样本
980002,2026-01-09,19.05,1090000,远山样本
980002,2026-01-12,18.96,890000,远山样本
980002,2026-01-13,19.01,760000,远山样本
980002,2026-01-14,19.20,990000,远山样本
980002,2026-01-15,19.38,1060000,远山样本
980002,2026-01-16,19.29,800000,远山样本
980002,2026-01-19,19.34,810000,远山样本
980002,2026-01-20,19.41,1070000,远山样本
980002,2026-01-21,19.63,980000,远山样本
980002,2026-01-22,19.87,760000,远山样本
980002,2026-01-23,19.78,1050000,远山样本
980002,2026-01-26,19.84,915000,远山样本
980002,2026-01-27,20.02,1035000,远山样本
980002,2026-01-28,19.95,1040000,远山样本
980002,2026-01-29,20.00,960000,远山样本
980002,2026-01-30,20.80,1200000,远山样本
980003,2026-01-05,13.98,1070000,松林样本
980003,2026-01-06,14.03,830000,松林样本
980003,2026-01-07,13.85,790000,松林样本
980003,2026-01-08,13.74,1050000,松林样本
980003,2026-01-09,13.62,1010000,松林样本
980003,2026-01-12,13.72,760000,松林样本
980003,2026-01-13,13.58,880000,松林样本
980003,2026-01-14,13.27,1090000,松林样本
980003,2026-01-15,13.32,920000,松林样本
980003,2026-01-16,13.49,750000,松林样本
980003,2026-01-19,13.44,970000,松林样本
980003,2026-01-20,13.31,1070000,松林样本
980003,2026-01-21,13.14,820000,松林样本
980003,2026-01-22,13.07,800000,松林样本
980003,2026-01-23,12.95,850000,松林样本
980003,2026-01-26,12.86,1100000,松林样本
980003,2026-01-27,12.72,950000,松林样本
980003,2026-01-28,12.69,1120000,松林样本
980003,2026-01-29,12.50,980000,松林样本
980003,2026-01-30,13.00,1650000,松林样本
980004,2026-01-05,7.86,940000,清溪样本
980004,2026-01-06,7.98,750000,清溪样本
980004,2026-01-07,8.05,950000,清溪样本
980004,2026-01-08,7.95,1080000,清溪样本
980004,2026-01-09,7.91,850000,清溪样本
980004,2026-01-12,7.85,780000,清溪样本
980004,2026-01-13,7.77,1030000,清溪样本
980004,2026-01-14,7.74,1030000,清溪样本
980004,2026-01-15,7.81,770000,清溪样本
980004,2026-01-16,7.76,850000,清溪样本
980004,2026-01-19,7.63,1080000,清溪样本
980004,2026-01-20,7.71,940000,清溪样本
980004,2026-01-21,7.68,750000,清溪样本
980004,2026-01-22,7.55,950000,清溪样本
980004,2026-01-23,7.57,1060000,清溪样本
980004,2026-01-26,7.53,940000,清溪样本
980004,2026-01-27,7.49,1080000,清溪样本
980004,2026-01-28,7.52,990000,清溪样本
980004,2026-01-29,7.50,930000,清溪样本
980004,2026-01-30,7.41,880000,清溪样本
`;
  globalThis.Watchlist = Object.freeze({sample, maxBytes, parseCSV, screen});
})();
