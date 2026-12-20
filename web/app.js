/* US Market Outlook dashboard. Static: reads JSON written by the agent; never calls a model. */
(() => {
  "use strict";

  const DATA = "data/";
  const REFRESH_MS = 5 * 60 * 1000;
  const $ = (id) => document.getElementById(id);
  const state = { data: null };

  // ---------- tiny DOM helper (text only; never innerHTML with data) ----------
  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "text") el.textContent = v;
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid instanceof Node ? kid : String(kid));
    return el;
  }
  const SVG = "http://www.w3.org/2000/svg";
  function s(tag, attrs) {
    const el = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v != null) el.setAttribute(k, v);
    return el;
  }
  const safeUrl = (u) => (typeof u === "string" && /^https?:\/\//i.test(u) ? u : null);
  const clear = (el) => { while (el.firstChild) el.removeChild(el.firstChild); return el; };

  // ---------- formatting ----------
  const nf = (dp) => new Intl.NumberFormat("en-US", { minimumFractionDigits: dp, maximumFractionDigits: dp });
  const fmtNum = (v, dp = 2) => (v == null ? "—" : nf(dp).format(v));
  const fmtPct = (v, dp = 2) => (v == null ? "—" : (v > 0 ? "+" : v < 0 ? "−" : "") + nf(dp).format(Math.abs(v)) + "%");
  const fmtBp = (v) => (v == null ? "—" : (v > 0 ? "+" : v < 0 ? "−" : "") + nf(0).format(Math.abs(v)) + " bp");
  const parse = (iso) => (iso ? new Date(iso.length === 10 ? iso + "T00:00:00Z" : iso) : null);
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
  const etDay = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", month: "short", day: "numeric" });
  const utcDay = new Intl.DateTimeFormat("en-US", { timeZone: "UTC", month: "short", day: "numeric" });
  const etTime = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  function et(iso) {
    const d = parse(iso);
    if (!d) return "—";
    // Date-only values (daily data) are calendar dates, not instants: never shift them by time zone.
    if (iso.length === 10) return utcDay.format(d) + " (daily)";
    return etFmt.format(d) + " ET";
  }
  const cap = (x) => (x ? x[0].toUpperCase() + x.slice(1) : x);
  const GLYPH = { bullish: "▲", bearish: "▼", neutral: "●" };
  const glyph = (dir) => h("span", { class: `glyph ${dir}`, "aria-hidden": "true", text: GLYPH[dir] || "●" });
  const dirOf = (v) => (v == null ? "neutral" : v > 0 ? "bullish" : v < 0 ? "bearish" : "neutral");

  // ---------- data ----------
  async function getJSON(name) {
    try {
      const r = await fetch(`${DATA}${name}?t=${Date.now()}`, { cache: "no-store" });
      return r.ok ? await r.json() : null;
    } catch { return null; }
  }
  async function load() {
    document.body.classList.add("loading-dim");
    const [latest, snapshot, health, history, accuracy, card, stocks] = await Promise.all(
      ["latest.json", "snapshot.json", "health.json", "history.json", "accuracy.json", "scorecard.json", "stocks.json"].map(getJSON));
    document.body.classList.remove("loading-dim");
    if (!latest && !snapshot && !health) {
      if (!state.data) showBanner("crit", "!", "The dashboard couldn't load any data yet. The agent may not have completed its first run.");
      return;
    }
    state.data = { latest, snapshot, health, history, accuracy, card, stocks };
    render();
  }

  function render() {
    const d = state.data;
    if (!d) return;
    renderBanner(d);
    renderHero(d.latest, d.health, d.card);
    renderNarrative(d.latest, d.snapshot);
    renderPicks(d.latest, d.stocks);
    renderModel(d.latest, d.health, d.accuracy);
    renderScorecard(d.card, d.latest);
    renderMarkets(d.snapshot);
    renderTrack(d.history, d.accuracy);
    renderSources(d.latest, d.health);
    renderHealth(d.health, d.latest);
  }

  // ---------- banner ----------
  function showBanner(kind, icon, text) {
    const b = $("banner");
    clear(b).append(h("span", { class: "icon", "aria-hidden": "true", text: icon }), h("span", { text }));
    b.className = `banner ${kind}`;
    b.hidden = false;
  }
  function renderBanner({ health, latest, snapshot }) {
    const agent = (health && health.agent) || {};
    const staleAfter = agent.stale_after_minutes || 45, alertAfter = agent.alert_after_minutes || 120;
    const age = minutesAgo(agent.last_run_at);
    const b = $("banner");
    if (age == null) { b.hidden = true; return; }
    if (age > alertAfter) {
      showBanner("crit", "!", `The site hasn't updated for ${rel(agent.last_run_at).replace(" ago", "")}. Everything below may be out of date.`);
    } else if (age > staleAfter) {
      showBanner("warn", "!", `The last update was ${rel(agent.last_run_at)}. Updates are sometimes a few minutes late; it should catch up shortly.`);
    } else if (snapshot && snapshot.stale) {
      showBanner("warn", "!", "Market data couldn't be refreshed on the latest update; showing the previous prices.");
    } else {
      b.hidden = true;
    }
  }

  // ---------- hero ----------
  const OUTAGE = { auth: "access refused", rate_limit: "usage limit reached", timeout: "timed out", disabled: "paused" };
  function renderHero(latest, health, card) {
    const title = $("hero-title");
    if (!latest || !latest.outlook) {
      const paused = health && health.agent && health.agent.llm_enabled === false;
      clear(title).append(h("span", { id: "hero-word", text: "No outlook yet" }));
      $("confidence").hidden = true;
      $("hero-meta").textContent = paused
        ? "AI analysis is paused. Market data below is still live and updates every 15 minutes."
        : "The first outlook appears after the next AI update.";
      return;
    }
    const o = latest.outlook;
    clear(title).append(glyph(o), h("span", { id: "hero-word", text: cap(o) + "." }));
    $("hero-eyebrow").textContent = `US stock market outlook · ${latest.horizon === "1 week" ? "next week" : "next session"}`;
    const c = Math.max(0, Math.min(100, latest.confidence));
    const meter = $("confidence").querySelector(".meter");
    meter.setAttribute("aria-valuenow", String(c));
    meter.setAttribute("aria-valuetext", `${c} out of 100`);
    requestAnimationFrame(() => { meter.querySelector(".meter-fill").style.width = c + "%"; });
    clear($("confidence-label")).append(
      `${c}% confidence `,
      h("span", { class: "muted", text: "· " + confBand(c).label.toLowerCase() }));
    $("confidence").hidden = false;
    const placeholder = latest.is_placeholder ? " · test outlook (no AI)" : "";
    const checked = latest.last_checked_at && minutesAgo(latest.last_checked_at) < minutesAgo(latest.generated_at) - 1
      ? ` · checked again ${rel(latest.last_checked_at)}${latest.last_check_reason === "no material change" ? ", no big change" : ""}` : "";
    $("hero-meta").textContent = `Updated ${rel(latest.generated_at)} (${et(latest.generated_at)})${checked}${placeholder}`;

    const note = $("model-note");
    const ms = latest.model_status || {};
    const outlookAge = minutesAgo(latest.generated_at);
    const live = card ? ` The signal scorecard is still live: ${Math.round(card.composite) > 0 ? "+" : ""}${Math.round(card.composite) || 0} (${card.label.toLowerCase()}), updated ${rel(card.generated_at)}.` : "";
    if (ms.available === false) {
      note.textContent = (ms.kind === "disabled"
        ? `AI analysis is paused. This outlook is from ${rel(latest.generated_at)}.`
        : `The AI is temporarily unavailable (${OUTAGE[ms.kind] || "error"}). This outlook is from ${rel(latest.generated_at)}.${ms.retry_after ? " Next try after " + et(ms.retry_after) + "." : ""}`) + live;
      note.hidden = false;
    } else if (outlookAge != null && outlookAge > 12 * 60) {
      note.textContent = `This outlook is ${rel(latest.generated_at).replace(" ago", "")} old.${live}`;
      note.hidden = false;
    } else note.hidden = true;
  }

  // ---------- the model ----------
  const BANDS = [
    { lo: 0, hi: 59, label: "Close to a coin flip", meaning: "The evidence is mixed; this call is barely better than guessing." },
    { lo: 60, hi: 69, label: "A modest lean", meaning: "More signals point one way than the other, but a miss would not be surprising." },
    { lo: 70, hi: 79, label: "A firmer lean", meaning: "Most signals agree. Markets still often move against signals like these." },
    { lo: 80, hi: 100, label: "A strong lean", meaning: "Signals line up clearly. Still a probability, never a certainty." },
  ];
  const confBand = (c) => BANDS.find((b) => c >= b.lo && c <= b.hi) || BANDS[0];
  const modelName = (id) => {
    if (!id) return "AI model";
    if (id === "fake-rule-based") return "Rule-based placeholder";
    const m = /^claude-([a-z]+)-(\d+)-(\d+)/.exec(id);
    return m ? `Claude ${cap(m[1])} ${m[2]}.${m[3]}` : id;
  };
  const sessionDay = (d) => new Intl.DateTimeFormat("en-US", { timeZone: "UTC", weekday: "short", month: "short", day: "numeric" }).format(parse(d));
  function triggerLabel(reason) {
    const r = reason || "";
    if (r.startsWith("material change")) {
      const NAMES = { spx: "S&P 500 move", ndx: "Nasdaq move", es: "S&P futures move", vix: "VIX level", us10y: "10-year yield",
        dxy: "dollar", wti: "oil", session: "market session", catalysts: "a major release is near" };
      const parts = r.slice(15).replace(/^:\s*/, "").split("; ").map((p) => {
        const k = p.split(":")[0].trim();
        return NAMES[k] || (/headline/.test(p) ? "breaking market news" : p);
      });
      return ["Markets moved", `Enough changed to update: ${parts.join(", ")}.`];
    }
    if (r.startsWith("outlook older")) return ["Scheduled refresh", `The previous outlook was ${r.replace("outlook older than ", "over ")} old.`];
    if (r === "no current outlook") return ["First outlook", "There was no outlook yet."];
    if (r === "forced") return ["Manual refresh", "A fresh outlook was requested."];
    return [r ? cap(r) : "—", ""];
  }

  function renderModel(latest, health, acc) {
    const L = latest || {};
    const has = !!L.outlook;
    $("model").hidden = !has;
    if (!has) return;
    const runs = (health && health.runs) || [];
    // Older outlooks predate the "generation" block: recover what we can from the run log.
    const runRec = runs.find((r) => r.started_at === L.generated_at && r.llm && r.llm.called) || {};
    const llm = runRec.llm || {};
    const g = L.generation || {};
    const attempts = g.attempts ?? llm.attempts;
    const trigger = g.trigger || llm.reason;
    const facts = L.facts || [];
    const factSources = new Set(facts.map((f) => f.source).filter((x) => x && x !== "indicators"));
    const allCites = [...(L.summary_citations || []), ...["drivers", "risks", "catalysts"].flatMap((k) => (L[k] || []).flatMap((x) => x.citations || []))];
    const cited = g.facts_cited ?? new Set(allCites.map((c) => c.id)).size;

    // balance of evidence (count of drivers by direction; text carries every number)
    const dirs = g.driver_directions || (L.drivers || []).reduce((a, d) => ((a[d.direction] = (a[d.direction] || 0) + 1), a), {});
    const total = (dirs.bullish || 0) + (dirs.neutral || 0) + (dirs.bearish || 0);
    const bal = clear($("balance"));
    if (total) {
      const bar = h("div", { class: "balance", role: "img", "aria-label": `${dirs.bullish || 0} bullish, ${dirs.neutral || 0} mixed, ${dirs.bearish || 0} bearish drivers` });
      for (const k of ["bullish", "neutral", "bearish"]) if (dirs[k]) bar.append(h("span", { class: `seg ${k}`, style: `flex-grow:${dirs[k]}` }));
      const up = dirs.bullish || 0, down = dirs.bearish || 0;
      const lean = up > down ? `${up} of ${total} drivers point higher` : down > up ? `${down} of ${total} drivers point lower` : "Drivers are evenly split";
      const against = L.outlook === "bullish" ? down : L.outlook === "bearish" ? up : 0;
      bal.append(bar,
        h("ul", { class: "legend balance-legend" },
          ...[["bullish", "Bullish"], ["neutral", "Mixed"], ["bearish", "Bearish"]].map(([k, t]) =>
            h("li", {}, glyph(k), h("strong", { text: String(dirs[k] || 0) }), " " + t))),
        h("p", { class: "caption", text: `${lean}${against ? `, while ${against} point${against === 1 ? "s" : ""} the other way` : ""}. ` +
          `The model weighs how strong each signal is, not just the count, and lands on ${cap(L.outlook)} at ${L.confidence}% confidence.` }));
    }

    // stat tiles
    const [trigShort, trigLong] = triggerLabel(trigger);
    const stats = clear($("model-stats"));
    const checkedAt = L.last_checked_at || (health && health.agent && health.agent.last_run_at);
    const tiles = [
      ["AI analyst", modelName(g.model || L.model), "Weighs every data point listed on this page"],
      ["Data points read", String(facts.length || g.facts_available || "—"), `From ${factSources.size || "—"} sources · ${cited} used as evidence`],
      ["Why it updated", trigShort, trigLong],
      ["Last check", checkedAt ? rel(checkedAt) : "—",
        L.last_check_reason === "no material change" ? "Fresh data showed no big change, so this outlook stands" : "The data is checked every 15 minutes"],
    ];
    for (const [k, v, d] of tiles) stats.append(h("div", { class: "stat" }, h("p", { class: "k", text: k }), h("p", { class: "v sm", text: v }), h("p", { class: "d", text: d })));

    // confidence scale
    const band = confBand(L.confidence);
    $("conf-title").textContent = `What ${L.confidence}% confidence means`;
    const scale = clear($("conf-scale"));
    scale.append(h("ol", { class: "scale", "aria-label": "Confidence scale" },
      ...BANDS.map((b) => h("li", { class: b === band ? "on" : null, "aria-current": b === band ? "true" : null },
        h("span", { class: "r", text: b.lo === 0 ? "<60%" : b.hi === 100 ? `${b.lo}%+` : `${b.lo}–${b.hi}%` }), h("span", { class: "t", text: b.label })))),
      h("p", { class: "caption", text: `${band.meaning} At ${L.confidence}%, the model expects calls like this to be right about ${Math.round(L.confidence / 10)} times in 10. ` +
        "The calibration chart under Track record checks whether that holds up." }));

    // grading
    const off = g.official || {};
    const pending = ((acc && acc.recent) || []).find((r) => r.hit == null);
    const target = off.session_date || (pending && pending.session_date);
    const bench = off.benchmark || (acc && acc.benchmark) || "SPY";
    const band_ = off.neutral_band_pct ?? (acc && acc.neutral_band_pct) ?? 0.25;
    const rule = L.outlook === "bullish" ? `closes more than ${band_}% above its previous close`
      : L.outlook === "bearish" ? `closes more than ${band_}% below its previous close` : `closes within ±${band_}% of its previous close`;
    const isOfficial = off.is_official ?? (pending && pending.made_at === L.generated_at);
    const w = (acc && acc.windows && acc.windows.all) || {};
    const grading = clear($("grading"));
    grading.append(
      h("p", { class: "grade-head" }, target ? `${isOfficial ? "Official call" : "Outlook"} for ${sessionDay(target)}: ` : "", glyph(L.outlook), ` ${cap(L.outlook)} at ${L.confidence}%`),
      h("p", { text: `It counts as a hit if ${bench} ${rule} that day.` }),
      h("p", { class: "caption", text: isOfficial === false
        ? "This outlook was made while the market was open, so it is informational. Only the last outlook before the 9:30 ET open is graded."
        : "The last outlook before the 9:30 ET open is the one graded; it can still update until then." }),
      h("p", { class: "caption", text: w.n > 0
        ? `Track record so far: ${fmtNum(w.hit_rate, 0)}% over ${w.n} graded call${w.n === 1 ? "" : "s"}, versus ${fmtNum(w.baseline_bullish_hit_rate, 0)}% for simply saying "bullish" every day.`
        : "No calls have been graded yet. Results appear after each session closes and are compared with an always-bullish baseline." }));

    // pipeline
    const src = (health && health.sources) || {};
    const srcAll = Object.values(src).filter((x) => x.status !== "disabled").length, srcOk = Object.values(src).filter((x) => x.status === "ok").length;
    const steps = [
      ["Collect", `Prices for indices, sectors, futures, rates, oil, gold, the dollar and crypto; every S&P 500 stock with analyst targets and earnings dates; news headlines; and the economic calendar${srcAll ? ` (${srcOk} of ${srcAll} sources responded on the latest update)` : ""}.`],
      ["Measure", `Turns them into ${facts.length || "about 150"} data points an analyst would check: returns, trend against the 50- and 200-day averages, RSI, breadth, the VIX's ranking, yield spreads, and a score for every S&P 500 stock.`],
      ["Decide", "Asks the AI again only when markets move enough, or at least every 2 hours while open and every 6 hours while closed."],
      ["Weigh", `${modelName(g.model || L.model)} gives a direction and confidence, the reasons, risks and upcoming events, and up to 5 stocks to buy and 5 to avoid from the shortlist.`],
      ["Check", "Every number the AI writes must match a data point it cites, and every pick must be an S&P 500 stock from the shortlist. Answers that fail are sent back once; if they still fail, the previous outlook stays."],
      ["Grade", `The call made before the open is graded against ${bench} after the close, and so is every stock pick.`],
    ];
    clear($("pipeline")).append(...steps.map(([t, d]) => h("li", {}, h("strong", { text: t }), h("span", { text: d }))));
  }

  function renderScorecard(card, latest) {
    const box = $("sc-card");
    if (!card) { box.hidden = true; return; }
    box.hidden = false;
    const ai = latest && latest.outlook;
    const nb = (card.thresholds && card.thresholds.neutral_band) || 15;
    const scDir = card.composite >= nb ? "bullish" : card.composite <= -nb ? "bearish" : "neutral";
    const verdict = !ai ? "" : scDir === ai ? `Agrees with the AI's ${ai} call.`
      : scDir === "neutral" ? `Neutral, while the AI is ${ai}: the AI is weighing context the rules don't capture, such as news and the calendar.`
      : `Disagrees with the AI (${ai}). Treat the outlook with extra caution.`;
    const top = card.groups.filter((g) => g.contribution != null).sort((a, b) => Math.abs(b.contribution) - Math.abs(a.contribution)).slice(0, 2);
    clear($("sc-body")).append(
      h("div", { class: "sc-row" },
        h("p", { class: "sc-num" }, glyph(scDir), `${Math.round(card.composite) > 0 ? "+" : Math.round(card.composite) < 0 ? "−" : ""}${Math.abs(Math.round(card.composite))}`),
        h("div", { class: "sc-text" },
          h("p", {}, h("strong", { text: card.label }), h("span", { class: "muted", text: ` · −100 to +100 · updated ${rel(card.generated_at)}` })),
          h("p", { class: "muted", text: `${verdict}${top.length ? ` Biggest influences: ${top.map((g) => `${g.name.toLowerCase()} (${g.contribution > 0 ? "+" : "−"}${Math.abs(Math.round(g.contribution))})`).join(", ")}.` : ""}` }))),
      h("a", { class: "how-link", href: "how-it-works.html#today", text: "See every reading behind the score →" }));
  }

  // ---------- stock picks ----------
  const money = (v) => (v == null ? "—" : "$" + nf(2).format(v));
  function currentPicks(latest, stocks) {
    const ai = latest && latest.picks;
    const sc = stocks && stocks.screen_picks;
    if (ai && (!sc || ai.target_session >= sc.target_session)) return { set: ai, fromAi: true };
    if (sc && (sc.buy || []).length) return { set: sc, fromAi: false };
    return ai ? { set: ai, fromAi: true } : null;
  }
  function rangeBar(p, now) {
    const vals = [p.low, p.high, p.predicted, now].filter((v) => v != null);
    const lo = Math.min(...vals), hi = Math.max(...vals);
    const pad = (hi - lo) * 0.08 || 1, a = lo - pad, b = hi + pad;
    const pos = (v) => ((v - a) / (b - a)) * 100;
    const up = p.predicted >= (now ?? p.base);
    return h("div", { class: "rng", role: "img", "aria-label": `Likely close between ${money(p.low)} and ${money(p.high)}; predicted ${money(p.predicted)}${now != null ? `; now ${money(now)}` : ""}.` },
      h("span", { class: "rng-band", style: `left:${pos(p.low)}%;width:${pos(p.high) - pos(p.low)}%` }),
      now != null ? h("span", { class: "rng-now", style: `left:${pos(now)}%` }) : null,
      h("span", { class: `rng-pred ${up ? "bullish" : "bearish"}`, style: `left:${pos(p.predicted)}%` }));
  }
  function pickItem(p, quotes, side) {
    const q = quotes[p.ticker];
    const now = q ? q[0] : p.base, chg = q ? q[1] : null;
    const exp = now ? (p.predicted / now - 1) * 100 : p.expected_pct;
    const url = safeUrl(p.url) || `https://finance.yahoo.com/quote/${encodeURIComponent(p.ticker.replace(".", "-"))}`;
    return h("li", { class: "pick" },
      h("div", { class: "pick-head" },
        h("a", { class: "tkr", href: url, target: "_blank", rel: "noopener", "aria-label": `${p.ticker}, ${p.name}: open on Yahoo Finance in a new tab` },
          p.ticker, h("span", { class: "ext", "aria-hidden": "true", text: "↗" })),
        h("span", { class: "pick-name", text: `${p.name}${p.sector ? " · " + p.sector : ""}` }),
        side === "avoid" && p.kind ? h("span", { class: `tag ${p.kind === "too uncertain" ? "tag-unc" : "tag-down"}`, text: p.kind === "too uncertain" ? "Too uncertain" : "Likely to fall" }) : null),
      h("dl", { class: "pick-nums" },
        h("div", {}, h("dt", { text: "Now" }), h("dd", {}, money(now), chg != null ? h("span", { class: "muted", text: ` ${fmtPct(chg)}` }) : null)),
        h("div", {}, h("dt", { text: "Predicted close" }), h("dd", {}, h("strong", { text: money(p.predicted) }), h("span", { class: "muted", text: ` ${fmtPct(exp)}` }))),
        h("div", {}, h("dt", { text: "Likely range" }), h("dd", { text: `${money(p.low)} – ${money(p.high)}` }))),
      rangeBar(p, now),
      h("p", { class: "claim", text: p.reason }),
      (p.citations || []).length ? chips(p.citations) : null);
  }
  function renderPicks(latest, stocks) {
    const cur = currentPicks(latest, stocks);
    $("picks").hidden = !cur;
    if (!cur) return;
    const { set, fromAi } = cur;
    const quotes = (stocks && stocks.quotes) || {};
    const day = set.target_session ? sessionDay(set.target_session) : "the next session";
    const who = fromAi ? `Chosen by the AI ${rel(set.made_at)}` : "Top-ranked by the stock screen while the AI's picks for this session are pending";
    $("picks-sub").textContent = `${who}, from a shortlist of the strongest, weakest and most volatile of ${stocks && stocks.scored ? stocks.scored : "the ~500"} S&P 500 stocks. Predicted closes are for ${day}. Select a ticker to open it on Yahoo Finance.`;
    for (const side of ["buy", "avoid"]) {
      const list = clear($(`${side}-list`));
      const items = set[side] || [];
      items.forEach((p) => list.append(pickItem(p, quotes, side)));
      if (!items.length) list.append(h("li", { class: "empty", text: side === "buy" ? "No buys this session: nothing on the shortlist looks strong enough." : "None." }));
      $(`${side}-count`).textContent = items.length ? `· ${items.length}` : "";
    }
    $("picks-key").textContent = "Each bar is the likely closing range (about 2 days in 3 close inside it). The colored dot is the predicted close; the dark line is the price now. "
      + "Predicted closes come from a fixed formula: the expected S&P 500 move, how strongly the stock follows the index, and the direction of the pick.";
    renderPicksRecord(stocks && stocks.record);
  }
  function renderPicksRecord(rec) {
    const box = clear($("picks-record"));
    if (!rec || !rec.sessions) {
      box.append(h("p", { class: "caption", text: "Picks are graded after every close: a buy is right if it beats the S&P 500 that day, and an avoid is right if it trails it. Each predicted close is compared with the actual close. The first results appear after the next session." + (rec && rec.pending ? ` ${rec.pending} picks are waiting to be graded.` : "") }));
      return;
    }
    const a = rec.all;
    const tiles = [
      ["Buys that beat the S&P 500", a.buy.right_rate, "%", a.buy.n ? `${a.buy.n} graded · average ${fmtPct(a.buy.avg_vs_sp500)} vs the S&P 500` : "None graded yet"],
      ["Avoids that trailed the S&P 500", a.avoid.right_rate, "%", a.avoid.n ? `${a.avoid.n} graded · average ${fmtPct(a.avoid.avg_vs_sp500)} vs the S&P 500` : "None graded yet"],
      ["Closes inside the likely range", a.in_range_rate, "%", `Over ${rec.sessions} session${rec.sessions === 1 ? "" : "s"}; about 68% is expected`],
      ["Average miss on the predicted close", a.avg_close_error_pct, "%", "Gap between predicted and actual close"],
    ];
    box.append(h("div", { class: "grid stats" }, ...tiles.map(([k, v, u, d]) => h("div", { class: "stat" },
      h("p", { class: "k", text: k }), h("p", { class: "v", text: v == null ? "—" : `${fmtNum(v, Number.isInteger(v) ? 0 : 2)}${u}` }), h("p", { class: "d", text: d })))));
    const last = rec.last_session;
    if (last && last.rows && last.rows.length) box.append(h("div", { class: "tbl-wrap" }, h("table", { class: "tbl" },
      h("caption", { class: "tbl-cap", text: `Last graded session: ${sessionDay(last.date)}` }),
      h("thead", {}, h("tr", {}, ...["Stock", "Call", "Predicted", "Actual", "Day", "vs S&P 500", "Result"].map((t) => h("th", { scope: "col", text: t })))),
      h("tbody", {}, ...last.rows.map((r) => h("tr", {},
        h("td", {}, h("a", { href: `https://finance.yahoo.com/quote/${encodeURIComponent(r.symbol)}`, target: "_blank", rel: "noopener", text: r.ticker })),
        h("td", { text: r.side === "buy" ? "Buy" : "Avoid" }),
        h("td", { text: money(r.predicted) }), h("td", { text: money(r.actual) }),
        h("td", { text: fmtPct(r.return_pct) }),
        h("td", { text: r.sp500_pct == null ? "—" : fmtPct(r.return_pct - r.sp500_pct) }),
        h("td", { text: r.right == null ? "—" : r.right ? "✓ Right" : "✗ Wrong" })))))));
  }

  // ---------- citations ----------
  let citeSeq = 0;
  function chips(citations) {
    const wrap = h("div", { class: "chips" });
    for (const c of citations || []) {
      const id = `cite-${++citeSeq}`;
      const detail = h("div", { class: "cite-detail", id, hidden: true },
        h("dl", {},
          h("dt", { text: "Data" }), h("dd", { text: c.label }),
          h("dt", { text: "Value" }), h("dd", { text: c.value }),
          h("dt", { text: "Source" }), h("dd", {}, safeUrl(c.url) ? h("a", { href: c.url, rel: "noopener", target: "_blank", text: c.source_name }) : c.source_name),
          h("dt", { text: "As of" }), h("dd", { text: et(c.as_of) + (c.live ? " · live" : "") })));
      const btn = h("button", {
        class: "chip", type: "button", "aria-expanded": "false", "aria-controls": id,
        onclick: () => { const open = btn.getAttribute("aria-expanded") === "true"; btn.setAttribute("aria-expanded", String(!open)); detail.hidden = open; },
      }, shortSource(c));
      wrap.append(btn, detail);
    }
    return wrap;
  }
  function shortSource(c) {
    if (c.kind === "headline" || c.kind === "stock_news") return c.value;   // publisher name
    if (c.kind === "stock") return c.label.split(" ")[0] + " data";
    if (c.kind === "event") return "Calendar";
    // Name the data point itself ("S&P 500 5-day return"), so chips are distinguishable at a glance.
    const lbl = (c.label || "").replace(/^Scorecard (group: )?/, "Scorecard: ").replace(/ \(.*?\)/g, "");
    return lbl.length > 36 ? lbl.slice(0, 34).trimEnd() + "…" : lbl || (c.source_name || c.source);
  }

  function renderNarrative(latest, snapshot) {
    citeSeq = 0;
    const L = latest || {};
    $("summary").textContent = L.summary || "";
    clear($("summary-cites")).append(...(L.summary ? chips(L.summary_citations).childNodes : []));
    $("uncertainty").textContent = L.uncertainty_note ? `Uncertainty: ${L.uncertainty_note}` : "";

    const drivers = clear($("drivers"));
    for (const d of L.drivers || []) {
      drivers.append(h("li", {},
        h("span", { class: "dir" }, glyph(d.direction), cap(d.direction)),
        h("p", { class: "claim", text: d.claim }),
        chips(d.citations)));
    }
    const risks = clear($("risks"));
    for (const r of L.risks || []) risks.append(h("li", {}, h("p", { class: "claim", text: r.text }), chips(r.citations)));
    if (!(L.risks || []).length) risks.append(h("li", {}, h("p", { class: "claim muted", text: "No risks listed." })));
    const cats = clear($("catalysts"));
    for (const c of L.catalysts || []) cats.append(h("li", {}, h("p", { class: "claim", text: c.event }), h("p", { class: "when", text: c.when }), chips(c.citations)));
    if (!(L.catalysts || []).length) {
      // No model catalysts: fall back to the official calendar so the section is still useful.
      const upcoming = ((snapshot && snapshot.calendar) || []).filter((e) => !e.released).slice(0, 4);
      for (const e of upcoming) {
        const url = safeUrl(e.url);
        cats.append(h("li", {}, h("p", { class: "claim", text: e.name }), h("p", { class: "when" }, e.when_et,
          url ? [" · ", h("a", { href: url, rel: "noopener", target: "_blank", text: (e.source || "").toUpperCase() || "Source" })] : null)));
      }
      if (!upcoming.length) cats.append(h("li", {}, h("p", { class: "claim muted", text: "No scheduled releases in the next two weeks." })));
    }
  }

  // ---------- markets ----------
  function spark(values) {
    if (!values || values.length < 2) return null;
    const w = 200, hgt = 40, pad = 4;
    const min = Math.min(...values), max = Math.max(...values), span = max - min || 1;
    const x = (i) => pad + (i * (w - 2 * pad)) / (values.length - 1);
    const y = (v) => hgt - pad - ((v - min) / span) * (hgt - 2 * pad);
    const d = values.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join("");
    const svg = s("svg", { class: "spark", viewBox: `0 0 ${w} ${hgt}`, preserveAspectRatio: "none", "aria-hidden": "true", focusable: "false" });
    svg.append(s("path", { d, "vector-effect": "non-scaling-stroke" }));
    const lx = x(values.length - 1), ly = y(values[values.length - 1]);
    const dot = s("circle", { cx: lx, cy: ly, r: 3.5, "vector-effect": "non-scaling-stroke" });
    svg.append(dot);
    return svg;
  }
  function quoteCard(q) {
    if (q.hidden) {
      return h("article", { class: "quote" }, h("p", { class: "quote-name", text: q.name }), h("p", { class: "muted", text: "Hidden (licence restrictions)" }));
    }
    const isYield = q.unit === "yield";
    const price = isYield ? `${fmtNum(q.price, 3)}%` : fmtNum(q.price, q.price >= 1000 ? 0 : 2);
    const chgVal = isYield ? q.change_bp : q.change_pct;
    const chgText = isYield ? fmtBp(q.change_bp) : fmtPct(q.change_pct);
    const dir = dirOf(chgVal);
    return h("article", { class: "quote", "aria-label": `${q.name}: ${price}, ${chgText}` },
      h("div", { class: "quote-head" },
        h("p", { class: "quote-name", text: q.name }),
        h("span", { class: `badge ${q.live ? "live" : "stale"}`, text: q.live ? "Live" : "As of close" })),
      h("p", { class: "quote-price", text: price }),
      h("p", { class: "quote-chg" }, glyph(dir), chgText, h("span", { class: "muted", text: isYield ? " vs prior close" : q.change_basis === "since_close" ? " since 4pm close" : " today" })),
      spark(q.spark),
      h("p", { class: "quote-foot" },
        h("span", { text: et(q.as_of) }),
        safeUrl(q.url) ? h("a", { href: q.url, rel: "noopener", target: "_blank", text: q.source === "yahoo" ? "Yahoo" : q.source }) : null));
  }
  function cryptoCard(key, c, name, sparkFrom) {
    const el = quoteCard({
      name, price: c.price, change_pct: c.change_24h_pct, unit: "price",
      live: (minutesAgo(c.as_of) ?? 999) < 60, as_of: c.as_of,
      url: `https://www.coingecko.com/en/coins/${key === "btc" ? "bitcoin" : "ethereum"}`,
      source: "CoinGecko", spark: sparkFrom ? sparkFrom.spark : [],
    });
    const m = el.querySelector(".quote-chg .muted");
    if (m) m.textContent = " 24h";
    return el;
  }

  function heatColor(v) {
    const css = getComputedStyle(document.documentElement);
    const max = parseFloat(css.getPropertyValue("--heat-max")) || 60;
    const t = Math.max(-1, Math.min(1, (v || 0) / 2));   // ±2% saturates
    const p = Math.round(Math.abs(t) * max);
    return `color-mix(in oklab, var(${t >= 0 ? "--bull" : "--bear"}) ${p}%, var(--heat-mid))`;
  }

  function renderMarkets(snap) {
    if (!snap) return;
    const sess = snap.session || {};
    const open = sess.state === "open";
    const sub = open
      ? "US markets are open. Equity quotes are live (typically delayed up to 15 minutes by the source)."
      : `US markets are ${sess.state === "holiday" ? "closed for a holiday" : sess.state === "pre" ? "in pre-market" : sess.state === "post" ? "in after-hours" : "closed"}. Equity figures are as of the last close; futures, crypto and FX trade around the clock. Next open ${et(sess.next_open_utc)}.`;
    $("markets-sub").textContent = sub + (snap.stale ? " Showing the previous snapshot because sources failed." : "");

    const g = snap.groups || {};
    const fill = (id, items) => { const el = clear($(id)); for (const q of items || []) el.append(quoteCard(q)); if (!(items || []).length) el.append(h("p", { class: "empty", text: "No data this run." })); };
    fill("g-index", g.index);
    fill("g-volatility", g.volatility);
    fill("g-futures", g.futures);

    const macro = clear($("g-macro"));
    for (const q of [...(g.commodities || []), ...(g.fx || [])]) macro.append(quoteCard(q));
    const cr = snap.crypto || {};
    for (const [key, name] of [["btc", "Bitcoin"], ["eth", "Ether"]]) {
      const yq = (g.crypto || []).find((q) => q.key === key);
      if (cr[key]) macro.append(cryptoCard(key, cr[key], name, yq));
      else if (yq) macro.append(quoteCard(yq));
    }
    if (vixPct(snap) != null) {
      const v = $("g-volatility").querySelector(".quote");
      if (v) v.append(h("p", { class: "caption", text: `1-year percentile: ${vixPct(snap)}th (higher = more fear than usual).` }));
    }

    // sector heat grid (diverging, value always printed as text)
    const heat = clear($("g-sector"));
    const sectors = [...(g.sector || [])].sort((a, b) => (b.change_pct ?? -99) - (a.change_pct ?? -99));
    for (const q of sectors) {
      heat.append(h("div", { class: "cell", role: "listitem", style: `background:${heatColor(q.change_pct)}`, "aria-label": `${q.name} ${fmtPct(q.change_pct)}` },
        h("p", { class: "n", text: q.name }), h("p", { class: "s", text: q.symbol }),
        h("p", { class: "v" }, h("span", { class: "visually-hidden", text: q.change_pct > 0 ? "up " : q.change_pct < 0 ? "down " : "" }), fmtPct(q.change_pct))));
    }
    const b = snap.breadth || {};
    $("breadth").textContent = b.sectors_total
      ? `${b.sectors_up} of ${b.sectors_total} sectors are up today; ${b.sectors_above_50dma} of ${b.sectors_total} are above their 50-day average.` +
        (b.rsp_minus_spy_1m != null ? ` Equal-weight vs cap-weight S&P 500 over 1 month: ${fmtPct(b.rsp_minus_spy_1m)}.` : "") +
        " Shading: blue is up, red is down, and stronger shades mean bigger moves (capped at ±2%)."
      : "";

    // rates
    const rates = clear($("g-rates"));
    const rq = Object.fromEntries((g.rates || []).map((q) => [q.key, q]));
    const off = (snap.rates || {}).official || {};
    const curve = (snap.rates || {}).curve || {};
    const tbl = h("table", { class: "rates-table" },
      h("caption", { class: "visually-hidden", text: "US Treasury yields" }),
      h("thead", {}, h("tr", {}, h("th", { scope: "col", text: "Maturity" }), h("th", { scope: "col", text: "Intraday" }), h("th", { scope: "col", text: "Change" }), h("th", { scope: "col", text: "Official close" }))),
      h("tbody", {}, ...[["2-year", null, "us2y"], ["5-year", "us5y", null], ["10-year", "us10y", "us10y"], ["30-year", "us30y", "us30y"]].map(([lbl, k, ok]) => {
        const q = k ? rq[k] : null;
        return h("tr", {}, h("th", { scope: "row", text: lbl }),
          h("td", { text: q && !q.hidden ? fmtNum(q.price, 3) + "%" : "—" }),
          h("td", { text: q && !q.hidden ? fmtBp(q.change_bp) : "—" }),
          h("td", { text: ok && off[ok] != null ? fmtNum(off[ok], 2) + "%" : "—" }));
      })));
    rates.append(tbl,
      h("p", { class: "caption", text:
        `Curve (official${off.date ? ", " + off.date : ""}): 2s10s ${curve.spread_2s10s_bp != null ? fmtBp(curve.spread_2s10s_bp) : "—"}, 10s30s ${curve.spread_10s30s_bp != null ? fmtBp(curve.spread_10s30s_bp) : "—"}. ` +
        "Intraday yields from Yahoo; official daily par yields from " + (off.source === "fred" ? "FRED." : "the U.S. Treasury.") }));

    // headlines
    const news = clear($("news"));
    for (const n of snap.headlines || []) {
      const url = safeUrl(n.link);
      news.append(h("li", {},
        url ? h("a", { href: url, rel: "noopener", target: "_blank", text: n.title }) : h("span", { text: n.title }),
        h("span", { class: "meta" }, `${n.source} · ${rel(n.published)}`, n.market_moving ? h("span", { class: "flag", text: "market-moving" }) : null)));
    }
    if (!(snap.headlines || []).length) news.append(h("li", { class: "empty", text: "No headlines available." }));
  }
  const vixPct = (snap) => (snap.vix_percentile_1y == null ? null : Math.round(snap.vix_percentile_1y));

  // ---------- tooltip ----------
  const tip = () => $("tooltip");
  function showTip(x, y, title, lines) {
    const t = clear(tip());
    t.append(h("strong", { text: title }), ...lines.map((l) => h("div", { text: l })));
    t.hidden = false;
    const r = t.getBoundingClientRect();
    t.style.left = Math.min(window.innerWidth - r.width - 8, Math.max(8, x + 14)) + "px";
    t.style.top = Math.max(8, y - r.height - 12) + "px";
  }
  const hideTip = () => { tip().hidden = true; };

  // ---------- track record ----------
  function renderTrack(history, acc) {
    $("method").textContent = acc ? acc.method : "Accuracy is computed once official calls have been scored.";
    const stats = clear($("accuracy-stats"));
    const w = (acc && acc.windows) || {};
    for (const [key, label] of [["30d", "Hit rate · 30 days"], ["90d", "Hit rate · 90 days"], ["all", "Hit rate · all time"]]) {
      const x = w[key] || {};
      const has = x.n > 0;
      const better = has && x.baseline_bullish_hit_rate != null ? x.hit_rate - x.baseline_bullish_hit_rate : null;
      stats.append(h("div", { class: "stat" },
        h("p", { class: "k", text: label }),
        h("p", { class: "v", text: has ? `${fmtNum(x.hit_rate, 0)}%` : "—" }),
        h("p", { class: "d", text: has
          ? `${x.n} scored call${x.n === 1 ? "" : "s"} · always-bullish baseline ${fmtNum(x.baseline_bullish_hit_rate, 0)}%${better != null ? (better >= 0 ? " (beating it)" : " (trailing it)") : ""}`
          : "No scored calls yet" })));
    }
    const sw = acc && acc.scorecard && acc.scorecard.windows && acc.scorecard.windows.all;
    stats.append(h("div", { class: "stat" }, h("p", { class: "k", text: "Scorecard hit rate · all time" }),
      h("p", { class: "v", text: sw && sw.n ? `${fmtNum(sw.hit_rate, 0)}%` : "—" }),
      h("p", { class: "d", text: sw && sw.n ? `${sw.n} graded day${sw.n === 1 ? "" : "s"} · the rule-based cross-check` : "Rule-based cross-check; no graded days yet" })));
    stats.append(h("div", { class: "stat" }, h("p", { class: "k", text: "Awaiting score" }),
      h("p", { class: "v", text: String((acc && acc.pending) || 0) }), h("p", { class: "d", text: "Scored after the session closes" })));

    renderHistoryChart((history && history.outlooks) || []);
    renderCalibration((acc && acc.calibration) || []);

    const recent = clear($("recent-calls"));
    const rows = (acc && acc.recent) || [];
    if (!rows.length) { recent.append(h("p", { class: "empty", text: "The first official call is recorded before the next session opens and scored after it closes." })); return; }
    recent.append(h("div", { class: "tbl-wrap" }, h("table", { class: "tbl" },
      h("thead", {}, h("tr", {}, ...["Session", "Call", "Conf.", "SPY", "Result"].map((t) => h("th", { scope: "col", text: t })))),
      h("tbody", {}, ...rows.slice(0, 10).map((r) => h("tr", {},
        h("td", { text: r.session_date }),
        h("td", {}, glyph(r.outlook), " ", cap(r.outlook)),
        h("td", { text: `${r.confidence}%` }),
        h("td", { text: r.return_pct == null ? "—" : fmtPct(r.return_pct) }),
        h("td", { text: r.hit == null ? "Pending" : r.hit ? "✓ Hit" : "✗ Miss" })))))));
  }

  function renderHistoryChart(items) {
    const box = clear($("history-chart"));
    const tableBox = clear($("history-table"));
    if (!items.length) { box.append(h("p", { class: "empty", text: "History builds up as the agent runs." })); return; }
    const W = 800, H = 230, L = 36, R = 12, T = 12, B = 28;
    const t = items.map((i) => parse(i.generated_at).getTime());
    const t0 = Math.min(...t), t1 = Math.max(...t), span = t1 - t0 || 1;
    const x = (v) => L + ((v - t0) / span) * (W - L - R);
    const y = (c) => T + (1 - c / 100) * (H - T - B);
    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Outlook confidence over the last 30 days, ${items.length} outlooks. Use the table below for exact values.`, tabindex: "0" });
    for (const v of [0, 50, 100]) {
      svg.append(s("line", { class: "gridline", x1: L, x2: W - R, y1: y(v), y2: y(v) }));
      const lbl = s("text", { class: "axis-label", x: L - 8, y: y(v) + 4, "text-anchor": "end" }); lbl.textContent = v; svg.append(lbl);
    }
    const ticks = 4;
    for (let i = 0; i <= ticks; i++) {
      const tv = t0 + (span * i) / ticks;
      const lbl = s("text", { class: "axis-label", x: x(tv), y: H - 8, "text-anchor": i === 0 ? "start" : i === ticks ? "end" : "middle" });
      lbl.textContent = (span < 2 * 86400000 ? etTime : etDay).format(new Date(tv)); svg.append(lbl);
    }
    svg.append(s("path", { class: "series-line", d: items.map((it, i) => `${i ? "L" : "M"}${x(t[i]).toFixed(1)},${y(it.confidence).toFixed(1)}`).join("") }));
    const cross = s("line", { class: "crosshair", y1: T, y2: H - B, visibility: "hidden" });
    svg.append(cross);
    const r = 5;
    items.forEach((it, i) => {
      const cx = x(t[i]), cy = y(it.confidence);
      const shape = it.outlook === "bullish" ? s("path", { d: `M${cx},${cy - r - 1}L${cx + r + 1},${cy + r}L${cx - r - 1},${cy + r}Z` })
        : it.outlook === "bearish" ? s("path", { d: `M${cx - r - 1},${cy - r}L${cx + r + 1},${cy - r}L${cx},${cy + r + 1}Z` })
        : s("circle", { cx, cy, r });
      shape.setAttribute("class", `pt ${it.outlook}`);
      svg.append(shape);
    });
    let active = items.length - 1;
    const show = (i, clientX, clientY) => {
      active = i;
      const it = items[i];
      cross.setAttribute("x1", x(t[i])); cross.setAttribute("x2", x(t[i])); cross.setAttribute("visibility", "visible");
      const rect = svg.getBoundingClientRect();
      const px = clientX ?? rect.left + (x(t[i]) / W) * rect.width;
      const py = clientY ?? rect.top + (y(it.confidence) / H) * rect.height;
      showTip(px, py, `${cap(it.outlook)} · ${it.confidence}%`, [et(it.generated_at), (it.summary || "").slice(0, 140) + ((it.summary || "").length > 140 ? "…" : "")]);
    };
    const hit = s("rect", { class: "hit", x: L, y: T, width: W - L - R, height: H - T - B });
    hit.addEventListener("pointermove", (e) => {
      const rect = svg.getBoundingClientRect();
      const sx = ((e.clientX - rect.left) / rect.width) * W;
      let best = 0, bd = Infinity;
      t.forEach((tv, i) => { const dd = Math.abs(x(tv) - sx); if (dd < bd) { bd = dd; best = i; } });
      show(best, e.clientX, e.clientY);
    });
    hit.addEventListener("pointerleave", () => { cross.setAttribute("visibility", "hidden"); hideTip(); });
    svg.append(hit);
    svg.addEventListener("keydown", (e) => {
      if (e.key === "ArrowLeft") { show(Math.max(0, active - 1)); e.preventDefault(); }
      if (e.key === "ArrowRight") { show(Math.min(items.length - 1, active + 1)); e.preventDefault(); }
      if (e.key === "Escape") { hideTip(); cross.setAttribute("visibility", "hidden"); }
    });
    svg.addEventListener("focus", () => show(active));
    svg.addEventListener("blur", () => { hideTip(); cross.setAttribute("visibility", "hidden"); });
    box.append(svg);

    tableBox.append(h("div", { class: "tbl-wrap" }, h("table", { class: "tbl" },
      h("thead", {}, h("tr", {}, ...["Generated (ET)", "Outlook", "Confidence", "Session"].map((x) => h("th", { scope: "col", text: x })))),
      h("tbody", {}, ...[...items].reverse().slice(0, 200).map((it) => h("tr", {},
        h("td", { text: et(it.generated_at) }), h("td", { text: cap(it.outlook) }), h("td", { text: `${it.confidence}%` }), h("td", { text: it.session || "" })))))));
  }

  function renderCalibration(buckets) {
    const box = clear($("calibration-chart"));
    if (!buckets.some((b) => b.n > 0)) { box.append(h("p", { class: "empty", text: "Calibration appears once calls are scored. A well-calibrated model is right more often when it is more confident." })); return; }
    const W = 400, rowH = 44, L = 64, R = 96, H = buckets.length * rowH + 8;
    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Hit rate by confidence bucket: " + buckets.map((b) => `${b.range}%: ${b.n ? b.hit_rate + "% of " + b.n : "no calls"}`).join("; ") });
    buckets.forEach((b, i) => {
      const yy = 8 + i * rowH, bh = 18, bw = W - L - R;
      const lab = s("text", { class: "axis-label", x: L - 10, y: yy + bh / 2 + 4, "text-anchor": "end" }); lab.textContent = `${b.range}%`; svg.append(lab);
      svg.append(s("rect", { class: "bar-bg", x: L, y: yy, width: bw, height: bh, rx: 4 }));
      if (b.n > 0) {
        const len = Math.max(4, (b.hit_rate / 100) * bw);
        const bar = s("rect", { class: "bar", x: L, y: yy, width: len, height: bh, rx: 4 });
        bar.addEventListener("pointermove", (e) => showTip(e.clientX, e.clientY, `Confidence ${b.range}%`, [`Hit rate ${b.hit_rate}%`, `${b.n} scored call${b.n === 1 ? "" : "s"}`]));
        bar.addEventListener("pointerleave", hideTip);
        svg.append(bar);
      }
      const v = s("text", { class: "value-label", x: L + bw + 8, y: yy + bh / 2 + 5 });
      v.textContent = b.n ? `${fmtNum(b.hit_rate, 0)}% · n=${b.n}` : "no calls";
      svg.append(v);
    });
    box.append(svg);
  }

  // ---------- sources ----------
  function renderSources(latest, health) {
    const list = clear($("sources-list"));
    const reg = (latest && latest.sources) || {};
    const hs = (health && health.sources) || {};
    const claims = {};
    const add = (where, text, cites) => (cites || []).forEach((c) => {
      const list = (claims[c.source] = claims[c.source] || []);
      const hit = list.find((x) => x.where === where);
      if (hit) { if (!hit.ids.includes(c.id)) hit.ids.push(c.id); }
      else list.push({ where, text, ids: [c.id] });
    });
    if (latest) {
      add("Summary", latest.summary, latest.summary_citations);
      (latest.drivers || []).forEach((d, i) => add(`Driver ${i + 1}`, d.claim, d.citations));
      (latest.risks || []).forEach((r, i) => add(`Risk ${i + 1}`, r.text, r.citations));
      (latest.catalysts || []).forEach((c, i) => add(`Catalyst ${i + 1}`, c.event, c.citations));
      const pk = latest.picks || {};
      [...(pk.buy || []), ...(pk.avoid || [])].forEach((p) => add(`${p.side === "buy" ? "Buy" : "Avoid"} ${p.ticker}`, p.reason, p.citations));
    }
    const keys = Object.keys(reg).length ? Object.keys(reg) : Object.keys(hs);
    for (const k of keys) {
      if (k === "indicators") continue;
      const info = reg[k] || hs[k] || {};
      const st = hs[k] || {};
      const uniq = claims[k] || [];
      list.append(h("article", { class: "source" },
        h("h3", {}, st.status ? h("span", { class: `status-dot ${st.status}`, "aria-hidden": "true" }) : null,
          safeUrl(info.url) ? h("a", { href: info.url, rel: "noopener", target: "_blank", text: info.name }) : info.name || k),
        h("p", { class: "lic", text: info.license || "" }),
        st.status ? h("p", { class: "lic", text: `Status: ${statusLabel(st.status)}${st.as_of ? " · data as of " + et(st.as_of) : ""}` }) : null,
        uniq.length ? h("ul", {}, ...uniq.slice(0, 8).map((c) => h("li", {}, h("strong", { text: `${c.where}: ` }), c.text.length > 120 ? c.text.slice(0, 120) + "…" : c.text)))
          : h("p", { class: "none", text: "Not used in the current outlook." })));
    }
  }

  // ---------- health ----------
  const statusLabel = (st) => ({ ok: "Working", degraded: "Partial", failed: "Down", disabled: "Off" }[st] || cap(st || "unknown"));
  function humanReason(r) {
    r = r || "";
    if (r.startsWith("cooldown")) return "AI paused after an error";
    if (r === "no material change") return "No big change, outlook kept";
    if (r.startsWith("material change")) return "Markets moved, outlook updated";
    if (r.startsWith("outlook older")) return "Scheduled refresh";
    if (r.startsWith("LLM disabled")) return "AI paused";
    if (r === "no market data this run") return "No market data, outlook kept";
    if (r === "forced") return "Manual refresh";
    if (r === "no current outlook") return "First outlook";
    return cap(r);
  }
  function renderHealth(health, latest) {
    const stats = clear($("health-stats"));
    const a = (health && health.agent) || {};
    const runs = (health && health.runs) || [];
    const last = runs[0] || {};
    const cd = a.cooldown || {};
    const coolingUntil = cd.until && parse(cd.until) > new Date() ? cd.until : null;
    const modelState = !a.llm_enabled ? "Paused" : coolingUntil ? "Paused" : (latest && latest.model_status && latest.model_status.available === false) ? "Unavailable" : "Working";
    const tiles = [
      ["Last update", rel(a.last_run_at), a.last_status === "ok" ? "Everything worked" : a.last_status === "degraded" ? "Worked, with some data or the AI missing" : "Failed", a.last_status],
      ["AI analyst", modelState, coolingUntil ? `Retrying after ${et(coolingUntil)}` : "Ready", null],
      ["Last AI outlook", latest ? rel(latest.generated_at) : "—", last.llm ? humanReason(last.llm.reason) : "", null],
      ["Schedule", "Every 15 min", "Around the clock, every day", null],
    ];
    for (const [k, v, d, st] of tiles) {
      stats.append(h("div", { class: "stat" }, h("p", { class: "k", text: k }),
        h("p", { class: "v" }, st ? h("span", { class: `status-dot ${st === "ok" ? "ok" : st}`, "aria-hidden": "true" }) : null, v),
        h("p", { class: "d", text: d })));
    }

    const fr = clear($("freshness"));
    const src = (health && health.sources) || {};
    fr.append(h("div", { class: "tbl-wrap" }, h("table", { class: "tbl" },
      h("thead", {}, h("tr", {}, ...["Source", "Status", "Data as of", "Checked", "Note"].map((t) => h("th", { scope: "col", text: t })))),
      h("tbody", {}, ...Object.entries(src).map(([k, v]) => h("tr", {},
        h("td", { text: v.name || k }),
        h("td", {}, h("span", { class: `status-dot ${v.status}`, "aria-hidden": "true" }), statusLabel(v.status)),
        h("td", { text: v.as_of ? et(v.as_of) : "—" }),
        h("td", { text: rel(v.fetched_at) }),
        h("td", { text: v.status === "disabled" ? "Not configured" : (v.detail || (v.error ? "Couldn't be reached" : "")) })))))));

    const rr = clear($("runs"));
    for (const r of [...runs].reverse()) {
      const label = `${et(r.started_at)}: ${statusLabel(r.status)}${r.llm && r.llm.called ? ", AI updated" : ""}`;
      const el = h("div", { class: `run ${r.status}${r.llm && r.llm.called ? " llm" : ""}`, role: "listitem", "aria-label": label, tabindex: "0" });
      el.addEventListener("pointermove", (e) => showTip(e.clientX, e.clientY, et(r.started_at), [`Status: ${statusLabel(r.status)}`, r.llm ? `AI: ${humanReason(r.llm.reason)}` : "", r.sources_failed && r.sources_failed.length ? `Missing: ${r.sources_failed.join(", ")}` : ""].filter(Boolean)));
      el.addEventListener("pointerleave", hideTip);
      el.addEventListener("focus", () => { const b = el.getBoundingClientRect(); showTip(b.left, b.top, et(r.started_at), [`Status: ${statusLabel(r.status)}`, r.llm ? `AI: ${humanReason(r.llm.reason)}` : ""]); });
      el.addEventListener("blur", hideTip);
      rr.append(el);
    }
    $("footer-build").textContent = a.version ? "Data refreshes every 15 minutes; this page checks for updates every 5 minutes." : "";
  }

  // ---------- theme + motion ----------
  function setupTheme() {
    const btn = document.querySelector(".theme-toggle");
    btn.addEventListener("click", () => {
      const cur = document.documentElement.dataset.theme
        || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
      const next = cur === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = next;
      try { localStorage.setItem("theme", next); } catch {}
      render();
    });
    matchMedia("(prefers-color-scheme: dark)").addEventListener("change", render);
  }
  function setupReveal() {
    const els = document.querySelectorAll(".reveal");
    if (!("IntersectionObserver" in window) || matchMedia("(prefers-reduced-motion: reduce)").matches) {
      els.forEach((e) => e.classList.add("in")); return;
    }
    const io = new IntersectionObserver((entries) => entries.forEach((en) => {
      if (en.isIntersecting) { en.target.classList.add("in"); io.unobserve(en.target); }
    }), { rootMargin: "0px 0px -8% 0px" });
    els.forEach((e) => io.observe(e));
    // Safety net: content must never stay hidden if the observer doesn't fire (embedded views, odd browsers).
    setTimeout(() => els.forEach((e) => e.classList.add("in")), 2500);
  }

  document.addEventListener("DOMContentLoaded", () => {
    setupTheme();
    setupReveal();
    load();
    setInterval(() => { if (!document.hidden) load(); }, REFRESH_MS);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
    window.addEventListener("scroll", hideTip, { passive: true });
  });
})();
