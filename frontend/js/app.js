/* MPONJOLI AI Market Intelligence - dashboard controller.
   Every number shown comes from the local backend (MT5 data or explicitly labelled DEMO). */
(() => {
  const S = { symbol: null, tf: "H1", quotes: {}, analysis: null, status: null, lastAlertId: 0, alerts: [],
              ai: {}, toggles: {}, alertCfg: null, settings: null, busy: false };
  const $ = id => document.getElementById(id);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  async function api(path, opts = {}) {
    const o = { headers: { "Content-Type": "application/json" }, ...opts };
    if (o.body && typeof o.body !== "string") o.body = JSON.stringify(o.body);
    const r = await fetch(path, o);
    let j = null; try { j = await r.json(); } catch (e) { /* non-JSON */ }
    if (!r.ok) throw new Error((j && j.detail) ? (typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail)) : `HTTP ${r.status}`);
    return j;
  }
  function toast(msg, ms = 3500) { const el = $("toast"); el.textContent = msg; el.classList.remove("hidden"); clearTimeout(el._t); el._t = setTimeout(() => el.classList.add("hidden"), ms); }
  function digitsOf(sym) { return (S.quotes[sym] && S.quotes[sym].digits) ?? 5; }
  function fp(v, sym = S.symbol) { if (v == null || !isFinite(v)) return "-"; return Number(v).toFixed(digitsOf(sym)); }
  const fmtTZ = new Intl.DateTimeFormat("en-GB", { timeZone: "Africa/Dar_es_Salaam", hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const fmtTZd = new Intl.DateTimeFormat("en-GB", { timeZone: "Africa/Dar_es_Salaam", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
  const tz = ts => ts ? fmtTZ.format(new Date(ts * 1000)) : "-";
  const tzd = ts => ts ? fmtTZd.format(new Date(ts * 1000)) : "-";
  // MT5 bar times are broker-server time; convert to Tanzania time when the server offset is known
  const brokerTime = ts => {
    if (!ts) return "-";
    const off = S.status && S.status.mt5 ? S.status.mt5.server_utc_offset_hours : null;
    return off != null ? tzd(ts - off * 3600) : new Date(ts * 1000).toISOString().slice(0, 16).replace("T", " ") + " (server)";
  };

  /* ---------------- status bar ---------------- */
  function pill(id, cls, text) { const el = $(id); el.className = "pill " + cls; el.querySelector("b").textContent = text; }
  async function refreshStatus() {
    try {
      const s = await api("/api/status"); S.status = s;
      pill("pillApp", s.app.monitor_running ? "ok" : "warn", s.app.monitor_running ? t("ok") : t("connecting"));
      pill("pillMt5", s.mt5.connected ? "ok" : "err", s.mt5.connected ? (s.mt5.source === "DEMO" ? "DEMO" : t("connected")) : t("disconnected"));
      pill("pillBroker", s.mt5.broker_connected ? "ok" : (s.mt5.source === "DEMO" ? "warn" : "err"),
        s.mt5.broker_connected ? (s.mt5.account.server || t("connected")) : (s.mt5.source === "DEMO" ? "DEMO" : t("disconnected")));
      const cs = s.claude.state;
      pill("pillClaude", cs === "ok" ? "ok" : cs === "error" ? "err" : cs === "configured" ? "warn" : "", cs === "ok" ? t("ok") : cs === "error" ? t("error") : cs === "configured" ? t("configured") : t("not_configured"));
      $("pillClaude").title = s.claude.message || "";
      $("pillMt5").title = s.mt5.last_error || "";
      $("demoBanner").classList.toggle("hidden", s.app.mode !== "DEMO");
      $("lastUpdate").textContent = s.last_market_update ? tz(s.last_market_update) : "-";
      $("unresolved").textContent = (s.unresolved_symbols || []).length ? t("unresolved") + ": " + s.unresolved_symbols.join(", ") : "";
      if (!S.symbol && s.watchlist.length) selectSymbol(s.watchlist[0]);
    } catch (e) { pill("pillApp", "err", t("error")); }
  }

  /* ---------------- watchlist ---------------- */
  async function refreshQuotes() {
    try {
      const r = await api("/api/quotes");
      r.quotes.forEach(q => { S.quotes[q.symbol] = q; });
      renderWatch(r.quotes);
      if (S.symbol && S.quotes[S.symbol]) renderSymbolHeader();
    } catch (e) { /* status bar shows connection errors */ }
  }
  function renderWatch(list) {
    $("watchBody").innerHTML = list.map(q => {
      const ch = q.change_pct; const chCls = ch > 0 ? "up" : ch < 0 ? "down" : "";
      return `<tr data-sym="${esc(q.symbol)}" class="${q.symbol === S.symbol ? "sel" : ""}">
        <td class="sym"><span class="dot ${esc(q.status)}"></span>${esc(q.symbol)}<small>${esc(t(q.status) || "")}${q.age_seconds != null && q.status !== "LIVE" && q.status !== "DEMO" ? " · " + Math.round(q.age_seconds) + t("sec") : ""}</small></td>
        <td class="${q.direction === "up" ? "up" : q.direction === "down" ? "down" : ""}">${q.bid != null ? fp(q.bid, q.symbol) : "-"}<br><span class="muted small">${q.ask != null ? fp(q.ask, q.symbol) : ""}</span></td>
        <td>${q.spread_points != null ? q.spread_points : "-"}</td>
        <td class="${chCls}">${ch != null ? ch.toFixed(2) : "-"} <button class="rm" data-rm="${esc(q.symbol)}" title="remove">×</button></td></tr>`;
    }).join("");
  }
  $("watchBody").addEventListener("click", async ev => {
    const rm = ev.target.closest("[data-rm]");
    if (rm) { ev.stopPropagation(); try { await api("/api/watchlist/" + encodeURIComponent(rm.dataset.rm), { method: "DELETE" }); refreshQuotes(); } catch (e) { toast(e.message); } return; }
    const tr = ev.target.closest("tr[data-sym]"); if (tr) selectSymbol(tr.dataset.sym);
  });
  $("addForm").addEventListener("submit", async ev => {
    ev.preventDefault(); const v = $("addInput").value.trim(); if (!v) return;
    try { await api("/api/watchlist", { method: "POST", body: { symbol: v } }); $("addInput").value = ""; await refreshQuotes(); } catch (e) { toast(e.message); }
  });
  let symLoaded = false;
  $("addInput").addEventListener("focus", async () => {
    if (symLoaded) return;
    try { const r = await api("/api/symbols"); $("symbolList").innerHTML = r.symbols.map(s => `<option value="${esc(s)}">`).join(""); symLoaded = true; } catch (e) { /* ignore */ }
  });

  function selectSymbol(sym) {
    S.symbol = sym; S.analysis = null;
    document.querySelectorAll("#watchBody tr").forEach(tr => tr.classList.toggle("sel", tr.dataset.sym === sym));
    renderSymbolHeader(); loadChart(true); loadAnalysis(true); renderAI(); loadAIHistory();
  }
  function renderSymbolHeader() {
    const q = S.quotes[S.symbol] || {};
    $("symTitle").textContent = S.symbol || "-";
    $("symPrice").textContent = q.bid != null ? `${fp(q.bid)} / ${fp(q.ask)}` : "";
    const st = $("symStatus"); st.className = "tag " + (q.status || ""); st.textContent = q.status ? t(q.status) : "";
    $("staleBanner").classList.toggle("hidden", !q.status || ["LIVE", "DEMO"].includes(q.status));
  }

  /* ---------------- chart ---------------- */
  async function loadChart(showMsg) {
    if (!S.symbol) return;
    const msg = $("chartMsg");
    try {
      if (showMsg) { msg.textContent = t("connecting"); msg.classList.remove("hidden"); }
      const r = await api(`/api/chart/${encodeURIComponent(S.symbol)}?tf=${S.tf}&limit=400`);
      ChartView.setData(r, { __toggles: S.toggles }, digitsOf(S.symbol));
      $("chartSource").textContent = r.source + (r.display_offset_seconds != null ? " · " + t("chart_tz") : " · " + t("chart_tz_server"));
      msg.classList.add("hidden");
    } catch (e) { msg.textContent = e.message; msg.classList.remove("hidden"); }
  }
  $("tfTabs").addEventListener("click", ev => {
    const b = ev.target.closest("button[data-tf]"); if (!b) return;
    S.tf = b.dataset.tf; document.querySelectorAll("#tfTabs button").forEach(x => x.classList.toggle("active", x === b)); loadChart(true);
  });
  function readToggles() { document.querySelectorAll("#ovToggles input").forEach(i => { S.toggles[i.dataset.ov] = i.checked; }); }
  $("ovToggles").addEventListener("change", () => { readToggles(); ChartView.setToggles(S.toggles); });

  /* ---------------- analysis panels ---------------- */
  async function loadAnalysis(force) {
    if (!S.symbol) return;
    try {
      const a = await api(`/api/analysis/${encodeURIComponent(S.symbol)}${force ? "" : ""}`);
      if (a.symbol !== S.symbol) return;
      if (a.quote && a.quote.digits != null) S.quotes[a.symbol] = { ...(S.quotes[a.symbol] || {}), ...a.quote };
      S.analysis = a; renderAnalysis();
    } catch (e) { $("decisionReasons").innerHTML = `<li class="bad-t">${esc(e.message)}</li>`; }
  }
  function renderAnalysis() {
    const a = S.analysis; if (!a) return;
    const box = $("decisionBox"); box.className = "decision " + (a.decision || "").replace(" ", "_");
    box.querySelector(".d-label").textContent = t(a.decision || "NO TRADE");
    box.querySelector(".d-class").textContent = t(a.classification || "") + (a.data_status ? " · " + t(a.data_status) : "");
    $("decisionReasons").innerHTML = (a.decision_reasons || []).map(r => `<li>${esc(r)}</li>`).join("") + (a.errors || []).map(r => `<li class="bad-t">${esc(r)}</li>`).join("");
    $("decisionAge").textContent = tz(a.generated_at);
    renderPlan(a.best_setup, a); renderBias(a); renderEngines(a);
  }
  function lvl(cls, label, value, why) { return `<div class="lvl ${cls}"><div class="l">${esc(label)}</div><div class="v">${value}</div>${why ? `<div class="why">${esc(why)}</div>` : ""}</div>`; }
  const STAGE_PCT = { no_setup: 0, zone_established: 35, zone_approached: 55, in_zone_awaiting_trigger: 75, triggered: 100, invalidated: 0, missed: 0 };
  function renderPlan(b, a) {
    const el = $("planBox");
    if (!b) { el.innerHTML = `<div class="muted">${esc(t("no_plan"))}</div>`; return; }
    const dirLbl = b.direction === "bullish" ? t("BUY") : t("SELL");
    let h = `<div class="stage"><b>${esc(b.timeframe)} · ${esc(dirLbl)}</b><span class="muted">${esc(t("st_" + b.status))}</span></div>
      <div class="stage"><div class="bar"><i style="width:${STAGE_PCT[b.status] || 0}%"></i></div></div>`;
    if (b.entry_zone && b.valid_levels !== undefined) {
      h += `<div class="plan-grid">
        ${lvl("en", t("entry_zone"), `${fp(b.entry_zone[0])} – ${fp(b.entry_zone[1])}`, b.zone ? `${b.zone.kind} ${b.zone.direction}` : "")}
        ${lvl("en", t("preferred_entry"), fp(b.preferred_entry?.price), b.preferred_entry?.reason)}
        ${lvl("sl", t("stop_loss"), fp(b.stop_loss?.price), b.stop_loss?.reason)}
        ${lvl("", t("invalidation"), fp(b.invalidation?.price), b.invalidation?.reason)}
        ${(b.targets || []).map((tp, i) => lvl("tp", `TP${i + 1} · RR ${b.rr[i]}`, fp(tp.price), tp.reason)).join("")}
      </div>`;
      if (b.rr_at_market != null) h += `<div class="small muted" style="margin-top:6px">${esc(t("rr_market"))}: ${b.rr_at_market}</div>`;
    }
    h += `<div class="score-box"><div class="score-num">${b.score}</div><div class="small muted">/100 · ${esc(t("score"))}<br>${esc(t("score_note"))}</div></div>
      <table class="factors">${(b.score_factors || []).map(f => `<tr><td title="${esc(f.detail)}">${esc(t("f_" + f.factor))} <span class="muted">· ${esc(f.detail)}</span></td><td>${f.points}/${f.max}</td></tr>`).join("")}</table>`;
    if ((b.reasons_for || []).length) h += `<div class="sub">${esc(t("reasons_for"))}</div><ul class="list">${b.reasons_for.map(r => `<li>${esc(r)}</li>`).join("")}</ul>`;
    if ((b.reasons_against || []).length) h += `<div class="sub">${esc(t("reasons_against"))}</div><ul class="list">${b.reasons_against.map(r => `<li class="warn-t">${esc(r)}</li>`).join("")}</ul>`;
    if ((b.missing || []).length) h += `<div class="sub">${esc(t("confirmations"))}</div><ul class="list">${b.missing.map(r => `<li>${esc(r)}</li>`).join("")}</ul>`;
    if (b.trigger && b.trigger.confirmed) h += `<div class="small" style="margin-top:6px">${esc(t("trigger"))}: ${esc(b.trigger.rule)} · ${esc(brokerTime(b.trigger.trigger_time))}</div>`;
    el.innerHTML = h;
  }
  function renderBias(a) {
    const b = a.bias || {};
    const al = a.alignment || {};
    $("biasBox").innerHTML = `<div class="bias-grid">${["D1", "H4", "H1", "M15"].map(tf => `<div class="bias ${esc(b[tf])}"><div class="tf">${tf}</div><div class="b">${esc(t(b[tf] || "unavailable"))}</div></div>`).join("")}</div>
      <div class="align"><span class="muted">${esc(t("alignment"))}:</span> <b>${esc(al.state || "-")}</b></div>
      ${(al.warnings || []).length || a.htf_conflict ? `<ul class="warn-list">${(al.warnings || []).map(w => `<li>${esc(w)}</li>`).join("")}</ul>` : ""}`;
  }
  function kv(k, v) { return `<div class="kv"><span>${esc(k)}</span><span>${v}</span></div>`; }
  function renderEngines(a) {
    const tfs = a.timeframes || {};
    const rowsA = ["D1", "H4", "H1", "M15"].map(tf => {
      const d = tfs[tf]; if (!d || !d.available) return kv(tf, t("unavailable"));
      const st = d.structure, le = st.last_event;
      return kv(tf, `<span class="${st.trend === "bullish" ? "up" : st.trend === "bearish" ? "down" : ""}">${esc(t(st.trend))}</span>${le ? ` · ${esc(le.kind)} ${fp(le.level)}` : ""}${st.consolidation ? " · ⇄" : ""}`);
    }).join("");
    const m = a.monthly_levels;
    const mHtml = m ? kv(t("m_high"), fp(m.high)) + kv(t("m_low"), fp(m.low)) + kv(t("m_open"), fp(m.open)) + kv(t("m_close"), fp(m.close)) : kv("-", t("unavailable"));
    const tfB = S.tf === "D1" ? "H4" : S.tf;
    const smc = (tfs[tfB] && tfs[tfB].smc) || {};
    const chip = (z, label) => `<span class="chip ${z.direction === "bullish" ? "bull" : "bear"}">${esc(label)} ${fp(z.bottom)}–${fp(z.top)}</span>`;
    const pdz = smc.premium_discount;
    const ind = smc.inducement;
    const bHtml = `<div class="sub">${tfB} · ${esc(t("active_ob"))}</div><div class="chips">${(smc.active_order_blocks || []).map(z => chip(z, "OB")).join("") || `<span class="muted small">${t("none")}</span>`}</div>
      <div class="sub">${esc(t("active_fvg"))}</div><div class="chips">${(smc.active_fvgs || []).map(z => chip(z, "FVG")).join("") || `<span class="muted small">${t("none")}</span>`}</div>
      <div class="sub">${esc(t("sweeps"))}</div><div class="chips">${(smc.recent_sweeps || []).map(s => `<span class="chip ${s.direction === "bullish" ? "bull" : "bear"}">${fp(s.level)} · ${esc(brokerTime(s.time))}</span>`).join("") || `<span class="muted small">${t("none")}</span>`}</div>
      ${kv(t("bsl"), (smc.buy_side_liquidity || []).slice(0, 3).map(p => fp(p.price) + (p.equal_levels ? "=" : "")).join(" · ") || "-")}
      ${kv(t("ssl"), (smc.sell_side_liquidity || []).slice(0, 3).map(p => fp(p.price) + (p.equal_levels ? "=" : "")).join(" · ") || "-")}
      ${kv(t("pd_zone"), pdz ? `${esc(pdz.zone)} (${pdz.position_pct}%)` : "-")}
      ${kv(t("inducement"), ind ? `${fp(ind.price)} · ${ind.inducement_taken ? "taken" : "untaken"}` : "-")}`;
    const vp = a.volume_profile;
    const cHtml = vp && vp.available ? `${vp.approximate ? `<span class="badge warn">${esc(t("approximate"))}</span>` : ""}
      ${kv(t("poc"), fp(vp.poc))}${kv(t("vah"), fp(vp.vah))}${kv(t("val"), fp(vp.val))}
      ${kv(t("hvn"), (vp.hvn || []).slice(0, 3).map(h => fp(h.price)).join(" · ") || "-")}
      ${kv(t("lvn"), (vp.lvn || []).slice(0, 3).map(h => fp(h.price)).join(" · ") || "-")}
      ${kv(t("acceptance"), vp.acceptance ? esc(vp.acceptance.state) : "-")}
      <div class="small muted" style="margin-top:6px">${esc(vp.volume_type)} · ${esc(vp.timeframe)} · ${esc(vp.method)}</div>
      <div class="small muted">${esc(vp.approximation_note || "")}</div>` : kv("-", esc((vp && vp.reason) || t("unavailable")));
    $("engines").innerHTML = `<div class="engine"><h4>${esc(t("engine_a"))}</h4>${rowsA}<div class="sub">${esc(t("monthly_levels"))}</div>${mHtml}</div>
      <div class="engine"><h4>${esc(t("engine_b"))}</h4>${bHtml}</div>
      <div class="engine"><h4>${esc(t("engine_c"))}</h4>${cHtml}</div>`;
  }

  /* ---------------- AI ---------------- */
  async function loadAIHistory() {
    if (!S.symbol) return;
    try { const r = await api("/api/ai/history?symbol=" + encodeURIComponent(S.symbol)); if (r.history.length) { S.ai[S.symbol] = r.history[r.history.length - 1]; } renderAI(); } catch (e) { /* ignore */ }
  }
  function renderAI() {
    const el = $("aiBox"); const rec = S.ai[S.symbol];
    const cs = S.status && S.status.claude ? S.status.claude.state : "";
    if (!rec) { el.innerHTML = `<div class="muted">${esc(t("ai_no_analysis"))}</div>${cs === "not_configured" ? `<div class="small muted" style="margin-top:4px">${esc(t("ai_not_configured"))}</div>` : ""}`; return; }
    const an = rec.analysis;
    const isLocal = rec.source === "local";
    let h = `<div><span class="badge ${isLocal ? "warn" : "ok"}">${esc(isLocal ? t("ai_local") : t("ai_claude"))}</span><span class="badge ${rec.valid ? "ok" : "bad"}">${esc(rec.valid ? t("ai_valid") : t("ai_invalid"))}</span>
      <span class="muted small">${esc(tzd(rec.time))} · ${esc(isLocal ? t("ai_local_engine") : rec.model)}${isLocal ? "" : " · " + esc(t("ai_tokens")) + ": " + (rec.usage ? rec.usage.input_tokens + "/" + rec.usage.output_tokens : "-")}</span></div>`;
    if (isLocal && rec.fallback_reason) h += `<div class="small muted" style="margin-top:4px">${esc(t("ai_fallback_reason"))}: ${esc(rec.fallback_reason)}</div>`;
    if (rec.errors && rec.errors.length) h += `<ul class="list">${rec.errors.map(e => `<li class="bad-t">${esc(e)}</li>`).join("")}</ul>`;
    if (rec.warnings && rec.warnings.length) h += `<ul class="list">${rec.warnings.map(e => `<li class="warn-t">${esc(e)}</li>`).join("")}</ul>`;
    if (an) {
      h += `<div class="ai-summary"><b>${esc(t(an.final_decision))}</b> · ${esc(an.setup_direction)} · ${esc(t("st_" + an.setup_status))}\n${esc(an.summary)}</div>`;
      h += kv(t("daily_context"), esc(an.daily_bias)) + kv("H4", esc(an.h4_structure)) + kv("H1", esc(an.h1_structure)) + kv("M15", esc(an.m15_structure));
      if (an.entry_zone) h += kv(t("entry_zone"), `${fp(an.entry_zone.low)} – ${fp(an.entry_zone.high)}`);
      if (an.stop_loss) h += kv(t("stop_loss"), fp(an.stop_loss));
      ["tp1", "tp2", "tp3"].forEach((k, i) => { if (an[k]) h += kv(k.toUpperCase(), `${fp(an[k])}${an.risk_reward && an.risk_reward[i] ? " · RR " + an.risk_reward[i] : ""}`); });
      h += kv(t("trigger"), esc(an.entry_trigger));
      const lst = (title, arr, cls = "") => (arr && arr.length) ? `<div class="sub">${esc(title)}</div><ul class="list">${arr.map(x => `<li class="${cls}">${esc(x)}</li>`).join("")}</ul>` : "";
      h += lst(t("reasons_for"), an.reasons_for) + lst(t("reasons_against"), an.reasons_against, "warn-t") + lst(t("confirmations"), an.missing_confirmations) + lst(t("ai_invalidating"), an.invalidating_conditions);
      if (an.possible_upside) h += kv(t("ai_upside"), esc(an.possible_upside));
      if (an.possible_downside) h += kv(t("ai_downside"), esc(an.possible_downside));
    }
    h += `<div class="small muted" style="margin-top:6px">${esc(t("ai_local_authoritative"))}: <b>${esc(t(rec.local_decision || "-"))}</b></div>`;
    el.innerHTML = h;
  }
  $("btnAnalyse").addEventListener("click", async () => {
    if (!S.symbol) return; const b = $("btnAnalyse"); b.disabled = true; b.textContent = t("analysing");
    try { const r = await api("/api/ai/analyse", { method: "POST", body: { symbol: S.symbol, language: LANG } }); S.ai[S.symbol] = r; renderAI(); loadAnalysis(); refreshStatus(); }
    catch (e) { toast(e.message, 6000); $("aiBox").insertAdjacentHTML("afterbegin", `<div class="bad-t small">${esc(e.message)}</div>`); }
    finally { b.disabled = false; b.textContent = t("analyse_market"); }
  });

  /* ---------------- lower tabs ---------------- */
  $("lowerTabs").addEventListener("click", ev => {
    const b = ev.target.closest("button[data-tab]"); if (!b) return;
    document.querySelectorAll("#lowerTabs button").forEach(x => x.classList.toggle("active", x === b));
    ["intel", "vp", "hist"].forEach(k => $("tab-" + k).classList.toggle("hidden", k !== b.dataset.tab));
    if (b.dataset.tab === "hist") loadHistory();
  });
  $("vpForm").addEventListener("submit", async ev => {
    ev.preventDefault(); if (!S.symbol) return;
    $("vpResult").innerHTML = `<div class="muted">${esc(t("analysing"))}</div>`;
    try {
      const r = await api("/api/volume-profile", { method: "POST", body: { symbol: S.symbol, timeframe: $("vpTf").value, bars: +$("vpBars").value, method: $("vpMethod").value } });
      if (!r.available) { $("vpResult").innerHTML = `<div class="warn-t">${esc(r.reason)}</div>`; return; }
      const maxV = Math.max(...r.histogram.map(h => h.volume)) || 1; const step = r.histogram.length > 1 ? r.histogram[1].price - r.histogram[0].price : 0;
      const rows = r.histogram.map(h => `<div class="vp-row ${Math.abs(h.price - r.poc) < step / 2 + 1e-12 ? "poc" : (h.price <= r.vah && h.price >= r.val ? "va" : "")}"><span class="p">${fp(h.price)}</span><span class="bar" style="width:${(h.volume / maxV * 100).toFixed(1)}%"></span></div>`).join("");
      $("vpResult").innerHTML = `<div class="vp-wrap"><div class="vp-hist">${rows}</div><div>
        ${r.approximate ? `<span class="badge warn">${esc(t("approximate"))}</span>` : ""}
        ${kv(t("poc"), fp(r.poc))}${kv(t("vah"), fp(r.vah))}${kv(t("val"), fp(r.val))}
        ${kv(t("hvn"), r.hvn.map(x => fp(x.price)).join(" · ") || "-")}${kv(t("lvn"), r.lvn.map(x => fp(x.price)).join(" · ") || "-")}
        ${kv(t("acceptance"), r.acceptance ? esc(r.acceptance.state) : "-")}
        ${kv(t("rejections"), (r.rejections || []).map(x => esc(x.side)).join(", ") || "-")}
        <div class="small muted" style="margin-top:6px">${esc(r.method)} · ${esc(r.volume_type)}</div><div class="small muted">${esc(r.approximation_note)}</div>
        ${r.note ? `<div class="small warn-t">${esc(r.note)}</div>` : ""}</div></div>`;
    } catch (e) { $("vpResult").innerHTML = `<div class="bad-t">${esc(e.message)}</div>`; }
  });
  async function loadHistory() {
    try {
      const r = await api("/api/history");
      $("histList").innerHTML = `<div class="small muted">${esc(r.note)}</div><table class="hist-table"><tr><th>${t("time")}</th><th>${t("col_symbol")}</th><th></th><th>${t("decision")}</th><th>${t("status")}</th><th>${t("score")}</th><th>${t("data")}</th></tr>
        ${r.history.slice().reverse().map(h => `<tr><td>${esc(tzd(h.time))}</td><td>${esc(h.symbol)}</td><td>${esc(h.kind === "ai" ? t("hist_ai") : t("hist_engine"))}</td><td><b>${esc(t(h.decision || "-"))}</b></td>
        <td>${esc(h.kind === "ai" ? (h.valid ? t("ai_valid") : t("ai_invalid")) : (h.status ? t("st_" + h.status) : "-"))}</td><td>${h.score ?? "-"}</td><td>${esc(h.data_status || "")}</td></tr>`).join("")}</table>`;
    } catch (e) { $("histList").innerHTML = `<div class="bad-t">${esc(e.message)}</div>`; }
  }

  /* ---------------- risk ---------------- */
  $("rkUsePlan").addEventListener("click", () => {
    const b = S.analysis && S.analysis.best_setup; if (!b || !b.preferred_entry) { toast(t("no_plan")); return; }
    const r = v => Number(v).toFixed(digitsOf(S.symbol));
    $("rkEntry").value = r(b.preferred_entry.price); $("rkStop").value = r(b.stop_loss.price); $("rkTargets").value = (b.targets || []).map(x => r(x.price)).join(",");
  });
  $("riskForm").addEventListener("submit", async ev => {
    ev.preventDefault();
    const num = id => { const v = $(id).value; return v === "" ? null : Number(v); };
    try {
      const r = await api("/api/risk/calculate", { method: "POST", body: { symbol: S.symbol, entry: num("rkEntry"), stop: num("rkStop"), balance: num("rkBalance"),
        risk_pct: num("rkPct"), max_risk: num("rkMax"), targets: $("rkTargets").value.split(",").map(Number).filter(x => x > 0) } });
      if (!r.reliable) { $("riskResult").innerHTML = `<div class="result warn-t">${esc(r.reason)}</div>`; return; }
      $("riskResult").innerHTML = `<div class="result">${kv(t("lots"), `<b>${r.lots}</b>`)}${kv(t("risk_money"), r.risk_money)}${kv(t("est_loss"), r.estimated_loss_at_stop)}
        ${kv(t("loss_per_lot"), r.loss_per_lot)}${r.targets.map((x, i) => kv(`TP${i + 1} (RR ${x.rr})`, `${t("est_profit")} ${x.estimated_profit}`)).join("")}
        ${r.warnings.map(w => `<div class="warn-t small">${esc(w)}</div>`).join("")}<div class="small muted">${esc(r.disclaimer)}</div></div>`;
    } catch (e) { $("riskResult").innerHTML = `<div class="result bad-t">${esc(e.message)}</div>`; }
  });

  /* ---------------- alerts ---------------- */
  let audioCtx = null;
  function beep(sev) {
    try {
      audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
      const freq = { success: 880, warning: 660, error: 330 }[sev] || 520;
      const o = audioCtx.createOscillator(), g = audioCtx.createGain(); o.frequency.value = freq; o.connect(g); g.connect(audioCtx.destination);
      g.gain.setValueAtTime(0.15, audioCtx.currentTime); g.gain.exponentialRampToValueAtTime(0.001, audioCtx.currentTime + 0.35); o.start(); o.stop(audioCtx.currentTime + 0.36);
    } catch (e) { /* audio not available */ }
  }
  async function refreshAlerts() {
    try {
      const r = await api("/api/alerts?since=" + S.lastAlertId); S.alertCfg = r.config;
      if (r.alerts.length) {
        const fresh = S.lastAlertId > 0;
        r.alerts.forEach(a => { S.alerts.unshift(a); S.lastAlertId = Math.max(S.lastAlertId, a.id);
          if (fresh && r.config.sound) beep(a.severity);
          if (fresh && r.config.desktop && "Notification" in window && Notification.permission === "granted") { try { new Notification("MPONJOLI AI", { body: a.message }); } catch (e) { /* ignore */ } } });
        S.alerts = S.alerts.slice(0, 150); renderAlerts();
      } else if (!S.alerts.length) renderAlerts();
    } catch (e) { /* ignore */ }
  }
  function renderAlerts() {
    const types = t("alert_types");
    $("alertList").innerHTML = S.alerts.length ? S.alerts.map(a => `<div class="alert ${esc(a.severity)}"><div class="a-top"><span>${esc(types[a.type] || a.type)}${a.timeframe ? " · " + esc(a.timeframe) : ""}</span><span>${esc(tz(a.time))}</span></div>${esc(a.message)}</div>`).join("")
      : `<div class="muted small">${esc(t("no_alerts"))}</div>`;
  }
  $("clearAlerts").addEventListener("click", () => { S.alerts = []; renderAlerts(); });

  /* ---------------- modals ---------------- */
  function openModal(id) { $(id).classList.remove("hidden"); }
  document.querySelectorAll(".modal").forEach(m => m.addEventListener("click", ev => { if (ev.target === m || ev.target.closest("[data-close]")) m.classList.add("hidden"); }));
  document.addEventListener("keydown", ev => { if (ev.key === "Escape") document.querySelectorAll(".modal").forEach(m => m.classList.add("hidden")); });

  async function openSettings() {
    openModal("settingsModal");
    try {
      const s = await api("/api/settings"); S.settings = s;
      $("setModel").value = s.claude_model; $("setLang").value = LANG; $("setAuto").checked = s.auto_ai_analysis; $("setInterval").value = s.auto_ai_min_interval_minutes;
      $("setRR").value = s.min_rr; $("setSwing").value = s.swing_strength; $("setTrade").value = s.score_trade_threshold; $("setWait").value = s.score_wait_threshold;
      $("keyStatus").innerHTML = s.api_key.configured ? `<span class="ok-t">${esc(t("configured"))} ${esc(s.api_key.hint)}</span>` : `<span class="warn-t">${esc(t("not_configured"))}</span>`;
      const ac = (await api("/api/alerts")).config; const types = t("alert_types");
      $("alertTypes").innerHTML = ac.types.map(k => `<label class="check" style="display:inline-flex;gap:5px;margin:2px 10px 2px 0;font-size:12px"><input type="checkbox" data-at="${k}" ${ac.enabled[k] ? "checked" : ""}>${esc(types[k] || k)}</label>`).join("");
      $("setSound").checked = ac.sound; $("setDesktop").checked = ac.desktop;
    } catch (e) { toast(e.message); }
  }
  $("btnSettings").addEventListener("click", openSettings);
  $("saveKey").addEventListener("click", async () => {
    const k = $("apiKey").value.trim(); if (!k) return;
    try { const r = await api("/api/settings/api-key", { method: "POST", body: { api_key: k } }); $("apiKey").value = "";
      $("keyStatus").innerHTML = `<span class="ok-t">${esc(t("configured"))} ${esc(r.api_key.hint)}</span> ${r.warning ? `<span class="warn-t">${esc(r.warning)}</span>` : ""}`; refreshStatus(); }
    catch (e) { $("keyStatus").innerHTML = `<span class="bad-t">${esc(e.message)}</span>`; }
  });
  $("testKey").addEventListener("click", async () => {
    $("keyStatus").textContent = t("connecting");
    try { const r = await api("/api/settings/api-key/test", { method: "POST" }); $("keyStatus").innerHTML = `<span class="${r.state === "ok" ? "ok-t" : "bad-t"}">${esc(r.message)}</span>`; refreshStatus(); }
    catch (e) { $("keyStatus").innerHTML = `<span class="bad-t">${esc(e.message)}</span>`; }
  });
  $("delKey").addEventListener("click", async () => { try { await api("/api/settings/api-key", { method: "DELETE" }); $("keyStatus").innerHTML = `<span class="warn-t">${esc(t("not_configured"))}</span>`; refreshStatus(); } catch (e) { toast(e.message); } });
  $("settingsForm").addEventListener("submit", async ev => {
    ev.preventDefault();
    try {
      await api("/api/settings", { method: "POST", body: { claude_model: $("setModel").value.trim(), language: $("setLang").value, auto_ai_analysis: $("setAuto").checked,
        auto_ai_min_interval_minutes: +$("setInterval").value, min_rr: +$("setRR").value, swing_strength: +$("setSwing").value,
        score_trade_threshold: +$("setTrade").value, score_wait_threshold: +$("setWait").value } });
      const enabled = {}; document.querySelectorAll("#alertTypes input").forEach(i => { enabled[i.dataset.at] = i.checked; });
      const wantDesktop = $("setDesktop").checked;
      if (wantDesktop && "Notification" in window && Notification.permission === "default") { try { await Notification.requestPermission(); } catch (e) { /* ignore */ } }
      await api("/api/alerts/config", { method: "POST", body: { enabled, sound: $("setSound").checked, desktop: wantDesktop } });
      switchLang($("setLang").value); toast(t("save") + " ✓"); $("settingsModal").classList.add("hidden"); loadAnalysis(true);
    } catch (e) { toast(e.message); }
  });

  async function runDiag() {
    $("diagBody").innerHTML = `<div class="muted">${esc(t("connecting"))}</div>`;
    try {
      const d = await api("/api/diagnostics");
      const yes = ok => ok ? `<span class="ok-t">✔</span>` : `<span class="bad-t">✖</span>`;
      $("diagBody").innerHTML = `<div class="diag-grid">
        <div class="engine"><h4>Python</h4>${kv("version", esc(d.python.version) + " " + yes(d.python.ok))}${kv("platform", esc(d.python.platform))}</div>
        <div class="engine"><h4>Packages</h4>${Object.entries(d.packages).map(([k, v]) => kv(k, v ? esc(v) + " " + yes(true) : yes(false))).join("")}</div>
        <div class="engine"><h4>MT5</h4>${kv("connected", yes(d.mt5.connected))}${kv("broker", yes(d.mt5.broker_connected))}${kv("server", esc(d.mt5.account?.server || "-"))}${kv("login", esc(d.mt5.account?.login || "-"))}${kv("terminal build", esc(d.mt5.terminal?.build || "-"))}${kv("server UTC offset h", esc(d.mt5.server_utc_offset_hours ?? "auto (pending)"))}${d.mt5.last_error ? `<div class="bad-t small">${esc(d.mt5.last_error)}</div>` : ""}</div>
        <div class="engine"><h4>Market data</h4>${d.market_data.checked.map(c => kv(c.symbol, `${esc(c.status)} ${c.bid ?? ""} ${c.age_seconds != null ? "(" + c.age_seconds + "s)" : ""}`)).join("") || "-"}</div>
        <div class="engine"><h4>Claude API</h4>${kv("state", esc(d.claude.state))}<div class="small">${esc(d.claude.message || "")}</div></div>
        <div class="engine"><h4>Frontend / Monitor</h4>${Object.entries(d.frontend).map(([k, v]) => kv(k, yes(v))).join("")}${kv("monitor", yes(d.monitor.running))}${kv("cycle errors", d.monitor.cycle_errors)}${kv("read-only guard", yes(d.read_only_trading_guard))}</div>
      </div><h3>${esc(t("failed"))}</h3>${d.failed_components.length ? `<ul class="list">${d.failed_components.map(f => `<li class="bad-t">${esc(f)}</li>`).join("")}</ul>` : `<div class="ok-t">${esc(t("none"))}</div>`}
      ${d.recent_warnings.length ? `<h3>Log</h3><ul class="list">${d.recent_warnings.map(w => `<li class="small">${esc(w.level)} · ${esc(w.message)}</li>`).join("")}</ul>` : ""}`;
    } catch (e) { $("diagBody").innerHTML = `<div class="bad-t">${esc(e.message)}</div>`; }
  }
  $("btnDiag").addEventListener("click", () => { openModal("diagModal"); runDiag(); });
  $("diagRun").addEventListener("click", runDiag);
  $("btnReconnect").addEventListener("click", async () => { try { const r = await api("/api/reconnect", { method: "POST" }); toast(r.connected ? t("connected") : t("disconnected") + ": " + (r.error || "")); refreshStatus(); refreshQuotes(); } catch (e) { toast(e.message); } });

  $("btnResearch").addEventListener("click", () => {
    $("btSymbols").innerHTML = Object.keys(S.quotes).map(s => `<option ${s === S.symbol ? "selected" : ""}>${esc(s)}</option>`).join("");
    openModal("researchModal");
  });
  $("btForm").addEventListener("submit", async ev => {
    ev.preventDefault();
    const sel = id => Array.from($(id).selectedOptions).map(o => o.value);
    try {
      const r = await api("/api/research/backtest", { method: "POST", body: { symbols: sel("btSymbols"), timeframes: sel("btTfs"), months: +$("btMonths").value, slippage_points: +$("btSlip").value } });
      pollBacktest(r.job_id);
    } catch (e) { $("btProgress").innerHTML = `<span class="bad-t">${esc(e.message)}</span>`; }
  });
  async function pollBacktest(id) {
    try {
      const j = await api("/api/research/backtest/" + id);
      $("btProgress").textContent = `${t(j.state === "done" ? "done" : "running")} ${Math.round(j.progress * 100)}%`;
      if (j.state === "running") { setTimeout(() => pollBacktest(id), 1000); return; }
      if (j.state === "error") { $("btProgress").innerHTML = `<span class="bad-t">${esc(j.error)}</span>`; return; }
      const m = (l, v) => `<div class="metric"><div class="l">${esc(l)}</div><div class="v">${v ?? "-"}</div></div>`;
      $("btResults").innerHTML = j.results.map(r => !r.ok ? `<div class="bt-card bad-t">${esc(r.symbol || "")} ${esc(r.timeframe || "")}: ${esc(r.error)}</div>` : `<div class="bt-card">
        <div><span class="tag HISTORICAL">${esc(t("bt_label"))}</span> <b>${esc(r.symbol)} ${esc(r.timeframe)}</b> · ${esc(t("period"))}: ${esc(r.period.from)} → ${esc(r.period.to)} (${r.period.bars} bars)</div>
        <div class="bt-metrics">${m(t("qualifying"), r.qualifying_setups)}${m(t("invalidated"), r.invalidated_setups)}${m(t("trades"), r.trades)}${m(t("wins"), r.wins)}${m(t("losses"), r.losses)}
        ${m(t("timeouts"), r.timeouts)}${m(t("win_rate"), r.win_rate_pct != null ? r.win_rate_pct + "%" : "-")}${m(t("total_r"), r.total_r)}${m(t("max_dd"), r.max_drawdown_r)}${m(t("avg_rr"), r.average_planned_rr)}</div>
        <div class="small muted">${esc(t("late"))}: ${r.skipped_late_triggers} · ${esc(t("assumptions"))}: ${esc(Object.entries(r.assumptions).map(([k, v]) => k + "=" + v).join("; "))}</div>
        <div class="small warn-t">${esc(r.disclaimer)}</div></div>`).join("");
    } catch (e) { $("btProgress").innerHTML = `<span class="bad-t">${esc(e.message)}</span>`; }
  }

  /* ---------------- language + clock + loops ---------------- */
  function switchLang(l) {
    setLang(l);
    document.querySelectorAll(".lang-switch button").forEach(b => b.classList.toggle("active", b.dataset.lang === LANG));
    renderAnalysis(); renderAI(); renderAlerts(); renderSymbolHeader(); refreshQuotes(); refreshStatus();
    api("/api/settings", { method: "POST", body: { language: LANG } }).catch(() => {});
  }
  document.querySelectorAll(".lang-switch button").forEach(b => b.addEventListener("click", () => switchLang(b.dataset.lang)));
  setInterval(() => { $("tzClock").textContent = fmtTZ.format(new Date()); }, 1000);

  ChartView.init($("chart"), $("overlay"));
  readToggles();
  setLang(LANG);
  document.querySelectorAll(".lang-switch button").forEach(b => b.classList.toggle("active", b.dataset.lang === LANG));
  renderAlerts();
  refreshQuotes().then(refreshStatus);
  setInterval(refreshQuotes, 1000);
  setInterval(refreshStatus, 4000);
  setInterval(refreshAlerts, 2000);
  setInterval(() => loadChart(false), 5000);
  setInterval(() => loadAnalysis(false), 15000);
})();
