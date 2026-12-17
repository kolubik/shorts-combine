// 3D-вьюпорт студии: сцена 9:16, ассеты, партиклы, анимация, экспорт слоя.
// Всё, что движется, — чистая функция от времени t: так кадры экспорта
// совпадают с тем, что видно в превью, при любой скорости машины.
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { TransformControls } from "three/addons/controls/TransformControls.js";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";
import { RoundedBoxGeometry } from "three/addons/geometries/RoundedBoxGeometry.js";

export const C = {
  bg: 0x0b0d14, surface: 0x151822, card: 0x1e2230, line: 0x2a3042,
  violet: 0x7c3aed, cyan: 0x06b6d4, coral: 0xef4444, white: 0xf8fafc,
};
// Экран 9:16 в мировых единицах
const SH = 3.2, SW = SH * 9 / 16, SCREEN_Y = SH / 2 + 0.35;
const LAYER_VIEWPORT_ONLY = 2; // сетка, корпус, пыль — в экспорт не попадают

/* ---------------- материалы ---------------- */
export const MATERIALS = {
  glass:    { label: "Стекло",   swatch: "radial-gradient(circle at 30% 30%,#fff,#9fe7f5 35%,#3b4a6b 80%)" },
  chrome:   { label: "Хром",     swatch: "radial-gradient(circle at 30% 30%,#fff,#9aa3b5 40%,#22262f 85%)" },
  gradient: { label: "Градиент", swatch: "linear-gradient(135deg,#7c3aed,#06b6d4)" },
  gold:     { label: "Золото",   swatch: "radial-gradient(circle at 30% 30%,#fff3c4,#e8b04a 40%,#6b4a12 85%)" },
  neon:     { label: "Неон",     swatch: "radial-gradient(circle,#67e8f9,#06b6d4 55%,#0e4c5a)" },
  obsidian: { label: "Обсидиан", swatch: "radial-gradient(circle at 30% 30%,#4b4f63,#0b0b12 60%)" },
};

function makeMaterial(kind) {
  switch (kind) {
    case "glass":
      // Настоящая transmission преломляет только то, что есть в 3D-сцене, а
      // видео в экспорте — отдельный слой под ней. Поэтому стекло собрано из
      // прозрачности + отражений + иридисценции: в превью и в ролике оно
      // выглядит одинаково.
      return new THREE.MeshPhysicalMaterial({
        color: 0xdff8ff, metalness: 0, roughness: 0.04, transparent: true, opacity: 0.38,
        iridescence: 0.9, iridescenceIOR: 1.6, clearcoat: 1, clearcoatRoughness: 0.03,
        specularIntensity: 1, side: THREE.DoubleSide, depthWrite: false });
    case "chrome":
      return new THREE.MeshStandardMaterial({ color: 0xffffff, metalness: 1, roughness: 0.06 });
    case "gradient":
      return new THREE.MeshPhysicalMaterial({ color: C.violet, metalness: 0.35, roughness: 0.18,
        iridescence: 1, iridescenceIOR: 2.0, iridescenceThicknessRange: [150, 700], clearcoat: 1 });
    case "gold":
      return new THREE.MeshStandardMaterial({ color: 0xe8b04a, metalness: 1, roughness: 0.22 });
    case "neon":
      return new THREE.MeshStandardMaterial({ color: C.cyan, emissive: C.cyan, emissiveIntensity: 2.2, roughness: 0.9 });
    case "obsidian":
    default:
      return new THREE.MeshPhysicalMaterial({ color: 0x0c0c14, metalness: 0.25, roughness: 0.12, clearcoat: 1, clearcoatRoughness: 0.05 });
  }
}

/* ---------------- партиклы (GPU, детерминированные) ---------------- */
const PARTICLE_VS = /* glsl */`
  attribute vec4 seed;            // x: угол, y: радиус, z: высота, w: фаза
  uniform float uTime, uSpeed, uSize, uSpread, uAudio, uPixelRatio;
  uniform int uShape;             // 0 — вихрь, 1 — облако пыли
  varying float vAlpha; varying float vMix;
  void main() {
    vec3 p;
    float t = uTime * uSpeed;
    if (uShape == 0) {
      float r = seed.y * uSpread;
      float a = seed.x + t * (1.6 / (0.35 + r)) + seed.z * 2.5;
      float rise = fract(seed.w + t * 0.08);
      p = vec3(cos(a) * r, (rise - 0.5) * 2.2 * uSpread, sin(a) * r);
      p *= 1.0 + uAudio * 0.35;
      vAlpha = smoothstep(0.0, 0.15, rise) * (1.0 - smoothstep(0.8, 1.0, rise));
    } else {
      p = vec3(seed.x, seed.z, seed.y) * uSpread;
      p += vec3(sin(t * 0.3 + seed.w * 6.28), cos(t * 0.21 + seed.w * 9.0), sin(t * 0.17 + seed.w * 3.0)) * 0.35;
      vAlpha = 0.55 + 0.45 * sin(t * 1.3 + seed.w * 40.0);
    }
    vMix = seed.w;
    vec4 mv = modelViewMatrix * vec4(p, 1.0);
    gl_PointSize = uSize * (0.6 + seed.w) * uPixelRatio * (1.0 + uAudio * 0.6) / -mv.z;
    gl_Position = projectionMatrix * mv;
  }`;
const PARTICLE_FS = /* glsl */`
  uniform vec3 uColorA, uColorB; uniform float uGlow;
  varying float vAlpha; varying float vMix;
  void main() {
    float d = length(gl_PointCoord - 0.5);
    float core = smoothstep(0.5, 0.0, d);
    float a = pow(core, 2.2 - uGlow) * vAlpha;
    if (a < 0.01) discard;
    gl_FragColor = vec4(mix(uColorA, uColorB, vMix) * (0.7 + uGlow), a);
  }`;

function makeParticles({ count = 2400, shape = 0, spread = 0.9, size = 26, colorA = C.cyan, colorB = C.violet } = {}) {
  const geo = new THREE.BufferGeometry();
  const seeds = new Float32Array(count * 4);
  let s = 1234567;
  const rnd = () => ((s = (s * 16807) % 2147483647) / 2147483647); // детерминированный ГПСЧ
  for (let i = 0; i < count; i++) {
    if (shape === 0) { seeds.set([rnd() * Math.PI * 2, Math.pow(rnd(), 0.6), rnd(), rnd()], i * 4); }
    else { seeds.set([(rnd() - 0.5) * 2, (rnd() - 0.5) * 2, (rnd() - 0.5) * 2, rnd()], i * 4); }
  }
  geo.setAttribute("seed", new THREE.BufferAttribute(seeds, 4));
  geo.setAttribute("position", new THREE.BufferAttribute(new Float32Array(count * 3), 3));
  geo.boundingSphere = new THREE.Sphere(new THREE.Vector3(), spread * 3);
  const mat = new THREE.ShaderMaterial({
    vertexShader: PARTICLE_VS, fragmentShader: PARTICLE_FS,
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
    uniforms: {
      uTime: { value: 0 }, uSpeed: { value: 1 }, uSize: { value: size }, uSpread: { value: spread },
      uAudio: { value: 0 }, uGlow: { value: 0.8 }, uShape: { value: shape },
      uPixelRatio: { value: 1 },
      uColorA: { value: new THREE.Color(colorA) }, uColorB: { value: new THREE.Color(colorB) },
    },
  });
  return new THREE.Points(geo, mat);
}

/* ---------------- ассеты ---------------- */
export const ASSETS = {
  torus:   { label: "Glass Torus",     hint: "Стеклянный тор с иридисценцией", material: "glass" },
  crystal: { label: "Wireframe Crystal", hint: "Неоновый каркасный многогранник", material: "neon" },
  sphere:  { label: "Chrome Sphere",   hint: "Зеркальная сфера с отражениями", material: "chrome" },
  swirl:   { label: "Particle Swirl",  hint: "Спиральный вихрь частиц", material: null },
  portal:  { label: "Portal Ring",     hint: "Энергетическое кольцо-портал", material: "neon" },
  chevron: { label: "Kinetic Chevron", hint: "Кинетическая стрелка-акцент", material: "gradient" },
};

const PORTAL_FS = /* glsl */`
  uniform float uTime, uAudio; varying vec2 vUv;
  void main() {
    vec2 p = vUv - 0.5; float r = length(p) * 2.0; float a = atan(p.y, p.x);
    float swirl = sin(a * 6.0 + r * 14.0 - uTime * 3.0) * 0.5 + 0.5;
    float ring = smoothstep(1.0, 0.55, r) * smoothstep(0.0, 0.5, r);
    vec3 col = mix(vec3(0.486, 0.227, 0.929), vec3(0.024, 0.714, 0.831), swirl);
    float alpha = ring * (0.35 + 0.5 * swirl) * (0.8 + uAudio);
    gl_FragColor = vec4(col * 1.4, alpha);
  }`;

function chevronShape() {
  const s = new THREE.Shape();
  s.moveTo(-0.55, 0.6); s.lineTo(-0.15, 0.6); s.lineTo(0.45, 0); s.lineTo(-0.15, -0.6);
  s.lineTo(-0.55, -0.6); s.lineTo(0.05, 0); s.closePath();
  return s;
}

/** Собрать объект ассета. root.userData.main — меши, к которым применяется материал. */
export function buildAsset(type, materialKind) {
  const root = new THREE.Group();
  const main = [];
  const mk = materialKind ?? ASSETS[type].material;
  if (type === "torus") {
    const m = new THREE.Mesh(new THREE.TorusGeometry(0.42, 0.16, 48, 128), makeMaterial(mk));
    main.push(m); root.add(m);
  } else if (type === "crystal") {
    const geo = new THREE.IcosahedronGeometry(0.5, 0);
    const inner = new THREE.Mesh(geo, makeMaterial(mk)); inner.scale.setScalar(0.62);
    const edges = new THREE.LineSegments(new THREE.EdgesGeometry(geo),
      new THREE.LineBasicMaterial({ color: C.cyan, transparent: true, opacity: 0.95 }));
    const halo = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.IcosahedronGeometry(0.62, 0)),
      new THREE.LineBasicMaterial({ color: C.violet, transparent: true, opacity: 0.45 }));
    main.push(inner); root.add(inner, edges, halo);
  } else if (type === "sphere") {
    const m = new THREE.Mesh(new THREE.SphereGeometry(0.42, 64, 32), makeMaterial(mk));
    main.push(m); root.add(m);
  } else if (type === "swirl") {
    const p = makeParticles({ count: 2600, shape: 0, spread: 0.55, size: 30 });
    root.userData.particles = p; root.add(p);
  } else if (type === "portal") {
    const ring = new THREE.Mesh(new THREE.TorusGeometry(0.55, 0.035, 24, 160), makeMaterial(mk));
    const disc = new THREE.Mesh(new THREE.CircleGeometry(0.55, 96), new THREE.ShaderMaterial({
      vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.); }",
      fragmentShader: PORTAL_FS, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
      side: THREE.DoubleSide, uniforms: { uTime: { value: 0 }, uAudio: { value: 0 } } }));
    root.userData.portal = disc;
    main.push(ring); root.add(disc, ring);
  } else if (type === "chevron") {
    const geo = new THREE.ExtrudeGeometry(chevronShape(), { depth: 0.18, bevelEnabled: true,
      bevelThickness: 0.04, bevelSize: 0.03, bevelSegments: 4, curveSegments: 4 });
    geo.center();
    const m = new THREE.Mesh(geo, makeMaterial(mk)); m.scale.setScalar(0.7);
    main.push(m); root.add(m);
  }
  root.userData.main = main;
  root.userData.type = type;
  return root;
}

function setMaterial(obj, kind) {
  for (const m of obj.userData.main) { m.material.dispose(); m.material = makeMaterial(kind); }
}

/* ---------------- кривые и анимация ---------------- */
export function bezierEase(x1, y1, x2, y2) {
  const cx = 3 * x1, bx = 3 * (x2 - x1) - cx, ax = 1 - cx - bx;
  const cy = 3 * y1, by = 3 * (y2 - y1) - cy, ay = 1 - cy - by;
  const sx = t => ((ax * t + bx) * t + cx) * t, sy = t => ((ay * t + by) * t + cy) * t;
  const dx = t => (3 * ax * t + 2 * bx) * t + cx;
  return x => {
    if (x <= 0) return 0; if (x >= 1) return 1;
    let t = x;
    for (let i = 0; i < 8; i++) { const e = sx(t) - x; const d = dx(t); if (Math.abs(e) < 1e-5 || Math.abs(d) < 1e-6) break; t -= e / d; }
    t = Math.min(1, Math.max(0, t));
    return sy(t);
  };
}

/** Значение анимации в момент t (0..1 — фаза движения). Для дорожки MOTION. */
export function motionValue(spec, t) {
  const a = spec.anim;
  const ease = bezierEase(...a.curve);
  const u = (((t - spec.inT) * a.speed * 0.5) % 1 + 1) % 1;
  const ping = u < 0.5 ? u * 2 : 2 - u * 2;
  switch (a.preset) {
    case "orbit": return ease(u);
    case "bounce": return Math.abs(Math.sin(Math.PI * ease(u)));
    default: return ease(ping);
  }
}

export function defaultSpec(type, duration) {
  return {
    id: Math.random().toString(36).slice(2, 9), type,
    material: ASSETS[type].material,
    pos: [(Math.random() - 0.5) * 0.9, SCREEN_Y + (Math.random() - 0.2) * 1.2, 0.75],
    rot: [0.4, 0.3, 0], scale: 1,
    anim: { preset: type === "chevron" ? "bounce" : type === "portal" ? "pulse" : "float",
            speed: 1, amp: 1, curve: [0.42, 0, 0.58, 1] },
    particles: { density: 1, speed: 1, glow: 0.8 },
    inT: 0, outT: duration || 30,
  };
}

/* ---------------- окружение ---------------- */
function makeEnvironment(renderer) {
  const pmrem = new THREE.PMREMGenerator(renderer);
  const env = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
  pmrem.dispose();
  return env;
}

/* ---------------- студия ---------------- */
export class Studio {
  constructor(canvas, { onSelect, onChange } = {}) {
    this.canvas = canvas;
    this.onSelect = onSelect || (() => {});
    this.onChange = onChange || (() => {});
    this.specs = [];       // описание сцены (сериализуется)
    this.objects = new Map();
    this.selected = null;
    this.time = 0; this.duration = 30;
    this.audio = null;     // {step, rms[]} — для 3D Sync
    this.sync = true;
    this.view = "orbit";   // orbit | camera
    this.busy = 0;         // 0..1 — ускорение пыли во время анализа

    const r = this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: "high-performance" });
    r.setPixelRatio(Math.min(devicePixelRatio, 2));
    r.toneMapping = THREE.ACESFilmicToneMapping;
    r.toneMappingExposure = 1.05;
    r.setClearColor(0x000000, 0);
    r.autoClear = false;

    const scene = this.scene = new THREE.Scene();
    scene.environment = this.env = makeEnvironment(r);
    scene.environmentIntensity = 0.9;

    // Камера вьюпорта и «выходная» камера: она смотрит в экран 9:16 ровно
    // так, как будет выглядеть ролик.
    this.cam = new THREE.PerspectiveCamera(38, 1, 0.05, 200);
    this.cam.position.set(3.4, 3.1, 7.4);
    this.cam.layers.enable(LAYER_VIEWPORT_ONLY);
    const fov = 30;
    this.outCam = new THREE.PerspectiveCamera(fov, 9 / 16, 0.05, 200);
    this.outCam.position.set(0, SCREEN_Y, (SH / 2) / Math.tan(THREE.MathUtils.degToRad(fov / 2)));
    this.outCam.lookAt(0, SCREEN_Y, 0);

    this.orbit = new OrbitControls(this.cam, canvas);
    this.orbit.target.set(0, SCREEN_Y, 0);
    this.orbit.enableDamping = true; this.orbit.dampingFactor = 0.08;
    this.orbit.minDistance = 2.5; this.orbit.maxDistance = 22;
    this.orbit.maxPolarAngle = Math.PI * 0.49;

    this.gizmo = new TransformControls(this.cam, canvas);
    this.gizmo.setSize(0.8);
    this.gizmo.addEventListener("dragging-changed", e => { this.orbit.enabled = !e.value; if (!e.value) this.#syncSelectedSpec(); });
    this.gizmo.addEventListener("objectChange", () => this.#syncSelectedSpec(true));
    const helper = this.gizmo.getHelper();
    helper.traverse(o => o.layers.set(LAYER_VIEWPORT_ONLY));
    scene.add(helper);

    this.#buildStage();
    this.#bindPointer();

    this.timer = new THREE.Timer();
    this.timer.connect(document);
    this.resize();
    new ResizeObserver(() => this.resize()).observe(canvas.parentElement);
    r.setAnimationLoop(() => this.#frame());
  }

  #vp(o) { o.layers.set(LAYER_VIEWPORT_ONLY); o.traverse(c => c.layers.set(LAYER_VIEWPORT_ONLY)); return o; }

  #buildStage() {
    const s = this.scene;
    // свет: ключ + цветные контровые — дают блики на хроме и стекле
    const key = new THREE.DirectionalLight(0xffffff, 1.6); key.position.set(3, 6, 5);
    const rimV = new THREE.PointLight(C.violet, 30, 12); rimV.position.set(-3, 3.5, 1.5);
    const rimC = new THREE.PointLight(C.cyan, 26, 12); rimC.position.set(3, 1.2, 2.5);
    s.add(key, rimV, rimC);

    // пол: сетка, растворяющаяся к краям
    const grid = new THREE.GridHelper(24, 48, C.line, 0x161a26);
    grid.material.transparent = true; grid.material.opacity = 0.55; grid.material.depthWrite = false;
    s.add(this.#vp(grid));
    const glow = new THREE.Mesh(new THREE.CircleGeometry(3.2, 64), new THREE.ShaderMaterial({
      transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
      vertexShader: "varying vec2 vUv; void main(){ vUv=uv; gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.); }",
      fragmentShader: "varying vec2 vUv; void main(){ float d=length(vUv-.5)*2.; gl_FragColor=vec4(0.486,0.227,0.929, pow(1.-clamp(d,0.,1.),2.5)*0.35); }" }));
    glow.rotation.x = -Math.PI / 2; glow.position.y = 0.002;
    s.add(this.#vp(glow));

    // корпус «телефона» и экран с видео
    const body = new THREE.Mesh(new RoundedBoxGeometry(SW + 0.14, SH + 0.14, 0.09, 5, 0.09),
      new THREE.MeshPhysicalMaterial({ color: 0x10131c, metalness: 0.6, roughness: 0.25, clearcoat: 1 }));
    body.position.set(0, SCREEN_Y, -0.05);
    s.add(this.#vp(body));
    const edge = new THREE.LineSegments(new THREE.EdgesGeometry(new RoundedBoxGeometry(SW + 0.15, SH + 0.15, 0.1, 2, 0.09)),
      new THREE.LineBasicMaterial({ color: C.violet, transparent: true, opacity: 0.35 }));
    edge.position.copy(body.position);
    s.add(this.#vp(edge));

    this.video = document.createElement("video");
    this.video.crossOrigin = "anonymous"; this.video.playsInline = true; this.video.preload = "auto";
    const vt = new THREE.VideoTexture(this.video); vt.colorSpace = THREE.SRGBColorSpace;
    this.screenMat = new THREE.MeshBasicMaterial({ color: 0x0f1220, toneMapped: false });
    this.videoTex = vt;
    this.screen = new THREE.Mesh(new THREE.PlaneGeometry(SW, SH), this.screenMat);
    this.screen.position.set(0, SCREEN_Y, 0.001);
    s.add(this.#vp(this.screen));

    // пыль в пространстве студии
    this.dust = makeParticles({ count: 1800, shape: 1, spread: 6, size: 14, colorA: C.cyan, colorB: C.violet });
    this.dust.position.y = 3; this.dust.material.uniforms.uGlow.value = 0.5;
    s.add(this.#vp(this.dust));

    this.objRoot = new THREE.Group();
    s.add(this.objRoot);
  }

  /* ---------- видео ---------- */
  setVideo(url, duration) {
    this.duration = duration || 30;
    if (!url) { this.video.removeAttribute("src"); this.screenMat.map = null; this.screenMat.color.set(0x0f1220); this.screenMat.needsUpdate = true; return; }
    this.video.src = url;
    this.video.load();
    this.screenMat.map = this.videoTex; this.screenMat.color.set(0xffffff); this.screenMat.needsUpdate = true;
  }
  setAudio(a) { this.audio = a; }
  audioAt(t) {
    if (!this.audio || !this.audio.rms.length) return 0;
    const i = Math.min(this.audio.rms.length - 1, Math.max(0, Math.floor(t / this.audio.step)));
    return this.audio.rms[i];
  }

  /* ---------- объекты ---------- */
  loadScene(specs) {
    for (const o of this.objects.values()) this.#disposeObj(o);
    this.objects.clear(); this.specs = [];
    this.select(null);
    for (const sp of specs || []) this.#addFromSpec(sp);
    this.onChange();
  }
  toJSON() { return { version: 1, sync: this.sync, objects: this.specs }; }

  add(type, at) {
    const sp = defaultSpec(type, this.duration);
    if (at) sp.pos = [at.x, at.y, Math.max(0.4, at.z)];
    const o = this.#addFromSpec(sp);
    this.select(sp.id);
    // появление: короткий «поп» с перелётом
    o.userData.popT = performance.now();
    this.onChange();
    return sp;
  }
  #addFromSpec(sp) {
    const o = buildAsset(sp.type, sp.material);
    o.userData.spec = sp;
    this.objRoot.add(o);
    this.objects.set(sp.id, o);
    this.specs.push(sp);
    return o;
  }
  remove(id) {
    const o = this.objects.get(id); if (!o) return;
    if (this.selected === id) this.select(null);
    this.#disposeObj(o); this.objects.delete(id);
    this.specs = this.specs.filter(s => s.id !== id);
    this.onChange();
  }
  duplicate(id) {
    const sp = this.specs.find(s => s.id === id); if (!sp) return;
    const copy = structuredClone(sp); copy.id = Math.random().toString(36).slice(2, 9);
    copy.pos = [sp.pos[0] + 0.35, sp.pos[1] - 0.2, sp.pos[2]];
    this.#addFromSpec(copy); this.select(copy.id); this.onChange();
  }
  #disposeObj(o) {
    this.objRoot.remove(o);
    o.traverse(c => { c.geometry?.dispose(); if (c.material) c.material.dispose(); });
  }
  spec(id = this.selected) { return this.specs.find(s => s.id === id) || null; }
  update(id, patch) {
    const sp = this.spec(id); if (!sp) return;
    if (patch.material && patch.material !== sp.material) setMaterial(this.objects.get(id), patch.material);
    Object.assign(sp, patch);
    this.onChange();
  }

  select(id) {
    this.selected = id;
    const o = id ? this.objects.get(id) : null;
    if (o) this.gizmo.attach(o); else this.gizmo.detach();
    this.onSelect(this.spec());
  }
  setTool(mode) {
    if (mode === "translate" || mode === "rotate") this.gizmo.setMode(mode);
  }
  setView(v) { this.view = v; this.gizmo.enabled = v === "orbit"; this.gizmo.getHelper().visible = v === "orbit"; this.resize(); }

  #syncSelectedSpec(live) {
    const o = this.selected && this.objects.get(this.selected); if (!o) return;
    const sp = o.userData.spec;
    // гизмо двигает «базовую» позицию; анимация добавляется сверху
    sp.pos = [o.position.x - (o.userData.dpos?.x || 0), o.position.y - (o.userData.dpos?.y || 0), o.position.z - (o.userData.dpos?.z || 0)];
    sp.rot = [o.rotation.x, o.rotation.y - (o.userData.drot || 0), o.rotation.z];
    if (!live) this.onChange();
    this.onSelect(sp);
  }

  /* ---------- вычисление сцены в момент t ---------- */
  evaluate(t) {
    const level = this.sync ? this.audioAt(t) : 0;
    for (const [, o] of this.objects) {
      const sp = o.userData.spec; const a = sp.anim;
      const local = t - sp.inT, span = sp.outT - sp.inT;
      const visible = local >= 0 && local <= span;
      o.visible = visible;
      if (!visible) continue;
      // появление/исчезновение: упругий вход 0.35 с, мягкий выход 0.25 с
      // Объект с первого кадра не «выпрыгивает» из нуля — иначе кадр 0:00
      // пустой и в редакторе, и в ролике. Вход анимируется только у поздних.
      const inK = sp.inT <= 0.01 ? 1 : Math.min(1, local / 0.35);
      const outK = sp.outT >= this.duration - 0.01 ? 1 : Math.min(1, (span - local) / 0.25);
      const backOut = k => 1 + 2.2 * Math.pow(k - 1, 3) + 1.2 * Math.pow(k - 1, 2);
      const appear = Math.max(0, backOut(inK)) * (outK < 1 ? outK * outK * (3 - 2 * outK) : 1);

      const v = motionValue(sp, t), amp = a.amp;
      const d = new THREE.Vector3(); let drot = 0, sMul = 1;
      if (a.preset === "float") { d.y = (v - 0.5) * 0.36 * amp; drot = local * 0.35 * a.speed; }
      else if (a.preset === "pulse") { sMul = 1 + (this.sync && this.audio ? level * 0.55 : v * 0.22) * amp; drot = local * 0.2 * a.speed; }
      else if (a.preset === "orbit") { const ang = v * Math.PI * 2; d.set(Math.cos(ang) * 0.55 * amp, Math.sin(ang * 2) * 0.12 * amp, Math.sin(ang) * 0.3 * amp); drot = ang; }
      else if (a.preset === "bounce") { d.y = v * 0.55 * amp; sMul = 1 + (1 - v) * 0.06 * amp; }
      if (sp.type === "chevron" && a.preset === "bounce") { d.x = v * 0.25 * amp; d.y *= 0.3; }

      o.userData.dpos = d; o.userData.drot = drot;
      if (!(this.gizmo.dragging && this.selected === sp.id)) {
        o.position.set(sp.pos[0] + d.x, sp.pos[1] + d.y, sp.pos[2] + d.z);
        o.rotation.set(sp.rot[0], sp.rot[1] + drot, sp.rot[2]);
      }
      let pop = 1;
      if (o.userData.popT) { const k = (performance.now() - o.userData.popT) / 450; pop = k >= 1 ? 1 : Math.max(0.01, backOut(k)); if (k >= 1) o.userData.popT = 0; }
      o.scale.setScalar(sp.scale * sMul * appear * pop);

      const pp = o.userData.particles;
      if (pp) {
        const u = pp.material.uniforms;
        u.uTime.value = t; u.uSpeed.value = sp.particles.speed * (1 + level * 0.8);
        u.uGlow.value = sp.particles.glow; u.uAudio.value = level;
        u.uSize.value = 30 * (0.5 + sp.particles.glow * 0.6);
        const n = Math.round(pp.geometry.attributes.seed.count * Math.min(1, sp.particles.density));
        pp.geometry.setDrawRange(0, n);
      }
      if (o.userData.portal) { const u = o.userData.portal.material.uniforms; u.uTime.value = t * a.speed; u.uAudio.value = level; }
      for (const m of o.userData.main) {
        if (m.material.emissive && m.material.emissiveIntensity > 0.5) m.material.emissiveIntensity = 1.6 + level * 2.4;
      }
    }
  }

  /* ---------- кадр ---------- */
  #frame() {
    // Во время экспорта вьюпорт не рисуем: его цикл перезаписывал бы
    // uniform-ы (размер точек) между evaluate и render экспортного кадра.
    if (this.exporting) return;
    this.timer.update();
    const now = this.timer.getElapsed();
    if (!this.video.paused) this.time = this.video.currentTime;
    this.evaluate(this.time);
    const du = this.dust.material.uniforms;
    du.uTime.value = now * (1 + this.busy * 6);
    du.uAudio.value = this.busy * 0.6;
    du.uPixelRatio.value = this.renderer.getPixelRatio();
    for (const [, o] of this.objects) if (o.userData.particles) o.userData.particles.material.uniforms.uPixelRatio.value = this.renderer.getPixelRatio();
    this.orbit.update();

    const r = this.renderer, w = this.w, h = this.h;
    r.setScissorTest(false); r.clear();
    if (this.view === "camera") {
      // ровно кадр ролика: 9:16 по центру вьюпорта
      // рамка между верхним HUD (48px) и тулбаром (72px): иначе тулбар
      // закрывает низ кадра — ровно ту зону, где стоят субтитры
      const top = 48, bottom = 72;
      const vh = Math.max(120, h - top - bottom), vw = vh * 9 / 16, x = (w - vw) / 2, y = bottom;
      this.outFrame = { x, y: top, w: vw, h: vh };
      r.setViewport(x, y, vw, vh); r.setScissor(x, y, vw, vh); r.setScissorTest(true);
      r.setClearColor(0x000000, 1); r.clear(); r.setClearColor(0x000000, 0);
      this.screen.layers.enable(0);
      r.render(this.scene, this.outCam);
      this.screen.layers.set(LAYER_VIEWPORT_ONLY);
      r.setScissorTest(false);
    } else {
      r.setViewport(0, 0, w, h);
      r.render(this.scene, this.cam);
    }
  }

  resize() {
    const p = this.canvas.parentElement; if (!p) return;
    this.w = p.clientWidth; this.h = p.clientHeight;
    this.renderer.setSize(this.w, this.h, false);
    this.cam.aspect = this.w / Math.max(1, this.h); this.cam.updateProjectionMatrix();
  }

  /* ---------- выбор кликом и drag-and-drop ---------- */
  #bindPointer() {
    const ray = new THREE.Raycaster(); ray.layers.enable(0);
    const ndc = new THREE.Vector2();
    let down = null;
    this.canvas.addEventListener("pointerdown", e => { down = [e.clientX, e.clientY]; });
    this.canvas.addEventListener("pointerup", e => {
      if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 4 || this.gizmo.dragging) return;
      if (this.view !== "orbit") return;
      const rect = this.canvas.getBoundingClientRect();
      ndc.set(((e.clientX - rect.left) / rect.width) * 2 - 1, -((e.clientY - rect.top) / rect.height) * 2 + 1);
      ray.setFromCamera(ndc, this.cam);
      ray.params.Points.threshold = 0.08;
      const hit = ray.intersectObjects(this.objRoot.children, true).find(h => h.object.visible);
      let id = null;
      if (hit) { let o = hit.object; while (o && !o.userData.spec) o = o.parent; id = o?.userData.spec.id ?? null; }
      this.select(id);
    });
  }
  /** Точка перед экраном под курсором — куда положить брошенный ассет. */
  dropPoint(clientX, clientY) {
    const rect = this.canvas.getBoundingClientRect();
    const ndc = new THREE.Vector2(((clientX - rect.left) / rect.width) * 2 - 1, -((clientY - rect.top) / rect.height) * 2 + 1);
    const ray = new THREE.Raycaster();
    ray.setFromCamera(ndc, this.view === "camera" ? this.outCam : this.cam);
    const plane = new THREE.Plane(new THREE.Vector3(0, 0, 1), -0.75);
    const p = new THREE.Vector3();
    return ray.ray.intersectPlane(plane, p) ? p : null;
  }

  /* ---------- экспорт 3D-слоя ---------- */
  /**
   * Рендерит 3D-слой кадр за кадром в PNG с прозрачным фоном.
   * Отдельный рендерер: дисплейный холст не дёргается, а окружение (PMREM)
   * пересоздаётся — текстуры одного WebGL-контекста в другом недействительны.
   */
  async exportLayer({ fps, frames, width, height }, onFrame, isCancelled) {
    if (!this.specs.length) return 0;
    const canvas = document.createElement("canvas");
    canvas.width = width; canvas.height = height;
    const r = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, preserveDrawingBuffer: true });
    r.setPixelRatio(1); r.setSize(width, height, false);
    r.toneMapping = this.renderer.toneMapping; r.toneMappingExposure = this.renderer.toneMappingExposure;
    r.setClearColor(0x000000, 0);
    const env = makeEnvironment(r);
    const prevEnv = this.scene.environment;
    const pr = new Map();
    for (const [, o] of this.objects) if (o.userData.particles) { const u = o.userData.particles.material.uniforms.uPixelRatio; pr.set(u, u.value); u.value = height / this.h; }
    const prevSel = this.gizmo.getHelper().visible;
    this.gizmo.getHelper().visible = false;
    this.exporting = true;
    try {
      for (let i = 0; i < frames; i++) {
        if (isCancelled?.()) throw new Error("отменено");
        this.scene.environment = env;
        this.evaluate(i / fps);
        r.render(this.scene, this.outCam);   // outCam видит только слой 0: без экрана, сетки и пыли
        this.scene.environment = prevEnv;
        const blob = await new Promise(res => canvas.toBlob(res, "image/png"));
        await onFrame(i, blob);
      }
    } finally {
      this.exporting = false;
      this.scene.environment = prevEnv;
      for (const [u, v] of pr) u.value = v;
      this.gizmo.getHelper().visible = prevSel;
      env.dispose(); r.dispose(); r.forceContextLoss();
    }
    return frames;
  }
}

/* ---------------- превью ассетов для библиотеки ---------------- */
export function renderAssetThumbs(size = 168) {
  const canvas = document.createElement("canvas");
  const r = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, preserveDrawingBuffer: true });
  r.setPixelRatio(1); r.setSize(size, size, false);
  r.toneMapping = THREE.ACESFilmicToneMapping; r.setClearColor(0x000000, 0);
  const scene = new THREE.Scene();
  scene.environment = makeEnvironment(r);
  const key = new THREE.DirectionalLight(0xffffff, 1.5); key.position.set(2, 3, 4);
  const rimV = new THREE.PointLight(C.violet, 14, 8); rimV.position.set(-2, 1, 1.5);
  const rimC = new THREE.PointLight(C.cyan, 12, 8); rimC.position.set(2, -1, 2);
  scene.add(key, rimV, rimC);
  const cam = new THREE.PerspectiveCamera(32, 1, 0.1, 50); cam.position.set(0, 0.35, 3.1); cam.lookAt(0, 0, 0);
  const out = {};
  for (const type of Object.keys(ASSETS)) {
    const o = buildAsset(type);
    o.rotation.set(0.5, 0.6, 0.1);
    if (type === "chevron") o.rotation.set(0.25, -0.5, 0);
    if (o.userData.particles) { const u = o.userData.particles.material.uniforms; u.uTime.value = 2.4; u.uSize.value = 46; }
    if (o.userData.portal) o.userData.portal.material.uniforms.uTime.value = 1.3;
    scene.add(o);
    r.clear(); r.render(scene, cam);
    out[type] = canvas.toDataURL("image/png");
    scene.remove(o);
    o.traverse(c => { c.geometry?.dispose(); c.material?.dispose?.(); });
  }
  scene.environment.dispose(); r.dispose(); r.forceContextLoss();
  return out;
}
