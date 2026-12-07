// Scroll-driven 3D "gamma landscape". The surface is built from today's real levels:
// each level is a ridge (positive GEX) or a trench (negative GEX) along the price axis.
import * as THREE from "https://cdn.jsdelivr.net/npm/three@0.170.0/build/three.module.js";

const canvas = document.getElementById("gl");
const hero = document.querySelector(".hero");
const copy = document.getElementById("heroCopy");
const meta = document.getElementById("heroMeta");
const rail = document.getElementById("rail");
const captions = [...document.querySelectorAll(".caption")];

const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
let noMotion = mq.matches;
mq.addEventListener("change", (e) => { noMotion = e.matches; });

let renderer;
try {
  renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: false, powerPreference: "high-performance" });
} catch (e) {
  document.documentElement.classList.add("no-webgl");
}

if (renderer) init();

function parseGex(s) {
  const m = /([+-]?)([\d.]+)\s*([BM])/.exec(s || "");
  if (!m) return 0;
  const v = parseFloat(m[2]) * (m[3] === "B" ? 1e9 : 1e6);
  return m[1] === "-" ? -v : v;
}

// fallback shape if the data can't be loaded: a plausible gamma profile
const DEMO = [
  { x: -0.75, a: 0.9 }, { x: -0.45, a: -0.7 }, { x: -0.2, a: -1 }, { x: 0.05, a: 0.5 },
  { x: 0.3, a: -0.6 }, { x: 0.55, a: 0.8 }, { x: 0.8, a: 0.4 },
];

async function loadBumps() {
  try {
    const r = await fetch("data/latest.json", { cache: "no-store" });
    const d = await r.json();
    const spot = d.spot_ndx;
    const lv = d.levels.filter((l) => !l.front);
    if (!lv.length) throw new Error("no levels yet");   // waiting for New York data: use the demo landscape
    const prices = lv.map((l) => l.price).concat(spot ? [spot] : []);
    const lo = Math.min(...prices), hi = Math.max(...prices);
    const mid = (lo + hi) / 2, half = Math.max((hi - lo) / 2, 1);
    const gs = lv.map((l) => Math.abs(parseGex(l.info))).filter(Boolean);
    const gmax = Math.max(...gs, 1);
    const bumps = lv.map((l) => {
      let a = parseGex(l.info) / gmax;
      if (!a) a = l.kind === "call" ? 0.8 : l.kind === "put" ? -0.8 : 0.3;
      return { x: (l.price - mid) / half * 0.85, a, kind: l.kind };
    });
    const flip = d.levels.find((l) => l.type === "F");
    return { bumps, spotX: spot ? (spot - mid) / half * 0.85 : 0, flipX: flip ? (flip.price - mid) / half * 0.85 : null, lines: bumps };
  } catch (e) {
    return { bumps: DEMO, spotX: 0.1, flipX: 0.25, lines: DEMO.map((b) => ({ ...b, kind: b.a > 0 ? "gamma" : "put" })) };
  }
}

async function init() {
  const W = 46, D = 30;              // surface size (world units): x = price, z = depth
  const SX = 220, SZ = 140;          // segments
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x050608);
  scene.fog = new THREE.FogExp2(0x050608, 0.034);

  const camera = new THREE.PerspectiveCamera(42, 1, 0.1, 200);
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));

  const data = await loadBumps();

  // ── surface heights
  const geo = new THREE.PlaneGeometry(W, D, SX, SZ);
  geo.rotateX(-Math.PI / 2);
  const pos = geo.attributes.position;
  const h = new Float32Array(pos.count);
  const sigma = 0.045;
  for (let i = 0; i < pos.count; i++) {
    const x = pos.getX(i) / (W / 2);           // -1..1
    const z = pos.getZ(i) / (D / 2);
    let y = 0;
    for (const b of data.bumps) y += b.a * Math.exp(-((x - b.x) ** 2) / (2 * sigma * sigma));
    // slow "terrain" undulation so the far field isn't flat
    y += 0.12 * Math.sin(x * 7.0 + z * 2.0) * Math.cos(z * 3.1);
    // fade toward the edges of the depth axis
    y *= 0.55 + 0.45 * Math.cos(z * Math.PI * 0.5);
    h[i] = y * 3.2;
  }
  geo.setAttribute("h", new THREE.BufferAttribute(h, 1));

  const uniforms = {
    uTime: { value: 0 },
    uMorph: { value: 0 },
    uCyan: { value: new THREE.Color(0x2cf2ff) },
    uNeg: { value: new THREE.Color(0x3b4652) },
    uFog: { value: new THREE.Color(0x050608) },
    fogDensity: { value: 0.034 },
  };
  const vert = /* glsl */`
    attribute float h;
    uniform float uTime; uniform float uMorph;
    varying float vH; varying float vDepth; varying vec2 vXZ;
    void main() {
      vec3 p = position;
      float wave = 0.85 + 0.15 * sin(uTime * 0.6 + p.z * 0.35 + p.x * 0.08);
      p.y = h * wave * mix(0.25, 1.0, uMorph);
      vH = h; vXZ = p.xz;
      vec4 mv = modelViewMatrix * vec4(p, 1.0);
      vDepth = -mv.z;
      gl_Position = projectionMatrix * mv;
      gl_PointSize = clamp(2.2 * (22.0 / vDepth), 1.0, 3.0);
    }`;
  const fragLines = /* glsl */`
    uniform vec3 uCyan; uniform vec3 uNeg; uniform vec3 uFog; uniform float fogDensity;
    varying float vH; varying float vDepth; varying vec2 vXZ;
    void main() {
      float pos = smoothstep(0.0, 2.4, vH);
      float neg = smoothstep(0.0, -2.4, vH);
      vec3 c = mix(vec3(0.10, 0.13, 0.15), uCyan, pos);
      c = mix(c, uNeg * 1.6, neg);
      float a = 0.22 + 0.7 * pos + 0.25 * neg;
      float f = 1.0 - exp(-fogDensity * fogDensity * vDepth * vDepth);
      gl_FragColor = vec4(mix(c, uFog, f), a * (1.0 - f));
    }`;
  const matLines = new THREE.ShaderMaterial({
    uniforms, vertexShader: vert, fragmentShader: fragLines,
    wireframe: true, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
  });
  const mesh = new THREE.Mesh(geo, matLines);
  scene.add(mesh);

  // sparkle points on the ridges
  const matPts = new THREE.ShaderMaterial({
    uniforms, vertexShader: vert, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
    fragmentShader: /* glsl */`
      uniform vec3 uCyan; uniform vec3 uFog; uniform float fogDensity;
      varying float vH; varying float vDepth;
      void main() {
        vec2 q = gl_PointCoord - 0.5; if (dot(q, q) > 0.25) discard;
        float pos = smoothstep(0.6, 2.6, vH);
        float f = 1.0 - exp(-fogDensity * fogDensity * vDepth * vDepth);
        gl_FragColor = vec4(uCyan, pos * 0.9 * (1.0 - f));
      }`,
  });
  scene.add(new THREE.Points(geo, matPts));

  // level lines (appear in the last scroll phase)
  const KC = { flip: 0x6f9bff, call: 0x2bd99f, put: 0xff5d6c, gamma: 0x2cf2ff, lambda: 0xb583ff };
  const lineGroup = new THREE.Group();
  const lineMats = [];
  for (const b of data.lines) {
    const x = b.x * (W / 2);
    const g = new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(x, 0, -D / 2), new THREE.Vector3(x, 0, D / 2)]);
    const m = new THREE.LineBasicMaterial({ color: KC[b.kind] || KC.gamma, transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false });
    lineMats.push(m);
    const ln = new THREE.Line(g, m);
    ln.position.y = 4.2;
    lineGroup.add(ln);
  }
  if (data.flipX !== null) {
    const x = data.flipX * (W / 2);
    const plane = new THREE.Mesh(new THREE.PlaneGeometry(D, 9), new THREE.MeshBasicMaterial({ color: 0x6f9bff, transparent: true, opacity: 0, side: THREE.DoubleSide, blending: THREE.AdditiveBlending, depthWrite: false }));
    plane.rotation.y = Math.PI / 2; plane.position.set(x, 1, 0);
    plane.material.userData.max = 0.08;
    lineMats.push(plane.material);
    lineGroup.add(plane);
  }
  scene.add(lineGroup);

  // spot marker: a vertical beam of light
  const beam = new THREE.Mesh(new THREE.CylinderGeometry(0.03, 0.03, 14, 8), new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.5, blending: THREE.AdditiveBlending }));
  beam.position.set(data.spotX * (W / 2), 4, 0);
  scene.add(beam);

  // camera keyframes along the scroll (position, target)
  const P = [
    [new THREE.Vector3(0, 16, 30), new THREE.Vector3(0, 0, -2)],
    [new THREE.Vector3(-16, 6.5, 14), new THREE.Vector3(-4, 0.5, -2)],
    [new THREE.Vector3(14, 3.2, 9), new THREE.Vector3(2, 0, -4)],
    [new THREE.Vector3(0.5, 19, 15), new THREE.Vector3(0, 0, -3)],
  ];
  const camPath = new THREE.CatmullRomCurve3(P.map((p) => p[0]));
  const tgtPath = new THREE.CatmullRomCurve3(P.map((p) => p[1]));

  let target = 0, prog = 0, pointerX = 0, pointerY = 0, px = 0, py = 0;
  const onScroll = () => {
    const r = hero.getBoundingClientRect();
    const total = hero.offsetHeight - window.innerHeight;
    target = Math.min(1, Math.max(0, -r.top / Math.max(total, 1)));
  };
  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("pointermove", (e) => {
    pointerX = (e.clientX / window.innerWidth - 0.5) * 2;
    pointerY = (e.clientY / window.innerHeight - 0.5) * 2;
  }, { passive: true });
  onScroll();

  const resize = () => {
    const w = canvas.clientWidth, hh = canvas.clientHeight;
    renderer.setSize(w, hh, false);
    camera.aspect = w / hh;
    camera.fov = w < 700 ? 58 : 42;
    camera.updateProjectionMatrix();
  };
  window.addEventListener("resize", resize);
  resize();

  let visible = true;
  new IntersectionObserver(([e]) => { visible = e.isIntersecting; }).observe(canvas);

  const clock = new THREE.Clock();
  const ease = (t) => t * t * (3 - 2 * t);
  const band = (p, a, b, f = 0.05) => Math.min(ease(Math.min(1, Math.max(0, (p - a) / f))), ease(Math.min(1, Math.max(0, (b - p) / f))));

  function frame() {
    requestAnimationFrame(frame);
    if (!visible || document.hidden) return;
    const dt = Math.min(clock.getDelta(), 0.05);
    if (noMotion) { prog = 0.3; } else { prog += (target - prog) * 0.08; uniforms.uTime.value += dt; }
    px += (pointerX - px) * 0.04; py += (pointerY - py) * 0.04;

    uniforms.uMorph.value = ease(Math.min(1, 0.35 + prog * 1.4));
    const t = Math.min(0.999, prog);
    const cp = camPath.getPoint(t), tp = tgtPath.getPoint(t);
    camera.position.set(cp.x + px * 1.2, cp.y - py * 0.6, cp.z);
    camera.lookAt(tp);

    const linesOn = noMotion ? 1 : ease(Math.min(1, Math.max(0, (prog - 0.66) / 0.18)));
    for (const m of lineMats) m.opacity = linesOn * (m.userData?.max ?? 0.85);
    beam.material.opacity = 0.25 + 0.35 * linesOn;

    // DOM: hero copy out, captions in, progress rail
    if (!noMotion) {
      const out = Math.min(1, prog / 0.14);
      copy.style.opacity = String(1 - out);
      copy.style.transform = `translateY(calc(-50% - ${out * 60}px))`;
      copy.style.pointerEvents = out > 0.6 ? "none" : "";
      meta.style.opacity = String(1 - Math.min(1, prog / 0.1));
      for (const c of captions) {
        const v = band(prog, +c.dataset.from, +c.dataset.to);
        c.style.opacity = String(v);
        c.style.transform = `translateY(${(1 - v) * 24}px)`;
      }
      rail.style.transform = `scaleY(${prog})`;
    }
    renderer.render(scene, camera);
  }
  frame();
}
