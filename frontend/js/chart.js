/* Chart module: Lightweight Charts (bundled locally) + a canvas overlay for zones,
   structure segments, trade plan boxes and the volume profile. */
const ChartView = (() => {
  const C = { bull: "#22c55e", bear: "#f43f5e", info: "#60a5fa", wait: "#f59e0b", monthly: "#a78bfa", grid: "#141b25" };
  let chart, candles, volume, wrap, canvas, ctx2d, data = null, priceLines = [], ov = {}, lastKey = "";

  function init(el, overlayCanvas) {
    wrap = el.parentElement; canvas = overlayCanvas; ctx2d = canvas.getContext("2d");
    chart = LightweightCharts.createChart(el, {
      autoSize: true,
      layout: { background: { type: "solid", color: "#0a0e14" }, textColor: "#8a97aa", fontFamily: "Inter, Segoe UI, sans-serif", fontSize: 11 },
      grid: { vertLines: { color: C.grid }, horzLines: { color: C.grid } },
      rightPriceScale: { borderColor: "#1d2633", scaleMargins: { top: 0.08, bottom: 0.2 } },
      timeScale: { borderColor: "#1d2633", timeVisible: true, secondsVisible: false, rightOffset: 8 },
      crosshair: { mode: 0 },
    });
    candles = chart.addCandlestickSeries({ upColor: C.bull, downColor: C.bear, borderVisible: false,
      wickUpColor: C.bull, wickDownColor: C.bear, priceLineColor: "#94a3b8" });
    volume = chart.addHistogramSeries({ priceScaleId: "vol", priceFormat: { type: "volume" }, color: "#26324a", lastValueVisible: false, priceLineVisible: false });
    chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.84, bottom: 0 } });
    chart.timeScale().subscribeVisibleLogicalRangeChange(draw);
    new ResizeObserver(() => { resizeCanvas(); draw(); }).observe(wrap);
    resizeCanvas();
    setInterval(draw, 300);   // keeps the overlay aligned with vertical zoom/scroll
  }

  function resizeCanvas() {
    const r = wrap.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
    canvas.width = Math.max(1, r.width * dpr); canvas.height = Math.max(1, r.height * dpr);
    canvas.style.width = r.width + "px"; canvas.style.height = r.height + "px";
    ctx2d.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  const TIME_KEYS = new Set(["time", "break_time", "swing_time", "origin_time", "trigger_time", "touched_zone_time"]);
  function shiftTimes(obj, off) {   // display in Tanzania time: shift every bar timestamp consistently
    if (Array.isArray(obj)) return obj.map(v => shiftTimes(v, off));
    if (obj && typeof obj === "object") {
      const out = {};
      for (const [k, v] of Object.entries(obj)) out[k] = (TIME_KEYS.has(k) && typeof v === "number") ? v + off : shiftTimes(v, off);
      return out;
    }
    return obj;
  }

  function setData(payload, overlays, digits) {
    const off = payload.display_offset_seconds || 0;
    if (off) payload = shiftTimes(payload, off);
    data = payload; ov = overlays;
    const key = payload.symbol + "|" + payload.timeframe;
    const cs = payload.candles.map(c => {
      const d = { time: c.time, open: c.open, high: c.high, low: c.low, close: c.close };
      if (!c.complete) { d.color = c.close >= c.open ? "rgba(34,197,94,.45)" : "rgba(244,63,94,.45)"; d.wickColor = d.color; }
      return d;
    });
    const prec = Math.min(Math.max(digits ?? 5, 0), 8);
    candles.applyOptions({ priceFormat: { type: "price", precision: prec, minMove: Math.pow(10, -prec) } });
    candles.setData(cs);
    volume.setData(payload.candles.map(c => ({ time: c.time, value: c.volume, color: c.close >= c.open ? "rgba(34,197,94,.25)" : "rgba(244,63,94,.25)" })));
    if (key !== lastKey) { chart.timeScale().fitContent(); chart.timeScale().scrollToRealTime(); lastKey = key; }
    applyLinesAndMarkers();
    draw();
  }

  function setToggles(t) { ov.__toggles = t; applyLinesAndMarkers(); draw(); }

  function applyLinesAndMarkers() {
    if (!data) return;
    const tg = ov.__toggles || {};
    priceLines.forEach(l => candles.removePriceLine(l)); priceLines = [];
    const o = data.overlays || {};
    const add = (price, color, title, style = 2, width = 1) => {
      if (price == null || !isFinite(price)) return;
      priceLines.push(candles.createPriceLine({ price, color, lineWidth: width, lineStyle: style, axisLabelVisible: true, title }));
    };
    if (tg.monthly && o.monthly_levels) {
      const m = o.monthly_levels;
      add(m.high, C.monthly, "M-High", 0, 1); add(m.low, C.monthly, "M-Low", 0, 1);
      add(m.open, "#c4b5fd", "M-Open", 1, 1); add(m.close, "#c4b5fd", "M-Close", 1, 1);
    }
    const b = o.best_setup;
    if (tg.plan && b && b.entry_zone) {
      const buy = b.direction === "bullish";
      if (b.preferred_entry) add(b.preferred_entry.price, C.info, (buy ? "BUY" : "SELL") + " entry", 0, 2);
      if (b.stop_loss) add(b.stop_loss.price, C.bear, "SL", 0, 2);
      (b.targets || []).forEach((tp, i) => add(tp.price, C.bull, "TP" + (i + 1), 0, 1));
    }
    const marks = [];
    if (tg.structure) (o.events || []).forEach(e => marks.push({ time: e.break_time, position: e.direction === "bullish" ? "belowBar" : "aboveBar",
      color: e.direction === "bullish" ? C.bull : C.bear, shape: e.direction === "bullish" ? "arrowUp" : "arrowDown", text: e.kind }));
    if (tg.sweeps) (o.sweeps || []).forEach(s => marks.push({ time: s.time, position: s.direction === "bullish" ? "belowBar" : "aboveBar",
      color: C.wait, shape: "circle", text: "SWP" }));
    const times = new Set(data.candles.map(c => c.time));
    candles.setMarkers(marks.filter(m => times.has(m.time)).sort((a, b) => a.time - b.time));
  }

  function snap(t) {            // map any timestamp onto the nearest chart bar at or before it
    const cs = data ? data.candles : []; if (!cs.length) return t;
    let lo = 0, hi = cs.length - 1;
    if (t <= cs[0].time) return cs[0].time;
    if (t >= cs[hi].time) return cs[hi].time;
    while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (cs[mid].time <= t) lo = mid; else hi = mid - 1; }
    return cs[lo].time;
  }
  function x(t) { return chart.timeScale().timeToCoordinate(snap(t)); }
  function y(p) { return candles.priceToCoordinate(p); }

  function draw() {
    if (!data || !ctx2d) return;
    const W = canvas.clientWidth, H = canvas.clientHeight;
    ctx2d.clearRect(0, 0, W, H);
    const tg = ov.__toggles || {}, o = data.overlays || {};
    const plotRight = W - (chart.priceScale("right").width() || 60);
    const firstT = data.candles.length ? data.candles[0].time : 0;
    const xFrom = t => { const v = x(Math.max(t, firstT)); return v == null ? 0 : v; };
    const box = (t0, top, bottom, fill, stroke, label) => {
      const yt = y(top), yb = y(bottom); if (yt == null || yb == null) return;
      const x0 = Math.max(0, xFrom(t0)); const w = plotRight - x0; if (w <= 0) return;
      ctx2d.fillStyle = fill; ctx2d.fillRect(x0, Math.min(yt, yb), w, Math.max(1, Math.abs(yb - yt)));
      if (stroke) { ctx2d.strokeStyle = stroke; ctx2d.lineWidth = 1; ctx2d.strokeRect(x0 + .5, Math.min(yt, yb) + .5, w - 1, Math.max(1, Math.abs(yb - yt)) - 1); }
      if (label) { ctx2d.fillStyle = stroke || "#cbd5e1"; ctx2d.font = "10px Inter, sans-serif"; ctx2d.fillText(label, x0 + 4, Math.min(yt, yb) + 11); }
    };
    if (tg.ob) (o.order_blocks || []).forEach(z => box(z.origin_time, z.top, z.bottom,
      z.direction === "bullish" ? "rgba(34,197,94,.10)" : "rgba(244,63,94,.10)", z.direction === "bullish" ? "rgba(34,197,94,.55)" : "rgba(244,63,94,.55)",
      (z.direction === "bullish" ? "Bull OB" : "Bear OB") + (z.status === "mitigated" ? " (mitigated)" : "")));
    if (tg.fvg) (o.fvgs || []).forEach(z => box(z.origin_time, z.top, z.bottom,
      "rgba(96,165,250,.10)", "rgba(96,165,250,.45)", (z.direction === "bullish" ? "Bull FVG" : "Bear FVG")));
    if (tg.structure) (o.events || []).forEach(e => {
      const x0 = x(e.swing_time), x1 = x(e.break_time), yy = y(e.level);
      if (x1 == null || yy == null) return;
      const col = e.direction === "bullish" ? C.bull : C.bear;
      ctx2d.strokeStyle = col; ctx2d.setLineDash([4, 3]); ctx2d.beginPath();
      ctx2d.moveTo(x0 == null ? 0 : x0, yy); ctx2d.lineTo(x1, yy); ctx2d.stroke(); ctx2d.setLineDash([]);
    });
    const b = o.best_setup;
    if (tg.plan && b && b.entry_zone && b.zone) {
      const buy = b.direction === "bullish";
      box(b.zone.origin_time, b.entry_zone[1], b.entry_zone[0], "rgba(96,165,250,.16)", "rgba(96,165,250,.8)", "ENTRY ZONE");
      if (b.stop_loss) box(b.zone.time, buy ? b.entry_zone[0] : b.stop_loss.price, buy ? b.stop_loss.price : b.entry_zone[1], "rgba(244,63,94,.12)", null, "");
      const lastTp = (b.targets || []).slice(-1)[0];
      if (lastTp) box(b.zone.time, buy ? lastTp.price : b.entry_zone[0], buy ? b.entry_zone[1] : lastTp.price, "rgba(34,197,94,.07)", null, "");
    }
    if (tg.vp && (o.volume_profile_histogram || []).length) {
      const hist = o.volume_profile_histogram, vp = o.volume_profile || {};
      const maxV = Math.max(...hist.map(h => h.volume)) || 1, maxW = (plotRight) * 0.22;
      const step = hist.length > 1 ? Math.abs(hist[1].price - hist[0].price) : 0;
      hist.forEach(h => {
        const y0 = y(h.price + step / 2), y1 = y(h.price - step / 2); if (y0 == null || y1 == null) return;
        const w = h.volume / maxV * maxW;
        const inVA = h.price <= vp.vah && h.price >= vp.val;
        const isPoc = Math.abs(h.price - vp.poc) < step / 2 + 1e-12;
        ctx2d.fillStyle = isPoc ? "rgba(245,158,11,.75)" : inVA ? "rgba(47,111,143,.55)" : "rgba(71,85,105,.45)";
        ctx2d.fillRect(plotRight - w, Math.min(y0, y1), w, Math.max(1, Math.abs(y1 - y0) - 1));
      });
      [["POC", vp.poc, "#f59e0b"], ["VAH", vp.vah, "#38bdf8"], ["VAL", vp.val, "#38bdf8"]].forEach(([n, p, col]) => {
        const yy = y(p); if (yy == null) return;
        ctx2d.fillStyle = col; ctx2d.font = "10px Inter, sans-serif"; ctx2d.fillText(n, plotRight - maxW - 26, yy + 3);
      });
      if (vp.approximate) { ctx2d.fillStyle = "#f59e0b"; ctx2d.font = "10px Inter, sans-serif"; ctx2d.fillText("VP: " + t("approximate"), 8, H - 8); }
    }
  }

  return { init, setData, setToggles };
})();
