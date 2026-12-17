// Контроллер студии: проекты, режимы, навыки, ассеты, инспектор, таймлайн, экспорт.
import { Studio, ASSETS, MATERIALS, renderAssetThumbs, bezierEase, motionValue, defaultSpec } from "/ui/scene.js";

const $ = (s, r = document) => r.querySelector(s);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const svg = (path, vb = "0 0 16 16") => { const s = document.createElementNS("http://www.w3.org/2000/svg", "svg"); s.setAttribute("viewBox", vb); s.innerHTML = path; return s; };
const fmt = s => { s = Math.max(0, s || 0); const m = Math.floor(s / 60); return `${String(m).padStart(2, "0")}:${(s % 60).toFixed(2).padStart(5, "0")}`; };
const api = async (path, opt = {}) => {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opt });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || `HTTP ${r.status}`);
  return data;
};
const toast = (msg, err) => { const t = $("#toast"); t.textContent = msg; t.className = "toast show" + (err ? " err" : ""); clearTimeout(toast.t); toast.t = setTimeout(() => t.className = "toast", 3200); };

const S = {
  mode: "shorts", jobs: [], jobId: null, job: null, clipId: null,
  audio: null, strip: null, thumbs: {}, poll: null, exporting: false,
  skills: Object.assign({ autocut: false, hook: true, sync: true, captions: true }, JSON.parse(localStorage.getItem("skills") || "{}")),
};
const clip = () => S.job?.clips.find(c => c.id === S.clipId) || null;

/* ====================== 3D ====================== */
let saveT = null;
const studio = new Studio($("#gl"), {
  onSelect: () => { renderInspector(); drawTimeline(); },
  onChange: () => {
    drawTimeline();
    if (S.mode !== "shorts" && S.mode !== "presets") refreshObjList();
    clearTimeout(saveT);
    if (S.jobId && S.clipId) saveT = setTimeout(() => api(`/api/jobs/${S.jobId}/clips/${S.clipId}/scene`, { method: "PUT", body: JSON.stringify(studio.toJSON()) }).catch(() => {}), 400);
  },
});
studio.sync = S.skills.sync;

/* ====================== шапка ====================== */
function moveInk() {
  const b = $(`#modes button[data-mode="${S.mode}"]`), ink = $("#modesInk");
  ink.style.left = b.offsetLeft + "px"; ink.style.width = b.offsetWidth + "px";
}
$("#modes").addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b) return;
  S.mode = b.dataset.mode;
  document.querySelectorAll("#modes button").forEach(x => x.classList.toggle("on", x === b));
  moveInk(); renderInspector();
});
addEventListener("resize", moveInk);

$("#projBtn").onclick = e => { e.stopPropagation(); $("#proj").classList.toggle("open"); renderProjMenu(); };
document.addEventListener("click", () => $("#proj").classList.remove("open"));
function renderProjMenu() {
  const m = $("#projMenu"); m.replaceChildren();
  const n = el("button", "new"); n.append(svg('<path d="M8 3v10M3 8h10" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>'), el("span", null, "Новый проект"));
  n.firstChild.style.width = n.firstChild.style.height = "14px";
  n.onclick = () => showImport(); m.append(n);
  if (!S.jobs.length) m.append(el("div", "tip", "Проектов пока нет")), m.lastChild.style.padding = "8px 10px";
  for (const j of [...S.jobs].reverse()) {
    const b = el("button"); const st = el("span", "dot " + (j.status === "running" ? "v" : j.status === "error" ? "r" : "c"));
    b.append(st, el("span", null, j.source.split(/[\\/]/).pop()), el("small", null, `${j.clips} клип.`));
    b.title = j.source; b.onclick = () => openJob(j.id); m.append(b);
  }
}
async function loadJobs() { S.jobs = await api("/api/jobs").catch(() => []); }

$("#btnClaude").onclick = () => showImport();

/* ====================== навыки ====================== */
const SKILLS = [
  { k: "autocut", t: "Auto-Cut", d: "Вырезка тихих пауз в речи", ic: '<path d="M4 4l8 8M12 4l-8 8"/><circle cx="4" cy="12" r="1.6"/><circle cx="4" cy="4" r="1.6"/>' },
  { k: "hook", t: "Viral Hook", d: "Моменты по пикам звука и речи", ic: '<path d="M8.5 1.5 3 9h4.5l-1 5.5L13 7H8.5z"/>' },
  { k: "sync", t: "3D Sync", d: "3D и частицы в такт аудио", ic: '<path d="M1.5 8h2l1.5-4 2.5 8 2-6 1.5 3h3.5"/>' },
  { k: "captions", t: "Smart Captions", d: "Караоке-субтитры в кадре", ic: '<rect x="1.5" y="3.5" width="13" height="9" rx="2"/><path d="M4.5 9.5h3M9.5 9.5h2M4.5 7h7"/>' },
];
function renderSkills() {
  const box = $("#skills"); box.replaceChildren();
  for (const s of SKILLS) {
    const row = el("div", "skill" + (s.disabled ? " off-feature" : ""));
    const ic = el("span", "ic"); ic.append(svg(s.ic));
    const txt = el("div"); txt.append(el("b", null, s.t), el("small", null, s.d));
    const tg = el("button", "tog" + (S.skills[s.k] && !s.disabled ? " on" : ""));
    tg.setAttribute("role", "switch"); tg.setAttribute("aria-checked", String(!!S.skills[s.k])); tg.setAttribute("aria-label", s.t);
    // Auto-Cut пересобирает клипы — во время обработки переключать нельзя
    const busy = s.k === "autocut" && S.job?.status === "running";
    tg.disabled = !!s.disabled || busy;
    if (busy) tg.title = "Дождитесь окончания обработки";
    tg.onclick = () => {
      S.skills[s.k] = !S.skills[s.k]; localStorage.setItem("skills", JSON.stringify(S.skills));
      tg.classList.toggle("on", S.skills[s.k]); tg.setAttribute("aria-checked", String(S.skills[s.k]));
      if (s.k === "sync") { studio.sync = S.skills.sync; drawTimeline(); }
      if (s.k === "autocut" && S.jobId) { applyAutocut({ autocut: S.skills.autocut }); return; }
      toast(`${s.t}: ${S.skills[s.k] ? "включено" : "выключено"}`);
    };
    row.append(ic, txt, tg); box.append(row);
  }
}

// Auto-Cut меняет сами клипы — превью пересобираются, 3D-тайминги подрезаются
async function applyAutocut(patch) {
  // при любом отказе тумблер возвращается в реальное состояние проекта
  const revert = () => { S.skills.autocut = !!S.job?.config.autocut; renderSkills(); };
  if (S.job?.status === "running") { toast("Дождитесь окончания обработки", true); revert(); return; }
  try {
    await api(`/api/jobs/${S.jobId}/config`, { method: "PATCH", body: JSON.stringify(patch) });
    await api(`/api/jobs/${S.jobId}/rerender`, { method: "POST" });
    toast(patch.autocut === false ? "Auto-Cut выключен — пересобираю превью" : "Вырезаю паузы и пересобираю превью…");
    S.job.status = "running"; renderSkills();   // блокируем тумблер сразу, не ждём опроса
    refreshJob(true);
  } catch (e) { toast(e.message, true); revert(); }
}

/* ====================== ассеты ====================== */
function renderAssets() {
  const box = $("#assets"); box.replaceChildren();
  for (const [type, a] of Object.entries(ASSETS)) {
    const card = el("button", "asset"); card.draggable = true; card.title = a.hint;
    if (S.thumbs[type]) { const img = el("img"); img.src = S.thumbs[type]; img.alt = ""; card.append(img); }
    else card.append(el("i", "skel"));
    card.append(el("span", null, a.label));
    card.ondragstart = e => { e.dataTransfer.setData("text/x-asset", type); e.dataTransfer.effectAllowed = "copy"; };
    card.onclick = () => addAsset(type);
    card.onpointermove = e => { const r = card.getBoundingClientRect(); card.style.setProperty("--ry", ((e.clientX - r.left) / r.width - 0.5) * 16 + "deg"); card.style.setProperty("--rx", -((e.clientY - r.top) / r.height - 0.5) * 16 + "deg"); };
    card.onpointerleave = () => { card.style.removeProperty("--rx"); card.style.removeProperty("--ry"); };
    box.append(card);
  }
}
function addAsset(type, at) {
  if (!S.clipId) { toast("Сначала откройте проект и выберите клип", true); return; }
  studio.add(type, at);
  if (S.mode === "shorts") { S.mode = "scene"; document.querySelectorAll("#modes button").forEach(x => x.classList.toggle("on", x.dataset.mode === "scene")); moveInk(); }
  renderInspector();
}
const vp = $("#vp");
vp.addEventListener("dragover", e => { if (e.dataTransfer.types.includes("text/x-asset")) { e.preventDefault(); vp.classList.add("drop"); } });
vp.addEventListener("dragleave", e => { if (e.target === vp || !vp.contains(e.relatedTarget)) vp.classList.remove("drop"); });
vp.addEventListener("drop", e => {
  vp.classList.remove("drop");
  const type = e.dataTransfer.getData("text/x-asset"); if (!type) return;
  e.preventDefault(); addAsset(type, studio.dropPoint(e.clientX, e.clientY));
});

/* ====================== тулбар и вид ====================== */
const setTool = t => {
  if (t === "play") return togglePlay();
  if (t === "camera") { const cam = studio.view !== "camera"; studio.setView(cam ? "camera" : "orbit"); $("#toolbar [data-tool=camera]").classList.toggle("on", cam); $("#hudView").textContent = cam ? "Кадр ролика 9:16" : "Перспектива"; return; }
  studio.setTool(t);
  document.querySelectorAll("#toolbar [data-tool=translate],#toolbar [data-tool=rotate]").forEach(b => b.classList.toggle("on", b.dataset.tool === t));
};
$("#toolbar").addEventListener("click", e => { const b = e.target.closest("button"); if (b) setTool(b.dataset.tool); });
function togglePlay() {
  const v = studio.video; if (!v.src) return;
  if (v.paused) { if (v.ended || v.currentTime >= (clip()?.duration || 0) - 0.05) v.currentTime = 0; v.play().catch(() => {}); } else v.pause();
}
studio.video.addEventListener("play", () => $("#toolbar .play").classList.add("playing"));
studio.video.addEventListener("pause", () => $("#toolbar .play").classList.remove("playing"));
addEventListener("keydown", e => {
  if (e.target.closest("input,textarea,[contenteditable]")) return;
  if (e.code === "Space") { e.preventDefault(); togglePlay(); }
  else if (e.key === "w" || e.key === "ц") setTool("translate");
  else if (e.key === "e" || e.key === "у") setTool("rotate");
  else if (e.key === "c" || e.key === "с") setTool("camera");
  else if ((e.key === "Delete" || e.key === "Backspace") && studio.selected) studio.remove(studio.selected);
  else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "d" && studio.selected) { e.preventDefault(); studio.duplicate(studio.selected); }
  else if (e.key === "Escape") studio.select(null);
});

// безопасные зоны Shorts поверх кадра в режиме Camera
function placeSafe() {
  const s = $("#safe"); const f = studio.outFrame;
  s.hidden = studio.view !== "camera" || !f;
  if (s.hidden) return;
  Object.assign(s.style, { left: f.x + "px", top: f.y + "px", width: f.w + "px", height: f.h + "px" });
  const [r, b] = s.querySelectorAll("i");
  Object.assign(r.style, { right: "2%", top: "38%", width: (140 / 1080 * 100) + "%", height: "42%" });
  Object.assign(b.style, { left: "2%", right: "2%", bottom: "1%", height: (300 / 1920 * 100) + "%" });
}

/* ====================== проект ====================== */
function stopPoll() { clearInterval(S.poll); S.poll = null; }
async function openJob(id) {
  $("#proj").classList.remove("open");
  S.jobId = id; S.clipId = null; S.job = null; stopPoll();
  await refreshJob(true);
  S.poll = setInterval(() => refreshJob(false), 1000);
}
async function refreshJob(force) {
  if (!S.jobId) return;
  let d; try { d = await api(`/api/jobs/${S.jobId}`); } catch { return; }
  // дальше везде длительность клипа — после Auto-Cut; исходная — src_duration
  for (const c of d.clips) { c.src_duration = c.duration; c.duration = c.out_duration ?? c.duration; }
  const prev = S.job; S.job = d;
  if (!prev || prev.config.autocut !== d.config.autocut) { S.skills.autocut = !!d.config.autocut; renderSkills(); }
  $("#projName").textContent = d.config.source.split(/[\\/]/).pop();
  $("#projName").parentElement.style.color = "var(--ink)";
  studio.busy = d.status === "running" ? 1 : 0;
  const sig = x => x && JSON.stringify([x.status, x.config.sub_style, x.config.autocut, x.clips.map(c => [c.id, c.start_sec, c.end_sec, c.duration, c.preview, c.final, c.qa?.passed, c.qa?.info?.duration])]);
  if (!force && sig(prev) === sig(d)) { updateProgress(); return; }
  if (prev && prev.status !== d.status) { renderSkills(); await loadJobs(); if (d.status === "done" && S.exporting) finishExport(); if (d.status === "error") toast(d.error, true); }
  if (!S.clipId && d.clips.some(c => c.preview)) await selectClip(d.clips.find(c => c.preview).id);
  else if (S.clipId && force === false && prev) {
    const a = prev.clips.find(c => c.id === S.clipId), b = clip();
    if (a && b && (a.preview !== b.preview || a.qa?.info?.duration !== b.qa?.info?.duration || a.start_sec !== b.start_sec || a.duration !== b.duration)) await selectClip(S.clipId, true);
  }
  renderCenter(); renderInspector(); updateExportBtn();
}
async function selectClip(id, keepScene) {
  S.clipId = id; const c = clip(); if (!c) return;
  $("#hudClip").textContent = `Клип #${c.id} · ${c.duration.toFixed(1)}с`;
  studio.video.pause();
  studio.setVideo(c.preview ? `/media/${S.jobId}/${c.id}/preview.mp4?v=${c.qa?.info?.duration || 0}-${c.start_sec}` : null, c.duration);
  studio.time = 0;
  // клип стал короче (Auto-Cut, новые границы) — 3D-тайминги не должны торчать за край
  for (const sp of studio.specs) { sp.outT = Math.min(sp.outT, c.duration); sp.inT = Math.min(sp.inT, Math.max(0, sp.outT - 0.3)); }
  S.audio = null; S.strip = null;
  if (c.preview) {
    api(`/api/jobs/${S.jobId}/clips/${id}/audio`).then(a => { if (S.clipId === id) { S.audio = a; studio.setAudio(a); drawTimeline(); } }).catch(() => {});
    const img = new Image(); img.onload = () => { if (S.clipId === id) { S.strip = img; drawTimeline(); } };
    img.src = `/api/jobs/${S.jobId}/clips/${id}/strip.jpg?v=${c.qa?.info?.duration || 0}-${c.start_sec}`;
  }
  if (!keepScene) {
    const sc = await api(`/api/jobs/${S.jobId}/clips/${id}/scene`).catch(() => ({}));
    studio.loadScene((sc.objects || []).map(o => ({ ...o, outT: Math.min(o.outT, c.duration) })));
  }
  renderInspector(); drawTimeline(); updateExportBtn();
}
function updateExportBtn() { $("#btnExport").disabled = !clip()?.preview || S.job?.status === "running"; }

/* ====================== центр: импорт / прогресс ====================== */
const STAGES = [["ingest", "Загрузка исходника"], ["transcribe", "Распознавание речи"], ["signals", "Пики звука и склейки"], ["plan", "Отбор моментов"], ["render", "Превью клипов"], ["qa", "Проверка качества"]];
function renderCenter() {
  const box = $("#vpCenter");
  // окно экспорта (и его итог «Готово») закрывает только пользователь
  if (S.exporting || box.querySelector(".export-box")) return;
  if (!S.jobId) { if (!box.querySelector(".import")) showImport(true); return; }
  const d = S.job;
  if (d && d.status === "running" && !d.clips.some(c => c.preview)) {
    if (!box.querySelector(".progress")) {
      const p = el("div", "glass progress");
      p.append(el("h3", null, "Ищу вирусные моменты"), el("div", "steps"), el("div", "pbar"), el("div", "logline"));
      p.querySelector(".pbar").append(el("i"));
      box.replaceChildren(p);
    }
    updateProgress();
  } else if (d && d.status === "error" && !d.clips.length) {
    const p = el("div", "glass progress");
    p.append(el("h3", null, "Не получилось"), el("p", "err", d.error));
    const b = el("button", "btn v", "Новый проект"); b.onclick = () => showImport(); p.append(b);
    box.replaceChildren(p);
  } else if (!box.querySelector(".import")) box.replaceChildren();
}
function updateProgress() {
  const p = $("#vpCenter .progress"), d = S.job; if (!p || !d) return;
  const st = Object.fromEntries(d.stages);
  const firstPending = STAGES.findIndex(([k]) => st[k] !== "done");
  const steps = p.querySelector(".steps"); steps.replaceChildren();
  STAGES.forEach(([k, t], i) => {
    const row = el("div", "step" + (st[k] === "done" ? " done" : i === firstPending ? " active" : ""));
    row.append(el("i"), el("span", null, t), el("small", "mono", st[k] === "done" ? "готово" : ""));
    steps.append(row);
  });
  const done = STAGES.filter(([k]) => st[k] === "done").length;
  p.querySelector(".pbar i").style.width = Math.max(4, (done + d.progress) / STAGES.length * 100) + "%";
  p.querySelector(".logline").textContent = (d.logs.at(-1) || "").slice(10);
}

function showImport(auto) {
  $("#proj").classList.remove("open");
  const f = el("div", "glass import");
  const h = el("h1"); h.append("Нарежь фильм на "); h.append(el("em", null, "вирусные шортсы"));
  f.append(h, el("p", null, "Найду пики по звуку и речи, кадрирую в 9:16, впечатаю караоке-субтитры. Дальше — 3D и партиклы поверх."));
  const src = el("div", "fld"); src.append(el("label", null, "Файл или ссылка"));
  const dz = el("div", "drop-zone"); const inp = el("input", "in"); inp.placeholder = "C:\\Videos\\film.mkv  или  https://…"; dz.append(inp);
  if (window.pywebview) { const pick = el("button", "btn", "Обзор…"); pick.onclick = async () => { const p = await window.pywebview.api.pick_file(); if (p) inp.value = p; }; dz.append(pick); }
  src.append(dz); f.append(src);
  const sel = (label, key, opts, val) => { const w = el("div", "fld"); w.append(el("label", null, label)); const s = el("select", "in"); s.dataset.key = key; for (const [v, t] of opts) { const o = el("option", null, t); o.value = v; o.selected = v === val; s.append(o); } w.append(s); return w; };
  const num = (label, key, val, min, max) => { const w = el("div", "fld"); w.append(el("label", null, label)); const i = el("input", "in"); i.type = "number"; i.value = val; i.min = min; i.max = max; i.dataset.key = key; w.append(i); return w; };
  const g1 = el("div", "g2"); g1.append(sel("Тип", "mode", [["movie", "Кино / сериал"], ["stream", "Стрим"], ["podcast", "Подкаст"]], "movie"), sel("Язык речи", "lang", [["ru", "Русский"], ["uk", "Українська"], ["en", "English"], ["auto", "Определить"]], "ru"));
  const g2 = el("div", "g2"); g2.append(num("Клипов", "target_count", 3, 1, 20), sel("Кадрирование", "reframe", [["blur_pad", "Кадр + размытый фон"], ["face_crop", "Кроп по центру"], ["split_cam", "Игра + вебка"]], "blur_pad"));
  const g3 = el("div", "g2"); g3.append(num("Мин. длительность, с", "min_duration", 22, 8, 120), num("Макс. длительность, с", "max_duration", 55, 10, 180));
  const g4 = el("div", "g2"); g4.append(sel("Точность распознавания", "whisper_model", [["small", "Быстро"], ["medium", "Баланс"], ["large-v3", "Максимум (GPU)"]], "medium"), sel("Субтитры", "sub_style", [["karaoke_yellow", "Караоке"], ["clean_white", "Белые"], ["minimal_box", "Плашка"]], "karaoke_yellow"));
  f.append(g1, g2, g3, g4);
  const err = el("div", "err"); const row = el("div", "row");
  const go = el("button", "btn v", "Найти моменты");
  if (!auto || S.jobs.length) { const cancel = el("button", "btn", S.jobId ? "Отмена" : "Открыть проект"); cancel.onclick = e => { e.stopPropagation(); if (S.jobId) { $("#vpCenter").replaceChildren(); renderCenter(); } else { $("#proj").classList.add("open"); renderProjMenu(); } }; row.append(cancel); }
  row.append(go); f.append(err, row);
  go.onclick = async () => {
    err.textContent = "";
    const body = { source: inp.value.trim(), viral_hook: S.skills.hook, autocut: S.skills.autocut };
    f.querySelectorAll("[data-key]").forEach(x => body[x.dataset.key] = x.type === "number" ? Number(x.value) : x.value);
    if (!body.source) { err.textContent = "Укажите файл или ссылку"; inp.focus(); return; }
    if (body.min_duration >= body.max_duration) { err.textContent = "Минимальная длительность должна быть меньше максимальной"; return; }
    go.disabled = true; go.textContent = "Запускаю…";
    try { const r = await api("/api/jobs", { method: "POST", body: JSON.stringify(body) }); await loadJobs(); $("#vpCenter").replaceChildren(); openJob(r.id); }
    catch (e) { err.textContent = e.message; go.disabled = false; go.textContent = "Найти моменты"; }
  };
  $("#vpCenter").replaceChildren(f); inp.focus();
}

/* ====================== инспектор ====================== */
function sec(title, right) { const s = el("section", "sec"); const h = el("h3"); h.append(title); if (right) h.append(el("span", "r", right)); s.append(h); return s; }
function slider({ label, cls = "", min, max, step, value, fmt: f = v => v.toFixed(2), onInput }) {
  const row = el("div", "sl " + cls); const lb = el("label", null, label);
  const r = el("input"); r.type = "range"; r.min = min; r.max = max; r.step = step; r.value = value; r.setAttribute("aria-label", label);
  const out = el("output", null, f(Number(value)));
  const paint = () => r.style.setProperty("--p", ((r.value - min) / (max - min) * 100) + "%");
  r.oninput = () => { paint(); out.textContent = f(Number(r.value)); onInput(Number(r.value)); };
  paint(); row.append(lb, r, out); return row;
}
function emptyInsp(title, text) {
  const e = el("div", "empty-insp"); e.append(el("div", "orb"), el("b", null, title), el("span", null, text)); return e;
}

function renderInspector() {
  const box = $("#insp"); const act = document.activeElement;
  if (act && box.contains(act) && (act.matches("input,[contenteditable]")) && renderInspector.mode === S.mode && renderInspector.sel === studio.selected) return;
  renderInspector.mode = S.mode; renderInspector.sel = studio.selected;
  box.replaceChildren();
  if (!S.job) { box.append(emptyInsp("Начните с проекта", "Нажмите «Claude Skills» или выберите проект сверху.")); return; }
  ({ shorts: inspShorts, scene: inspScene, assets: inspAssets, presets: inspPresets, motion: inspMotion })[S.mode](box);
}

function inspShorts(box) {
  const d = S.job;
  const s1 = sec("Клипы", `${d.clips.length}`); const list = el("div", "clips");
  for (const c of d.clips) {
    const b = el("button", "clip" + (c.id === S.clipId ? " on" : ""));
    const th = el("div", "th"); if (c.preview && c.qa) th.style.backgroundImage = `url(/media/${S.jobId}/${c.id}/hook.png?${c.start_sec})`;
    th.append(el("span", "sc" + (c.score_vvsa >= 8 ? " hi" : ""), c.score_vvsa.toFixed(1)));
    const t = el("div"); t.append(el("b", null, c.hook_line), el("small", null, `${fmt(c.start_sec)} → ${fmt(c.end_sec)} · ${c.duration.toFixed(1)}с`));
    if (c.autocut?.removed_seconds > 0.05) t.append(el("span", "badge cut", `✂ −${c.autocut.removed_seconds.toFixed(1)}с`));
    t.append(el("span", "badge " + (c.final ? (c.qa?.passed ? "ok" : "fail") : c.preview ? "pv" : "pv"), c.final ? (c.qa?.passed ? "экспортирован" : "QA ✗") : c.preview ? "превью" : "готовится…"));
    b.append(th, t); b.onclick = () => selectClip(c.id); list.append(b);
  }
  if (!d.clips.length) list.append(el("p", "why", d.status === "running" ? "Анализирую исходник…" : "Клипов нет"));
  s1.append(list); box.append(s1);
  const c = clip(); if (!c) return;

  const dirty = {};
  const s2 = sec("Границы клипа", `${c.duration.toFixed(2)}с`); const g = el("div", "g2");
  const nud = (label, key) => {
    const f = el("div", "fld"); f.append(el("label", null, label));
    const n = el("div", "nudge"); const mi = el("button", null, "−"); const pl = el("button", null, "+");
    const i = el("input"); i.value = c[key].toFixed(2); i.inputMode = "decimal"; i.setAttribute("aria-label", label);
    const set = v => { i.value = Math.max(0, v).toFixed(2); dirty[key] = Number(i.value); };
    mi.onclick = () => set(Number(i.value) - 0.25); pl.onclick = () => set(Number(i.value) + 0.25);
    i.oninput = () => { dirty[key] = Number(i.value.replace(",", ".")); };
    n.append(mi, i, pl); f.append(n); return f;
  };
  g.append(nud("Начало, с", "start_sec"), nud("Конец, с", "end_sec")); s2.append(g, el("p", "why", c.rationale)); s2.lastChild.style.marginTop = "10px";
  box.append(s2);

  const sa = sec("Auto-Cut", S.job.config.autocut ? "включён" : "выключен");
  if (S.job.config.autocut) {
    const a = c.autocut || {};
    const stat = el("div", "cut-stat");
    const box1 = el("div"); box1.append(el("b", "mono", `−${(a.removed_seconds || 0).toFixed(1)}с`), el("small", null, "вырезано"));
    const box2 = el("div"); box2.append(el("b", "mono", String(a.pauses || 0)), el("small", null, "пауз"));
    const box3 = el("div"); box3.append(el("b", "mono", String(a.kept_loud || 0)), el("small", null, "громких оставлено"));
    stat.append(box1, box2, box3); sa.append(stat);
    let gap = S.job.config.autocut_gap;
    sa.append(slider({ label: "Порог паузы", cls: "wide", min: 0.2, max: 1.5, step: 0.05, value: gap, fmt: v => v.toFixed(2) + "с", onInput: v => { gap = v; ap.disabled = Math.abs(v - S.job.config.autocut_gap) < 0.001; } }));
    sa.append(el("p", "why", "Режутся только тихие паузы длиннее порога. Паузы со смехом, криком или взрывом остаются."));
    const ap = el("button", "btn c wide", "Применить порог"); ap.disabled = true; ap.style.marginTop = "8px";
    ap.onclick = () => applyAutocut({ autocut_gap: gap });
    sa.append(ap);
  } else {
    sa.append(el("p", "why", "Выключен: клип идёт целиком, с паузами. Включите Auto-Cut в Claude Skills — превью пересоберётся без тишины."));
  }
  box.append(sa);

  const s3 = sec("Субтитры", "правка опечаток"); const wb = el("div", "words"); wb.append(el("span", "why", "загрузка…")); s3.append(wb); box.append(s3);
  api(`/api/jobs/${S.jobId}/clips/${c.id}/words`).then(words => {
    wb.replaceChildren(); if (!words.length) { wb.append(el("span", "why", "В этом отрезке речь не распознана")); return; }
    for (const w of words) {
      const s = el("span", "w", w.word); s.contentEditable = "plaintext-only"; s.spellcheck = false; s.dataset.i = w.i;
      s.title = `${w.start.toFixed(2)}с — клик переходит к слову`;
      if (w.t == null) s.classList.add("gone");   // слово попало в вырезанную паузу
      s.onfocus = () => { if (w.t == null) return; studio.video.currentTime = w.t; studio.time = w.t; drawTimeline(); };
      s.onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); s.blur(); } };
      s.oninput = () => s.classList.toggle("dirty", s.textContent.trim() !== w.word);
      wb.append(s);
    }
  }).catch(e => wb.replaceChildren(el("span", "n", e.message)));

  if (c.qa) {
    const s4 = sec("Проверка качества", c.qa.passed ? "пройдена" : "есть проблемы"); const ql = el("div", "qa");
    const N = { resolution: "Разрешение", pix_fmt: "Пиксели", codecs: "Кодеки", fps: "Кадры/с", duration_vs_plan: "Длительность", duration_limit: "Лимит 60 с", loudness: "Громкость", true_peak: "Пики звука", frames_extracted: "Кадры", has_audio: "Звук" };
    for (const k of c.qa.checks) { const r = el("div"); r.append(el("span", k.ok ? "y" : k.severity === "warn" ? "wn" : "n", k.ok ? "✓" : k.severity === "warn" ? "!" : "✗"), el("span", "k", N[k.check] || k.check), el("span", null, k.detail)); ql.append(r); }
    s4.append(ql); box.append(s4);
  }
  const s5 = el("section", "sec"); const busy = S.job.status === "running";
  const upd = el("button", "btn c wide", "Применить правки и обновить превью"); upd.disabled = busy;
  upd.onclick = async () => {
    try {
      const edits = [...box.querySelectorAll(".w.dirty")].map(s => ({ i: Number(s.dataset.i), word: s.textContent.trim() }));
      if (edits.length) await api(`/api/jobs/${S.jobId}/words`, { method: "PUT", body: JSON.stringify({ words: edits }) });
      if (Object.keys(dirty).length) await api(`/api/jobs/${S.jobId}/clips/${c.id}`, { method: "PATCH", body: JSON.stringify(dirty) });
      await api(`/api/jobs/${S.jobId}/clips/${c.id}/render?profile=preview`, { method: "POST" });
      toast("Пересобираю превью…"); refreshJob(true);
    } catch (e) { toast(e.message, true); }
  };
  s5.append(upd);
  if (c.final) { const a = el("a", "btn wide", "Скачать MP4"); a.href = `/media/${S.jobId}/${c.id}/final.mp4`; a.download = `short_${c.id}.mp4`; a.style.marginTop = "8px"; a.style.textDecoration = "none"; s5.append(a); }
  box.append(s5);
}

function objListSection(title = "Объекты сцены") {
  const s = sec(title, `${studio.specs.length}`); const l = el("div", "obj-list"); l.id = "objList"; s.append(l); fillObjList(l); return s;
}
function fillObjList(l) {
  l.replaceChildren();
  if (!studio.specs.length) { l.append(el("p", "why", "Пусто. Перетащите ассет из библиотеки во вьюпорт.")); return; }
  for (const sp of studio.specs) {
    const b = el("button", "obj" + (sp.id === studio.selected ? " on" : ""));
    const img = el("img"); img.alt = ""; if (S.thumbs[sp.type]) img.src = S.thumbs[sp.type];
    b.append(img, el("span", null, ASSETS[sp.type].label), el("small", null, `${sp.inT.toFixed(1)}–${sp.outT.toFixed(1)}с`));
    b.onclick = () => studio.select(sp.id); l.append(b);
  }
}
function refreshObjList() { const l = $("#objList"); if (l) fillObjList(l); }

function inspScene(box) {
  const sp = studio.spec();
  if (!sp) { box.append(emptyInsp("Выберите объект", "Кликните по объекту во вьюпорте или добавьте ассет из библиотеки."), objListSection()); return; }
  const upd = p => studio.update(sp.id, p);
  const s1 = sec("Design", ASSETS[sp.type].label);
  const axis = (i, label, cls, min, max) => slider({ label, cls, min, max, step: 0.01, value: sp.pos[i], onInput: v => { const pos = [...sp.pos]; pos[i] = v; upd({ pos }); } });
  s1.append(axis(0, "X", "x", -2, 2), axis(1, "Y", "y", 0, 4), axis(2, "Z", "z", -0.5, 3));
  s1.append(slider({ label: "Масштаб", cls: "wide", min: 0.2, max: 3, step: 0.01, value: sp.scale, onInput: v => upd({ scale: v }) }));
  s1.append(slider({ label: "Поворот", cls: "wide", min: -3.14, max: 3.14, step: 0.01, value: sp.rot[1], fmt: v => Math.round(v * 57.3) + "°", onInput: v => upd({ rot: [sp.rot[0], v, sp.rot[2]] }) }));
  if (sp.type !== "swirl") {
    const mats = el("div", "mats"); mats.style.marginTop = "12px";
    for (const [k, m] of Object.entries(MATERIALS)) {
      const b = el("button", "mat" + (sp.material === k ? " on" : "")); const i = el("i"); i.style.setProperty("--sw", m.swatch);
      b.append(i, el("span", null, m.label)); b.onclick = () => { upd({ material: k }); mats.querySelectorAll(".mat").forEach(x => x.classList.toggle("on", x === b)); };
      mats.append(b);
    }
    s1.append(mats);
  }
  box.append(s1);

  const s2 = sec("Particles", sp.type === "swirl" ? "эмиттер" : "");
  if (sp.type === "swirl") {
    const P = k => v => upd({ particles: { ...sp.particles, [k]: v } });
    s2.append(slider({ label: "Density", cls: "wide", min: 0.05, max: 1, step: 0.01, value: sp.particles.density, fmt: v => Math.round(v * 100) + "%", onInput: P("density") }),
      slider({ label: "Speed", cls: "wide", min: 0, max: 3, step: 0.01, value: sp.particles.speed, onInput: P("speed") }),
      slider({ label: "Glow", cls: "wide", min: 0, max: 1.6, step: 0.01, value: sp.particles.glow, onInput: P("glow") }));
  } else s2.append(el("p", "why", "Параметры частиц доступны у ассета Particle Swirl."));
  box.append(s2);
  box.append(animSection(sp));
  const s4 = el("section", "sec"); const row = el("div", "row");
  const dup = el("button", "btn", "Дублировать"); dup.onclick = () => studio.duplicate(sp.id);
  const del = el("button", "btn r", "Удалить"); del.onclick = () => studio.remove(sp.id);
  row.append(dup, del); s4.append(row); box.append(s4);
}

const CURVES = { "Ease": [0.42, 0, 0.58, 1], "Out": [0.16, 1, 0.3, 1], "Back": [0.34, 1.56, 0.64, 1], "Linear": [0, 0, 1, 1] };
function animSection(sp, big) {
  const upd = p => studio.update(sp.id, { anim: { ...sp.anim, ...p } });
  const s = sec("Animation", sp.anim.preset);
  const ch = el("div", "chips");
  for (const [k, t] of [["float", "Float"], ["pulse", "Pulse"], ["orbit", "Orbit"], ["bounce", "Bounce"]]) {
    const b = el("button", "chipbtn" + (sp.anim.preset === k ? " on" : ""), t);
    b.onclick = () => { upd({ preset: k }); ch.querySelectorAll(".chipbtn").forEach(x => x.classList.toggle("on", x === b)); s.querySelector("h3 .r").textContent = k; };
    ch.append(b);
  }
  s.append(ch);
  const cv = el("canvas", "curve"); cv.style.marginTop = "12px"; if (big) cv.style.height = "220px"; s.append(cv);
  const val = el("div", "curve-val"); s.append(val);
  const cc = el("div", "chips"); cc.style.marginTop = "8px";
  for (const [k, v] of Object.entries(CURVES)) { const b = el("button", "chipbtn", k); b.onclick = () => { upd({ curve: [...v] }); draw(); }; cc.append(b); }
  s.append(cc);
  s.append(slider({ label: "Скорость", cls: "wide", min: 0.1, max: 4, step: 0.05, value: sp.anim.speed, onInput: v => upd({ speed: v }) }),
    slider({ label: "Амплитуда", cls: "wide", min: 0, max: 2.5, step: 0.05, value: sp.anim.amp, onInput: v => upd({ amp: v }) }));
  // редактор кривой: две ручки кубического Безье
  let drag = -1;
  const pad = 14;
  const toPx = (x, y) => { const w = cv.clientWidth, h = cv.clientHeight; return [pad + x * (w - 2 * pad), h - pad - y * (h - 2 * pad) * 0.72 - (h - 2 * pad) * 0.14]; };
  const fromPx = (px, py) => { const w = cv.clientWidth, h = cv.clientHeight; return [Math.min(1, Math.max(0, (px - pad) / (w - 2 * pad))), Math.min(1.6, Math.max(-0.6, (h - pad - (h - 2 * pad) * 0.14 - py) / ((h - 2 * pad) * 0.72)))]; };
  function draw() {
    const dpr = devicePixelRatio || 1, w = cv.clientWidth, h = cv.clientHeight; if (!w) return;
    cv.width = w * dpr; cv.height = h * dpr; const g = cv.getContext("2d"); g.scale(dpr, dpr);
    g.strokeStyle = "#1c2131"; g.lineWidth = 1;
    for (let i = 0; i <= 4; i++) { const [x] = toPx(i / 4, 0); g.beginPath(); g.moveTo(x, 6); g.lineTo(x, h - 6); g.stroke(); }
    for (const yy of [0, 1]) { const [, y] = toPx(0, yy); g.beginPath(); g.moveTo(6, y); g.lineTo(w - 6, y); g.stroke(); }
    const c = sp.anim.curve, [x0, y0] = toPx(0, 0), [x3, y3] = toPx(1, 1), [x1, y1] = toPx(c[0], c[1]), [x2, y2] = toPx(c[2], c[3]);
    g.strokeStyle = "rgba(148,163,184,.45)"; g.setLineDash([3, 3]);
    g.beginPath(); g.moveTo(x0, y0); g.lineTo(x1, y1); g.moveTo(x3, y3); g.lineTo(x2, y2); g.stroke(); g.setLineDash([]);
    const grad = g.createLinearGradient(x0, 0, x3, 0); grad.addColorStop(0, "#7c3aed"); grad.addColorStop(1, "#06b6d4");
    g.strokeStyle = grad; g.lineWidth = 2.5; g.shadowColor = "#06b6d4"; g.shadowBlur = 10;
    g.beginPath(); g.moveTo(x0, y0); g.bezierCurveTo(x1, y1, x2, y2, x3, y3); g.stroke(); g.shadowBlur = 0;
    for (const [x, y] of [[x1, y1], [x2, y2]]) { g.fillStyle = "#0b0d14"; g.strokeStyle = "#06b6d4"; g.lineWidth = 2; g.beginPath(); g.arc(x, y, 6, 0, 7); g.fill(); g.stroke(); }
    for (const [x, y] of [[x0, y0], [x3, y3]]) { g.fillStyle = "#94a3b8"; g.beginPath(); g.arc(x, y, 3, 0, 7); g.fill(); }
    val.textContent = ""; val.append(el("span", null, `cubic-bezier(${c.map(v => v.toFixed(2)).join(", ")})`), el("span", null, sp.anim.preset));
  }
  cv.onpointerdown = e => {
    const r = cv.getBoundingClientRect(), px = e.clientX - r.left, py = e.clientY - r.top, c = sp.anim.curve;
    const d1 = Math.hypot(px - toPx(c[0], c[1])[0], py - toPx(c[0], c[1])[1]), d2 = Math.hypot(px - toPx(c[2], c[3])[0], py - toPx(c[2], c[3])[1]);
    drag = d1 < d2 ? 0 : 1; cv.setPointerCapture(e.pointerId); cv.onpointermove(e);
  };
  cv.onpointermove = e => {
    if (drag < 0) return; const r = cv.getBoundingClientRect(); const [x, y] = fromPx(e.clientX - r.left, e.clientY - r.top);
    const c = [...sp.anim.curve]; c[drag * 2] = x; c[drag * 2 + 1] = y; upd({ curve: c }); draw();
  };
  cv.onpointerup = () => { drag = -1; };
  requestAnimationFrame(draw);
  return s;
}

function inspAssets(box) {
  const s = sec("Библиотека", "6 ассетов"); const l = el("div", "presets");
  for (const [type, a] of Object.entries(ASSETS)) {
    const b = el("button", "preset"); const pv = el("div", "pv"); if (S.thumbs[type]) { const i = el("img"); i.src = S.thumbs[type]; i.alt = ""; i.style.width = "100%"; pv.append(i); }
    const t = el("div"); t.append(el("b", null, a.label), el("small", null, a.hint)); b.append(pv, t); b.onclick = () => addAsset(type); l.append(b);
  }
  s.append(l); box.append(s, objListSection());
}

const SCENE_PRESETS = {
  neon: { t: "Neon Night", d: "Портал, кристалл и вихрь частиц", objs: [["portal", { pos: [0, 3.2, 0.6], anim: { preset: "pulse" } }], ["crystal", { pos: [-0.55, 1.25, 0.9], scale: 0.7 }], ["swirl", { pos: [0.5, 2.3, 0.8], scale: 0.8 }]] },
  chrome: { t: "Chrome Studio", d: "Хромовая сфера и стеклянный тор", objs: [["sphere", { pos: [0.5, 3.1, 0.9], scale: 0.7 }], ["torus", { pos: [-0.5, 1.2, 0.8], scale: 0.8, material: "glass" }]] },
  gold: { t: "Gold Rush", d: "Золото и кинетическая стрелка", objs: [["torus", { pos: [0.45, 3.0, 0.8], scale: 0.7, material: "gold" }], ["chevron", { pos: [-0.45, 1.0, 0.9], scale: 0.9, material: "gold" }]] },
  clean: { t: "Без 3D", d: "Чистый ролик: только видео и субтитры", objs: [] },
};
const CAPTION_PRESETS = {
  karaoke_yellow: { t: "Караоке", d: "Белый текст, жёлтое активное слово", html: ['ВОТ ', ['ЭТО', "#ffe100"], ' ДА'], style: "color:#fff;-webkit-text-stroke:.6px #000" },
  clean_white: { t: "Чистый белый", d: "Без цветового акцента", html: ['ВОТ ЭТО ДА'], style: "color:#fff;-webkit-text-stroke:.6px #000" },
  minimal_box: { t: "Плашка", d: "Текст на тёмной подложке", html: ['ВОТ ', ['ЭТО', "#ffe100"], ' ДА'], style: "color:#fff;background:rgba(0,0,0,.7);padding:2px 3px;border-radius:2px" },
};
function inspPresets(box) {
  const s1 = sec("Стиль субтитров", S.job.config.sub_style); const l1 = el("div", "presets");
  for (const [k, p] of Object.entries(CAPTION_PRESETS)) {
    const b = el("button", "preset" + (S.job.config.sub_style === k ? " on" : "")); const pv = el("div", "pv"); const t = el("span"); t.style.cssText = p.style;
    for (const part of p.html) { if (Array.isArray(part)) { const e = el("span", null, part[0]); e.style.color = part[1]; t.append(e); } else t.append(part); }
    pv.append(t); const tx = el("div"); tx.append(el("b", null, p.t), el("small", null, p.d)); b.append(pv, tx);
    b.onclick = async () => { try { await api(`/api/jobs/${S.jobId}/config`, { method: "PATCH", body: JSON.stringify({ sub_style: k }) }); S.job.config.sub_style = k; renderInspector(); toast("Стиль применится при следующем рендере"); } catch (e) { toast(e.message, true); } };
    l1.append(b);
  }
  s1.append(l1); box.append(s1);
  const s2 = sec("Пресеты сцены"); const l2 = el("div", "presets");
  for (const [k, p] of Object.entries(SCENE_PRESETS)) {
    const b = el("button", "preset"); const pv = el("div", "pv"); pv.style.cssText = "display:flex;gap:2px;padding:4px";
    for (const [type] of p.objs.slice(0, 3)) if (S.thumbs[type]) { const i = el("img"); i.src = S.thumbs[type]; i.alt = ""; i.style.cssText = "width:100%;min-width:0;object-fit:contain"; pv.append(i); }
    if (!p.objs.length) pv.append(el("span", null, "—"));
    const tx = el("div"); tx.append(el("b", null, p.t), el("small", null, p.d)); b.append(pv, tx);
    b.onclick = () => {
      if (!S.clipId) return toast("Сначала выберите клип", true);
      const dur = clip().duration;
      studio.loadScene(p.objs.map(([type, o]) => { const sp = defaultSpec(type, dur); return { ...sp, ...o, anim: { ...sp.anim, ...(o.anim || {}) }, material: o.material || sp.material }; }));
      toast(`Пресет «${p.t}» применён`);
    };
    l2.append(b);
  }
  s2.append(l2); box.append(s2);
}

function inspMotion(box) {
  const sp = studio.spec();
  if (!sp) { box.append(emptyInsp("Motion", "Выберите объект, чтобы настроить кривую, скорость и время появления."), objListSection()); return; }
  box.append(animSection(sp, true));
  const s = sec("Тайминг", ASSETS[sp.type].label); const dur = clip()?.duration || 30;
  s.append(slider({ label: "Появление", cls: "wide", min: 0, max: dur, step: 0.05, value: sp.inT, fmt: v => v.toFixed(2) + "с", onInput: v => studio.update(sp.id, { inT: Math.min(v, sp.outT - 0.3) }) }),
    slider({ label: "Уход", cls: "wide", min: 0, max: dur, step: 0.05, value: sp.outT, fmt: v => v.toFixed(2) + "с", onInput: v => studio.update(sp.id, { outT: Math.max(v, sp.inT + 0.3) }) }));
  s.append(el("p", "why", "Тайминг также тянется ромбами на дорожке 3D SCENE."));
  box.append(s, objListSection());
}

/* ====================== таймлайн ====================== */
const tlc = $("#tlc"); const RULER = 26;
let tlDrag = null;
function tlGeom() { const w = tlc.clientWidth, h = tlc.clientHeight; const rows = (h - RULER - 6) / 5; return { w, h, rows, pad: 12 }; }
const tX = (t, G) => G.pad + (t / (clip()?.duration || 1)) * (G.w - G.pad * 2);
const xT = (x, G) => Math.min(clip()?.duration || 0, Math.max(0, (x - G.pad) / (G.w - G.pad * 2) * (clip()?.duration || 1)));
function drawTimeline() {
  const dpr = devicePixelRatio || 1, G = tlGeom(); if (!G.w) return;
  if (tlc.width !== Math.round(G.w * dpr) || tlc.height !== Math.round(G.h * dpr)) { tlc.width = G.w * dpr; tlc.height = G.h * dpr; }
  const g = tlc.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, G.w, G.h);
  const c = clip(); const D = c?.duration || 0;
  // линейка
  g.fillStyle = "#11141d"; g.fillRect(0, 0, G.w, RULER);
  g.strokeStyle = "#2a3042"; g.beginPath(); g.moveTo(0, RULER + .5); g.lineTo(G.w, RULER + .5); g.stroke();
  for (let r = 0; r < 5; r++) { const y = RULER + r * G.rows; g.fillStyle = r % 2 ? "rgba(255,255,255,.012)" : "transparent"; g.fillRect(0, y, G.w, G.rows); g.strokeStyle = "#1b1f2c"; g.beginPath(); g.moveTo(0, y + G.rows + .5); g.lineTo(G.w, y + G.rows + .5); g.stroke(); }
  if (!c) { g.fillStyle = "#5f6a80"; g.font = "12px Inter"; g.fillText("Выберите клип — здесь появятся дорожки", G.pad, RULER + 30); return; }
  const step = D > 40 ? 5 : D > 15 ? 2 : 1;
  g.font = "10px 'JetBrains Mono'"; g.textBaseline = "middle";
  for (let t = 0; t <= D + 0.001; t += step / 2) {
    const x = Math.round(tX(t, G)) + .5, major = Math.abs(t / step - Math.round(t / step)) < 1e-6;
    g.strokeStyle = major ? "#3a4258" : "#262b3b"; g.beginPath(); g.moveTo(x, major ? 14 : 19); g.lineTo(x, RULER); g.stroke();
    if (major) { g.fillStyle = "#94a3b8"; g.fillText(fmt(t).slice(0, 5), x + 4, 9); }
  }
  const row = i => RULER + i * G.rows, x0 = tX(0, G), x1 = tX(D, G), rh = G.rows;
  const rr = (x, y, w, h, r) => { g.beginPath(); g.roundRect(x, y, Math.max(0, w), h, r); };
  // VIDEO: раскадровка + метки склеек
  if (S.strip) { g.save(); rr(x0, row(0) + 4, x1 - x0, rh - 8, 5); g.clip(); g.globalAlpha = .9; g.drawImage(S.strip, x0, row(0) + 4, x1 - x0, rh - 8); g.restore(); }
  else { g.fillStyle = "#1e2230"; rr(x0, row(0) + 4, x1 - x0, rh - 8, 5); g.fill(); }
  g.strokeStyle = "rgba(148,163,184,.35)"; rr(x0, row(0) + 4, x1 - x0, rh - 8, 5); g.stroke();
  // склейки сцен из исходника — тонкие белые; склейки Auto-Cut — ✂ коралловым
  for (const t of S.audio?.cuts || []) { const x = tX(t, G); g.strokeStyle = "rgba(248,250,252,.55)"; g.beginPath(); g.moveTo(x, row(0) + 4); g.lineTo(x, row(0) + rh - 4); g.stroke(); }
  for (const t of S.audio?.joins || []) {
    const x = tX(t, G);
    g.strokeStyle = "#ef4444"; g.lineWidth = 2; g.shadowColor = "#ef4444"; g.shadowBlur = 6;
    g.beginPath(); g.moveTo(x, row(0) + 2); g.lineTo(x, row(0) + rh - 2); g.stroke(); g.shadowBlur = 0; g.lineWidth = 1;
    g.fillStyle = "#11141d"; g.beginPath(); g.arc(x, row(0) + 3, 6.5, 0, 7); g.fill();
    g.fillStyle = "#ef4444"; g.font = "9px Inter"; g.textAlign = "center"; g.fillText("✂", x, row(0) + 3.5); g.textAlign = "start";
  }
  // AUDIO: волна
  const yA = row(4) + rh / 2;
  if (S.audio) {
    const n = S.audio.rms.length, bw = (x1 - x0) / n;
    const grad = g.createLinearGradient(0, row(4), 0, row(4) + rh); grad.addColorStop(0, "#f87171"); grad.addColorStop(.5, "#ef4444"); grad.addColorStop(1, "#f87171");
    g.fillStyle = grad;
    for (let i = 0; i < n; i++) { const a = Math.max(.04, S.audio.rms[i]) * (rh / 2 - 4); g.fillRect(x0 + i * bw, yA - a, Math.max(1, bw - .6), a * 2); }
  } else { g.strokeStyle = "rgba(239,68,68,.35)"; g.beginPath(); g.moveTo(x0, yA); g.lineTo(x1, yA); g.stroke(); }
  // 3D SCENE: полосы объектов и ромбы ключей
  const specs = studio.specs, lane = Math.max(1, Math.min(3, specs.length)), lh = (rh - 8) / lane;
  specs.forEach((sp, i) => {
    const y = row(1) + 4 + (i % lane) * lh, a = tX(sp.inT, G), b = tX(sp.outT, G), sel = sp.id === studio.selected;
    g.fillStyle = sel ? "rgba(124,58,237,.55)" : "rgba(124,58,237,.25)"; rr(a, y + 1, b - a, lh - 2, 4); g.fill();
    if (sel) { g.strokeStyle = "#a78bfa"; rr(a, y + 1, b - a, lh - 2, 4); g.stroke(); }
    if (lh > 12) { g.fillStyle = "#e9e4ff"; g.font = "600 10px Inter"; g.fillText(ASSETS[sp.type].label, a + 12, y + lh / 2); }
    for (const x of [a, b]) { g.save(); g.translate(x, y + lh / 2); g.rotate(Math.PI / 4); g.fillStyle = sel ? "#fff" : "#a78bfa"; g.shadowColor = "#7c3aed"; g.shadowBlur = sel ? 10 : 0; const s = Math.min(5, lh / 3.2); g.fillRect(-s, -s, s * 2, s * 2); g.restore(); }
  });
  if (!specs.length) { g.fillStyle = "#3d4459"; g.font = "11px Inter"; g.fillText("нет 3D-объектов", x0 + 4, row(1) + rh / 2); }
  // PARTICLES: плотность частиц во времени (с 3D Sync — от громкости)
  const sw = specs.filter(s => s.type === "swirl"); const yP = row(2) + rh - 4;
  g.beginPath(); g.moveTo(x0, yP);
  const N = 160;
  for (let i = 0; i <= N; i++) {
    const t = D * i / N; let v = 0.12;
    for (const s of sw) if (t >= s.inT && t <= s.outT) v = Math.max(v, s.particles.density * (studio.sync && S.audio ? 0.35 + 0.65 * studio.audioAt(t) : 0.8));
    g.lineTo(tX(t, G), yP - v * (rh - 10));
  }
  g.lineTo(x1, yP); g.closePath();
  const pg = g.createLinearGradient(0, row(2), 0, yP); pg.addColorStop(0, "rgba(6,182,212,.65)"); pg.addColorStop(1, "rgba(6,182,212,.05)");
  g.fillStyle = pg; g.fill(); g.strokeStyle = "#06b6d4"; g.stroke();
  // MOTION: кривая выбранного объекта
  const sel = studio.spec();
  if (sel) {
    g.beginPath(); const yM = row(3);
    for (let i = 0; i <= 240; i++) { const t = D * i / 240; const v = t < sel.inT || t > sel.outT ? 0 : motionValue(sel, t); const x = tX(t, G), y = yM + rh - 5 - v * (rh - 10); i ? g.lineTo(x, y) : g.moveTo(x, y); }
    g.strokeStyle = "#f8fafc"; g.lineWidth = 1.6; g.stroke(); g.lineWidth = 1;
  } else { g.fillStyle = "#3d4459"; g.font = "11px Inter"; g.fillText("выберите объект, чтобы увидеть кривую", x0 + 4, row(3) + rh / 2); }
  // плейхед
  const px = tX(studio.time, G);
  g.strokeStyle = "#ef4444"; g.lineWidth = 1.5; g.shadowColor = "#ef4444"; g.shadowBlur = 8;
  g.beginPath(); g.moveTo(px, RULER - 2); g.lineTo(px, G.h); g.stroke(); g.shadowBlur = 0; g.lineWidth = 1;
  g.fillStyle = "#ef4444"; g.beginPath(); g.moveTo(px - 6, 4); g.lineTo(px + 6, 4); g.lineTo(px + 6, 13); g.lineTo(px, 20); g.lineTo(px - 6, 13); g.closePath(); g.fill();
}
function seek(t) { studio.time = t; studio.video.currentTime = t; drawTimeline(); $("#hudTc").textContent = fmt(t); }
tlc.addEventListener("pointerdown", e => {
  const c = clip(); if (!c) return; const G = tlGeom(); const r = tlc.getBoundingClientRect(); const x = e.clientX - r.left, y = e.clientY - r.top;
  tlc.setPointerCapture(e.pointerId);
  if (y > RULER + G.rows && y < RULER + 2 * G.rows && studio.specs.length) {
    // попали в ромб? — тянем время появления/ухода
    const lane = Math.max(1, Math.min(3, studio.specs.length)), lh = (G.rows - 8) / lane;
    for (const [i, sp] of studio.specs.entries()) {
      const yy = RULER + G.rows + 4 + (i % lane) * lh + lh / 2;
      for (const k of ["inT", "outT"]) if (Math.abs(tX(sp[k], G) - x) < 8 && Math.abs(yy - y) < lh / 2 + 2) { studio.select(sp.id); tlDrag = { sp, k }; return; }
      if (x > tX(sp.inT, G) && x < tX(sp.outT, G) && Math.abs(yy - y) < lh / 2) { studio.select(sp.id); }
    }
  }
  tlDrag = { seek: true }; studio.video.pause(); seek(xT(x, G));
});
tlc.addEventListener("pointermove", e => {
  if (!tlDrag) return; const G = tlGeom(); const r = tlc.getBoundingClientRect(); const t = xT(e.clientX - r.left, G);
  if (tlDrag.seek) seek(t);
  else { const { sp, k } = tlDrag; studio.update(sp.id, { [k]: k === "inT" ? Math.min(t, sp.outT - 0.3) : Math.max(t, sp.inT + 0.3) }); }
});
tlc.addEventListener("pointerup", () => { if (tlDrag && !tlDrag.seek && S.mode === "motion") renderInspector(); tlDrag = null; });
new ResizeObserver(() => drawTimeline()).observe(tlc);

// цикл HUD/плейхеда — дешёвый, отдельно от WebGL
(function hudLoop() {
  if (!studio.video.paused) { $("#hudTc").textContent = fmt(studio.time); drawTimeline(); }
  placeSafe();
  requestAnimationFrame(hudLoop);
})();
studio.video.addEventListener("ended", () => { studio.video.currentTime = 0; studio.video.play().catch(() => {}); }); // шортсы зациклены

/* ====================== экспорт ====================== */
let cancelExport = false;
function exportBox() {
  const b = el("div", "glass export-box");
  b.innerHTML = `<div class="ring"><svg viewBox="0 0 120 120"><defs><linearGradient id="rg"><stop offset="0" stop-color="#7c3aed"/><stop offset="1" stop-color="#06b6d4"/></linearGradient></defs><circle class="bg" cx="60" cy="60" r="52"/><circle class="fg" cx="60" cy="60" r="52" stroke-dasharray="326.7" stroke-dashoffset="326.7"/></svg><b>0%</b></div>`;
  b.append(el("h3", null, "Экспорт"), el("p", null, "Подготовка…"));
  const x = el("button", "btn", "Отменить"); x.onclick = () => { cancelExport = true; }; b.append(x);
  $("#vpCenter").replaceChildren(b); return b;
}
function setExport(p, text) {
  const b = $("#vpCenter .export-box"); if (!b) return;
  b.querySelector(".fg").style.strokeDashoffset = 326.7 * (1 - p); b.querySelector(".ring b").textContent = Math.round(p * 100) + "%";
  if (text) b.querySelector("p").textContent = text;
}
$("#btnExport").onclick = async () => {
  const c = clip(); if (!c || S.exporting) return;
  S.exporting = true; cancelExport = false; updateExportBtn(); studio.video.pause(); exportBox();
  try {
    const has3d = studio.specs.length > 0;
    if (has3d) {
      const meta = await api(`/api/jobs/${S.jobId}/clips/${c.id}/overlay/begin`, { method: "POST" });
      const inflight = new Set(); let sent = 0;
      await studio.exportLayer(meta, async (i, blob) => {
        const p = fetch(`/api/jobs/${S.jobId}/clips/${c.id}/overlay/${i}`, { method: "PUT", body: blob }).then(r => { if (!r.ok) throw new Error("кадр не принят"); sent++; setExport(sent / meta.frames * 0.55, `3D-слой: кадр ${sent} из ${meta.frames}`); }).finally(() => inflight.delete(p));
        inflight.add(p); if (inflight.size >= 4) await Promise.race(inflight);
      }, () => cancelExport);
      await Promise.all(inflight);
    } else await api(`/api/jobs/${S.jobId}/clips/${c.id}/overlay`, { method: "DELETE" });
    if (cancelExport) throw new Error("отменено");
    setExport(has3d ? 0.55 : 0.05, "Сборка 1080×1920: видео + 3D + субтитры + звук");
    await api(`/api/jobs/${S.jobId}/clips/${c.id}/render?profile=final&overlay=${has3d}&captions=${S.skills.captions}`, { method: "POST" });
    S.exportBase = has3d ? 0.55 : 0.05;
    S.exportWatch = setInterval(() => { if (S.job?.status === "running") setExport(S.exportBase + (1 - S.exportBase) * S.job.progress, null); }, 300);
  } catch (e) { S.exporting = false; $("#vpCenter").replaceChildren(); toast("Экспорт: " + e.message, true); updateExportBtn(); }
};
function finishExport() {
  clearInterval(S.exportWatch); S.exporting = false;
  const c = clip(); const b = $("#vpCenter .export-box"); if (!b || !c) return;
  setExport(1, c.qa?.passed ? "Готово. Проверка качества пройдена." : "Готово, но QA нашёл проблемы — см. режим Shorts.");
  b.querySelector("h3").textContent = "Шортс готов";
  const row = el("div", "row"); const a = el("a", "btn v", "Скачать MP4"); a.href = `/media/${S.jobId}/${c.id}/final.mp4`; a.download = `short_${c.id}.mp4`; a.style.textDecoration = "none";
  const close = el("button", "btn", "Закрыть"); close.onclick = () => $("#vpCenter").replaceChildren();
  b.querySelector("button").replaceWith(row); row.append(close, a);
  updateExportBtn();
}

/* ====================== старт ====================== */
renderSkills(); renderAssets(); moveInk();
await loadJobs();
renderInspector(); drawTimeline();
if (S.jobs.length) openJob(S.jobs.at(-1).id); else showImport(true);
// превью ассетов рисуем после первого кадра, чтобы не задерживать запуск
// (requestIdleCallback не годится: цикл WebGL занимает каждый кадр, простоя не бывает)
setTimeout(() => { try { S.thumbs = renderAssetThumbs(); } catch (e) { console.error(e); } renderAssets(); renderInspector(); drawTimeline(); }, 250);
document.fonts?.ready.then(moveInk);
