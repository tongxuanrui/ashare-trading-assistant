// Synthetic trades for offline use. Only the net amounts mirror stock.json.
(() => {
  "use strict";

  const sample = `code,date,time,id,side,amount
000000,2026-01-08,09:31:20,DEMO01,B,12000000
000000,2026-01-08,09:45:12,DEMO02,S,250000
000000,2026-01-08,10:05:04,DEMO03,S,260000
000000,2026-01-08,10:25:05,DEMO04,S,12000000
000000,2026-01-08,10:48:21,DEMO05,S,240000
000000,2026-01-08,11:22:17,DEMO06,S,250000
000000,2026-01-08,13:11:24,DEMO07,B,10000000
000000,2026-01-08,13:37:01,DEMO08,S,280000
000000,2026-01-08,13:50:03,DEMO09,S,220000
000000,2026-01-08,14:25:46,DEMO10,S,270000
000000,2026-01-08,14:49:59,DEMO11,S,230000
000000,2026-01-08,14:50:00,DEMO12,S,4000000
000000,2026-01-08,14:56:45,DEMO13,B,2000000
`;

  // At 2^46 yuan adjacent JS Numbers are 0.015625 yuan apart. Stay below
  // that boundary so distinct cents remain distinct, even after JSON export.
  const limit = 2n ** 46n * 100n;
  function checkRange(fen) {
    if (fen >= limit || fen <= -limit) {
      throw new Error("成交金额或合计金额过大，无法精确到分。");
    }
  }

  function yuan(fen) {
    if (fen === null) return null;
    checkRange(fen);
    return Number(fen) / 100;
  }

  function screen(text) {
    const rows = globalThis.Watchlist.parseCSV(text, ["code", "date", "time", "id", "side", "amount"]);
    const {code, date} = rows[0];
    if (!/^\d{6}$/.test(code)) throw new Error("code 应为六位数字，请保留开头的 0。");
    const day = new Date(date + "T00:00:00Z");
    if (!/^(?!0000)\d{4}-\d{2}-\d{2}$/.test(date) || !Number.isFinite(day.getTime())
        || day.toISOString().slice(0, 10) !== date || [0, 6].includes(day.getUTCDay())) {
      throw new Error("date 无效或为周末，请按 YYYY-MM-DD 填写交易日。");
    }

    const ids = new Set();
    let net = 0n, big = 0n, prev = null, last = null;
    for (const [i, row] of rows.entries()) {
      const label = "第 " + (i + 1) + " 笔成交的 ";
      const {time, id, side, amount} = row;
      if (row.code !== code || row.date !== date) {
        throw new Error("请只导入同一只股票、同一交易日的成交记录。");
      }
      if (!id || /[\p{Default_Ignorable_Code_Point}\p{Cc}]/u.test(id) || ids.has(id)) {
        throw new Error(label + "id 为空、包含不可见字符或重复。");
      }
      ids.add(id);
      if (!/^\d{2}:[0-5]\d:[0-5]\d$/.test(time)
          || !(time >= "09:30:00" && time <= "11:30:00" || time >= "13:00:00" && time <= "15:00:00")) {
        throw new Error(label + "time 应为 HH:MM:SS，限 09:30–11:30 或 13:00–15:00。");
      }
      if (side !== "B" && side !== "S") throw new Error(label + "side 请填写 B 或 S。");
      const parts = /^(\d{1,14})(?:\.(\d{1,2}))?$/.exec(amount);
      if (!parts) throw new Error(label + "amount 需为正数，单位为元，最多两位小数。");
      const fen = BigInt(parts[1] + (parts[2] || "").padEnd(2, "0"));
      if (fen === 0n) throw new Error(label + "amount 必须大于零。");
      checkRange(fen);
      const delta = side === "B" ? fen : -fen;
      net += delta;
      if (fen >= 30_000_000n) big += delta;
      if (time >= "14:55:00") last = (last ?? 0n) + delta;
      else if (time >= "14:50:00") prev = (prev ?? 0n) + delta;
    }
    const tail = prev === null || last === null ? null : prev + last;
    return {code, date, count: rows.length, net: yuan(net), big: yuan(big),
            prev: yuan(prev), last: yuan(last), tail: yuan(tail)};
  }

  globalThis.Closing = Object.freeze({sample, screen});
})();
