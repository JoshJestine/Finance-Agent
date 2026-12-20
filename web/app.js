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
    const names = ["latest", "snapshot", "health", "history", "accuracy", "scorecard", "stocks", "activity", "evals"];
    const vals = await Promise.all(names.map((n) => getJSON(n + ".json")));
    document.body.classList.remove("loading-dim");
    const [latest, snapshot, health, history, accuracy, card, stocks, activity, evals] = vals;
    if (!latest && !snapshot && !health) {
      if (!state.data) showBanner("crit", "!", "The dashboard couldn't load any data yet. The agent may not have completed its first run.");
      return;
    }
    state.data = { latest, snapshot, health, history, accuracy, card, stocks, activity, evals };
    render();
  }

  function render() {
    const d = state.data;
    if (!d) return;
    const parts = [
      () => renderBanner(d),
      () => renderHero(d.latest, d.health, d.card),
      () => renderLoop(d.latest, d.health, d.accuracy),
      () => renderWhy(d.latest, d.snapshot, d.card),
      () => renderChanges(d.latest),
      () => renderActivity(d.activity, d.latest),
      () => renderTrack(d.history, d.accuracy, d.stocks),
      () => renderPicks(d.latest, d.stocks),
      () => renderChecks(d.evals),
      () => renderEvidence(d.latest, d.snapshot, d.health),
      () => renderHealth(d.health, d.latest),
    ];
    // One broken section must never blank the rest of the page.
    for (const f of parts) { try { f(); } catch (e) { console.error(e); } }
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
  function renderAgentState(health) {
    const a = (health && health.agent) || {};
    const age = minutesAgo(a.last_run_at);
    const on = age != null && age <= (a.stale_after_minutes || 45);
    $("agent-pulse").className = "pulse" + (on ? " on" : "");
    $("agent-state").textContent = age == null ? "Autonomous AI agent"
      : on ? `Autonomous AI agent · running · last checked the market ${rel(a.last_run_at)}`
      : `Autonomous AI agent · last run ${rel(a.last_run_at)}`;
  }

  function renderHero(latest, health, card) {
    renderAgentState(health);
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
    $("hero-eyebrow").textContent = `Its current call on the US stock market · ${latest.horizon === "1 week" ? "next week" : "next session"}`;
    const c = Math.max(0, Math.min(100, latest.confidence));
    const meter = $("confidence").querySelector(".meter");
    meter.setAttribute("aria-valuenow", String(c));
    meter.setAttribute("aria-valuetext", `${c} out of 100`);
    requestAnimationFrame(() => { meter.querySelector(".meter-fill").style.width = c + "%"; });
    clear($("confidence-label")).append(
      `${c}% confidence `,
      h("span", { class: "muted", text: "· " + confBand(c).label.toLowerCase() }));
    $("confidence-meaning").textContent = `${confBand(c).meaning} At ${c}%, calls like this should be right about ${Math.round(c / 10)} times in 10; the track record below checks that.`;
    $("confidence").hidden = false;
    const placeholder = latest.is_placeholder ? " · test outlook (no AI)" : "";
    const checked = latest.last_checked_at && minutesAgo(latest.last_checked_at) < minutesAgo(latest.generated_at) - 1
      ? ` · checked again ${rel(latest.last_checked_at)}${latest.last_check_reason === "no material change" ? ", no big change" : ""}` : "";
    $("hero-meta").textContent = `Call made ${rel(latest.generated_at)} (${et(latest.generated_at)})${checked}${placeholder}`;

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

  // ---------- the agent's loop (latest pass) ----------
  const STEP_ICON = { ok: "✓", warn: "!", fail: "✕", wait: "…", idle: "·" };
  const STEP_WORD = { ok: "Done", warn: "Done, with a note", fail: "Problem", wait: "Waiting", idle: "Skipped" };
  function renderLoop(latest, health, acc) {
    const L = latest || {};
    const g = L.generation || {};
    const runs = (health && health.runs) || [];
    const last = runs[0] || {};
    const src = (health && health.sources) || {};
    const live = Object.values(src).filter((x) => x.status !== "disabled");
    const okN = live.filter((x) => x.status === "ok").length;
    const quarantined = ((health && health.quarantined && health.quarantined.items) || []).length;
    const dq = ((health && health.data_quality && health.data_quality.issues) || []).length;
    const facts = (L.facts || []).length || g.facts_available;
    const reason = (last.llm && last.llm.reason) || "";
    const called = last.llm && last.llm.called;
    const rv = L.review || {};
    const ms = L.model_status || {};
    const off = g.official || {};
    const pending = ((acc && acc.recent) || []).find((r) => r.hit == null);
    const target = off.session_date || (pending && pending.session_date);
    const steps = [
      ["Gather", live.length ? (okN === live.length ? "ok" : okN ? "warn" : "fail") : "idle",
        live.length ? `${okN} of ${live.length} sources answered` : "Waiting for the first run",
        `${facts ? `About ${facts} data points: prices, trends, rates, volatility, every S&P 500 stock, headlines and the calendar.` : ""}` +
        `${dq ? ` ${dq} reading${dq === 1 ? "" : "s"} flagged by the data checks.` : ""}${quarantined ? ` ${quarantined} suspicious headline${quarantined === 1 ? "" : "s"} held back.` : ""}`],
      ["Decide", called ? "ok" : reason.startsWith("cooldown") || reason.startsWith("LLM disabled") ? "warn" : "idle",
        called ? "Something moved: think again" : "Nothing material changed",
        called ? (triggerLabel(reason)[1] || "") : `${humanReason(reason)} on the latest check, ${rel(last.started_at)}. It asks the AI again when markets move enough, or every 2 hours while open.`],
      ["Reason", L.outlook ? "ok" : "wait", L.outlook ? `${modelName(g.model || L.model)} made the call` : "No call yet",
        L.outlook ? `${g.attempts > 1 ? `${g.attempts} drafts` : "One draft"} · ${rel(L.generated_at)} · ${fmtNum(g.facts_cited, 0)} data points used as evidence` : ""],
      ["Verify", L.outlook ? "ok" : "wait", "Every number traced to a source",
        L.outlook ? `Each figure it wrote matches a data point it cites${g.citation_repairs ? `; ${g.citation_repairs} missing citation${g.citation_repairs === 1 ? "" : "s"} attached automatically` : ""}. Stock calls must be S&P 500 members.` : ""],
      ["Review", !L.outlook ? "wait" : rv.verdict === "approved with notes" ? "warn" : "ok",
        rv.verdict ? cap(rv.verdict) : L.outlook ? "Approved" : "—",
        rv.sent_back && rv.sent_back.length ? `Sent back once: ${trimText(plainProblem(rv.sent_back[0]), 110)}`
          : rv.notes && rv.notes.length ? `${rv.notes.length} note${rv.notes.length === 1 ? "" : "s"} published with the call.` : "A rule-based reviewer found nothing to challenge."],
      ["Publish", ms.available === false ? "warn" : L.outlook ? "ok" : "wait",
        ms.available === false ? "Kept its last valid call" : "Published to this page",
        ms.available === false ? `The AI is unavailable (${OUTAGE[ms.kind] || "error"}); the agent keeps the last call and retries on its own.` : `Logged with its inputs so it can be replayed and re-checked.`],
      ["Grade", target ? "wait" : "idle", target ? `After the ${sessionDay(target)} close` : "After the next close",
        `${off.is_official === false ? "This call came during trading, so it is informational; the pre-open call is the one graded." : `Scored against ${off.benchmark || "SPY"} at the close, along with every stock call.`}`],
    ];
    clear($("loop")).append(...steps.map(([name, st, head, detail], i) => h("li", { class: `step st-${st}` },
      h("p", { class: "step-top" }, h("span", { class: "step-n", text: String(i + 1) }), h("span", { class: "step-name", text: name }),
        h("span", { class: `step-icon st-${st}`, title: STEP_WORD[st], "aria-hidden": "true", text: STEP_ICON[st] }),
        h("span", { class: "visually-hidden", text: STEP_WORD[st] + ": " })),
      h("p", { class: "step-head", text: head }),
      detail ? h("p", { class: "step-detail", text: detail }) : null)));
  }
  // Validator messages are written for the model; turn them into plain English for readers.
  function plainProblem(t) {
    t = (t || "").replace(/^Reviewer: /, "");
    let m;
    if ((m = /numbers \[([^\]]*)\] do not appear/.exec(t))) return `A figure it wrote (${m[1].replace(/'/g, "")}) did not match the data it cited.`;
    if (/unknown fact ids/.test(t)) return "It cited a data point that does not exist.";
    if (/summary must cite/.test(t)) return "Its summary did not cite any market data.";
    if (/no driver has direction/.test(t)) return "None of its reasons supported the direction of its call.";
    if (/is high although most drivers/.test(t)) return "Its confidence was too high for reasons that mostly pointed the other way.";
    if ((m = /pick (\S+) is not in the stock shortlist/.exec(t))) return `It named ${m[1]}, which was not on its S&P 500 shortlist.`;
    if ((m = /pick (\S+) must cite its own stock fact/.exec(t))) return `Its call on ${m[1]} did not cite that stock's own data.`;
    if (/appears more than once/.test(t)) return "It listed the same stock twice.";
    if (/exactly 5 avoid/.test(t)) return "It gave the wrong number of stocks to avoid.";
    if (/at least 1 and at most 5 buy/.test(t)) return "It gave no stocks to buy.";
    if (/^[\w.]+: /.test(t) && !/ /.test(t.split(":")[0])) return "Its answer was not in the required format.";
    return t;
  }
  const trimText = (t, n) => (t && t.length > n ? t.slice(0, n - 1).trimEnd() + "…" : t || "");

  // ---------- why ----------
  function renderWhy(latest, snapshot, card) {
    renderNarrative(latest, snapshot);
    const L = latest || {};
    const g = L.generation || {};
    const dirs = g.driver_directions || (L.drivers || []).reduce((a, d) => ((a[d.direction] = (a[d.direction] || 0) + 1), a), {});
    const total = (dirs.bullish || 0) + (dirs.neutral || 0) + (dirs.bearish || 0);
    const bal = clear($("balance"));
    if (total) {
      const bar = h("div", { class: "balance", role: "img", "aria-label": `${dirs.bullish || 0} reasons point higher, ${dirs.neutral || 0} are mixed, ${dirs.bearish || 0} point lower` });
      for (const k of ["bullish", "neutral", "bearish"]) if (dirs[k]) bar.append(h("span", { class: `seg ${k}`, style: `flex-grow:${dirs[k]}` }));
      bal.append(h("p", { class: "card-title", text: "Balance of its reasons" }), bar,
        h("ul", { class: "legend balance-legend" },
          ...[["bullish", "Point higher"], ["neutral", "Mixed"], ["bearish", "Point lower"]].map(([k, t]) =>
            h("li", {}, glyph(k), h("strong", { text: String(dirs[k] || 0) }), " " + t))));
    }
    const so = $("second-opinion");
    if (card && L.outlook) {
      const nb = (card.thresholds && card.thresholds.neutral_band) || 15;
      const scDir = card.composite >= nb ? "bullish" : card.composite <= -nb ? "bearish" : "neutral";
      const score = `${Math.round(card.composite) > 0 ? "+" : Math.round(card.composite) < 0 ? "−" : ""}${Math.abs(Math.round(card.composite))}`;
      const verdict = scDir === L.outlook ? "agrees" : scDir === "neutral" ? "is neutral" : "disagrees";
      clear(so).append(h("strong", { text: "Second opinion: " }),
        `a fixed-rule scorecard, recomputed every 15 minutes, reads ${card.label.toLowerCase()} (${score} on a −100 to +100 scale) and ${verdict}`,
        verdict === "agrees" ? "." : verdict === "is neutral" ? "; the AI is weighing context the rules don't capture, such as news and the calendar." : ". Treat the call with extra caution.",
        " ", h("a", { href: "how-it-works.html#today", text: "See the scorecard →" }));
      so.hidden = false;
    } else so.hidden = true;

    const rv = L.review || {};
    const box = $("review-card");
    const notes = rv.notes || [], back = rv.sent_back || [];
    box.hidden = !(notes.length || back.length);
    const body = clear($("review-body"));
    if (back.length) body.append(h("p", { class: "caption flush-top", text: "Sent back to the AI before publishing, with these objections:" }),
      h("ul", { class: "plain-list" }, ...back.slice(0, 4).map((b) => h("li", { text: plainProblem(b) }))));
    if (notes.length) body.append(h("p", { class: "caption flush-top", text: back.length ? "Still open after the revision:" : "Published alongside the call:" }),
      h("ul", { class: "plain-list" }, ...notes.map((n) => h("li", { text: n }))));
  }

  // ---------- what changed ----------
  function renderChanges(latest) {
    const ch = latest && latest.changes;
    const body = clear($("changes-body"));
    if (!ch) {
      $("changes-sub").textContent = latest && latest.outlook
        ? "Change tracking starts with the agent's next call; the comparison appears here once it re-thinks."
        : "The comparison appears after the agent's second call.";
      return;
    }
    $("changes-sub").textContent = `Compared with its previous call, made ${rel(ch.since)} (${et(ch.since)}).`;
    const o = ch.outlook, c = ch.confidence;
    const moved = o.from !== o.to;
    const dc = c.to - c.from;
    const call = h("div", { class: "card" }, h("h3", { class: "card-title", text: "The call" }),
      h("p", { class: "change-big" }, glyph(o.from), cap(o.from), h("span", { class: "arrow", "aria-hidden": "true", text: " → " }),
        h("span", { class: "visually-hidden", text: " to " }), glyph(o.to), cap(o.to)),
      h("p", { class: "muted", text: moved ? `It changed its mind. Confidence ${c.from}% → ${c.to}%.`
        : `Same direction; confidence ${dc === 0 ? `unchanged at ${c.to}%` : `${dc > 0 ? "up" : "down"} from ${c.from}% to ${c.to}%`}.` }),
      ch.scorecard ? h("p", { class: "muted", text: `Rule-based scorecard: ${signed(ch.scorecard.from)} → ${signed(ch.scorecard.to)}.` }) : null);
    const ev = h("div", { class: "card" }, h("h3", { class: "card-title", text: "Its reasons" }));
    const evList = (items, label) => items.length ? [h("p", { class: "caption flush-top", text: label }),
      h("ul", { class: "plain-list" }, ...items.map((x) => h("li", {}, glyph(x.direction), " ", x.label)))] : [];
    ev.append(...evList(ch.evidence_added || [], "Now relies on"), ...evList(ch.evidence_dropped || [], "No longer cites"));
    if (!(ch.evidence_added || []).length && !(ch.evidence_dropped || []).length) ev.append(h("p", { class: "muted", text: "It leans on the same evidence as before, with updated values." }));
    const pk = h("div", { class: "card" }, h("h3", { class: "card-title", text: "Its stock calls" }));
    let any = false;
    for (const side of ["buy", "avoid"]) {
      const p = (ch.picks || {})[side] || { added: [], removed: [] };
      if (p.added.length || p.removed.length) {
        any = true;
        pk.append(h("p", {}, h("strong", { text: side === "buy" ? "Buy: " : "Avoid: " }),
          p.added.length ? h("span", { class: "tick-add", text: "added " + p.added.join(", ") }) : null,
          p.added.length && p.removed.length ? "; " : "",
          p.removed.length ? h("span", { class: "tick-rm", text: "dropped " + p.removed.join(", ") }) : null));
      }
    }
    if (!any) pk.append(h("p", { class: "muted", text: "Same stocks as before." }));
    body.append(call, ev, pk);
  }
  const signed = (v) => (v == null ? "—" : `${Math.round(v) > 0 ? "+" : Math.round(v) < 0 ? "−" : ""}${Math.abs(Math.round(v))}`);

  // ---------- activity feed ----------
  const clock = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", weekday: "short", hour: "numeric", minute: "2-digit" });
  const clockT = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", hour: "numeric", minute: "2-digit" });
  let feedAll = false;
  function feedItems(rows) {
    const items = [];
    for (const r of rows) {        // oldest → newest
      const prev = items[items.length - 1];
      const quiet = r.kind === "check" || r.kind === "paused";
      if (quiet && prev && prev.kind === r.kind && prev.outlook === r.outlook) { prev.rows.push(r); continue; }
      items.push({ kind: r.kind, outlook: r.outlook, rows: [r] });
    }
    return items.reverse();
  }
  function feedText(it) {
    const r = it.rows[it.rows.length - 1], first = it.rows[0];
    const n = it.rows.length;
    const when = n > 1 ? `${clock.format(parse(first.t))} – ${clockT.format(parse(r.t))} ET` : `${clock.format(parse(r.t))} ET`;
    const extras = [];
    const q = it.rows.reduce((a, x) => a + (x.quarantined || 0), 0);
    if (q) extras.push(`held back ${q} suspicious headline${q === 1 ? "" : "s"}`);
    if (it.kind === "check") {
      return [when, `Checked the market${n > 1 ? ` ${n} times` : ""}: nothing material changed`,
        `Kept its ${r.outlook ? `${cap(r.outlook)} ${r.confidence}%` : ""} call without asking the AI.${extras.length ? " " + cap(extras.join("; ")) + "." : ""}`];
    }
    if (it.kind === "paused") return [when, `AI paused${n > 1 ? ` (${n} checks)` : ""}`, "The agent kept its last call and keeps checking the data; it retries the AI on its own."];
    if (it.kind === "error" && r.error_kind === "invalid") return [when, "Re-thought, but both drafts failed the checks", "Nothing was published; it kept its last valid call. The decision log records why each draft was rejected."];
    if (it.kind === "error") return [when, "Tried to re-think, but the AI was unavailable", `${OUTAGE[r.error_kind] ? cap(OUTAGE[r.error_kind]) : "Error"}. It kept its last valid call and backed off before retrying.`];
    if (it.kind === "failed") return [when, "Run failed", "No usable market data this time; the page kept the previous data and call."];
    const [trig] = triggerLabel(r.reason);
    const changed = r.prev_outlook && r.prev_outlook !== r.outlook;
    const head = changed ? `${trig}: changed its call to ${cap(r.outlook)}` : r.prev_outlook ? `${trig}: re-thought and kept ${cap(r.outlook)}` : `${trig}: made its first call, ${cap(r.outlook)}`;
    const bits = [changed ? `${cap(r.prev_outlook)} ${r.prev_confidence}% → ${cap(r.outlook)} ${r.confidence}%`
      : r.prev_confidence != null ? `Confidence ${r.prev_confidence}% → ${r.confidence}%` : `Confidence ${r.confidence}%`];
    if (r.verdict && r.verdict !== "approved") bits.push(`reviewer: ${r.verdict}`);
    else if (r.attempts > 1) bits.push("revised once after the checks");
    if (r.picks_changed) bits.push(`${r.picks_changed} new stock call${r.picks_changed === 1 ? "" : "s"}`);
    return [when, head, cap(bits.concat(extras).join(" · ")) + "."];
  }
  function renderActivity(activity, latest) {
    const rows = (activity && activity.rows) || [];
    const stats = clear($("activity-stats"));
    const dayAgo = Date.now() - 24 * 3600 * 1000;
    const day = rows.filter((r) => parse(r.t).getTime() >= dayAgo);
    const count = (k) => day.filter((r) => r.kind === k).length;
    const changed = day.filter((r) => r.kind === "update" && r.prev_outlook && r.prev_outlook !== r.outlook).length;
    const tiles = [
      ["Market checks", String(day.length), "In the last 24 hours, one every 15 minutes"],
      ["Times it re-thought", String(count("update")), "Asked the AI only when the data had moved enough"],
      ["Changed its mind", String(changed), "Re-thinks that ended in a different call"],
      ["Problems", String(count("error") + count("failed")), count("error") + count("failed") ? "AI or data outages; the last valid call stayed up" : "None in the last 24 hours"],
    ];
    for (const [k, v, d] of tiles) stats.append(h("div", { class: "stat" }, h("p", { class: "k", text: k }), h("p", { class: "v", text: v }), h("p", { class: "d", text: d })));
    const feed = clear($("feed"));
    if (!rows.length) {
      feed.append(h("li", { class: "empty", text: "The activity log starts with the next run." }));
      $("feed-more").hidden = true;
      return;
    }
    const items = feedItems(rows);
    const shown = feedAll ? items : items.slice(0, 10);
    for (const it of shown) {
      const [when, head, detail] = feedText(it);
      feed.append(h("li", { class: `ev ev-${it.kind}` },
        h("span", { class: "ev-dot", "aria-hidden": "true" }),
        h("div", {}, h("p", { class: "ev-when", text: when }), h("p", { class: "ev-head", text: head }), h("p", { class: "ev-detail", text: detail }))));
    }
    const more = $("feed-more");
    more.hidden = feedAll || items.length <= 10;
    more.onclick = () => { feedAll = true; renderActivity(activity, latest); };
  }

  // ---------- self-checks ----------
  const LAYER = {
    validator: ["Hard rules", "Rejects the answer outright"],
    reviewer: ["Reviewer", "Sends the draft back once"],
    "input guard": ["Input guard", "Keeps untrusted text inert"],
  };
  function renderChecks(ev) {
    const stats = clear($("checks-stats"));
    const g = (ev && ev.guardrails) || null;
    const dm = (ev && ev.decisions) || {};
    const rg = dm.regression || {};
    const pct = (v) => (v == null ? "—" : `${fmtNum(v, 0)}%`);
    const reasons = dm.sent_back_reasons || {};
    const why = Object.entries({ rules: "a hard rule", reviewer: "the reviewer", schema: "bad format" })
      .filter(([k]) => reasons[k]).map(([k, t]) => `${reasons[k]} by ${t}`).join(", ");
    const tiles = [
      ["Safety tests passed", g ? `${g.passed}/${g.total}` : "—", "Known-bad answers and inputs it must catch; rerun on every update"],
      ["First drafts accepted", pct(dm.first_draft_pass_rate), dm.published ? `Of ${dm.published} published calls in ${dm.window_days} days` : "Builds up as the agent makes calls"],
      ["Sent back for revision", pct(dm.sent_back_rate), why ? `Caught ${why}` : "Drafts returned to the AI with reasons"],
      ["Past calls still valid", pct(rg.still_valid_rate), rg.checked ? `${rg.still_valid} of ${rg.checked} re-checked against today's rules; ${rg.prompt_reproduced} rebuilt exactly from the log` : "Every logged call is re-checked on each run"],
      ["AI response time", dm.avg_latency_s != null ? `${fmtNum(dm.avg_latency_s, 0)} s` : "—", "Average time for the AI to answer, revisions included"],
    ];
    for (const [k, v, d] of tiles) stats.append(h("div", { class: "stat" }, h("p", { class: "k", text: k }), h("p", { class: "v", text: v }), h("p", { class: "d", text: d })));

    const list = clear($("guard-list"));
    $("guard-count").textContent = g ? `· ${g.passed} of ${g.total} passing` : "";
    if (g) {
      for (const [layer, [name, effect]] of Object.entries(LAYER)) {
        const cases = g.cases.filter((c) => c.layer === layer && c.expected === "caught");
        if (!cases.length) continue;
        list.append(h("li", {}, h("strong", { text: `${name}` }), h("span", { class: "muted", text: ` · ${effect}` }),
          h("span", { class: "cl-ex", text: cases.slice(0, 4).map((c) => c.name.replace(/^Headline: /, "")).join(" · ") })));
      }
      const fp = g.cases.filter((c) => c.expected === "allowed");
      if (fp.length) list.append(h("li", {}, h("strong", { text: "No false alarms" }), h("span", { class: "muted", text: " · Ordinary text must pass" }),
        h("span", { class: "cl-ex", text: fp.map((c) => c.name.replace(/^Benign: /, "")).join(" · ") })));
      clear($("guard-table")).append(h("div", { class: "tbl-wrap" }, h("table", { class: "tbl tbl-text" },
        h("thead", {}, h("tr", {}, ...["Test", "Checked by", "Should be", "Result"].map((t) => h("th", { scope: "col", text: t })))),
        h("tbody", {}, ...g.cases.map((c) => h("tr", {}, h("td", { text: c.name }), h("td", { text: (LAYER[c.layer] || [c.layer])[0] }),
          h("td", { text: c.expected }), h("td", { text: c.passed ? "✓ Pass" : "✕ Fail" })))))));
    }

    const rec = clear($("checks-recent"));
    const days = (dm.by_day || []).slice(-7).reverse();
    if (!days.length) { rec.append(h("p", { class: "empty", text: "The decision log fills up as the agent makes calls." })); return; }
    rec.append(h("div", { class: "tbl-wrap" }, h("table", { class: "tbl" },
      h("thead", {}, h("tr", {}, ...["Day", "AI calls", "Published", "Revised", "Failed"].map((t) => h("th", { scope: "col", text: t })))),
      h("tbody", {}, ...days.map((d) => h("tr", {}, h("td", { text: utcDay.format(parse(d.date)) }), h("td", { text: String(d.calls) }),
        h("td", { text: String(d.published) }), h("td", { text: String(d.sent_back) }), h("td", { text: String(d.failed) })))))),
      h("p", { class: "caption", text: `Every call is logged with its exact inputs and replayable (prompt version ${ev.prompt_version}).` }));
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
    const ref = now ?? p.base;
    const tone = Math.abs(p.predicted - ref) < ref * 0.0005 ? "neutral" : p.predicted > ref ? "bullish" : "bearish";
    return h("div", { class: "rng", role: "img", "aria-label": `Likely close between ${money(p.low)} and ${money(p.high)}; predicted ${money(p.predicted)}${now != null ? `; now ${money(now)}` : ""}.` },
      h("span", { class: "rng-band", style: `left:${pos(p.low)}%;width:${pos(p.high) - pos(p.low)}%` }),
      now != null ? h("span", { class: "rng-now", style: `left:${pos(now)}%` }) : null,
      h("span", { class: `rng-pred ${tone}`, style: `left:${pos(p.predicted)}%` }));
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
        h("span", { class: "pick-name", text: p.name }),
        side === "avoid" && p.kind ? h("span", { class: `tag ${p.kind === "too uncertain" ? "tag-unc" : "tag-down"}`, text: p.kind === "too uncertain" ? "Too uncertain" : "Likely to fall" }) : null),
      h("p", { class: "claim", text: p.reason }),
      (p.citations || []).length ? chips(p.citations) : null,
      h("p", { class: "pick-line" },
        "Predicted close ", h("strong", { text: money(p.predicted) }), h("span", { class: "muted", text: ` (${fmtPct(exp)})` }),
        h("span", { class: "muted", text: ` · likely ${money(p.low)} – ${money(p.high)} · now ${money(now)}${chg != null ? ` (${fmtPct(chg)} today)` : ""}` })),
      rangeBar(p, now));
  }
  function renderPicks(latest, stocks) {
    const cur = currentPicks(latest, stocks);
    $("calls").hidden = !cur;
    if (!cur) return;
    const { set, fromAi } = cur;
    const quotes = (stocks && stocks.quotes) || {};
    const day = set.target_session ? sessionDay(set.target_session) : "the next session";
    $("picks-sub").textContent = (fromAi
      ? `Chosen by the agent ${rel(set.made_at)}, alongside its market call, from S&P 500 stocks only. Each call gives its reason and the data behind it.`
      : "The agent's calls for this session are still to come; until then these are the top picks of its rule-based stock screen.")
      + ` Predicted closes are for ${day}. Select a ticker to open it on Yahoo Finance.`;
    for (const side of ["buy", "avoid"]) {
      const list = clear($(`${side}-list`));
      const items = set[side] || [];
      items.forEach((p) => list.append(pickItem(p, quotes, side)));
      if (!items.length) list.append(h("li", { class: "empty", text: side === "buy" ? "No buys this session: nothing looked strong enough." : "None." }));
      $(`${side}-count`).textContent = items.length ? `· ${items.length}` : "";
    }
    $("picks-key").textContent = "Bars show the likely closing range (about 2 days in 3 close inside it); the colored dot is the predicted close and the dark line the price now. "
      + "The agent chooses the stocks; predicted closes come from a fixed formula using its market call, how closely each stock follows the index, and the direction of the call.";
  }
  function rateCell(x, nKey = "n") {
    if (!x || x.right_rate == null) return "—";
    return `${fmtNum(x.right_rate, 0)}%` + (x[nKey] != null ? ` (n=${x[nKey]}${x.ci_low != null ? `, ${fmtNum(x.ci_low, 0)}–${fmtNum(x.ci_high, 0)}%` : ""})` : "");
  }
  function renderPicksRecord(rec) {
    const box = clear($("picks-record"));
    if (!rec || !rec.sessions) {
      box.append(h("p", { class: "caption flush-top", text: "Stock calls are graded after every close: a buy is right if it beats the S&P 500, an avoid is right if it trails it. "
        + "They are compared with picking S&P 500 stocks at random and with the rule-based screen's own top picks, so skill can be told apart from luck. The first results appear after the next session."
        + (rec && rec.pending ? ` ${rec.pending} calls are waiting to be graded.` : "") }));
      return;
    }
    const a = rec.all, b = rec.baselines || {}, r = b.random || {}, sc = b.screen || {}, l = rec.all_5d || {};
    box.append(h("p", { class: "caption flush-top", text: `Over ${rec.sessions} graded session${rec.sessions === 1 ? "" : "s"}. Percentages are how often the call was right; ranges in brackets are 95% confidence intervals.` }),
      h("div", { class: "tbl-wrap" }, h("table", { class: "tbl" },
        h("thead", {}, h("tr", {}, ...["", "Buys that beat the S&P 500", "Avoids that trailed it"].map((t) => h("th", { scope: "col", text: t })))),
        h("tbody", {},
          h("tr", { class: "hl" }, h("th", { scope: "row", text: "The agent, next day" }), h("td", { text: rateCell(a.buy) }), h("td", { text: rateCell(a.avoid) })),
          h("tr", {}, h("th", { scope: "row", text: "The agent, over 5 sessions" }), h("td", { text: rateCell(l.buy) }), h("td", { text: rateCell(l.avoid) })),
          h("tr", {}, h("th", { scope: "row", text: "Random S&P 500 stocks" }), h("td", { text: r.buy_right_rate == null ? "—" : `${fmtNum(r.buy_right_rate, 0)}%` }),
            h("td", { text: r.avoid_right_rate == null ? "—" : `${fmtNum(r.avoid_right_rate, 0)}%` })),
          h("tr", {}, h("th", { scope: "row", text: "Screen's top picks, no AI" }), h("td", { text: rateCell(sc.buy) }), h("td", { text: rateCell(sc.avoid) }))))),
      h("p", { class: "caption", text: `Predicted closes: ${a.in_range_rate == null ? "—" : a.in_range_rate + "%"} landed inside the likely range (about 68% is expected); average miss ${a.avg_close_error_pct == null ? "—" : fmtNum(a.avg_close_error_pct) + "%"}.` }));
    const last = rec.last_session;
    if (last && last.rows && last.rows.length) box.append(h("details", { class: "table-view" }, h("summary", { text: `Show the last graded session (${sessionDay(last.date)})` }),
      h("div", { class: "tbl-wrap" }, h("table", { class: "tbl" },
        h("thead", {}, h("tr", {}, ...["Stock", "Call", "Predicted", "Actual", "Day", "vs S&P 500", "Result"].map((t) => h("th", { scope: "col", text: t })))),
        h("tbody", {}, ...last.rows.map((x) => h("tr", {},
          h("td", {}, h("a", { href: `https://finance.yahoo.com/quote/${encodeURIComponent(x.symbol)}`, target: "_blank", rel: "noopener", text: x.ticker })),
          h("td", { text: x.side === "buy" ? "Buy" : "Avoid" }),
          h("td", { text: money(x.predicted) }), h("td", { text: money(x.actual) }),
          h("td", { text: fmtPct(x.return_pct) }),
          h("td", { text: x.sp500_pct == null ? "—" : fmtPct(x.return_pct - x.sp500_pct) }),
          h("td", { text: x.right == null ? "—" : x.right ? "✓ Right" : "✕ Wrong" }))))))));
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

  // ---------- evidence drawer ----------
  function renderEvidence(latest, snapshot, health) {
    const facts = (latest && latest.facts) || [];
    const kinds = facts.reduce((a, f) => ((a[f.kind] = (a[f.kind] || 0) + 1), a), {});
    const srcs = Object.values((health && health.sources) || {}).filter((x) => x.status !== "disabled").length;
    $("evidence-summary").textContent = facts.length
      ? `Show all ${facts.length} data points from ${srcs || "its"} sources: market data, ${kinds.stock || 0} stocks, ${(kinds.headline || 0) + (kinds.stock_news || 0)} headlines and ${kinds.event || 0} scheduled events`
      : "Show the market data, headlines and sources";
    renderMarkets(snapshot);
    renderSources(latest, health);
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
  function renderTrack(history, acc, stocks) {
    $("method").textContent = acc ? acc.method : "Accuracy is computed once official calls have been scored.";
    const stats = clear($("accuracy-stats"));
    const w = (acc && acc.windows) || {};
    const all = w.all || {}, m30 = w["30d"] || {};
    const hr = (x) => (x.n > 0 ? `${fmtNum(x.hit_rate, 0)}%` : "—");
    const vsBase = (x) => {
      if (!(x.n > 0) || x.baseline_bullish_hit_rate == null) return "";
      const diff = x.hit_rate - x.baseline_bullish_hit_rate;
      const sig = x.beats_baseline_significantly ? ", by more than luck would explain" : x.n < 30 ? "; too few calls to tell skill from luck" : "";
      return ` · always saying "bullish" scored ${fmtNum(x.baseline_bullish_hit_rate, 0)}% (${diff >= 0 ? "beating" : "trailing"} it${sig})`;
    };
    const tiles = [
      ["Right · all time", hr(all), all.n > 0 ? `${all.n} graded call${all.n === 1 ? "" : "s"}, 95% range ${fmtNum(all.ci_low, 0)}–${fmtNum(all.ci_high, 0)}%${vsBase(all)}` : "No graded calls yet. One call per session is graded after the close."],
      ["Right · last 30 days", hr(m30), m30.n > 0 ? `${m30.n} graded call${m30.n === 1 ? "" : "s"}${vsBase(m30)}` : "No graded calls in the last 30 days"],
      ["Confidence honesty", all.brier == null ? "—" : fmtNum(all.brier, 2), "Brier score: 0 is perfect, 0.25 is a coin flip; lower is better"],
    ];
    const sw = acc && acc.scorecard && acc.scorecard.windows && acc.scorecard.windows.all;
    tiles.push(["Rule-based scorecard", sw && sw.n ? `${fmtNum(sw.hit_rate, 0)}%` : "—", sw && sw.n ? `Right on ${sw.n} graded day${sw.n === 1 ? "" : "s"}: the no-AI comparison` : "The no-AI comparison; no graded days yet"]);
    tiles.push(["Waiting to be graded", String((acc && acc.pending) || 0), "Graded after the session closes"]);
    for (const [k, v, d] of tiles) stats.append(h("div", { class: "stat" }, h("p", { class: "k", text: k }), h("p", { class: "v", text: v }), h("p", { class: "d", text: d })));
    renderPicksRecord(stocks && stocks.record);

    renderHistoryChart((history && history.outlooks) || []);
    renderCalibration((acc && acc.calibration) || []);

    const recent = clear($("recent-calls"));
    const rows = (acc && acc.recent) || [];
    if (!rows.length) { recent.append(h("p", { class: "empty", text: "The call made just before the next open is the one graded, after that session closes." })); return; }
    recent.append(h("div", { class: "tbl-wrap" }, h("table", { class: "tbl" },
      h("thead", {}, h("tr", {}, ...["Session", "Call", "Confidence", "S&P 500 (SPY)", "Result"].map((t) => h("th", { scope: "col", text: t })))),
      h("tbody", {}, ...rows.slice(0, 10).map((r) => h("tr", {},
        h("td", { text: r.session_date }),
        h("td", {}, glyph(r.outlook), " ", cap(r.outlook)),
        h("td", { text: `${r.confidence}%` }),
        h("td", { text: r.return_pct == null ? "—" : fmtPct(r.return_pct) }),
        h("td", { text: r.hit == null ? "Pending" : r.hit ? "✓ Right" : "✕ Wrong" })))))));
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
    const al = clear($("alerts"));
    for (const x of (health && health.alerts) || []) {
      al.append(h("div", { class: "banner crit", role: "status" }, h("span", { class: "icon", "aria-hidden": "true", text: "!" }),
        h("span", {}, h("strong", { text: x.title + ". " }), x.detail || "")));
    }
    const dq = ((health && health.data_quality) || {}).issues || [];
    const qn = ((health && health.quarantined) || {}).items || [];
    $("dq-card").hidden = !(dq.length || qn.length);
    const dqb = clear($("dq-body"));
    if (dq.length) dqb.append(h("p", { class: "caption flush-top", text: "Readings that failed an automated sanity check. The AI was told not to lean on them:" }),
      h("ul", { class: "plain-list" }, ...dq.map((i) => h("li", {}, h("strong", { text: i.item + ": " }), i.problem))));
    if (qn.length) dqb.append(h("p", { class: "caption flush-top", text: "Headlines held back because they read like instructions to an AI, not news:" }),
      h("ul", { class: "plain-list" }, ...qn.map((i) => h("li", {}, safeUrl(i.url) ? h("a", { href: i.url, rel: "noopener nofollow", target: "_blank", text: i.text }) : i.text,
        h("span", { class: "muted", text: ` · ${i.source}` })))));
    const stats = clear($("health-stats"));
    const a = (health && health.agent) || {};
    const runs = (health && health.runs) || [];
    const last = runs[0] || {};
    const cd = a.cooldown || {};
    const coolingUntil = cd.until && parse(cd.until) > new Date() ? cd.until : null;
    const modelState = !a.llm_enabled ? "Paused" : coolingUntil ? "Paused" : (latest && latest.model_status && latest.model_status.available === false) ? "Unavailable" : "Working";
    const tiles = [
      ["Last update", rel(a.last_run_at), a.last_status === "ok" ? "Everything worked" : a.last_status === "degraded" ? "Worked, with some data or the AI missing" : "Failed", a.last_status],
      ["AI model", modelState, coolingUntil ? `Retrying after ${et(coolingUntil)}` : "Ready", null],
      ["Last call", latest ? rel(latest.generated_at) : "—", last.llm ? humanReason(last.llm.reason) : "", null],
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
