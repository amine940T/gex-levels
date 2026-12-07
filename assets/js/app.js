/* GEX Levels — landing page logic: live snapshot (auto refresh), level map, copy, Pine viewer. */
(() => {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const CHECK_MS = 5 * 60 * 1000;          // look for a new snapshot every 5 min (data itself refreshes hourly)
  const KC = { flip: "#6f9bff", call: "#2bd99f", put: "#ff5d6c", gamma: "#2cf2ff", lambda: "#b583ff" };
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");

  let state = { data: null, paste: "", pine: "", filter: "all", lastCheck: 0, error: false };

  // ───────────────────────────── helpers
  const fmt = (n, d = 2) => n == null ? "—" : n.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
  const esc = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const ago = (iso) => {
    const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
    if (s < 90) return "just now";
    if (s < 3600) return `${Math.round(s / 60)} min ago`;
    if (s < 86400 * 2) return `${Math.round(s / 3600)} h ago`;
    return `${Math.round(s / 86400)} days ago`;
  };
  // a New York wall-clock time (today) shown in the visitor's own time zone
  const nyLocal = (h, m) => {
    const now = new Date();
    const ny = new Date(now.toLocaleString("en-US", { timeZone: "America/New_York" }));
    const offMs = now.getTime() - ny.getTime();             // local minus New York
    const t = new Date(ny); t.setHours(h, m, 0, 0);
    return new Date(t.getTime() + offMs).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  };
  const nyHours = () => `${nyLocal(9, 30)}–${nyLocal(16, 0)} your time (09:30–16:00 New York)`;
  function statusNote(d) {
    switch (d.status) {
      case "WAITING":
        return `No valid levels yet. Options data only exists while New York is open, ${nyHours()}. ` +
          `The first levels appear about 15 minutes after the open (≈ ${nyLocal(9, 45)} your time); this page loads them by itself.`;
      case "CLOSE":
        return `Levels from the last New York close${d.captured_et ? ` (data captured ${d.captured_et})` : ""}. ` +
          `Options don't trade outside New York hours, so this is the newest data that exists — use it for Asia and London. ` +
          `Live refreshes resume at ${nyLocal(9, 45)} your time.`;
      case "SNAPSHOT":
        return `Levels from the last saved New York data${d.captured_et ? ` (captured ${d.captured_et})` : ""}, re-priced to now. ` +
          `Fresh data arrives once New York is open, ${nyHours()}.`;
      default:
        return "";
    }
  }
  const sessionLabel = (iso) => {
    const d = new Date(iso + "T12:00:00Z");
    return d.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
  };

  function toast(msg) {
    const t = $("#toast");
    $("#toastText").textContent = msg;
    t.classList.add("show");
    clearTimeout(toast.h);
    toast.h = setTimeout(() => t.classList.remove("show"), 2600);
  }

  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); return true; } catch (e) { /* fall through */ }
    const ta = document.createElement("textarea");
    ta.value = text; ta.setAttribute("readonly", ""); ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    ta.remove();
    return ok;
  }

  function wireCopy(btn, getText, what) {
    btn.addEventListener("click", async () => {
      const text = getText();
      if (!text) {
        toast(state.data && state.data.status === "WAITING" && what === "Snapshots"
          ? "Nothing to copy yet — waiting for New York data." : "Still loading — try again in a second.");
        return;
      }
      const ok = await copyText(text);
      const span = btn.querySelector("span");
      if (ok) {
        btn.classList.add("is-done");
        span.textContent = "Copied";
        toast(`${what} copied — ${text.length.toLocaleString()} characters`);
        setTimeout(() => { btn.classList.remove("is-done"); span.textContent = btn.dataset.label; }, 2200);
      } else {
        toast("Copy was blocked by the browser — use Download instead.");
      }
    });
  }

  // ───────────────────────────── data
  async function fetchText(url) {
    const r = await fetch(`${url}?t=${Date.now()}`, { cache: "no-store" });
    if (!r.ok) throw new Error(`${url}: ${r.status}`);
    return r.text();
  }

  async function load(initial = false) {
    state.lastCheck = Date.now();
    try {
      const data = JSON.parse(await fetchText("data/latest.json"));
      const changed = !state.data || state.data.updated_utc !== data.updated_utc;
      if (changed) {
        state.data = data;
        state.paste = (await fetchText("data/snapshots.txt")).trim();
        renderAll();
        if (!initial) toast("New snapshot loaded");
      }
      if (initial || changed) {
        const pine = await fetchText("data/GEX_Levels.pine");
        if (pine !== state.pine) { state.pine = pine; renderPine(); }
      }
      state.error = false;
    } catch (e) {
      state.error = true;
      console.warn(e);
    }
    renderLive();
  }

  // ───────────────────────────── render: live strip
  function renderLive() {
    const d = state.data, dot = $("#liveDot"), txt = $("#liveText");
    if (!d) {
      dot.className = "dot err";
      txt.textContent = state.error ? "Could not load the snapshot — retrying automatically." : "Loading the latest snapshot…";
      return;
    }
    const ageH = (Date.now() - new Date(d.updated_utc).getTime()) / 3.6e6;
    const live = d.status === "DELAYED" || d.status === "OK" || d.status === "LIVE";
    dot.className = "dot" + (state.error ? " err" : !live && d.status !== "CLOSE" || ageH > 26 ? " stale" : "");
    const label = { DELAYED: "Live New York data (~15 min delay)", CLOSE: "Last New York close", SNAPSHOT: "Saved New York data" }[d.status];
    txt.textContent = (d.status === "WAITING"
      ? `Waiting for New York data · checked ${ago(d.updated_utc)}`
      : `${label ? label + " · " : ""}updated ${ago(d.updated_utc)} · run ${d.asof}`) + (state.error ? " · connection lost, retrying" : "");
    const left = Math.max(0, CHECK_MS - (Date.now() - state.lastCheck));
    const m = Math.floor(left / 60000), s = Math.floor((left % 60000) / 1000);
    $("#nextCheck").textContent = `Auto refresh · next check ${m}:${String(s).padStart(2, "0")}`;
  }

  // ───────────────────────────── render: stats, ladder, table, paste
  function renderAll() {
    const d = state.data;
    const spot = d.spot_ndx;
    const flip = d.levels.find((l) => l.type === "F");
    const neg = d.regime === "NEGATIVE";

    const note = statusNote(d);
    $("#noteText").textContent = note;
    $("#weekendNote").hidden = !note;
    if (d.status === "WAITING" || !d.levels.length) {
      $("#sSession").firstChild.textContent = "—";
      $("#sAsof").textContent = "Waiting for New York";
      $("#sRegime").firstChild.textContent = "—"; $("#sRegime").className = "";
      $("#sRegimeTxt").textContent = "";
      $("#sGex").firstChild.textContent = "—"; $("#sGex").className = "";
      $("#sSpot").firstChild.textContent = "—";
      $("#sFlipDist").textContent = "";
      $("#sCount").firstChild.textContent = "0";
      $("#sSnaps").textContent = "No snapshot yet";
      $("#snapPre").textContent = "No valid snapshot yet — it appears here once New York opens.";
      $("#pasteInfo").textContent = "Nothing to paste yet.";
      $("#rows").innerHTML = `<tr><td colspan="5" style="color:var(--dim)">Waiting for the first New York data of the day.</td></tr>`;
      $("#ladder").innerHTML = "";
      return;
    }
    $("#sSession").firstChild.textContent = sessionLabel(d.session);
    $("#sAsof").textContent = d.captured_et ? `Data ${d.captured_et}` : `Run ${d.asof}`;
    const reg = $("#sRegime");
    reg.firstChild.textContent = neg ? "Negative γ" : "Positive γ";
    reg.className = neg ? "neg" : "pos";
    $("#sRegimeTxt").textContent = neg ? "Moves can extend and trend" : "Ranges tend to hold";
    $("#sGex").firstChild.textContent = d.total_gex;
    $("#sGex").className = d.total_gex.startsWith("-") ? "neg" : "pos";
    $("#sSpot").firstChild.textContent = fmt(spot);
    $("#sFlipDist").textContent = flip && spot ? `Gamma Flip ${flip.price > spot ? "+" : ""}${fmt(flip.price - spot, 0)} pts ${flip.price > spot ? "above" : "below"}` : "";
    $("#sCount").firstChild.textContent = String(d.levels.length);
    $("#sSnaps").textContent = `${d.snapshots} snapshot${d.snapshots === 1 ? "" : "s"} in the paste`;

    $("#snapPre").textContent = state.paste;
    $("#pasteInfo").textContent = `${d.snapshots} snapshot${d.snapshots === 1 ? "" : "s"} · ${d.paste_chars.toLocaleString()} characters. Paste into GEX Levels → Settings → Inputs → GEX snapshots.`;

    renderTable();
    renderLadder();
  }

  const passes = (l, f) =>
    f === "all" ? true : f === "core" ? ["F", "CW", "PW"].includes(l.type) : f === "front" ? l.front :
    f === "gamma" ? l.type.startsWith("G") : l.type.startsWith("L");

  function renderTable() {
    const d = state.data, spot = d.spot_ndx;
    const rows = [];
    let spotDone = false;
    for (const l of d.levels) {
      if (!passes(l, state.filter)) continue;
      if (!spotDone && spot && l.price < spot) {
        rows.push(`<tr class="spot-row"><td>NDX spot</td><td class="num">${fmt(spot)}</td><td class="num">—</td><td class="num"></td><td></td></tr>`);
        spotDone = true;
      }
      const dist = spot ? l.price - spot : null;
      const tier = [1, 2, 3].map((i) => `<b class="${l.tier >= i ? "on" : ""}"></b>`).join("");
      rows.push(`<tr>
        <td><span class="tag k-${l.kind}"><i aria-hidden="true"></i>${esc(l.tag)}</span></td>
        <td class="num">${fmt(l.price)}</td>
        <td class="num">${dist == null ? "—" : `${dist > 0 ? "+" : ""}${fmt(dist, 0)} <span style="color:var(--dim)">(${(dist / spot * 100).toFixed(2)}%)</span>`}</td>
        <td class="num ${l.info.startsWith("-") ? "neg" : l.info.startsWith("+") ? "pos" : ""}">${esc(l.info && /[BM]$/.test(l.info) ? l.info : "—")}</td>
        <td><span class="tier" role="img" aria-label="Tier ${l.tier} of 3">${tier}</span></td>
      </tr>`);
    }
    if (!spotDone && spot) rows.push(`<tr class="spot-row"><td>NDX spot</td><td class="num">${fmt(spot)}</td><td class="num">—</td><td class="num"></td><td></td></tr>`);
    $("#rows").innerHTML = rows.join("") || `<tr><td colspan="5" style="color:var(--dim)">No levels in this group.</td></tr>`;
  }

  function renderLadder() {
    const svg = $("#ladder"), d = state.data, spot = d.spot_ndx;
    const W = Math.max(300, svg.clientWidth || 480), H = 540;
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    const lv = d.levels.filter((l) => passes(l, state.filter));
    const prices = lv.map((l) => l.price).concat(spot ? [spot] : []);
    if (!prices.length) { svg.innerHTML = ""; return; }
    let lo = Math.min(...prices), hi = Math.max(...prices);
    const pad = Math.max((hi - lo) * 0.06, 30); lo -= pad; hi += pad;
    const y = (p) => 14 + (hi - p) / (hi - lo) * (H - 28);
    const x0 = 66, x1 = Math.round(W * 0.42), lx = x1 + 18;
    const flip = d.levels.find((l) => l.type === "F");
    let out = `<title>Price ladder of today's GEX levels</title>`;

    // regime zones around the Gamma Flip
    if (flip && flip.price > lo && flip.price < hi) {
      const fy = y(flip.price);
      out += `<rect x="${x0}" y="14" width="${x1 - x0}" height="${fy - 14}" fill="#2bd99f" opacity=".045"/>`;
      out += `<rect x="${x0}" y="${fy}" width="${x1 - x0}" height="${H - 14 - fy}" fill="#ff5d6c" opacity=".05"/>`;
      out += `<text x="${x0 + 8}" y="${Math.max(30, fy - 10)}" fill="#2bd99f" opacity=".7" font-size="10" letter-spacing="1.5">POSITIVE γ</text>`;
      out += `<text x="${x0 + 8}" y="${Math.min(H - 20, fy + 20)}" fill="#ff5d6c" opacity=".75" font-size="10" letter-spacing="1.5">NEGATIVE γ</text>`;
    }
    // price axis ticks
    const step = niceStep((hi - lo) / 6);
    for (let p = Math.ceil(lo / step) * step; p <= hi; p += step) {
      out += `<line x1="${x0 - 6}" x2="${x0}" y1="${y(p)}" y2="${y(p)}" stroke="#2b3239"/><text x="${x0 - 10}" y="${y(p) + 4}" fill="#6f7881" font-size="11" text-anchor="end">${fmt(p, 0)}</text>`;
    }
    out += `<line x1="${x0}" x2="${x0}" y1="14" y2="${H - 14}" stroke="#2b3239"/>`;

    // labels with collision avoidance
    const items = lv.map((l) => ({ l, y: y(l.price), ly: y(l.price) })).sort((a, b) => a.y - b.y);
    const gap = 17;
    for (let i = 1; i < items.length; i++) if (items[i].ly - items[i - 1].ly < gap) items[i].ly = items[i - 1].ly + gap;
    const over = items.length ? items[items.length - 1].ly - (H - 10) : 0;
    if (over > 0) for (const it of items) it.ly -= over;
    for (let i = items.length - 2; i >= 0; i--) if (items[i + 1].ly - items[i].ly < gap) items[i].ly = items[i + 1].ly - gap;

    for (const it of items) {
      const c = KC[it.l.kind], dash = it.l.front ? ` stroke-dasharray="5 4"` : "";
      out += `<line x1="${x0}" x2="${x1}" y1="${it.y}" y2="${it.y}" stroke="${c}" stroke-width="1.4" opacity=".9"${dash}/>`;
      out += `<rect x="${x0}" y="${it.y - 3}" width="${x1 - x0}" height="6" fill="${c}" opacity=".1"/>`;
      out += `<path d="M${x1} ${it.y} L${lx - 6} ${it.ly}" stroke="${c}" stroke-opacity=".35" fill="none"/>`;
      out += `<text x="${lx}" y="${it.ly + 4}" font-size="12"><tspan fill="${c}" font-weight="600">${esc(it.l.tag)}</tspan><tspan fill="#6f7881" dx="8">${fmt(it.l.price, 0)}</tspan></text>`;
    }
    if (spot) {
      const sy = y(spot);
      out += `<line x1="${x0 - 6}" x2="${W - 8}" y1="${sy}" y2="${sy}" stroke="#e8ecef" stroke-dasharray="2 4" opacity=".7"/>`;
      out += `<rect x="2" y="${sy - 10}" width="${x0 - 10}" height="20" rx="5" fill="#e8ecef"/><text x="${(x0 - 8) / 2 + 2}" y="${sy + 4}" fill="#050608" font-size="11" font-weight="600" text-anchor="middle">${fmt(spot, 0)}</text>`;
    }
    svg.innerHTML = out;
  }
  function niceStep(raw) {
    const p = Math.pow(10, Math.floor(Math.log10(raw))), n = raw / p;
    return (n < 1.5 ? 1 : n < 3 ? 2 : n < 7 ? 5 : 10) * p;
  }

  // ───────────────────────────── Pine viewer (light syntax highlight)
  const KW = new Set("if else for while var varip switch and or not true false na to in break continue const import export method type series simple".split(" "));
  const TY = new Set("int float bool string color array line box label table map matrix".split(" "));
  function highlight(line) {
    const re = /(\/\/.*$)|("(?:[^"\\]|\\.)*")|(#[0-9A-Fa-f]{6,8}\b)|(\b\d+(?:\.\d+)?\b)|([A-Za-z_][\w.]*)(?=\s*\()|([A-Za-z_]\w*)/g;
    let out = "", last = 0, m;
    while ((m = re.exec(line))) {
      out += esc(line.slice(last, m.index));
      const t = esc(m[0]);
      if (m[1]) out += `<span class="tok-c">${t}</span>`;
      else if (m[2] || m[3]) out += `<span class="tok-s">${t}</span>`;
      else if (m[4]) out += `<span class="tok-n">${t}</span>`;
      else if (m[5]) out += KW.has(m[5]) ? `<span class="tok-k">${t}</span>` : `<span class="tok-f">${t}</span>`;
      else out += KW.has(m[6]) || TY.has(m[6]) ? `<span class="tok-k">${t}</span>` : t;
      last = re.lastIndex;
    }
    return out + esc(line.slice(last));
  }
  function renderPine() {
    const lines = state.pine.replace(/\r/g, "").replace(/\n$/, "").split("\n");
    $("#pineCode").innerHTML = lines.map((l) => `<span class="ln">${highlight(l) || " "}</span>`).join("");
    $("#pineMeta").textContent = `· ${lines.length} lines · Pine v6`;
  }

  // ───────────────────────────── reveal on scroll
  function setupReveal() {
    const els = $$(".reveal");
    if (reduce.matches || !("IntersectionObserver" in window)) { els.forEach((e) => e.classList.add("is-in")); return; }
    const io = new IntersectionObserver((ents) => {
      for (const e of ents) if (e.isIntersecting) { e.target.classList.add("is-in"); io.unobserve(e.target); }
    }, { rootMargin: "0px 0px -10% 0px", threshold: 0.08 });
    els.forEach((e) => io.observe(e));
  }

  // ───────────────────────────── boot
  document.addEventListener("DOMContentLoaded", () => {
    setupReveal();
    wireCopy($("#copySnap"), () => state.paste, "Snapshots");
    wireCopy($("#copyPine"), () => state.pine, "Pine Script");
    $$(".chip").forEach((b) => b.addEventListener("click", () => {
      $$(".chip").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
      state.filter = b.dataset.f;
      if (state.data) { renderTable(); renderLadder(); }
    }));
    let rz;
    window.addEventListener("resize", () => { clearTimeout(rz); rz = setTimeout(() => state.data && renderLadder(), 150); });
    load(true);
    setInterval(() => load(false), CHECK_MS);
    setInterval(renderLive, 1000);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden && Date.now() - state.lastCheck > CHECK_MS) load(false);
    });
  });
})();
