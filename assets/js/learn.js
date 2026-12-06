/* GEX Levels — guide page: annotated chart, interactive gamma profile, TOC, reveal. */
(() => {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const NS = "http://www.w3.org/2000/svg";
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");
  const C = { flip: "#6f9bff", call: "#2bd99f", put: "#ff5d6c", gamma: "#2cf2ff", lambda: "#b583ff", grid: "#161b20", dim: "#6f7881" };
  const fmt = (n) => Math.round(n).toLocaleString("en-US");

  // seeded RNG so the illustration is identical on every visit
  let seed = 7;
  const rnd = () => ((seed = (seed * 16807) % 2147483647) - 1) / 2147483646;

  // ───────────────────────────── annotated chart
  function mockChart() {
    const svg = $("#mockChart"); if (!svg) return;
    const W = 900, H = 460, L = 14, R = 740, T = 20, B = 430;
    const lo = 26650, hi = 28050;
    const y = (p) => T + (hi - p) / (hi - lo) * (B - T);
    const levels = [
      { p: 27925, tag: "Call Wall", c: C.call },
      { p: 27650, tag: "Γ-1 [+]", c: C.gamma },
      { p: 27500, tag: "λ-2", c: C.lambda },
      { p: 27420, tag: "Gamma Flip", c: C.flip },
      { p: 27290, tag: "Gamma Flip 0DTE", c: C.flip, dash: true },
      { p: 27175, tag: "Γ-2 [++]", c: C.gamma },
      { p: 26810, tag: "Put Wall 0DTE [+]", c: C.put },
    ];
    // price path through the story: drop to Put Wall, bounce, pause at Γ-2, reclaim Flip, stall under Call Wall
    const keys = [[0, 27330], [10, 27120], [18, 26830], [22, 26860], [27, 27170], [33, 27120], [38, 27200], [44, 27440], [48, 27400], [55, 27660], [60, 27620], [66, 27880], [72, 27840]];
    const N = 72, cw = (R - L) / (N + 2);
    const at = (i) => {
      for (let k = 1; k < keys.length; k++) if (i <= keys[k][0]) {
        const [a, pa] = keys[k - 1], [b, pb] = keys[k];
        const t = (i - a) / (b - a); return pa + (pb - pa) * (t * t * (3 - 2 * t));
      }
      return keys[keys.length - 1][1];
    };
    let out = "";
    for (let p = 26800; p <= 28000; p += 200) out += `<line x1="${L}" x2="${R}" y1="${y(p)}" y2="${y(p)}" stroke="${C.grid}"/><text x="${W - 8}" y="${y(p) + 4}" fill="${C.dim}" font-size="11" text-anchor="end" font-family="JetBrains Mono, monospace">${fmt(p)}</text>`;
    // bands (thin, full width)
    for (const l of levels) {
      out += `<rect x="${L}" y="${y(l.p) - 4}" width="${R - L}" height="8" fill="${l.c}" opacity=".13"/>`;
      out += `<line x1="${L}" x2="${R}" y1="${y(l.p)}" y2="${y(l.p)}" stroke="${l.c}" stroke-opacity=".55"${l.dash ? ' stroke-dasharray="6 5"' : ""}/>`;
    }
    // candles
    let prev = at(0);
    for (let i = 0; i < N; i++) {
      const o = prev, c = at(i + 1) + (rnd() - 0.5) * 60;
      const hiP = Math.max(o, c) + rnd() * 45, loP = Math.min(o, c) - rnd() * 45;
      const x = L + cw * (i + 0.5), up = c >= o, col = up ? "#2bd99f" : "#ff5d6c";
      out += `<line x1="${x + cw * .35}" x2="${x + cw * .35}" y1="${y(hiP)}" y2="${y(loP)}" stroke="${col}" stroke-opacity=".8"/>`;
      out += `<rect x="${x}" y="${y(Math.max(o, c))}" width="${cw * .7}" height="${Math.max(1.5, Math.abs(y(o) - y(c)))}" fill="${up ? "transparent" : col}" stroke="${col}" rx="1"/>`;
      prev = c;
    }
    // tags on the right, like the indicator
    for (const l of levels) out += `<text x="${R + 8}" y="${y(l.p) + 4}" fill="${l.c}" font-size="12" font-weight="600" font-family="Inter, sans-serif">${l.tag}</text>`;
    // annotations
    const note = (x, p, txt, dy = -16) => `<circle cx="${x}" cy="${y(p)}" r="16" fill="none" stroke="#e8ecef" stroke-opacity=".45" stroke-dasharray="3 3"/><text x="${x}" y="${y(p) + dy - 10}" fill="#c2cad1" font-size="12" text-anchor="middle" font-family="Inter, sans-serif">${txt}</text>`;
    out += note(L + cw * 19.5, 26830, "holds Put Wall", 44);
    out += note(L + cw * 36, 27180, "pause at Γ-2");
    out += note(L + cw * 67, 27900, "capped by Call Wall");
    svg.innerHTML = svg.innerHTML.split("</desc>")[0] + "</desc>" + out;
  }

  // ───────────────────────────── interactive gamma profile
  function profile() {
    const svg = $("#profile"), input = $("#spot"), read = $("#readout"); if (!svg) return;
    const W = 900, H = 320, L = 40, R = 870, T = 24, B = 280, mid = (T + B) / 2;
    const bumps = [[0.12, -0.55, 0.06], [0.28, -0.9, 0.07], [0.42, -0.35, 0.05], [0.58, 0.45, 0.05], [0.72, 0.95, 0.07], [0.86, 0.6, 0.06]];
    const f = (x) => bumps.reduce((s, [c, a, w]) => s + a * Math.exp(-((x - c) ** 2) / (2 * w * w)), 0) + (x - 0.5) * 0.5;
    const xs = Array.from({ length: 241 }, (_, i) => i / 240), ys = xs.map(f);
    const amp = Math.max(...ys.map(Math.abs));
    const X = (x) => L + x * (R - L), Y = (v) => mid - v / amp * (B - T) * 0.46;
    let flip = 0.5;
    for (let i = 1; i < xs.length; i++) if (ys[i - 1] < 0 && ys[i] >= 0) flip = xs[i - 1] + (0 - ys[i - 1]) / (ys[i] - ys[i - 1]) / 240;
    const path = xs.map((x, i) => `${i ? "L" : "M"}${X(x).toFixed(1)} ${Y(ys[i]).toFixed(1)}`).join(" ");
    const area = `${path} L${X(1)} ${mid} L${X(0)} ${mid} Z`;
    svg.innerHTML = `<title>Net gamma exposure profile with movable spot price</title>
      <defs>
        <clipPath id="above"><rect x="0" y="0" width="${W}" height="${mid}"/></clipPath>
        <clipPath id="below"><rect x="0" y="${mid}" width="${W}" height="${H - mid}"/></clipPath>
      </defs>
      <path d="${area}" fill="${C.call}" opacity=".16" clip-path="url(#above)"/>
      <path d="${area}" fill="${C.put}" opacity=".16" clip-path="url(#below)"/>
      <line x1="${L}" x2="${R}" y1="${mid}" y2="${mid}" stroke="#2b3239"/>
      <path d="${path}" fill="none" stroke="${C.gamma}" stroke-width="2" style="filter:drop-shadow(0 0 6px rgba(44,242,255,.5))"/>
      <line x1="${X(flip)}" x2="${X(flip)}" y1="${T}" y2="${B}" stroke="${C.flip}" stroke-dasharray="5 5"/>
      <text x="${X(flip) + 8}" y="${T + 12}" fill="${C.flip}" font-size="12" font-weight="600" font-family="Inter, sans-serif">Gamma Flip</text>
      <text x="${L}" y="${T + 12}" fill="${C.dim}" font-size="11" font-family="JetBrains Mono, monospace">NET GEX +</text>
      <text x="${L}" y="${B + 30}" fill="${C.dim}" font-size="11" font-family="JetBrains Mono, monospace">NET GEX −      price →</text>
      <g id="spotG"><line id="spotL" y1="${T}" y2="${B}" stroke="#e8ecef" stroke-width="1.5"/><circle id="spotC" r="6" fill="#e8ecef"/><text id="spotT" y="${B + 30}" fill="#e8ecef" font-size="12" text-anchor="middle" font-family="JetBrains Mono, monospace">SPOT</text></g>`;
    const update = () => {
      const x = input.value / 1000, v = f(x), px = X(x);
      $("#spotL").setAttribute("x1", px); $("#spotL").setAttribute("x2", px);
      $("#spotC").setAttribute("cx", px); $("#spotC").setAttribute("cy", Y(v));
      $("#spotT").setAttribute("x", Math.min(R - 20, Math.max(L + 20, px)));
      const pos = v >= 0;
      read.style.color = pos ? C.call : C.put;
      read.textContent = pos
        ? "Positive gamma — dealers sell rallies and buy dips. Expect ranges and mean reversion."
        : "Negative gamma — dealers sell weakness and buy strength. Expect bigger, trending moves.";
    };
    input.addEventListener("input", update);
    update();
  }

  // ───────────────────────────── TOC + reveal
  function toc() {
    const links = [...document.querySelectorAll(".toc a")];
    const map = new Map(links.map((a) => [a.getAttribute("href").slice(1), a]));
    const io = new IntersectionObserver((ents) => {
      for (const e of ents) if (e.isIntersecting) {
        links.forEach((a) => a.classList.remove("active"));
        map.get(e.target.id)?.classList.add("active");
      }
    }, { rootMargin: "-40% 0px -55% 0px" });
    document.querySelectorAll(".chapter").forEach((s) => io.observe(s));
  }
  function reveal() {
    const els = document.querySelectorAll(".reveal");
    if (reduce.matches || !("IntersectionObserver" in window)) { els.forEach((e) => e.classList.add("is-in")); return; }
    const io = new IntersectionObserver((ents) => {
      for (const e of ents) if (e.isIntersecting) { e.target.classList.add("is-in"); io.unobserve(e.target); }
    }, { rootMargin: "0px 0px -8% 0px", threshold: 0.05 });
    els.forEach((e) => io.observe(e));
  }

  document.addEventListener("DOMContentLoaded", () => { reveal(); toc(); mockChart(); profile(); });
})();
