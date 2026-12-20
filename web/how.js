/* "How it works" page: explains the scorecard and the AI with live data. Static; never calls a model. */
(() => {
  "use strict";

  const DATA = "data/";
  const $ = (id) => document.getElementById(id);

  // ---------- DOM helpers (text only; never innerHTML with data) ----------
  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "text") el.textContent = v;
      else if (k === "style") el.setAttribute("style", v);
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid instanceof Node ? kid : String(kid));
    return el;
  }
  const SVG = "http://www.w3.org/2000/svg";
  function s(tag, attrs, text) {
    const el = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v != null) el.setAttribute(k, v);
    if (text != null) el.textContent = text;
    return el;
  }
  const clear = (el) => { while (el.firstChild) el.removeChild(el.firstChild); return el; };

  // ---------- formatting ----------
  const nf = (dp) => new Intl.NumberFormat("en-US", { minimumFractionDigits: dp, maximumFractionDigits: dp });
  const signed = (v, dp = 0) => {
    if (v == null) return "—";
    const txt = nf(dp).format(Math.abs(v));
    return Number(txt.replace(/,/g, "")) === 0 ? txt : (v > 0 ? "+" : "−") + txt;   // never "−0"
  };
  const fmtPct = (v, dp = 2) => (v == null ? "—" : signed(v, dp) + "%");
  const parse = (iso) => (iso ? new Date(iso.length === 10 ? iso + "T12:00:00Z" : iso) : null);
  const minutesAgo = (iso) => { const d = parse(iso); return d ? (Date.now() - d.getTime()) / 60000 : null; };
  function rel(iso) {
    const m = minutesAgo(iso);
    if (m == null) return "unknown";
    if (m < 1) return "just now";
    if (m < 60) return `${Math.round(m)} min ago`;
    if (m < 48 * 60) return `${Math.round(m / 60)} h ago`;
    return `${Math.round(m / 1440)} days ago`;
  }
  const etFmt = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  const etShort = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", month: "short", day: "numeric", hour: "numeric" });
  const etDay = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", month: "short", day: "numeric" });
  const dayFmt = new Intl.DateTimeFormat("en-US", { timeZone: "UTC", weekday: "short", month: "short", day: "numeric" });
  const et = (iso) => (iso ? etFmt.format(parse(iso)) + " ET" : "—");
  const cap = (x) => (x ? x[0].toUpperCase() + x.slice(1) : x);
  const GLYPH = { bullish: "▲", bearish: "▼", neutral: "●" };
  const glyph = (dir) => h("span", { class: `glyph ${dir}`, "aria-hidden": "true", text: GLYPH[dir] || "●" });
  const dirOf = (v, band = 0) => (v == null ? "neutral" : v > band ? "bullish" : v < -band ? "bearish" : "neutral");

  // ---------- tooltip ----------
  function showTip(x, y, title, lines) {
    const t = clear($("tooltip"));
    t.append(h("strong", { text: title }), ...lines.filter(Boolean).map((l) => h("div", { text: l })));
    t.hidden = false;
    const r = t.getBoundingClientRect();
    t.style.left = Math.min(window.innerWidth - r.width - 8, Math.max(8, x + 14)) + "px";
    t.style.top = Math.max(8, y - r.height - 12) + "px";
  }
  const hideTip = () => { $("tooltip").hidden = true; };
  function hoverable(el, title, lines) {
    el.setAttribute("tabindex", "0");
    el.addEventListener("pointermove", (e) => showTip(e.clientX, e.clientY, title, lines));
    el.addEventListener("pointerleave", hideTip);
    el.addEventListener("focus", () => { const b = el.getBoundingClientRect(); showTip(b.left + b.width / 2, b.top, title, lines); });
    el.addEventListener("blur", hideTip);
    return el;
  }

  // ---------- copy ----------
  const WHY = {
    trend: "Markets trading above their long-run averages have tended to keep rising more often than not; below them, rallies fade more easily. The slowest signal, so it carries the most weight.",
    momentum: "Recent direction tends to persist for a while, but very sharp runs often pause. So momentum counts as positive until it looks stretched, then it starts to count against.",
    breadth: "A rally is sturdier when most sectors and the average stock join in, not only a handful of giant companies.",
    volatility: "The VIX shows how much investors pay for protection. Calm markets usually support stocks; jumps in fear usually come with selling.",
    futures: "S&P 500 futures trade almost around the clock, so they show how sentiment has moved since the stock market last closed.",
    macro: "Rising Treasury yields raise borrowing costs and make bonds a stronger alternative to stocks. A rising dollar trims the overseas earnings of US companies.",
  };
  const scoreWord = (v) => (v == null ? "No data" : v >= 0.5 ? "Clearly bullish" : v >= 0.15 ? "Mildly bullish" : v <= -0.5 ? "Clearly bearish" : v <= -0.15 ? "Mildly bearish" : "Neutral");

  // ---------- data ----------
  async function getJSON(name) {
    try {
      const r = await fetch(`${DATA}${name}?t=${Date.now()}`, { cache: "no-store" });
      return r.ok ? await r.json() : null;
    } catch { return null; }
  }
  let D = null;
  async function load() {
    const [card, latest, accuracy, history, stocks] = await Promise.all(
      ["scorecard.json", "latest.json", "accuracy.json", "history.json", "stocks.json"].map(getJSON));
    D = { card, latest, accuracy, history, stocks };
    render();
  }
  function render() {
    if (!D) return;
    const { card, latest, accuracy, stocks } = D;
    renderNow(card, latest);
    renderQuestions(card);
    renderGauge(card);
    renderFactors(card);
    renderWaterfall(card);
    renderTimeline(card, latest);
    renderAgree(card, latest);
    renderDots(latest);
    renderNumberLine(latest, accuracy);
    renderHitRates(accuracy);
    renderCompare(accuracy);
    renderPickExample(stocks, latest);
    renderShortlist(stocks);
  }
  const empty = (el, text) => clear(el).append(h("p", { class: "empty", text }));

  // ---------- live strip ----------
  function renderNow(card, latest) {
    const el = clear($("now-strip"));
    if (card) {
      el.append(h("div", { class: "now-item" },
        h("span", { class: "k", text: "Scorecard now" }),
        h("span", { class: "v" }, glyph(card.direction), ` ${signed(card.composite)} · ${card.label}`),
        h("span", { class: "d", text: `updated ${rel(card.generated_at)}` })));
    }
    if (latest && latest.outlook) {
      const ms = latest.model_status || {};
      el.append(h("div", { class: "now-item" },
        h("span", { class: "k", text: "AI outlook" }),
        h("span", { class: "v" }, glyph(latest.outlook), ` ${cap(latest.outlook)} · ${latest.confidence}%`),
        h("span", { class: "d", text: `written ${rel(latest.generated_at)}${ms.available === false ? " · AI currently unavailable" : ""}` })));
    }
    el.hidden = !el.childNodes.length;
  }

  // ---------- six questions ----------
  function sbar(score) {
    // Diverging score bar, -1..+1, filled from the centre.
    const wrap = h("div", { class: "sbar", "aria-hidden": "true" }, h("span", { class: "mid" }));
    if (score != null) {
      const w = Math.min(1, Math.abs(score)) * 50;
      wrap.append(h("span", { class: `fill ${score >= 0 ? "bull" : "bear"}`, style: score >= 0 ? `left:50%;width:${w}%` : `right:50%;width:${w}%` }));
    }
    return wrap;
  }
  function renderQuestions(card) {
    const box = clear($("questions"));
    if (!card) return empty(box, "The scorecard appears after the next run.");
    for (const g of card.groups) {
      const pct = Math.round((g.weight || 0) * 100);
      box.append(h("article", { class: "q" },
        h("div", { class: "q-head" }, h("h3", { text: g.name }), h("span", { class: "pill", text: `${pct}% weight` })),
        h("p", { class: "q-question", text: g.question }),
        h("p", { class: "q-why", text: WHY[g.key] || "" }),
        h("div", { class: "q-score" }, sbar(g.score),
          h("p", { class: "q-val" }, h("strong", { text: g.score == null ? "—" : signed(g.score, 2) }), " ", h("span", { class: "muted", text: scoreWord(g.score) }))),
        g.factors.length
          ? h("ul", { class: "q-readings" }, ...g.factors.map((f) => h("li", {},
              h("span", { class: "r-name", text: f.name }), h("span", { class: "r-val", text: f.reading }),
              h("span", { class: "r-note", text: `${f.note} Rule: ${f.rule}.` }))))
          : h("p", { class: "muted small", text: "No data this run, so this question is left out and the others are re-weighted." })));
    }
  }

  // ---------- gauge ----------
  function renderGauge(card) {
    const box = clear($("gauge"));
    if (!card) return empty(box, "No scorecard yet.");
    const nb = card.thresholds.neutral_band, st = card.thresholds.strong;
    const W = 800, H = 96, L = 16, R = 16, y0 = 34, th = 18;
    const x = (v) => L + ((v + 100) / 200) * (W - L - R);
    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, class: "gauge-svg", role: "img",
      "aria-label": `Composite score ${signed(card.composite)} on a scale from minus 100 to plus 100: ${card.label}.` });
    const zones = [[-100, -st, "z-bear2", "Bearish"], [-st, -nb, "z-bear1", "Leans bearish"], [-nb, nb, "z-neu", "Neutral"], [nb, st, "z-bull1", "Leans bullish"], [st, 100, "z-bull2", "Bullish"]];
    zones.forEach(([a, b, cls, label], i) => {
      svg.append(s("rect", { class: `zone ${cls}`, x: x(a) + (i ? 1 : 0), y: y0, width: x(b) - x(a) - (i ? 1 : 0) - (i < 4 ? 1 : 0), height: th,
        rx: i === 0 || i === 4 ? 4 : 0 }));
      svg.append(s("text", { class: "axis-label zone-label", x: (x(a) + x(b)) / 2, y: y0 - 10, "text-anchor": "middle" }, label));
    });
    for (const v of [-100, -st, -nb, 0, nb, st, 100]) {
      svg.append(s("text", { class: "axis-label", x: x(v), y: y0 + th + 18, "text-anchor": v === -100 ? "start" : v === 100 ? "end" : "middle" }, signed(v)));
    }
    const cx = x(Math.max(-100, Math.min(100, card.composite)));
    svg.append(s("line", { class: "gauge-needle", x1: cx, x2: cx, y1: y0 - 4, y2: y0 + th + 4 }));
    svg.append(s("circle", { class: "gauge-knob", cx, cy: y0 + th / 2, r: 7 }));
    box.append(svg);
    const agree = card.agreement != null ? ` ${Math.round(card.agreement * 100)}% of the readings that lean one way agree with it.` : "";
    box.append(h("p", { class: "gauge-read" }, glyph(card.direction), h("strong", { text: ` ${signed(card.composite)} · ${card.label}.` }),
      h("span", { class: "muted", text: `${agree} Based on ${card.coverage.factors} readings across ${card.coverage.groups} of ${card.coverage.groups_total} questions.` })),
      h("p", { class: "caption", text: `Bands: below −${st} bearish · −${st} to −${nb} leans bearish · −${nb} to +${nb} neutral · +${nb} to +${st} leans bullish · above +${st} bullish.` }));
  }

  // ---------- per-factor diverging bars (HTML so labels wrap on small screens) ----------
  function renderFactors(card) {
    const box = clear($("factor-chart"));
    const tbl = clear($("factor-table"));
    if (!card) return empty(box, "No scorecard yet.");
    const rows = card.groups.flatMap((g) => g.factors.map((f) => ({ ...f, groupName: g.name })));
    if (!rows.length) return empty(box, "No readings this run.");
    const max = Math.max(5, ...rows.map((r) => Math.abs(r.contribution || 0)));
    $("today-sub").textContent = `The composite is ${signed(card.composite)} (${card.label.toLowerCase()}). Below is every reading behind it, as of ${et(card.generated_at)}.`;
    const list = h("div", { class: "dbars", role: "list" });
    let lastGroup = null;
    for (const r of rows) {
      if (r.groupName !== lastGroup) { list.append(h("p", { class: "dbars-group", text: r.groupName })); lastGroup = r.groupName; }
      const c = r.contribution || 0;
      const w = (Math.abs(c) / max) * 50;
      const row = h("div", { class: "dbar", role: "listitem", "aria-label": `${r.name}: reading ${r.reading}, ${signed(c, 1)} points` },
        h("span", { class: "dbar-label" }, h("span", { text: r.name }), h("span", { class: "muted", text: ` · ${r.reading}` })),
        h("span", { class: "dbar-track" }, h("span", { class: "mid" }),
          Math.abs(c) > 0.05 ? h("span", { class: `fill ${c >= 0 ? "bull" : "bear"}`, style: c >= 0 ? `left:50%;width:${w}%` : `right:50%;width:${w}%` }) : null),
        h("span", { class: "dbar-val", text: signed(c, 1) }));
      list.append(hoverable(row, r.name, [`Reading: ${r.reading}`, `Score: ${signed(r.score, 2)} (${scoreWord(r.score).toLowerCase()})`, `Adds ${signed(c, 1)} points to the composite`, r.note, `Rule: ${r.rule}`]));
    }
    box.append(list, h("p", { class: "caption", text: `Scale: the longest bar is ${nf(1).format(max)} points. Bars add up to the composite of ${signed(card.composite)}.` }));
    tbl.append(h("div", { class: "tbl-wrap" }, h("table", { class: "tbl" },
      h("thead", {}, h("tr", {}, ...["Question", "Reading", "Value", "Score (−1 to +1)", "Points"].map((t) => h("th", { scope: "col", text: t })))),
      h("tbody", {}, ...rows.map((r) => h("tr", {}, h("td", { text: r.groupName }), h("td", { text: r.name }), h("td", { text: r.reading }),
        h("td", { text: signed(r.score, 2) }), h("td", { text: signed(r.contribution, 1) })))))));
  }

  // ---------- waterfall (horizontal, HTML) ----------
  function renderWaterfall(card) {
    const box = clear($("waterfall"));
    if (!card) return empty(box, "No scorecard yet.");
    const steps = [];
    let run = 0;
    for (const g of card.groups) {
      if (g.contribution == null) { steps.push({ name: g.name, missing: true }); continue; }
      steps.push({ name: g.name, from: run, to: run + g.contribution, delta: g.contribution, weight: g.effective_weight });
      run += g.contribution;
    }
    const pts = [0, card.composite, ...steps.filter((x) => !x.missing).flatMap((x) => [x.from, x.to])];
    let lo = Math.min(...pts), hi = Math.max(...pts);
    const pad = Math.max(4, (hi - lo) * 0.08);
    lo = Math.min(-10, lo - pad); hi = Math.max(10, hi + pad);
    const pos = (v) => ((v - lo) / (hi - lo)) * 100;
    const list = h("div", { class: "wf", role: "list" });
    const zero = pos(0);
    const bar = (a, b, cls) => h("span", { class: `wf-bar ${cls}`, style: `left:${pos(Math.min(a, b))}%;width:${Math.max(0.6, Math.abs(pos(b) - pos(a)))}%` });
    for (const st of steps) {
      const label = h("span", { class: "wf-label" }, h("span", { text: st.name }),
        st.missing ? h("span", { class: "muted", text: " · no data" }) : h("span", { class: "muted", text: ` · ${Math.round(st.weight * 100)}%` }));
      const track = h("span", { class: "wf-track" }, h("span", { class: "zero", style: `left:${zero}%` }),
        st.missing ? null : bar(st.from, st.to, st.delta >= 0 ? "bull" : "bear"));
      const row = h("div", { class: "wf-row", role: "listitem", "aria-label": st.missing ? `${st.name}: no data` : `${st.name}: ${signed(st.delta, 1)} points, running total ${signed(st.to, 1)}` },
        label, track, h("span", { class: "wf-val", text: st.missing ? "—" : signed(st.delta, 1) }));
      list.append(st.missing ? row : hoverable(row, st.name, [`${signed(st.delta, 1)} points`, `Running total: ${signed(st.to, 1)}`, `Weight this run: ${Math.round(st.weight * 100)}%`]));
    }
    list.append(h("div", { class: "wf-row total", role: "listitem", "aria-label": `Composite: ${signed(card.composite, 1)}` },
      h("span", { class: "wf-label" }, h("strong", { text: "Composite" })),
      h("span", { class: "wf-track" }, h("span", { class: "zero", style: `left:${zero}%` }), bar(0, card.composite, "total")),
      h("span", { class: "wf-val" }, h("strong", { text: signed(card.composite, 1) }))));
    box.append(list, h("p", { class: "caption", text: `Axis runs from ${signed(Math.round(lo))} to ${signed(Math.round(hi))}; the thin line marks zero. Weights are re-balanced when a question has no data.` }));
  }

  // ---------- timeline: scorecard line + AI calls in their own lane ----------
  function renderTimeline(card, latest) {
    const box = clear($("timeline"));
    const tbl = clear($("timeline-table"));
    const pts = ((card && card.history) || []).filter((p) => p.composite != null);
    if (pts.length < 2) return empty(box, "The timeline fills in hour by hour. Check back after a few runs.");
    // AI calls come from the dashboard history file (every outlook the model wrote in the last 30 days).
    const ai = (D.history && D.history.outlooks) || [];
    const nb = card.thresholds.neutral_band;
    const W = 800, H = 280, L = 40, R = 12, laneY = 16, T = 44, B = 28;
    const t = pts.map((p) => parse(p.t).getTime());
    const aiT = ai.map((o) => parse(o.generated_at).getTime());
    const t0 = Math.min(...t, ...aiT), t1 = Math.max(...t, ...aiT), span = t1 - t0 || 1;
    const vmax = Math.max(40, ...pts.map((p) => Math.abs(p.composite))) ;
    const lim = Math.min(100, Math.ceil(vmax / 20) * 20);
    const x = (v) => L + ((v - t0) / span) * (W - L - R);
    const y = (v) => T + (1 - (v + lim) / (2 * lim)) * (H - T - B);
    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", tabindex: "0",
      "aria-label": `Scorecard composite over time, ${pts.length} hourly readings from ${signed(Math.min(...pts.map((p) => p.composite)))} to ${signed(Math.max(...pts.map((p) => p.composite)))}. The table below lists every value.` });
    svg.append(s("rect", { class: "band bull", x: L, width: W - L - R, y: y(lim), height: y(nb) - y(lim) }));
    svg.append(s("rect", { class: "band bear", x: L, width: W - L - R, y: y(-nb), height: y(-lim) - y(-nb) }));
    for (const v of [-lim, -nb, 0, nb, lim]) {
      svg.append(s("line", { class: v === 0 ? "gridline zero" : "gridline", x1: L, x2: W - R, y1: y(v), y2: y(v) }));
      svg.append(s("text", { class: "axis-label", x: L - 8, y: y(v) + 4, "text-anchor": "end" }, signed(v)));
    }
    svg.append(s("text", { class: "axis-label", x: L, y: laneY + 4 }, "AI calls"));
    svg.append(s("line", { class: "gridline", x1: L + 56, x2: W - R, y1: laneY, y2: laneY }));
    for (let i = 0; i <= 4; i++) {
      const tv = t0 + (span * i) / 4;
      svg.append(s("text", { class: "axis-label", x: x(tv), y: H - 8, "text-anchor": i === 0 ? "start" : i === 4 ? "end" : "middle" },
        (span < 2 * 86400000 ? etShort : etDay).format(new Date(tv))));
    }
    svg.append(s("path", { class: "series-line ink", d: pts.map((p, i) => `${i ? "L" : "M"}${x(t[i]).toFixed(1)},${y(p.composite).toFixed(1)}`).join("") }));
    const r = 5;
    ai.forEach((o, i) => {
      const cx = Math.max(L + 64, x(aiT[i])), cy = laneY;
      const shape = o.outlook === "bullish" ? s("path", { d: `M${cx},${cy - r - 1}L${cx + r + 1},${cy + r}L${cx - r - 1},${cy + r}Z` })
        : o.outlook === "bearish" ? s("path", { d: `M${cx - r - 1},${cy - r}L${cx + r + 1},${cy - r}L${cx},${cy + r + 1}Z` })
        : s("circle", { cx, cy, r });
      shape.setAttribute("class", `pt ${o.outlook}`);
      svg.append(shape);
    });
    const cross = s("line", { class: "crosshair", y1: T, y2: H - B, visibility: "hidden" });
    const dot = s("circle", { class: "pt ink", r: 4.5, visibility: "hidden" });
    svg.append(cross, dot);
    const aiAt = (tv) => { let best = null; ai.forEach((o, i) => { if (aiT[i] <= tv) best = o; }); return best; };
    let active = pts.length - 1;
    const show = (i, cx, cy) => {
      active = i;
      const p = pts[i];
      cross.setAttribute("x1", x(t[i])); cross.setAttribute("x2", x(t[i])); cross.setAttribute("visibility", "visible");
      dot.setAttribute("cx", x(t[i])); dot.setAttribute("cy", y(p.composite)); dot.setAttribute("visibility", "visible");
      const rect = svg.getBoundingClientRect();
      const a = aiAt(t[i]);
      showTip(cx ?? rect.left + (x(t[i]) / W) * rect.width, cy ?? rect.top + (y(p.composite) / H) * rect.height,
        `Scorecard ${signed(p.composite)} · ${cap(dirOf(p.composite, nb))}`, [et(p.t), a ? `AI outlook then: ${cap(a.outlook)} ${a.confidence}%` : "No AI outlook yet"]);
    };
    const hit = s("rect", { class: "hit", x: L, y: T, width: W - L - R, height: H - T - B });
    hit.addEventListener("pointermove", (e) => {
      const rect = svg.getBoundingClientRect();
      const sx = ((e.clientX - rect.left) / rect.width) * W;
      let best = 0, bd = Infinity;
      t.forEach((tv, i) => { const dd = Math.abs(x(tv) - sx); if (dd < bd) { bd = dd; best = i; } });
      show(best, e.clientX, e.clientY);
    });
    const off = () => { hideTip(); cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); };
    hit.addEventListener("pointerleave", off);
    svg.append(hit);
    svg.addEventListener("keydown", (e) => {
      if (e.key === "ArrowLeft") { show(Math.max(0, active - 1)); e.preventDefault(); }
      if (e.key === "ArrowRight") { show(Math.min(pts.length - 1, active + 1)); e.preventDefault(); }
      if (e.key === "Escape") off();
    });
    svg.addEventListener("focus", () => show(active));
    svg.addEventListener("blur", off);
    box.append(svg, h("p", { class: "caption", text: `Shaded areas mark readings beyond ±${nb}, where the scorecard leans one way. The top lane marks each outlook the AI wrote.` }));
    tbl.append(h("div", { class: "tbl-wrap" }, h("table", { class: "tbl" },
      h("thead", {}, h("tr", {}, ...["Time (ET)", "Scorecard", "Reading"].map((x) => h("th", { scope: "col", text: x })))),
      h("tbody", {}, ...[...pts].reverse().map((p) => h("tr", {}, h("td", { text: et(p.t) }), h("td", { text: signed(p.composite) }), h("td", { text: cap(dirOf(p.composite, nb)) })))))));
  }

  // ---------- AI vs scorecard ----------
  function renderAgree(card, latest) {
    const box = clear($("agree"));
    if (!card || !latest || !latest.outlook) return empty(box, "Shown once both the scorecard and an AI outlook exist.");
    const nb = card.thresholds.neutral_band;
    const sc = dirOf(card.composite, nb);
    const agree = sc === latest.outlook;
    const g = latest.generation || {};
    const ageH = (minutesAgo(latest.generated_at) || 0) / 60;
    let verdict;
    if (agree) verdict = `They agree: both read the market as ${latest.outlook}.`;
    else if (sc === "neutral") verdict = `The AI is ${latest.outlook}, while the scorecard is neutral. The AI is leaning on something the rules weigh less, such as the news, the calendar or how signals fit together.`;
    else if (latest.outlook === "neutral") verdict = `The scorecard ${card.label.toLowerCase()}, while the AI is neutral, so it sees reasons for caution that the rules don't capture.`;
    else verdict = `They disagree: the AI is ${latest.outlook}, the scorecard ${card.label.toLowerCase()}. Treat both with extra caution.`;
    box.append(h("div", { class: "vs" },
      h("div", { class: "vs-side" }, h("p", { class: "k", text: "Scorecard (now)" }),
        h("p", { class: "v" }, glyph(sc), ` ${signed(card.composite)}`), h("p", { class: "d", text: card.label })),
      h("div", { class: "vs-mid", "aria-hidden": "true", text: agree ? "=" : "≠" }),
      h("div", { class: "vs-side" }, h("p", { class: "k", text: `AI outlook (${rel(latest.generated_at)})` }),
        h("p", { class: "v" }, glyph(latest.outlook), ` ${cap(latest.outlook)}`), h("p", { class: "d", text: `${latest.confidence}% confidence` }))),
      h("p", { class: "vs-verdict", text: verdict }),
      ...[ageH > 6 ? h("p", { class: "caption", text: `Note: the AI outlook is ${rel(latest.generated_at).replace(" ago", "")} old while the scorecard is current, so part of any gap may simply be time.` }) : null,
      g.scorecard && g.scorecard.composite != null ? h("p", { class: "caption", text: `When the AI wrote its outlook, the scorecard read ${signed(g.scorecard.composite)} (${g.scorecard.label.toLowerCase()}).` }) : null].filter(Boolean));
  }

  // ---------- confidence dots ----------
  function renderDots(latest) {
    const box = clear($("dots"));
    if (!latest || latest.confidence == null) return empty(box, "No AI outlook yet.");
    const c = latest.confidence, n = Math.round(c / 10);
    $("dots-title").textContent = `What ${c}% confidence means`;
    const row = h("div", { class: "dots", role: "img", "aria-label": `${n} filled circles out of 10` });
    for (let i = 0; i < 10; i++) row.append(h("span", { class: i < n ? "on" : "" }));
    box.append(row, h("p", { class: "dots-text" }, h("strong", { text: `About ${n} times in 10` }), ` the AI expects a ${latest.outlook} call made with ${c}% confidence to be right, and about ${10 - n} times in 10 to be wrong.`),
      h("p", { class: "caption", text: "Each circle is one imagined day like today. Filled circles are the days the call would be right." }));
  }

  // ---------- grading number line ----------
  function renderNumberLine(latest, acc) {
    const box = clear($("numberline"));
    const band = (acc && acc.neutral_band_pct) ?? 0.25;
    const bench = (acc && acc.benchmark) || "SPY";
    const moves = ((acc && acc.comparison) || []).filter((r) => r.return_pct != null);
    const lim = Math.max(1.5, ...moves.map((m) => Math.min(4, Math.abs(m.return_pct)) + 0.25));
    const W = 800, H = moves.length ? 132 : 104, L = 16, R = 16, y0 = 40, th = 22;
    const x = (v) => L + ((Math.max(-lim, Math.min(lim, v)) + lim) / (2 * lim)) * (W - L - R);
    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", class: "nl-svg",
      "aria-label": `${bench} daily move: below minus ${band}% a bearish call is right; between minus and plus ${band}% a neutral call is right; above plus ${band}% a bullish call is right.` });
    const zones = [[-lim, -band, "z-bear1", "Bearish call right"], [-band, band, "z-neu", "Neutral"], [band, lim, "z-bull1", "Bullish call right"]];
    zones.forEach(([a, b, cls, label], i) => {
      svg.append(s("rect", { class: `zone ${cls}`, x: x(a) + (i ? 1 : 0), y: y0, width: x(b) - x(a) - (i ? 1 : 0) - (i < 2 ? 1 : 0), height: th, rx: i !== 1 ? 4 : 0 }));
      svg.append(s("text", { class: "axis-label zone-label", x: (x(a) + x(b)) / 2, y: y0 - 10, "text-anchor": "middle" }, label));
    });
    const ticks = [-lim, -1, -band, 0, band, 1, lim].filter((v, i, a) => a.indexOf(v) === i && Math.abs(v) <= lim);
    for (const v of ticks) svg.append(s("text", { class: v === 0 ? "axis-label tick-zero" : "axis-label", x: x(v), y: y0 + th + 18, "text-anchor": v === -lim ? "start" : v === lim ? "end" : "middle" }, fmtPct(v, Math.abs(v) < 1 && v !== 0 ? 2 : 1)));
    moves.slice(0, 30).forEach((m) => {
      const c = s("circle", { class: `pt ${dirOf(m.return_pct, band)}`, cx: x(m.return_pct), cy: y0 + th + 34, r: 6 });
      c.addEventListener("pointermove", (e) => showTip(e.clientX, e.clientY, dayFmt.format(parse(m.session_date)), [`${bench} ${fmtPct(m.return_pct)}`]));
      c.addEventListener("pointerleave", hideTip);
      svg.append(c);
    });
    box.append(svg);
    const o = latest && latest.outlook;
    $("numberline-caption").textContent = (o
      ? `The current call is ${o}. It is right if ${bench} ${o === "bullish" ? `rises more than ${band}%` : o === "bearish" ? `falls more than ${band}%` : `moves less than ${band}% either way`} on the graded day. `
      : "") + (moves.length ? "Dots below the bar are the actual moves on graded days." : "Actual daily moves will appear as dots once days have been graded.");
  }

  // ---------- hit rates ----------
  function renderHitRates(acc) {
    const box = clear($("hitrates"));
    const ai = acc && acc.windows && acc.windows.all;
    const sc = acc && acc.scorecard && acc.scorecard.windows && acc.scorecard.windows.all;
    const rows = [
      ["AI analyst", ai && ai.hit_rate, ai && ai.n],
      ["Signal scorecard", sc && sc.hit_rate, sc && sc.n],
      ["Always bullish", ai && ai.baseline_bullish_hit_rate, ai && ai.n],
    ];
    if (!rows.some((r) => r[2] > 0)) {
      const pending = ((acc && acc.pending) || 0) + ((acc && acc.scorecard && acc.scorecard.pending) || 0);
      return empty(box, `No days graded yet${pending ? ` (${pending} call${pending === 1 ? "" : "s"} waiting for the close)` : ""}. The first results appear after the next trading day closes.`);
    }
    const list = h("div", { class: "hbars", role: "list" });
    for (const [name, rate, n] of rows) {
      list.append(h("div", { class: "hbar", role: "listitem", "aria-label": `${name}: ${rate == null ? "no data" : nf(0).format(rate) + "%"}` },
        h("span", { class: "hbar-label", text: name }),
        h("span", { class: "hbar-track" }, rate == null ? null : h("span", { class: "fill", style: `width:${Math.max(1, rate)}%` })),
        h("span", { class: "hbar-val", text: rate == null ? "—" : `${nf(0).format(rate)}%` }),
        h("span", { class: "hbar-n muted", text: n ? `${n} day${n === 1 ? "" : "s"}` : "" })));
    }
    box.append(list, h("p", { class: "caption", text: "With only a few graded days these numbers move a lot. Look for a gap that holds over months." }));
  }

  function renderCompare(acc) {
    const box = clear($("compare-table"));
    const rows = (acc && acc.comparison) || [];
    if (!rows.length) return empty(box, "Days appear here as calls are recorded before each open.");
    const res = (x) => (!x ? "—" : x.hit == null ? `${cap(x.outlook)} · pending` : `${cap(x.outlook)} · ${x.hit ? "✓ right" : "✗ wrong"}`);
    box.append(h("div", { class: "tbl-wrap" }, h("table", { class: "tbl" },
      h("thead", {}, h("tr", {}, ...["Day", "S&P move", "AI", "Scorecard"].map((t) => h("th", { scope: "col", text: t })))),
      h("tbody", {}, ...rows.slice(0, 12).map((r) => h("tr", {},
        h("td", { text: dayFmt.format(parse(r.session_date)) }),
        h("td", { text: r.return_pct == null ? "—" : fmtPct(r.return_pct) }),
        h("td", { text: res(r.ai) }),
        h("td", { text: res(r.scorecard) })))))));
  }

  // ---------- stock picks ----------
  const money = (v) => (v == null ? "—" : "$" + new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(v));
  const yahoo = (t) => `https://finance.yahoo.com/quote/${encodeURIComponent(String(t).replace(".", "-"))}`;
  function renderPickExample(stocks, latest) {
    const box = $("pick-example");
    if (!box) return;
    const ai = latest && latest.picks, sc = stocks && stocks.screen_picks;
    const set = ai && (!sc || ai.target_session >= sc.target_session) ? ai : sc;
    const p = set && (set.buy || [])[0];
    if (!p || p.beta == null) return empty(box, "The worked example appears with the next set of picks.");
    const m = set.market_move_pct || 0, frac = set.session_fraction_left ?? 1;
    const own = (Math.max(Math.abs(p.score), 30) / 100) * 0.25 * (p.typical_move || 0);
    const steps = [
      ["Start from the price", `${p.ticker} at ${money(p.base)}`],
      ["Expected S&P 500 move", `${fmtPct(m)}, from the ${ai && set === ai ? "AI's outlook" : "signal scorecard"} (a 100% confident call would mean ±1%)`],
      ["Times its market sensitivity", `beta ${p.beta.toFixed(2)} → ${fmtPct(p.beta * m)}`],
      ["Plus the pick's own call", `${p.side === "buy" ? "up" : p.kind === "too uncertain" ? "no lean" : "down"}: a quarter of its typical ${(p.typical_move || 0).toFixed(2)}% daily move, scaled by how strong its score is (${signed(p.score)}) → ${fmtPct(p.own_move_pct ?? own)}`],
      ...(frac < 0.99 ? [["Scaled to the time left today", `${Math.round(frac * 100)}% of the session remains`]] : []),
      ["Predicted close", `${fmtPct(p.expected_pct)} → ${money(p.predicted)}`],
      ["Likely range", `± one typical daily move (${(p.range_pct || 0).toFixed(2)}%): ${money(p.low)} to ${money(p.high)}`],
    ];
    clear(box).append(
      h("dl", { class: "glossary steps" }, ...steps.map(([k, v]) => h("div", {}, h("dt", { text: k }), h("dd", { text: v })))),
      h("p", { class: "caption", text: "The AI chooses which stocks to pick; it never sets the price. About 2 closes in 3 should land inside the likely range, and the dashboard tracks whether they do." }));
  }
  function renderShortlist(stocks) {
    const box = $("shortlist");
    if (!box) return;
    const rows = (stocks && stocks.shortlist) || [];
    if (!rows.length) return empty(box, "The shortlist appears after the next update.");
    const ROLE = { strong: "Strongest", weak: "Weakest", volatile: "Unusually volatile" };
    clear(box).append(
      h("p", { class: "caption", text: `${stocks.scored} S&P 500 stocks scored; prices ${stocks.live ? "live" : "as of the last close"}. The AI picks only from this list.` }),
      h("div", { class: "tbl-wrap" }, h("table", { class: "tbl" },
        h("caption", { class: "visually-hidden", text: "Today's stock shortlist" }),
        h("thead", {}, h("tr", {}, ...["Stock", "Group", "Score", "3 mo vs S&P", "vs 200-day", "Analyst target", "Next earnings"].map((t) => h("th", { scope: "col", text: t })))),
        h("tbody", {}, ...rows.map((r) => h("tr", {},
          h("td", {}, h("a", { href: yahoo(r.ticker), target: "_blank", rel: "noopener", text: r.ticker }), h("span", { class: "muted", text: " " + r.name })),
          h("td", { text: ROLE[r.role] || r.role }),
          h("td", { text: signed(r.score) }),
          h("td", { text: fmtPct(r.rs_3m, 1) }),
          h("td", { text: fmtPct(r.vs_200d, 1) }),
          h("td", { text: r.target_upside == null ? "—" : fmtPct(r.target_upside, 1) }),
          h("td", { text: r.earnings ? dayFmt.format(parse(r.earnings)) : "—" })))))));
  }

  // ---------- theme + motion ----------
  function setupTheme() {
    const btn = document.querySelector(".theme-toggle");
    btn.addEventListener("click", () => {
      const cur = document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
      const next = cur === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = next;
      try { localStorage.setItem("theme", next); } catch {}
      render();
    });
  }
  function setupReveal() {
    const els = document.querySelectorAll(".reveal");
    if (!("IntersectionObserver" in window) || matchMedia("(prefers-reduced-motion: reduce)").matches) { els.forEach((e) => e.classList.add("in")); return; }
    const io = new IntersectionObserver((entries) => entries.forEach((en) => { if (en.isIntersecting) { en.target.classList.add("in"); io.unobserve(en.target); } }), { rootMargin: "0px 0px -8% 0px" });
    els.forEach((e) => io.observe(e));
    setTimeout(() => els.forEach((e) => e.classList.add("in")), 2500);
  }

  document.addEventListener("DOMContentLoaded", async () => {
    setupTheme();
    setupReveal();
    window.addEventListener("scroll", hideTip, { passive: true });
    load();
    setInterval(() => { if (!document.hidden) load(); }, 5 * 60 * 1000);
  });
})();
