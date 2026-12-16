"use strict";
const S = { h: "daily", t: "board", asset: "CL", board: {}, desk: null };
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const fx = (v, d = 2) => (v == null || !isFinite(v)) ? "—" : Number(v).toFixed(d);
const sg = (v, d = 2) => (v == null || !isFinite(v)) ? "—" : (v > 0 ? "+" : "") + Number(v).toFixed(d);

function fp(v) {
  if (v == null || !isFinite(v)) return "—";
  const a = Math.abs(v);
  return a < 0.1 ? v.toFixed(6) : a < 10 ? v.toFixed(4) : a < 1000 ? v.toFixed(2) : v.toLocaleString("en-US", { maximumFractionDigits: 1 });
}

function toast(m) {
  const t = $("#toast");
  if (!t) return;
  t.textContent = m;
  t.classList.remove("hidden");
  clearTimeout(toast.t);
  toast.t = setTimeout(() => t.classList.add("hidden"), 2800);
}

function applyBundle(b) {
  if (!b || !b.daily || !b.weekly) return false;
  S.board = { daily: b.daily, weekly: b.weekly };
  S.desk = b.desk || false;
  snapshot(b.daily);
  return true;
}

function load(force) {
  return new Promise((resolve, reject) => {
    const hasInline = typeof window !== "undefined" && window.PRO_STATIC_BUNDLE;
    const scripts = Array.from(document.querySelectorAll("script[src]"));
    const extBundle = scripts.find(el => (el.getAttribute("src") || "").indexOf("data/bundle.js") !== -1);
    if (!force && hasInline && applyBundle(window.PRO_STATIC_BUNDLE)) {
      resolve();
      return;
    }
    if (force && extBundle) {
      const s = document.createElement("script");
      s.src = "data/bundle.js?t=" + Date.now();
      s.onload = () => {
        if (window.PRO_STATIC_BUNDLE && applyBundle(window.PRO_STATIC_BUNDLE)) resolve();
        else reject(new Error("bundle_invalid"));
        s.remove();
      };
      s.onerror = () => {
        s.remove();
        if (hasInline && applyBundle(window.PRO_STATIC_BUNDLE)) resolve();
        else reject(new Error("bundle_reload_failed"));
      };
      document.body.appendChild(s);
      return;
    }
    if (hasInline && applyBundle(window.PRO_STATIC_BUNDLE)) {
      resolve();
      return;
    }
    reject(new Error("no_bundle"));
  });
}

function cell(c, score, extra = "") {
  if (!c) return "";
  const cls = [c.tone, c.faded ? "faded" : "", c.warn ? "warn" : ""].filter(Boolean).join(" ");
  return `<span class="cell ${cls}">${esc(c.label)}${c.faded ? " →" : ""}${score != null ? ` <span class="sc">${score > 0 ? "+" : ""}${score}</span>` : ""}</span>${extra}`;
}

function spark(a, w = 70, h = 20) {
  a = (a || []).filter(x => x != null && isFinite(x));
  if (a.length < 2) return "";
  const mn = Math.min(...a), mx = Math.max(...a), r = (mx - mn) || 1;
  const p = a.map((v, i) => `${(i / (a.length - 1) * w).toFixed(1)},${(h - (v - mn) / r * h).toFixed(1)}`).join(" ");
  const up = a[a.length - 1] >= a[0];
  return `<svg class="spark" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}"><polyline fill="none" stroke="${up ? "#127a4b" : "#b42d2d"}" stroke-width="1.3" points="${p}"/></svg>`;
}

function board() {
  const B = S.board[S.h];
  if (!B) return "";
  const wk = S.h === "weekly";
  const hd = `<tr><th>大类</th><th>短线<small>${wk ? "DELTA · 1–4 周  周度 · FM · Gamma" : "DELTA · 1–4 周  Flash · FM · Gamma"}</small></th><th>长线<small>${wk ? "DELTA · 季内  Confirmed · RM · FV" : "DELTA · 1–3 月  Confirmed · RM · FV"}</small></th><th>VEGA<small>IV 分位 · VRP</small></th><th>SKEW<small>RR · 尾部分位</small></th><th>GAMMA<small>短窗 RV / 收 theta</small></th><th>VOL体制<small>分位 · 期限结构</small></th></tr>`;
  const rows = B.rows.map(r => `<tr class="row" data-id="${esc(r.id)}"><td><b>${esc(r.name)}</b> <span class="mono muted">${esc(r.ticker)}</span>${r.diverge ? '<span class="ne" title="短线与长线不一致">≠</span>' : ""}<br><span class="num">${fp(r.price)}</span> <span class="num ${r.changePct >= 0 ? "pos" : "negc"}">${sg(r.changePct)}%</span> ${spark(r.spark)}<br><span class="heat">热 ${fx(r.heat, 1)}</span></td>
   <td title="${esc(r.short.note)}">${cell(r.short, r.short.score)}</td><td title="${esc(r.long.note)}">${cell(r.long, r.long.score)}</td>
   <td title="${esc(r.vega.note)}">${cell(r.vega)}</td><td title="${esc(r.skew.note)}">${cell(r.skew)}</td><td title="${esc(r.gamma.note)}">${cell(r.gamma)}</td><td title="${esc(r.regime.note)}">${cell(r.regime)}</td></tr>`).join("");
  return `<div class="card table-wrap"><table>${hd}${rows}</table></div><div class="notes card"><p>${esc(B.shortNote)}</p><p>${esc(B.longNote)}</p></div>`;
}

function drawer(id) {
  const B = S.board[S.h];
  if (!B) return;
  const r = B.rows.find(x => x.id === id);
  if (!r) return;
  const m = r.metrics;
  const kv = [
    ["1 日", sg(m.ret1) + "%"],
    ["短窗", sg(m.ret5) + "%"],
    ["20 日", sg(m.ret20) + "%"],
    ["60 日", sg(m.ret60) + "%"],
    ["距均线", sg(m.distMaAtr) + " ATR"],
    ["RSI (14)", fx(m.rsi, 0)],
    ["IV 指数", fx(m.iv, 1)],
    ["IV 分位", m.ivPct == null ? "—" : fx(m.ivPct, 0) + "%"],
    ["RV5 / RV20 / RV60", `${fx(m.rv5, 1)} / ${fx(m.rv20, 1)} / ${fx(m.rv60, 1)}`],
    ["RV 分位", m.rvPct == null ? "—" : fx(m.rvPct, 0) + "%"],
    ["VRP (IV−RV20)", sg(m.vrp, 1)],
    ["期限 VIX/VIX3M", fx(m.term, 2)],
    ["CBOE SKEW", fx(m.skewIdx, 1)],
    ["实现 RR", sg(m.realizedRr, 1)],
    ["挂牌 25Δ RR", sg(m.listedRr)],
    ["挂牌 ATM IV", fx(m.listedAtmIv, 1)]
  ];
  $("#dbody").innerHTML = `<h3>${esc(r.name)} · ${esc(r.quoteLabel)}</h3>
  <p class="num">${fp(r.price)} <span class="${r.changePct >= 0 ? "pos" : "negc"}">${sg(r.change1d, 4)} (${sg(r.changePct)}%)</span></p>
  <p class="muted">${esc(r.desc)}</p>
  ${["short", "long", "vega", "skew", "gamma", "regime"].map(k => `<p><b>${{ short: "短线", long: "长线", vega: "VEGA", skew: "SKEW", gamma: "GAMMA", regime: "体制" }[k]}</b> ${cell(r[k], r[k].score)}<br><span class="muted">${esc(r[k].note)}</span></p>`).join("")}
  <div class="kv">${kv.map(([a, b]) => `<span>${esc(a)}</span><span class="num">${esc(b)}</span>`).join("")}</div>
  ${m.listedRr == null ? '<p class="muted">该品种没有可用的挂牌 25Δ，Skew 只用实现半波动。</p>' : `<p class="muted">${esc(m.listedRrNote)} · 截面 ${esc(m.listedRrAsOf)}</p>`}
  <p class="heat">综合热度 ${fx(r.heat, 1)} · 由 |短Δ| + |长Δ| + Vega/Skew/Gamma/体制强度加权 · <button type="button" class="btn" data-jump-desk="${esc(r.id)}" style="height:26px;padding:0 8px;margin-left:4px">跳转该品种结构页 →</button></p>`;
  $("#drawer").classList.remove("hidden");
}

function buildMemoText() {
  const B = S.board[S.h];
  if (!B) return "暂无数据。";
  const hzName = S.h === "daily" ? "日度" : "周度";
  const sortedHeat = [...B.rows].sort((a, b) => b.heat - a.heat);
  const lines = [
    `# 方向偏好 × 波动率偏好 · 晨会纪要（${B.asOf} · ${hzName}）`,
    ``,
    `1. 总体方向扫描`,
    `- ${B.shortNote}`,
    `- ${B.longNote}`,
    `- 跨品种最高热度：${sortedHeat.slice(0, 3).map(r => `${r.name}(${r.ticker} 热${fx(r.heat, 1)})`).join("、")}`,
    ``,
    `2. 波动率与期权偏度重点`
  ];
  B.rows.forEach(r => {
    const m = r.metrics;
    const vrpTxt = m.vrp != null ? `VRP ${sg(m.vrp, 1)}` : `RV20分位 ${fx(m.rvPct, 0)}%`;
    lines.push(`- ${r.name}(${r.ticker} ${fp(r.price)}, ${sg(r.changePct)}%): 短${sg(r.short.score, 0)}/长${sg(r.long.score, 0)} | VEGA:${r.vega.label}(${vrpTxt}) | SKEW:${r.skew.label}(25Δ ${sg(m.listedRr)}) | GAMMA:${r.gamma.label}`);
  });
  if (S.desk && S.desk.desks) {
    lines.push(``, `3. 单品种 GEX 墙位与 CFTC 聪明钱极值`);
    S.desk.desks.forEach(d => {
      const gx = d.gex ? `净GEX ${sg(d.gex.net)}M, Put墙 ${fp(d.gex.putWall)} / Call墙 ${fp(d.gex.callWall)}${d.gex.flip != null ? `, Flip ${fp(d.gex.flip)}` : ""}` : "无期权截面";
      const cf = d.cftc ? `${d.cftc.main}净 ${d.cftc.groups[0].net.toLocaleString()} (3Y分位 P${fx(d.cftc.mainPct3y, 0)})` : "无CFTC";
      lines.push(`- ${d.name}(${d.ticker}): 200d趋势[${d.chips[0].headline} ${d.chips[0].detail}] | ${gx} | ${cf}`);
    });
  }
  return lines.join("\n");
}

function openMemo() {
  const txt = buildMemoText();
  $("#dbody").innerHTML = `<h3>跨资产晨会纪要（本地规则引擎生成）</h3>
  <p class="muted">基于当前加载的 7 大品种矩阵、期权 GEX 映射墙与 CFTC 持仓截面自动归纳，无需外部服务器。</p>
  <div class="bar-actions"><button type="button" class="btn" id="copy-memo">复制纪要 Markdown</button></div>
  <pre class="memo-box" id="memo-pre">${esc(txt)}</pre>`;
  $("#drawer").classList.remove("hidden");
}

function copyText(text) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(() => toast("已复制纪要到剪贴板")).catch(() => fallbackCopy(text));
  } else {
    fallbackCopy(text);
  }
}

function fallbackCopy(text) {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  try { document.execCommand("copy"); toast("已复制纪要到剪贴板"); }
  catch (e) { toast("复制失败，请手动选中复制"); }
  ta.remove();
}

// ---- SVG charts
function lineChart(pts, series, { h = 220, bars = null, zero = false } = {}) {
  if (!pts || pts.length < 2) return '<p class="muted">暂无足够序列数据</p>';
  const W = 720, H = h, L = 52, Rr = 10, T = 10, Bm = 22;
  const xs = i => L + (i / (pts.length - 1)) * (W - L - Rr);
  let vals = [];
  series.forEach(s => pts.forEach(p => { const v = p[s.k]; if (v != null && isFinite(v)) vals.push(v); }));
  if (bars) pts.forEach(p => { if (p[bars.k] != null && isFinite(p[bars.k])) vals.push(p[bars.k]); });
  if (zero) vals.push(0);
  if (!vals.length) return "";
  let mn = Math.min(...vals), mx = Math.max(...vals);
  const pad = (mx - mn) * 0.05 || 1;
  mn -= pad; mx += pad;
  const ys = v => T + (1 - (v - mn) / (mx - mn)) * (H - T - Bm);
  let g = "";
  for (let i = 0; i <= 4; i++) {
    const v = mn + (mx - mn) * i / 4;
    g += `<line x1="${L}" x2="${W - Rr}" y1="${ys(v).toFixed(1)}" y2="${ys(v).toFixed(1)}" stroke="#eceef2"/><text x="2" y="${(ys(v) + 3).toFixed(1)}">${fp(v)}</text>`;
  }
  [0, 0.25, 0.5, 0.75, 1].forEach(f => {
    const i = Math.round(f * (pts.length - 1));
    const anchor = f === 1 ? ' text-anchor="end"' : (f === 0 ? "" : ' text-anchor="middle"');
    const xp = f === 1 ? (W - Rr) : (f === 0 ? L : xs(i));
    g += `<text x="${xp.toFixed(1)}" y="${H - 4}"${anchor}>${esc(pts[i].date)}</text>`;
  });
  if (bars) {
    const bw = Math.max(1, (W - L - Rr) / pts.length * 0.8);
    pts.forEach((p, i) => {
      const v = p[bars.k];
      if (v == null || !isFinite(v)) return;
      g += `<rect x="${(xs(i) - bw / 2).toFixed(1)}" y="${Math.min(ys(v), ys(0)).toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.abs(ys(v) - ys(0)).toFixed(1)}" fill="${v >= 0 ? bars.c : bars.c2}" opacity=".55"/>`;
    });
  }
  series.forEach(s => {
    let d = "";
    pts.forEach((p, i) => {
      const v = p[s.k];
      if (v == null || !isFinite(v)) return;
      d += (d ? "L" : "M") + xs(i).toFixed(1) + "," + ys(v).toFixed(1);
    });
    if (d) g += `<path d="${d}" fill="none" stroke="${s.c}" stroke-width="${s.w || 1.4}" ${s.dash ? 'stroke-dasharray="4 3"' : ""}/>`;
  });
  const lg = series.map(s => `<span style="color:${s.c}">━ ${esc(s.n)}</span>`).join(" ") + (bars ? ` <span style="color:${bars.c}">▮ ${esc(bars.n)}</span>` : "");
  return `<div class="heat" style="margin-bottom:4px">${lg}</div><svg viewBox="0 0 ${W} ${H}" width="100%">${g}</svg>`;
}

function gexChart(g) {
  const b = g.bars;
  if (!b || !b.length) return "";
  const W = 720, H = 240, L = 54, T = 14, Bm = 22;
  const ks = b.map(x => x.k);
  const vals = b.flatMap(x => [x.c, x.p, x.n, 0]);
  const mn = Math.min(...vals), mx = Math.max(...vals);
  const ys = v => T + (1 - (v - mn) / ((mx - mn) || 1)) * (H - T - Bm);
  const k0 = Math.min(...ks, g.spot), k1 = Math.max(...ks, g.spot);
  const xs = k => L + (k - k0) / ((k1 - k0) || 1) * (W - L - 14);
  const bw = Math.max(2, (W - L) / Math.max(b.length, 8) * 0.32);
  let s = `<line x1="${L}" x2="${W - 10}" y1="${ys(0).toFixed(1)}" y2="${ys(0).toFixed(1)}" stroke="#ccd"/>`;
  b.forEach(x => {
    s += `<rect x="${(xs(x.k) - bw).toFixed(1)}" y="${ys(Math.max(0, x.c)).toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.abs(ys(x.c) - ys(0)).toFixed(1)}" fill="#127a4b" opacity=".7"/>`;
    s += `<rect x="${xs(x.k).toFixed(1)}" y="${ys(0).toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.abs(ys(x.p) - ys(0)).toFixed(1)}" fill="#b42d2d" opacity=".7"/>`;
  });
  s += `<path d="${b.map((x, i) => (i ? "L" : "M") + xs(x.k).toFixed(1) + "," + ys(x.n).toFixed(1)).join("")}" fill="none" stroke="#243044" stroke-width="1.5"/>`;
  const vl = (k, c, t, yOff) => k == null ? "" : `<line x1="${xs(k).toFixed(1)}" x2="${xs(k).toFixed(1)}" y1="${T}" y2="${H - Bm}" stroke="${c}" stroke-dasharray="4 3"/><text x="${Math.min(W - 75, Math.max(L + 2, xs(k) + 3)).toFixed(1)}" y="${T + yOff}" style="fill:${c}">${esc(t)} ${fp(k)}</text>`;
  s += vl(g.putWall, "#b42d2d", "Put墙", 10) + vl(g.callWall, "#127a4b", "Call墙", 22) + vl(g.spot, "#243044", "现价", 34) + (g.flip != null ? vl(g.flip, "#9a6200", "Flip", 46) : "");
  [0, 0.5, 1].forEach(f => {
    const k = k0 + (k1 - k0) * f;
    const anchor = f === 1 ? ' text-anchor="end"' : (f === 0 ? "" : ' text-anchor="middle"');
    s += `<text x="${xs(k).toFixed(1)}" y="${H - 5}"${anchor}>${fp(k)}</text>`;
  });
  for (let i = 0; i <= 3; i++) {
    const v = mn + (mx - mn) * i / 3;
    s += `<text x="2" y="${(ys(v) + 3).toFixed(1)}">${fx(v, 1)}M</text>`;
  }
  return `<svg viewBox="0 0 ${W} ${H}" width="100%">${s}</svg><p class="heat">绿柱 Call GEX · 红柱 Put GEX · 折线净暴露。刻度已按当日 F_期货 / F_ETF 实时比例映射为期货价位。</p>`;
}

function desk() {
  if (S.desk === null) return '<p class="muted">结构页加载中…</p>';
  if (S.desk === false || !S.desk.desks) return '<p class="muted">结构页暂时拉不到数据。稍后刷新。</p>';
  const D = S.desk.desks.find(d => d.id === S.asset) || S.desk.desks[0];
  const g = D.gamma, x = D.gex;
  const sel = `<div class="assets">${S.desk.desks.map(d => `<button type="button" data-a="${esc(d.id)}" class="${d.id === D.id ? "on" : ""}">${esc(d.name)} ${esc(d.ticker)}</button>`).join("")}</div>`;
  const chips = `<div class="chips">${D.chips.map(c => `<div class="chip ${c.tone}"><div class="k">${esc(c.kicker)}</div><div class="h">${esc(c.headline)}</div><div class="d">${esc(c.detail)}</div></div>`).join("")}</div>`;
  const pts = D.chart;
  const px = lineChart(pts, [{ k: "px", n: "现价", c: "#243044" }, { k: "dn", n: "翻转价 200d", c: "#9a6200", dash: 1 }, { k: "gUp", n: "带上", c: "#9fb3c8", w: 1 }, { k: "gDown", n: "带下", c: "#9fb3c8", w: 1 }]);
  const gs = lineChart(pts, [{ k: "volRr", n: "Vol(15C−15P) 60d 实现", c: "#2c6db5" }], { bars: { k: "gSkew", n: "Gamma-Skew 20d 实现", c: "#127a4b", c2: "#b42d2d" }, zero: 1, h: 180 });
  const im = lineChart(pts, [{ k: "impulse", n: "Impulse RV5/RV20−1", c: "#9a6200" }, { k: "volAtm", n: "RV20 (小数)", c: "#2c6db5" }], { zero: 1, h: 150 });
  const da = lineChart(pts, [{ k: "deltaAdj", n: "Delta调整后（现价−200d）", c: "#127a4b" }], { zero: 1, h: 150 });
  const gcard = `<div class="card"><h3>Gamma-Skew</h3><div class="kv"><span>z 值（约 1 年）</span><span class="num">${sg(g.z)}</span><span>|G-S| 分位</span><span class="num">P${fx(g.absPctl, 0)}</span><span>翼</span><span>偏 ${esc(g.side)} Gamma</span><span>体制</span><span>${esc(g.regime)}</span><span>Impulse</span><span class="num">${sg(g.impulse)}</span><span>挂牌 15C−15P</span><span class="num">${g.listed15 == null ? "无链" : sg(g.listed15)}${g.listedAsOf ? " · 期权 " + esc(g.listedAsOf.slice(5)) : ""}</span><span>实现 20d</span><span class="num">${sg(g.realized20)}</span><span>实现 60d</span><span class="num">${sg(g.realized60)}</span><span>混合读数</span><span class="num">${sg(g.mix)}</span></div><p class="muted">${esc(g.playbook)}</p><p class="heat">${esc(g.read)}</p></div>`;
  const xcard = x ? `<div class="card"><h3>GEX · ${esc(x.underlier)} · 到期 ${esc(x.exp)}${x.quality === "thin" ? " · 薄链平滑" : ""}</h3><p class="heat">挂牌 OI×Γ 期货映射截面 · 不是 dealer 库存 · 截面 ${esc(x.asOf)}</p>
   <div class="kv"><span>净 GEX / 1%</span><span class="num">${sg(x.net)}M</span><span>映射 Call墙</span><span class="num">${fp(x.callWall)}</span><span>映射 Put墙</span><span class="num">${fp(x.putWall)}</span><span>Gamma Flip</span><span class="num">${x.flip == null ? "无交叉" : fp(x.flip)}</span><span>期货现价</span><span class="num">${fp(x.spot)}</span><span>夹持带</span><span class="num">${fp(x.pinLo)}–${fp(x.pinHi)} · ${x.inPin ? "带内" : "带外"}</span><span>Flip 下净 / 上净</span><span class="num">${sg(x.gexBelow, 1)}M / ${sg(x.gexAbove, 1)}M</span><span>距 Flip</span><span class="num">${x.flipDistFx == null ? "—" : sg(x.flipDistFx, 4)}</span></div>
   ${gexChart(x)}<p class="muted">${esc(x.playbook)}</p><p class="muted"><b>${esc(x.flipRegime)}</b> · ${esc(x.flipPlaybook)}</p><p class="heat">${esc(x.read)}</p><p class="heat">${esc(x.flipRead)}</p><p class="heat">${esc(x.squeezeRead)}</p></div>` : `<div class="card"><h3>GEX</h3><p class="muted">这一品种还没有挂牌 OI×Γ 截面。</p></div>`;
  const cf = D.cftc;
  const pc = cf ? lineChart(cf.series, [{ k: "net", n: cf.main + " 期货净头寸", c: "#243044" }, ...(cf.optDelta ? [{ k: "optNet", n: cf.main + " 期权净Delta (剥离)", c: "#2c6db5", dash: 1 }] : [])], { zero: 1, h: 160 }) : "";
  return sel + `<div class="card"><h3>${esc(D.name)} · ${esc(D.quoteLabel)} <span class="num">${fp(D.price)}</span> <span class="heat">截至 ${esc(D.asOf)}</span></h3>${chips}</div>
  <div class="grid2"><div class="card"><h3>价格 · 翻转价 (200d)</h3>${px}</div><div class="card"><h3>Gamma-Skew / Vol(15C−15P)</h3>${gs}</div><div class="card"><h3>Impulse · 实现波动</h3>${im}</div><div class="card"><h3>Delta调整后市场价格</h3>${da}</div></div>
  <div class="grid2">${gcard}${xcard}</div><div class="card"><dl class="rows">${D.rows.map(r => `<dt>${esc(r.title)}</dt><dd>${esc(r.body)}</dd>`).join("")}</dl>${pc ? "<h3 style='margin-top:14px'>玩家（CFTC 持仓历史）</h3>" + pc : ""}</div>
  <div class="card heat">${D.footnotes.map(esc).join("<br>")}</div>`;
}

function data() {
  const B = S.board.daily;
  if (!B) return '<p class="muted">先拉取看板后再看数据覆盖。</p>';
  const map = [
    ["短线 / 长线 Delta", "七个期货品种 10 年日线 OHLCV、ATR(14)、均线、RSI(14)。数据源：Yahoo Finance Chart v8 免 Key 连续期货（ES=F, ZN=F, 6E=F, 6J=F, GC=F, HG=F, CL=F）。"],
    ["Vega", "美股 VIX、黄金 GVZ、原油 OVX（Yahoo v8 + CBOE 官方免费历史 CSV + FRED 三重免 Key 互备）。美债 / 欧元(EVZ已停更) / 日元 / 铜用自身 20 日已实现波动率 1 年分位。"],
    ["Skew", "美股：CBOE SKEW (45%) + SPX 标普指数期权 25Δ RR (40%) + 实现 RR (15%)。其余：高流动性 ETF 期权链（IEF/FXE/FXY/GLD/CPER/USO）剔除休市陈旧报价并经平价远期校准后 Black-76 反算 25Δ RR + 实现半波动 RR。"],
    ["结构页 & GEX", "趋势 / 季节性 / 公允值用 10 年免费期货日线；玩家用 CFTC Socrata 免 Key 周报（gpe5-46if 金融表 & 72hh-3qpy 商品分项表）；GEX / Gamma Flip / 墙用同一条免费指数/ETF 期权链 OI×Γ 按当日 F_期货/F_ETF 动态比例映射至期货价位。"]
  ];
  const t = (h, rows) => `<div class="card table-wrap"><table><tr>${h.map(x => `<th>${x}</th>`).join("")}</tr>${rows.join("")}</table></div>`;
  return t(["列", "→ 全免费数据源方案"], map.map(([a, b]) => `<tr><td><b>${esc(a)}</b></td><td class="muted">${esc(b)}</td></tr>`)) +
    t(["代码", "用途", "来源", "样本数", "最新日", "状态", "说明"], B.feeds.map(f => `<tr><td class="mono">${esc(f.symbol)}</td><td>${esc(f.role)}</td><td class="mono">${esc(f.source)}</td><td class="num">${f.bars}</td><td class="num">${esc(f.lastBar || "—")}</td><td>${f.daily ? "日更可用" : (f.source === "cftc" && f.bars ? "周报可用" : "自动回退")}</td><td class="muted">${esc(f.note)}</td></tr>`)) +
    `<h3>挂牌 25Δ 风险逆转（免费期权链反算）</h3><p class="heat">正数 = 25Δ Put IV 高于 25Δ Call IV = 偏空 RR。经 lastTradeDate 新鲜度过滤与 Put-Call Parity 远期校准。</p>` +
    (B.cftcOptDelta && B.cftcOptDelta.length ? `<h3>CFTC 机构期权净 Delta 剥离截面（期权合并表 − 纯期货表）</h3><p class="heat">商品采用 kh3c-gbw2 − 72hh-3qpy，金融采用 yw9f-hn96 − gpe5-46if；用于捕捉 CME 真实机构期权对冲流并修正铜(HG)与欧元(6E)散户 ETF 期权偏度。</p>` + t(["品种", "报告日", "期权等效 OI", "主力基金期权Δ", "套保/长期机构期权Δ", "掉期/做市商期权Δ", "看跌保护需求 Z", "偏度校准"], B.cftcOptDelta.map(c => `<tr><td><b>${esc(c.assetId)}</b> ${esc(c.name)}</td><td class="num">${esc(c.date)}</td><td class="num">${Number(c.optOi).toLocaleString()}</td><td class="num">${esc(c.g0)}</td><td class="num">${esc(c.g1)}</td><td class="num">${esc(c.g2)}</td><td class="num">${sg(c.putDemandZ)}σ</td><td>${c.calibrated ? '<span class="cell watch">已校准 Skew</span>' : '<span class="muted">仅监控</span>'}</td></tr>`)) : "") +
    t(["品种", "映射标的", "到期 (DTE)", "截面", "校准后 25Δ RR", "原始 ETF RR", "ATM IV", "15C−15P", "有效行权价"], B.listedRr.map(o => `<tr><td><b>${esc(o.assetId)}</b></td><td>${esc(o.underlier)}</td><td class="num">${esc(o.exp)} (${o.dte}d)</td><td class="num">${esc(o.asOf)}</td><td class="num"><b>${sg(o.rr)}</b></td><td class="num muted">${sg(o.rawEtfRr != null ? o.rawEtfRr : o.rr)}</td><td class="num">${fx(o.atmIv, 1)}%</td><td class="num">${sg(o.listed15)}</td><td class="num">${o.n}${o.skewCalibration ? " · CFTC校准" : (o.quality === "thin" ? " · 薄链平滑" : "")}</td></tr>`)) +
    `<h3>挂牌 Gamma Exposure（期货点位映射）</h3><p class="heat">OI × Γ × 合约乘数 × F² × 1%，百万美元。Call 为正、Put 为负；墙与 Flip 已按期现比折算为期货报价点位。</p>` +
    t(["品种", "净 GEX / 1%", "映射 Call墙", "映射 Put墙", "映射 Flip", "相对 Flip", "OI (Call / Put)"], B.gex.map(o => `<tr><td><b>${esc(o.assetId)}</b></td><td class="num">${sg(o.net)}M</td><td class="num">${fp(o.callWall)}</td><td class="num">${fp(o.putWall)}</td><td class="num">${o.flip == null ? "无交叉" : fp(o.flip)}</td><td class="num">${o.flip == null ? "—" : sg((o.spot / o.flip - 1) * 100) + "%"}</td><td class="num">${o.oiCall.toLocaleString()} / ${o.oiPut.toLocaleString()}${o.quality === "thin" ? " · 薄" : ""}</td></tr>`)) +
    `<div class="card"><h3>每日早上 09:00 自动更新状态</h3><p class="muted">本复刻版由纯 Python 标准库脚本 <span class="mono">scripts/build_pro_free.py</span> 驱动（无需任何第三方 pip 包，无需 API Key，总数据费用 $0.00）。价格最新 ${esc(B.lastBarDate)} · 期权截面 ${esc(B.optAsOf)} · 构建时间 ${new Date(B.generatedAt).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai" })} (北京时间 UTC+8)。</p></div>`;
}

const METHOD = [
  ["这张表在看什么", "「方向偏好 × 波动率偏好」矩阵：左侧两列是 delta（短线 1–4 周、长线 1–3 月），右侧四列是波动率的拆解（Vega / Skew / Gamma / 体制）。行底热度 = |短Δ| + |长Δ| + 四个波动率因子的强度。短≠长会打 ≠。美债用 ZN 价格而非收益率；外汇用 EUR、JPY 期货；铜用 COMEX HG；原油用 NYMEX WTI CL。"],
  ["短线 DELTA", "窗口约 1–4 周（日度用 5/10/20 日，周度用 2/3/4 周）。收益换成 ATR 单位（ret_k / (ATR% × √k)），raw = 0.45 × 动量均值 + 0.35 × 距 20 日均线 ATR/1.5 + 0.20 × (RSI−50)/15。Flash = 最近 1–3 根相对 ATR 的脉冲大于 1.2；若脉冲大但分数为 0，格子显示 中性→（虚线框）。|raw| 小于 0.35 → 0，小于 1.0 → ±1，否则 ±2。"],
  ["长线 DELTA", "窗口 60/90 日（周度 8/13 周）动量 + 100 日（周度 20 周）均线斜率 + 价格在长均线上下。与短线同号标「确认」，否则「结构观察」（暂定结构、非正式配置）。JPY 上涨 = 日元升值，故「多JPY」= 做多日元期货。"],
  ["VEGA（买波 / 卖波）", "有上市波动率指数就用其一年分位：美股 VIX、黄金 GVZ、原油 OVX（通过 Yahoo + CBOE 官方历史 CSV 免 Key 拉取，修复了原版线上拉取失败的问题）。美债、欧元、日元、铜用自身 20 日已实现波动的一年分位。分位小于 10 且 RV5 大于 RV20 → 强买波；小于 25 且抬头 → 买波；大于 75 且回落 → 卖波；大于 90 且回落 → 强卖波。"],
  ["SKEW（风险逆转）", "正数 = 看跌尾溢价 = 偏空 RR。美股：0.45 × (SKEW−140)/12 + 0.40 × SPX 期权 25Δ RR/3 + 0.15 × 实现 RR/6。其余正常链：0.85 × 挂牌 25Δ RR/3 + 0.15 × 实现 RR/6；薄链自动调整为 50%/50% 防噪（实现 RR = 20 日下行半波动 − 上行半波动）。|mix| ≥ 0.55 才打偏空/偏多。挂牌与实现方向冲突时格子标 ⚠。"],
  ["GAMMA", "比较 RV5 与 RV20 及 5 日位移（σ 单位）。RV5/RV20 小于 0.85 且位移小于 1σ → 平静·收 theta；大于 1.15 → 初起；大于 1.6 或位移大于 2σ → 风暴（带方向）。"],
  ["Gamma-Skew（结构页）", "约定正值 = 15Δ Call 比 15Δ Put 更贵 = 偏 Call Gamma。最新读数融合免费期权链 15Δ call IV − 15Δ put IV 与 20 日实现翼差（上行半波动 − 下行半波动），再对过去一年实现翼差计算 z 分数。历史红绿柱 = 20 日实现翼差，蓝线 = 60 日同口径。Impulse = RV5/RV20 − 1。"],
  ["免费期权链清洗与期货点位映射（核心工程）", "使用 Yahoo Finance v7 免 Key 期权链拉取高流动性对应品种：^SPX→ES、IEF(7-10年美债，严格匹配ZN久期)→ZN、FXE→6E、FXY→6J、GLD→GC、CPER→HG、USO→CL。针对北京时间早上 9 点美股休市后的陈旧报价，先按 lastTradeDate 过滤出近 4.5 天活跃成交或紧价差合约，用平价公式 F = K + exp(rT)(C−P) 校准隐含远期价，再经 Black-76 反解与对数行权价加权二次微笑平滑，最后乘上 F_期货 / F_ETF 实时比例把 Call 墙、Put 墙与 Gamma Flip 还原至期货点位。"],
  ["Gamma Flip 与 GEX", "GEX = OI × Γ × 合约乘数 × F² × 1%（百万美元/涨跌 1%），Call 为正、Put 为负。Gamma Flip 是近端行权价由低到高累计净 GEX 由负转正的零点（离现价最近）：现价在 Flip 下 = 本地 Put Γ 主导；在 Flip 上 = 本地 Call Γ 主导。夹持带 = Put 墙到 Call 墙。注意不要与趋势模块的 200 日均线翻转价混淆。"],
  ["VOL 体制", "IV/RV 一年分位、VIX/VIX3M 期限结构、VVIX 共同判定：平静（分位小于 40）、混乱（分位大于 80 或 VVIX 大于 110 或 VIX/VIX3M 期限倒挂）、高Vol缓和（分位仍高但 RV5/RV20 小于 0.9）、其余中性。"],
  ["结构页基本面/仓位拆解", "翻转价 = 200 日均线；公允值 = 100 日均线（±8% 外为偏贵/偏便宜）。季节性用过去 8 个同日历月收益中位数与正收益胜率。玩家来自 CFTC Socrata 免 Key 周报：商品分项（管理资金 / 生产套保 / 掉期）与金融 TFF（杠杆基金 / 长期机构 / 做市商），统计主类净头寸 3 年滚动分位。"],
  ["每日早上 09:00 如何自动更新", "macOS 本地由 LaunchAgent 定时在每天 09:00 调用 /usr/bin/python3 执行 scripts/build_pro_free.py（零第三方依赖），一次性刷新 pro/data/*.json、pro/data/bundle.js 以及单文件离线版 vol_delta_desk_pro_standalone.html。打开网页或点「刷新」即可查看最新截面，同时自动写入浏览器本地存档。"]
];

function method() {
  return `<div class="card method">${METHOD.map(([a, b]) => `<h4>${esc(a)}</h4><p>${esc(b)}</p>`).join("")}</div>`;
}

const KEY = "volbias.free.snapshots.v1";
function snapshot(B) {
  try {
    const a = JSON.parse(localStorage.getItem(KEY) || "[]");
    const heat = Math.round(B.rows.reduce((s, r) => s + r.heat, 0) / B.rows.length * 10) / 10;
    const k = B.asOf + "|" + B.horizon;
    const n = a.filter(x => x.k !== k);
    n.unshift({
      k, date: B.asOf, h: B.horizon, heat, at: new Date().toISOString(),
      rows: B.rows.map(r => ({ id: r.id, s: r.short.score, l: r.long.score, v: r.vega.label, sk: r.skew.label, g: r.gamma.label, re: r.regime.label }))
    });
    localStorage.setItem(KEY, JSON.stringify(n.slice(0, 90)));
  } catch (e) {}
}

function archive() {
  let a = [];
  try { a = JSON.parse(localStorage.getItem(KEY) || "[]"); } catch (e) {}
  if (!a.length) return '<div class="card"><p class="muted">还没有本地存档。刷新看板后会按交易日自动留下快照。</p></div>';
  return `<div class="card"><div class="bar-actions"><button type="button" class="btn" id="exp-arch">导出存档 JSON</button><button type="button" class="btn" id="clr-arch">清空本地存档</button></div>
  <div class="table-wrap"><table><tr><th>日期</th><th>频率</th><th>均热度</th><th>记录时间</th><th class="hide-sm">各品种 短Δ/长Δ</th></tr>${a.map(x => `<tr><td class="num">${esc(x.date)}</td><td>${x.h === "daily" ? "日度" : "周度"}</td><td class="num">${fx(x.heat, 1)}</td><td class="num">${esc(new Date(x.at).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai" }))}</td><td class="hide-sm mono">${x.rows.map(r => `${esc(r.id)} ${r.s > 0 ? "+" : ""}${r.s}/${r.l > 0 ? "+" : ""}${r.l}`).join(" · ")}</td></tr>`).join("")}</table></div></div>`;
}

function exportArchive() {
  let raw = "[]";
  try { raw = localStorage.getItem(KEY) || "[]"; } catch (e) {}
  const blob = new Blob([raw], { type: "application/json;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "vol_delta_desk_snapshots.json";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  toast("已导出本地存档 JSON");
}

function render() {
  const v = $("#view");
  if (!v) return;
  v.innerHTML = { board, desk, data, method, archive }[S.t]();
  const B = S.board[S.h];
  if (B) {
    $("#foot").textContent = `数据截至 ${B.asOf} · 全免费数据源本地构建 ($0.00) · ${S.h === "daily" ? "日度" : "周度"} · ${B.sources.join(" · ")}`;
  }
}

document.addEventListener("click", e => {
  const t = e.target.closest("button,tr.row");
  if (!t) return;
  if (t.dataset.h) {
    S.h = t.dataset.h;
    document.querySelectorAll("#hz button").forEach(b => b.classList.toggle("on", b === t));
    snapshot(S.board[S.h]);
    render();
  } else if (t.dataset.t) {
    S.t = t.dataset.t;
    document.querySelectorAll("#tabs button").forEach(b => b.classList.toggle("on", b === t));
    render();
  } else if (t.dataset.a) {
    S.asset = t.dataset.a;
    render();
  } else if (t.dataset.jumpDesk) {
    S.asset = t.dataset.jumpDesk;
    S.t = "desk";
    document.querySelectorAll("#tabs button").forEach(b => b.classList.toggle("on", b.dataset.t === "desk"));
    $("#drawer").classList.add("hidden");
    render();
  } else if (t.matches("tr.row")) {
    drawer(t.dataset.id);
  } else if (t.id === "dclose") {
    $("#drawer").classList.add("hidden");
  } else if (t.id === "refresh") {
    load(true).then(() => {
      render();
      const B = S.board[S.h];
      toast(`已同步最新静态截面（截至 ${B ? B.asOf : "最新"}）`);
    }).catch(() => toast("已显示当前内置存档数据"));
  } else if (t.id === "memo") {
    openMemo();
  } else if (t.id === "copy-memo") {
    const pre = $("#memo-pre");
    if (pre) copyText(pre.textContent || "");
  } else if (t.id === "exp-arch") {
    exportArchive();
  } else if (t.id === "clr-arch") {
    try { localStorage.removeItem(KEY); } catch (err) {}
    render();
    toast("已清空本地存档记录");
  }
});

$("#drawer").addEventListener("click", e => {
  if (e.target.id === "drawer") $("#drawer").classList.add("hidden");
});

document.addEventListener("keydown", e => {
  if (e.key === "Escape") $("#drawer").classList.add("hidden");
});

load(false).then(render).catch(() => {
  $("#view").innerHTML = '<p class="muted">本地数据文件尚未生成，请先运行 python3 scripts/build_pro_free.py。</p>';
});
