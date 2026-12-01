// Pi LiDAR viewer: plain WebGL point renderer + orbit camera + UI wired to lidar_app.py.
// No external libraries so it works with no internet connection.
"use strict";

const $ = (id) => document.getElementById(id);
const canvas = $("gl");
const gl = canvas.getContext("webgl", { antialias: false });
// Without WebGL there's no 3D view, but everything else keeps working.
if (!gl) $("nogl").style.display = "flex";
canvas.addEventListener("webglcontextlost", (e) => { e.preventDefault(); $("nogl").style.display = "flex"; });
canvas.addEventListener("webglcontextrestored", () => location.reload());

// ---------------------------------------------------------------- shaders

const VERT = `
attribute vec3 aPos;
attribute float aInt;
uniform mat4 uMVP;
uniform float uMode;      // 0 height, 1 intensity, 2 distance, 3 white
uniform vec2 uRange;
uniform float uSize;
uniform vec2 uDist;       // only show points between these distances (m)
varying vec3 vColor;

vec3 turbo(float t) {     // polynomial approximation of the Turbo colormap
  t = clamp(t, 0.0, 1.0);
  vec4 v4 = vec4(1.0, t, t * t, t * t * t);
  vec2 v2 = v4.zw * v4.z;
  return vec3(
    dot(v4, vec4(0.13572138, 4.61539260, -42.66032258, 132.13108234)) + dot(v2, vec2(-152.94239396, 59.28637943)),
    dot(v4, vec4(0.09140261, 2.19418839, 4.84296658, -14.18503333)) + dot(v2, vec2(4.27729857, 2.82956604)),
    dot(v4, vec4(0.10667330, 12.64194608, -60.58204836, 110.36276771)) + dot(v2, vec2(-89.90310912, 27.34824973)));
}

void main() {
  gl_Position = uMVP * vec4(aPos, 1.0);
  gl_PointSize = uSize;
  float d = length(aPos);
  if (d < uDist.x || d > uDist.y) gl_Position = vec4(2.0, 2.0, 2.0, 1.0);  // off screen
  float s = uMode < 0.5 ? aPos.z : (uMode < 1.5 ? aInt : d);
  float t = (s - uRange.x) / max(uRange.y - uRange.x, 1e-6);
  vColor = uMode > 2.5 ? vec3(0.9) : turbo(t);
}`;

const FRAG = `
precision mediump float;
varying vec3 vColor;
void main() { gl_FragColor = vec4(vColor, 1.0); }`;

const LINE_VERT = `
attribute vec3 aPos;
uniform mat4 uMVP;
void main() { gl_Position = uMVP * vec4(aPos, 1.0); }`;

const LINE_FRAG = `
precision mediump float;
uniform vec3 uColor;
void main() { gl_FragColor = vec4(uColor, 1.0); }`;

function compile(vs, fs) {
  const p = gl.createProgram();
  for (const [type, src] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) {
    const s = gl.createShader(type);
    gl.shaderSource(s, src);
    gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    gl.attachShader(p, s);
  }
  gl.linkProgram(p);
  if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
  return p;
}

const pointProg = gl && compile(VERT, FRAG);
const lineProg = gl && compile(LINE_VERT, LINE_FRAG);
const loc = gl && {
  aPos: gl.getAttribLocation(pointProg, "aPos"),
  aInt: gl.getAttribLocation(pointProg, "aInt"),
  uMVP: gl.getUniformLocation(pointProg, "uMVP"),
  uMode: gl.getUniformLocation(pointProg, "uMode"),
  uRange: gl.getUniformLocation(pointProg, "uRange"),
  uSize: gl.getUniformLocation(pointProg, "uSize"),
  uDist: gl.getUniformLocation(pointProg, "uDist"),
  lPos: gl.getAttribLocation(lineProg, "aPos"),
  lMVP: gl.getUniformLocation(lineProg, "uMVP"),
  lColor: gl.getUniformLocation(lineProg, "uColor"),
};

// ---------------------------------------------------------------- geometry

const pointBuf = gl && gl.createBuffer();
let pointCount = 0;
let pointData = new Float32Array(0);   // x,y,z,i interleaved, kept for color ranges

// 1 m grid on the ground (z = 0) out to +-20 m, plus x/y/z axes at the sensor origin.
const gridBuf = gl && gl.createBuffer();
const axisBuf = gl && gl.createBuffer();
let gridCount = 0;
if (gl) {
  const g = [];
  for (let i = -20; i <= 20; i++) g.push(i, -20, 0, i, 20, 0, -20, i, 0, 20, i, 0);
  gridCount = g.length / 3;
  gl.bindBuffer(gl.ARRAY_BUFFER, gridBuf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(g), gl.STATIC_DRAW);
  gl.bindBuffer(gl.ARRAY_BUFFER, axisBuf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 1]), gl.STATIC_DRAW);
}

function setPoints(buffer) {
  // buffer layout from the server: uint32 seq, uint32 count, then count * 4 float32
  const view = new DataView(buffer);
  const seq = view.getUint32(0, true);
  const n = view.getUint32(4, true);
  pointData = new Float32Array(buffer, 8, n * 4);
  pointCount = n;
  if (gl) {
    gl.bindBuffer(gl.ARRAY_BUFFER, pointBuf);
    gl.bufferData(gl.ARRAY_BUFFER, pointData, gl.DYNAMIC_DRAW);
  }
  updateRange();
  updateCount();
  return seq;
}

// ---------------------------------------------------------------- distance filter

const NO_LIMIT = 1e9;
const FILTER_GAP = 40;                 // keeps Min below Max (slider steps)
const distFilter = { min: 0, max: NO_LIMIT };
const filterOn = () => distFilter.min > 0 || distFilter.max < NO_LIMIT;
function inFilter(x, y, z) {
  const d = Math.hypot(x, y, z);
  return d >= distFilter.min && d <= distFilter.max;
}

// 0-1000 slider position -> 0-70 m (the WLR-722's range). Squared, so nearby distances are easier to set.
function sliderToMeters(v) {
  const m = 70 * (v / 1000) ** 2;
  return m < 10 ? Math.round(m * 10) / 10 : Math.round(m * 2) / 2;
}
const fmtDist = (m) => m >= NO_LIMIT ? "No limit" : `${m.toFixed(1)} m`;

function updateCount() {
  if (!filterOn()) { $("npts").textContent = pointCount.toLocaleString(); return; }
  let shown = 0;
  for (let i = 0; i < pointCount; i++) if (inFilter(pointData[4 * i], pointData[4 * i + 1], pointData[4 * i + 2])) shown++;
  $("npts").textContent = `${shown.toLocaleString()} of ${pointCount.toLocaleString()}`;
}

let filterUpdateQueued = false;
function applyFilter(moved) {
  const lo = $("mindist"), hi = $("maxdist");
  if (+lo.value > +hi.value - FILTER_GAP) {   // push the other slider along
    if (moved === lo) hi.value = +lo.value + FILTER_GAP;
    else lo.value = +hi.value - FILTER_GAP;
  }
  distFilter.min = sliderToMeters(+lo.value);
  distFilter.max = +hi.value >= 1000 ? NO_LIMIT : sliderToMeters(+hi.value);
  $("minval").textContent = fmtDist(distFilter.min);
  $("maxval").textContent = fmtDist(distFilter.max);
  $("filterbtn").classList.toggle("primary", filterOn());
  $("filterbtn").textContent = !filterOn() ? "Filter"
    : distFilter.max >= NO_LIMIT ? `Filter: over ${fmtDist(distFilter.min)}`
    : `Filter: ${distFilter.min.toFixed(1)}–${fmtDist(distFilter.max)}`;
  if (filterUpdateQueued) return;             // at most one recount per drawn frame (big files)
  filterUpdateQueued = true;
  requestAnimationFrame(() => {
    filterUpdateQueued = false;
    colorRange = [0, 1];
    updateRange();
    updateCount();
  });
}

// Color range from the 2nd-98th percentile of a sample so outliers don't wash out the colors.
let colorRange = [0, 1];
function updateRange() {
  const mode = +$("color").value;
  if (pointCount === 0 || mode === 3) return;
  const step = Math.max(1, Math.floor(pointCount / 4000));
  const vals = [];
  for (let i = 0; i < pointCount; i += step) {
    const x = pointData[4 * i], y = pointData[4 * i + 1], z = pointData[4 * i + 2];
    if (!inFilter(x, y, z)) continue;
    vals.push(mode === 0 ? z : mode === 1 ? pointData[4 * i + 3] : Math.hypot(x, y, z));
  }
  if (!vals.length) return;
  vals.sort((a, b) => a - b);
  const lo = vals[Math.floor(vals.length * 0.02)], hi = vals[Math.floor(vals.length * 0.98)];
  // Smooth between frames so colors don't flicker.
  colorRange = colorRange[1] - colorRange[0] === 1 && colorRange[0] === 0
    ? [lo, hi] : [0.8 * colorRange[0] + 0.2 * lo, 0.8 * colorRange[1] + 0.2 * hi];
}

// ---------------------------------------------------------------- camera (z-up orbit)

const cam = { yaw: -2.4, pitch: 0.5, dist: 15, target: [0, 0, 0] };
function resetView() { Object.assign(cam, { yaw: -2.4, pitch: 0.5, dist: 15, target: [0, 0, 0] }); }
function topView() { Object.assign(cam, { yaw: -Math.PI / 2, pitch: 1.55 }); }

function perspective(fovy, aspect, near, far) {
  const f = 1 / Math.tan(fovy / 2), nf = 1 / (near - far);
  return [f / aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) * nf, -1, 0, 0, 2 * far * near * nf, 0];
}
function sub(a, b) { return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]; }
function cross(a, b) { return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]; }
function norm(a) { const l = Math.hypot(...a) || 1; return [a[0] / l, a[1] / l, a[2] / l]; }
function dot(a, b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }
function lookAt(eye, center, up) {
  const z = norm(sub(eye, center)), x = norm(cross(up, z)), y = cross(z, x);
  return [x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0, -dot(x, eye), -dot(y, eye), -dot(z, eye), 1];
}
function mul(a, b) { // column-major 4x4: a * b
  const o = new Array(16);
  for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) {
    let s = 0;
    for (let k = 0; k < 4; k++) s += a[k * 4 + r] * b[c * 4 + k];
    o[c * 4 + r] = s;
  }
  return o;
}
function eyePos() {
  const cp = Math.cos(cam.pitch);
  return [cam.target[0] + cam.dist * cp * Math.cos(cam.yaw),
          cam.target[1] + cam.dist * cp * Math.sin(cam.yaw),
          cam.target[2] + cam.dist * Math.sin(cam.pitch)];
}
function pan(dx, dy) {
  const fwd = norm(sub(cam.target, eyePos()));
  const right = norm(cross(fwd, [0, 0, 1]));
  const up = cross(right, fwd);
  const k = cam.dist * 0.0015;
  for (let i = 0; i < 3; i++) cam.target[i] += (-dx * right[i] + dy * up[i]) * k;
}
function rotate(dx, dy) {
  cam.yaw -= dx * 0.008;
  cam.pitch = Math.max(-1.55, Math.min(1.55, cam.pitch + dy * 0.008));
}
function zoom(factor) { cam.dist = Math.max(0.3, Math.min(500, cam.dist * factor)); }

// ---------------------------------------------------------------- input

let drag = null;
canvas.addEventListener("contextmenu", (e) => e.preventDefault());
canvas.addEventListener("mousedown", (e) => { drag = { x: e.clientX, y: e.clientY, pan: e.button === 2 || e.shiftKey }; });
window.addEventListener("mouseup", () => { drag = null; });
window.addEventListener("mousemove", (e) => {
  if (!drag) return;
  const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
  drag.x = e.clientX; drag.y = e.clientY;
  drag.pan ? pan(dx, dy) : rotate(dx, dy);
});
canvas.addEventListener("wheel", (e) => { e.preventDefault(); zoom(Math.exp(e.deltaY * 0.001)); }, { passive: false });
canvas.addEventListener("dblclick", resetView);

let touch = null;
function touchInfo(t) {
  if (t.length === 1) return { x: t[0].clientX, y: t[0].clientY, d: 0, n: 1 };
  const x = (t[0].clientX + t[1].clientX) / 2, y = (t[0].clientY + t[1].clientY) / 2;
  return { x, y, d: Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY), n: 2 };
}
canvas.addEventListener("touchstart", (e) => { e.preventDefault(); touch = touchInfo(e.touches); }, { passive: false });
canvas.addEventListener("touchend", (e) => { touch = e.touches.length ? touchInfo(e.touches) : null; });
canvas.addEventListener("touchmove", (e) => {
  e.preventDefault();
  const t = touchInfo(e.touches);
  if (touch && t.n === touch.n) {
    if (t.n === 1) rotate(t.x - touch.x, t.y - touch.y);
    else { pan(t.x - touch.x, t.y - touch.y); if (touch.d > 0 && t.d > 0) zoom(touch.d / t.d); }
  }
  touch = t;
}, { passive: false });

// ---------------------------------------------------------------- render loop

function resize() {
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.floor(canvas.clientWidth * dpr), h = Math.floor(canvas.clientHeight * dpr);
  if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
  return dpr;
}

function draw() {
  const dpr = resize();
  gl.viewport(0, 0, canvas.width, canvas.height);
  gl.clearColor(0.043, 0.055, 0.075, 1);
  gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
  gl.enable(gl.DEPTH_TEST);

  const mvp = mul(perspective(0.9, canvas.width / canvas.height, 0.05, 2000), lookAt(eyePos(), cam.target, [0, 0, 1]));

  gl.useProgram(lineProg);
  gl.uniformMatrix4fv(loc.lMVP, false, mvp);
  gl.enableVertexAttribArray(loc.lPos);
  if ($("grid").checked) {
    gl.bindBuffer(gl.ARRAY_BUFFER, gridBuf);
    gl.vertexAttribPointer(loc.lPos, 3, gl.FLOAT, false, 0, 0);
    gl.uniform3f(loc.lColor, 0.16, 0.19, 0.24);
    gl.drawArrays(gl.LINES, 0, gridCount);
  }
  gl.bindBuffer(gl.ARRAY_BUFFER, axisBuf);
  gl.vertexAttribPointer(loc.lPos, 3, gl.FLOAT, false, 0, 0);
  [[1, 0.3, 0.3], [0.3, 1, 0.3], [0.3, 0.5, 1]].forEach((c, i) => {
    gl.uniform3f(loc.lColor, ...c);
    gl.drawArrays(gl.LINES, i * 2, 2);
  });

  if (pointCount > 0) {
    gl.useProgram(pointProg);
    gl.uniformMatrix4fv(loc.uMVP, false, mvp);
    gl.uniform1f(loc.uMode, +$("color").value);
    gl.uniform2f(loc.uRange, colorRange[0], colorRange[1]);
    gl.uniform1f(loc.uSize, +$("size").value * dpr);
    gl.uniform2f(loc.uDist, distFilter.min, distFilter.max);
    gl.bindBuffer(gl.ARRAY_BUFFER, pointBuf);
    gl.enableVertexAttribArray(loc.aPos);
    gl.enableVertexAttribArray(loc.aInt);
    gl.vertexAttribPointer(loc.aPos, 3, gl.FLOAT, false, 16, 0);
    gl.vertexAttribPointer(loc.aInt, 1, gl.FLOAT, false, 16, 12);
    gl.drawArrays(gl.POINTS, 0, pointCount);
  }
  requestAnimationFrame(draw);
}
if (gl) requestAnimationFrame(draw);

// ---------------------------------------------------------------- server comms

let live = true;
let lastSeq = 0;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function pollFrames() {
  for (;;) {
    if (!live) { await sleep(200); continue; }
    try {
      const r = await fetch(`/api/frame?since=${lastSeq}`, { cache: "no-store" });
      if (r.status === 200) {
        const buffer = await r.arrayBuffer();
        if (live) lastSeq = setPoints(buffer);   // a saved scan may have been opened meanwhile
      } else await sleep(30);
    } catch { await sleep(1000); }
  }
}

function toast(msg) {
  const t = $("toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.remove("show"), Math.max(2500, msg.length * 60));
}

async function api(path, method = "POST", data) {
  // The server only accepts changes from pages that send this header.
  const r = await fetch(path, { method, cache: "no-store", headers: { "X-Lidar-App": "1" },
    body: data === undefined ? undefined : JSON.stringify(data) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}

function fmtSize(b) {
  return b > 1e9 ? (b / 1e9).toFixed(2) + " GB" : b > 1e6 ? (b / 1e6).toFixed(1) + " MB" : (b / 1e3).toFixed(0) + " KB";
}
function fmtTime(s) { return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; }

let recording = false;
let localPage = false;   // true in a browser on the Pi itself
async function pollStatus() {
  for (;;) {
    try {
      const s = await api("/api/status", "GET");
      localPage = s.local;
      document.dispatchEvent(new CustomEvent("lidar-status", { detail: s }));
      const fresh = s.last_msg_age !== null && s.last_msg_age < 2;
      $("dot").className = "dot " + (fresh ? "ok" : "warn");
      $("conn").textContent = fresh ? `${s.topic}${s.frame_id ? " [" + s.frame_id + "]" : ""}`
        : s.scanner.state === "stopped" ? "No live data" : s.last_msg_age === null ? `Waiting for ${s.topic}…` : `No data for ${Math.round(s.last_msg_age)} s`;
      $("fps").textContent = fresh ? s.fps : 0;
      $("disk").textContent = `${s.disk_free_gb} GB`;
      $("savedir").textContent = `Folder: ${s.save_dir}`;
      if (s.recording !== recording) { recording = s.recording; loadScans(); }
      $("recstat").style.display = recording ? "" : "none";
      $("rectime").textContent = fmtTime(s.record_seconds);
      $("rec").textContent = recording ? "■ Stop recording" : "● Start recording";
      $("rec").className = recording ? "rec" : "";
    } catch {
      $("dot").className = "dot";
      $("conn").textContent = "Lost connection to Pi";
    }
    await sleep(1000);
  }
}

// ---------------------------------------------------------------- saved scans

let current = null;    // name of the saved scan on screen, or null for live
let viewId = 0;        // changes whenever another scan (or live) is chosen, so late replies are ignored

const selected = new Set();   // names ticked in the list, for USB copy and delete
const selectionChanged = () => document.dispatchEvent(new Event("lidar-selection"));

function markCurrent() {
  for (const li of $("scans").children) li.classList.toggle("current", current !== null && li.dataset.name === current);
  $("scanslive").classList.toggle("primary", live);
}

let scansRequest = 0;
async function loadScans() {
  const id = ++scansRequest;
  let scans = [];
  try { scans = await api("/api/scans", "GET"); } catch (e) { toast(e.message); return; }
  if (id !== scansRequest) return;
  const kind = $("showkind").value;
  scans = scans.filter((s) => !kind || s.kind === kind);
  const names = new Set(scans.filter((s) => !s.recording).map((s) => s.name));
  for (const name of [...selected]) if (!names.has(name)) selected.delete(name);   // never act on hidden scans
  const ul = $("scans");
  ul.innerHTML = "";
  if (!scans.length) ul.innerHTML = `<li class="empty">${kind ? "None saved." : "No scans saved yet."}</li>`;
  for (const s of scans) {
    const li = document.createElement("li");
    li.dataset.name = s.name;
    li.innerHTML = `<div class="item"><input type="checkbox"><button class="pick"><span class="name"></span><span class="meta"></span></button></div><div class="actions"></div>`;
    const tick = li.querySelector("input");
    tick.setAttribute("aria-label", `Select ${s.name}`);
    tick.disabled = s.recording;
    tick.checked = selected.has(s.name);
    tick.onchange = () => { tick.checked ? selected.add(s.name) : selected.delete(s.name); selectionChanged(); };
    li.querySelector(".name").textContent = s.name;
    li.querySelector(".meta").textContent = s.recording ? "Recording now…"
      : `${s.kind === "bag" ? "Recording" : "Snapshot"} · ${fmtSize(s.size)} · ${s.modified.replace("T", " ")}`;
    const pick = li.querySelector(".pick");
    pick.title = s.recording ? "Stop recording to view it" : "View this scan";
    pick.disabled = s.recording;
    pick.onclick = () => viewScan(s);
    if (!s.recording) {
      const actions = li.querySelector(".actions");
      const add = (label, fn) => { const b = document.createElement("button"); b.textContent = label; b.onclick = fn; actions.appendChild(b); };
      add("View", () => viewScan(s));
      add("Rename", () => renameScan(s.name));
      // On the Pi itself the file is already here; use Copy to USB instead.
      if (!localPage) add("Download", () => { location.href = `/api/download?name=${encodeURIComponent(s.name)}`; });
      add("Delete", async () => {
        if (!confirm(`Delete ${s.name}? This cannot be undone.`)) return;
        try {
          await api(`/api/delete?name=${encodeURIComponent(s.name)}`);
          if (current === s.name) goLive();
        } catch (e) { toast(e.message); }
        loadScans();
      });
    }
    ul.appendChild(li);
  }
  markCurrent();
  selectionChanged();
}

async function renameScan(name) {
  const to = prompt("New name (letters, numbers, dots, dashes and underscores):", name.replace(/\.pcd$/i, ""));
  if (to === null || !to.trim()) return;
  try {
    const r = await api(`/api/rename?name=${encodeURIComponent(name)}&to=${encodeURIComponent(to.trim())}`);
    if (selected.delete(name)) selected.add(r.name);
    if (current === name) {   // keep showing it under its new name
      current = r.name;
      if (bag) bag.name = r.name;
      $("bannertext").textContent = r.name;
    }
  } catch (e) { toast(e.message); }
  loadScans();
}

async function fetchPoints(path) {
  const r = await fetch(path, { cache: "no-store" });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.statusText);
  return r.arrayBuffer();
}

function showScan(name, buffer) {
  live = false;
  current = name;
  colorRange = [0, 1];
  const t = setPoints(buffer);
  $("bannertext").textContent = name;
  $("banner").style.display = "flex";
  markCurrent();
  if (window.innerWidth < 700) openPanel(null);
  return t;
}

async function viewScan(s) {
  const id = ++viewId;
  stopPlaying();
  toast(`Loading ${s.name}…`);
  const name = encodeURIComponent(s.name);
  try {
    if (s.kind === "bag") {
      const info = await api(`/api/bag/info?name=${name}`, "GET");
      const buffer = await fetchPoints(`/api/bag/frame?name=${name}&t=0`);
      if (id !== viewId) return;
      bag = { name: s.name, duration: info.duration_ms, pos: 0 };
      $("seek").max = info.duration_ms;
      $("player").style.display = "flex";
      setPosition(showScan(s.name, buffer));
    } else {
      const buffer = await fetchPoints(`/api/view?name=${name}`);
      if (id !== viewId) return;
      bag = null;
      $("player").style.display = "none";
      showScan(s.name, buffer);
    }
  } catch (e) { if (id === viewId) toast(e.message); }
}

function goLive() {
  viewId++;
  stopPlaying();
  bag = null;
  current = null;
  live = true;
  lastSeq = 0;
  colorRange = [0, 1];
  $("banner").style.display = "none";
  markCurrent();
}

// ---------------------------------------------------------------- recording playback

let bag = null;        // { name, duration, pos } in ms, while a recording is on screen
let playId = 0;        // changes to stop the current playback loop
let playing = false;
let seekTo = null;     // newest slider position still to be loaded
let seeking = false;

function setPosition(ms) {
  bag.pos = ms;
  $("seek").value = ms;
  $("playtime").textContent = `${fmtTime(Math.floor(ms / 1000))} / ${fmtTime(Math.floor(bag.duration / 1000))}`;
}

// Show the first frame at or after ms. Returns its time, or null if something else was opened meanwhile.
async function showBagFrame(ms, stillWanted = () => true) {
  const id = viewId;
  const buffer = await fetchPoints(`/api/bag/frame?name=${encodeURIComponent(bag.name)}&t=${Math.round(ms)}`);
  if (id !== viewId || !stillWanted()) return null;
  return setPoints(buffer);
}

function stopPlaying() {
  playId++;
  seekTo = null;
  playing = false;
  $("play").textContent = "Play";
}

async function startPlaying() {
  const id = ++playId;
  seekTo = null;
  playing = true;
  $("play").textContent = "Pause";
  const wanted = () => id === playId;
  try {
    // At the last frame (which can be a little before the end), start over.
    let t = await showBagFrame(bag.pos + 1, wanted);
    if (t !== null && t <= bag.pos) t = await showBagFrame(0, wanted);
    if (t !== null) setPosition(t);
    while (t !== null && wanted()) {
      const began = performance.now();
      const next = await showBagFrame(t + 1, wanted);
      if (next === null || next <= t) break;   // stopped, or that was the last frame
      setPosition(next);
      // Play at the recorded speed, or as fast as the Pi can send frames. Skip long gaps.
      await sleep(Math.max(0, Math.min(next - t, 1000) - (performance.now() - began)));
      t = next;
    }
  } catch (e) { if (wanted()) toast(e.message); }
  if (wanted()) stopPlaying();
}

$("play").onclick = () => { playing ? stopPlaying() : startPlaying(); };

// Dragging sends many positions; load one frame at a time and skip to the newest position.
$("seek").oninput = async () => {
  stopPlaying();
  seekTo = +$("seek").value;
  setPosition(seekTo);
  if (seeking) return;
  seeking = true;
  while (seekTo !== null && bag) {
    const want = seekTo, id = playId;
    seekTo = null;
    try {
      const t = await showBagFrame(want, () => id === playId || seekTo !== null);
      if (t !== null && seekTo === null && bag) setPosition(t);
    } catch (e) { toast(e.message); }
  }
  seekTo = null;
  seeking = false;
};

// ---------------------------------------------------------------- panels and buttons

const PANELS = { filterpanel: "filterbtn", scanspanel: "scansbtn", connpanel: "connbtn",
  phonepanel: "phonebtn", panel: "toggle" };
function openPanel(which) {   // only one panel is open at a time; null closes them all
  for (const [panel, button] of Object.entries(PANELS)) {
    $(panel).classList.toggle("hidden", panel !== which);
    $(button).classList.toggle("open", panel === which);
    $(button).setAttribute("aria-expanded", panel === which);
  }
  document.body.classList.toggle("docked", which !== null);
  if (which === "scanspanel") loadScans();
  document.dispatchEvent(new CustomEvent("lidar-panel", { detail: which }));
}
for (const [panel, button] of Object.entries(PANELS)) {
  $(button).onclick = () => openPanel($(panel).classList.contains("hidden") ? panel : null);
}
// Keep the panels clear of the top bar (which wraps on small screens) and the playback bar.
const barSizes = new ResizeObserver(() => {
  const foot = $("banner").offsetHeight;   // 0 while it's hidden
  document.documentElement.style.setProperty("--bar", `${$("bar").offsetHeight}px`);
  document.documentElement.style.setProperty("--foot", `${foot ? foot + 16 : 0}px`);
});
barSizes.observe($("bar"));
barSizes.observe($("banner"));

$("mindist").oninput = (e) => applyFilter(e.target);
$("maxdist").oninput = (e) => applyFilter(e.target);
$("filterreset").onclick = () => { $("mindist").value = 0; $("maxdist").value = 1000; applyFilter(); };
$("backlive").onclick = goLive;
$("scanslive").onclick = () => { goLive(); if (window.innerWidth < 700) openPanel(null); };
$("refresh").onclick = loadScans;
$("showkind").onchange = loadScans;
$("reset").onclick = resetView;
$("top").onclick = topView;
$("color").onchange = () => { colorRange = [0, 1]; updateRange(); };
$("snap").onclick = async () => {
  try { const j = await api("/api/snapshot"); toast(`Saved ${j.name} (${j.points.toLocaleString()} points)`); loadScans(); }
  catch (e) { toast(e.message); }
};
$("rec").onclick = async () => {
  $("rec").disabled = true;
  try {
    const j = await api(recording ? "/api/record/stop" : "/api/record/start");
    toast(recording ? `Saved ${j.name}` : `Recording to ${j.name}`);
    recording = !recording;
    loadScans();
  } catch (e) { toast(e.message); }
  $("rec").disabled = false;
};
openPanel(window.innerWidth < 700 ? null : "panel");
applyFilter();

pollFrames();
pollStatus();
loadScans();
