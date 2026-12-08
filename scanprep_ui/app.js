import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { STLLoader } from 'three/addons/loaders/STLLoader.js';

const PALETTE = [[0.95, 0.55, 0.1], [0.2, 0.55, 0.95], [0.3, 0.8, 0.35], [0.85, 0.25, 0.6],
  [0.95, 0.85, 0.2], [0.45, 0.85, 0.9], [0.7, 0.45, 0.95], [0.6, 0.6, 0.6]];
const PICK_COLORS = ['#ff4d4d', '#4dd2ff', '#7dff4d', '#ffd24d', '#d24dff', '#ff8c4d', '#4dffb8', '#ffffff'];
const REFERENCE_GREY = [0.62, 0.66, 0.72];
const RUNNING = new Set(['preparing', 'realigning', 'editing', 'fusing', 'patching', 'meshediting']);
const $ = (id) => document.getElementById(id);
const hex = (c) => '#' + c.map((v) => Math.round(v * 255).toString(16).padStart(2, '0')).join('');
const fmt = (n) => Number(n).toLocaleString();
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

// ------------------------------------------------------------------ api
async function api(path, options = {}) {
  const response = await fetch(path, options);
  if (!response.ok) {
    let message = response.statusText;
    try { const body = await response.json(); message = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail); } catch { /* not json */ }
    throw new Error(message);
  }
  return response;
}
const getJSON = async (path) => (await api(path)).json();
const postJSON = async (path, body) => (await api(path, {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body ?? {}),
})).json();

function toast(message, bad = false) {
  const el = document.createElement('div');
  el.className = 'toast' + (bad ? ' bad' : '');
  el.textContent = message;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), bad ? 7000 : 3500);
}

// ------------------------------------------------------------------ viewer
const viewer = $('viewer');
const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
viewer.appendChild(renderer.domElement);
const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(40, 1, 0.1, 1e6);
camera.position.set(1, 0.8, 1.2);
const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = false;
// Wheel-button (middle) drag moves the part in every mode; scrolling the wheel still zooms.
controls.mouseButtons = { LEFT: THREE.MOUSE.ROTATE, MIDDLE: THREE.MOUSE.PAN, RIGHT: THREE.MOUSE.PAN };   // no inertia: the view stops the moment the mouse is released
scene.add(new THREE.HemisphereLight(0xffffff, 0x2a3340, 1.1));
const headlight = new THREE.DirectionalLight(0xffffff, 1.8);
headlight.position.set(0.5, 1, 1);
camera.add(headlight);
scene.add(camera);
const content = new THREE.Group();
scene.add(content);

function resize() {
  const w = viewer.clientWidth, h = viewer.clientHeight;
  if (!w || !h) return;
  renderer.setSize(w, h);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}
new ResizeObserver(resize).observe(viewer);
renderer.setAnimationLoop(() => { controls.update(); renderer.render(scene, camera); drawGizmo(); });

// Axis indicator (top right of the view): X red, Y green, Z blue, turning with the camera.
const gizmo = document.getElementById('gizmo');
gizmo.width = gizmo.height = 240;
const gz = gizmo.getContext('2d');
gz.scale(2, 2);
const AXES = [['X', '#ff5a5a', new THREE.Vector3(1, 0, 0)], ['Y', '#5fd35f', new THREE.Vector3(0, 1, 0)], ['Z', '#4d8dff', new THREE.Vector3(0, 0, 1)]];
const inverseCamera = new THREE.Quaternion();
function drawGizmo() {
  gz.clearRect(0, 0, 120, 120);
  inverseCamera.copy(camera.quaternion).invert();
  const axes = AXES.map(([name, colour, v]) => ({ name, colour, v: v.clone().applyQuaternion(inverseCamera) })).sort((a, b) => a.v.z - b.v.z);
  const c = 60, len = 36;
  gz.fillStyle = '#9a9a9a'; gz.fillRect(c - 4, c - 4, 8, 8);
  gz.font = '600 13px Segoe UI, sans-serif'; gz.textAlign = 'center'; gz.textBaseline = 'middle';
  for (const { name, colour, v } of axes) {
    const x = c + v.x * len, y = c - v.y * len;
    gz.globalAlpha = v.z < -0.2 ? 0.45 : 1;
    gz.strokeStyle = colour; gz.lineWidth = 2.5;
    gz.beginPath(); gz.moveTo(c, c); gz.lineTo(x, y); gz.stroke();
    gz.fillStyle = colour; gz.beginPath(); gz.arc(x, y, 3.5, 0, Math.PI * 2); gz.fill();
    gz.fillText(name, c + v.x * (len + 12), c - v.y * (len + 12));
  }
  gz.globalAlpha = 1;
}

function fitView() {
  scene.updateMatrixWorld(true);
  const box = new THREE.Box3().setFromObject(content);
  if (box.isEmpty()) return;
  const sphere = box.getBoundingSphere(new THREE.Sphere());
  const distance = sphere.radius / Math.sin(THREE.MathUtils.degToRad(camera.fov / 2)) * 1.05;
  const direction = camera.position.clone().sub(controls.target);
  if (direction.lengthSq() < 1e-12) direction.set(1, 0.8, 1.2);
  direction.normalize();
  controls.target.copy(sphere.center);
  camera.position.copy(sphere.center).addScaledVector(direction, distance);
  camera.near = distance / 1000;
  camera.far = distance * 100;
  camera.updateProjectionMatrix();
}

function clearContent() {
  content.traverse((o) => { o.geometry?.dispose(); o.material?.map?.dispose(); o.material?.dispose(); });
  content.clear();
}

const matrixOf = (t) => new THREE.Matrix4().set(...t.flat());

function makePoints(data, color, size = 2) {
  const n = data.length / 6;
  const position = new Float32Array(n * 3), colour = new Float32Array(n * 3);
  const lx = 0.36, ly = 0.56, lz = 0.75;
  for (let i = 0; i < n; i++) {
    const s = i * 6;
    position[i * 3] = data[s]; position[i * 3 + 1] = data[s + 1]; position[i * 3 + 2] = data[s + 2];
    const shade = 0.3 + 0.7 * Math.abs(data[s + 3] * lx + data[s + 4] * ly + data[s + 5] * lz);
    colour[i * 3] = color[0] * shade; colour[i * 3 + 1] = color[1] * shade; colour[i * 3 + 2] = color[2] * shade;
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.BufferAttribute(position, 3));
  geometry.setAttribute('color', new THREE.BufferAttribute(colour, 3));
  geometry.computeBoundingSphere();
  return new THREE.Points(geometry, new THREE.PointsMaterial({ size, vertexColors: true, sizeAttenuation: false }));
}

const previewCache = new Map();
async function preview(jobId, index) {
  const version = (current?.id === jobId && current.scans[index]?.preview_version) || 1;
  const set = (current?.id === jobId && current.scan_set) || 0;   // changes when a scan is deleted
  const key = `${jobId}/${set}/${index}/${version}`;
  if (!previewCache.has(key)) {
    const buffer = await (await api(`/api/jobs/${jobId}/preview/${index}?v=${version}&s=${set}`)).arrayBuffer();
    previewCache.set(key, new Float32Array(buffer));
  }
  return previewCache.get(key);
}

// ------------------------------------------------------------------ app state
let jobs = [];
let current = null;          // job state from the server
let currentId = null;
let view = 'aligned';        // 'aligned' | 'mesh'
let visible = {};            // index -> bool (per job)
let shownKey = '';           // what the viewer currently shows
let fittedFor = '';
let pick = null;             // manual alignment session
let cut = null;              // hand cleanup (lasso) session
let patch = null;            // hole patching session
let defaults = {};
let tool = null;             // right panel: 'import' | 'align' | 'mesh' | 'export' | null = follow the job
let selScan = null;          // scan selected in the Model list
let colorMode = 'color';     // aligned scans: 'color' = one colour per scan, 'mono' = all blue
const MONO = [0.12, 0.44, 0.82];
const isAligned = (s) => !!s?.voxel && s.scans.every((x) => x.transform);
const scanColour = (i) => (colorMode === 'mono' ? MONO : PALETTE[i % PALETTE.length]);

// ------------------------------------------------------------------ new job form
let files = [];
const fileInput = $('fileInput'), drop = $('drop');
let newProject = null;   // set while the file picker for a new project (Projects page) is open
fileInput.addEventListener('change', () => {
  if (newProject && fileInput.files.length) startNewProject();
  newProject = null;
  addFiles(fileInput.files); fileInput.value = '';
});
fileInput.addEventListener('cancel', () => {   // picker closed without files: stay on Projects
  if (newProject) { tool = newProject.tool; renderPanel(); }
  newProject = null;
});

// Leave the open project and show an empty New Merge form for the chosen files.
function startNewProject() {
  if (pick) endPick();
  if (cut) endCut();
  if (patch) endPatch();
  currentId = null; current = null; selScan = null; shownKey = ''; fittedFor = ''; visible = {};
  files.length = 0;
  clearContent();
  tool = 'import';
  if ($('main').classList.contains('hide-right')) $('toggleRight').click();   // show the New Merge form
  hideProjects();
  renderModelList();
  renderPanel();
}
['dragenter', 'dragover'].forEach((e) => drop.addEventListener(e, (ev) => { ev.preventDefault(); drop.classList.add('over'); }));
['dragleave', 'drop'].forEach((e) => drop.addEventListener(e, () => drop.classList.remove('over')));
drop.addEventListener('drop', (ev) => { ev.preventDefault(); addFiles(ev.dataTransfer.files); });

function addFiles(list) {
  for (const f of list) {
    if (/\.(ply|obj|stl)$/i.test(f.name)) files.push(f);
    else toast(`${f.name}: only PLY, OBJ or STL`, true);
  }
  renderFiles();
}

function renderFiles() {
  const ol = $('fileList');
  ol.innerHTML = files.map((f, i) => `
    <li><span class="swatch" style="background:${hex(PALETTE[i % PALETTE.length])}"></span>
      <span class="nm" title="${esc(f.name)}">${esc(f.name)}</span>
      ${i === 0 ? '<span class="ref">Reference</span>' : ''}
      <span class="sz">${(f.size / 1048576).toFixed(1)} MB</span>
      <button data-up="${i}" title="Move up" ${i === 0 ? 'disabled' : ''}>↑</button>
      <button data-rm="${i}" title="Remove">✕</button></li>`).join('');
  $('startBtn').disabled = files.length === 0;
  $('startBtn').textContent = files.length === 1 ? 'Clean up' : 'Clean & align';
  $('fileHint').textContent = files.length === 1
    ? 'One scan: it will only be cleaned (add more to merge).'
    : 'The first scan is the reference; the others are aligned to it.';
}
$('fileList').addEventListener('click', (ev) => {
  const up = ev.target.dataset.up, rm = ev.target.dataset.rm;
  if (up !== undefined) { const i = +up; [files[i - 1], files[i]] = [files[i], files[i - 1]]; }
  if (rm !== undefined) files.splice(+rm, 1);
  renderFiles();
});

$('startBtn').addEventListener('click', () => {
  const form = new FormData();
  files.forEach((f) => form.append('files', f, f.name));
  form.append('name', $('jobName').value);
  form.append('options', JSON.stringify({
    remove_plane: $('optPlane').checked,
    main_only: $('optMain').checked,
    max_gap: +$('optGap').value || 0,
    min_part: +$('optMinPart').value || 0,
    outlier_std: +$('optOutlier').value || 0,
    voxel: +$('optVoxel').value || 0,
    min_fitness: +$('optFitness').value || 0.3,
  }));
  const button = $('startBtn');
  button.disabled = true;
  const xhr = new XMLHttpRequest();
  xhr.open('POST', '/api/jobs');
  xhr.upload.onprogress = (e) => { if (e.lengthComputable) button.textContent = `Uploading ${Math.round(100 * e.loaded / e.total)}%`; };
  xhr.onload = async () => {
    let body = {};
    try { body = JSON.parse(xhr.responseText); } catch { /* ignore */ }
    if (xhr.status >= 400) { toast(body.detail || 'Upload failed', true); renderFiles(); return; }
    files = []; $('jobName').value = ''; renderFiles();
    tool = null;
    await refreshJobs();
    selectJob(body.id);
  };
  xhr.onerror = () => { toast('Upload failed - is the Scan Prep server running?', true); renderFiles(); };
  xhr.send(form);
});

// ------------------------------------------------------------------ jobs list
const STATUS_LABEL = { queued: 'Queued', preparing: 'Cleaning & aligning', aligned: 'Check alignment', realigning: 'Re-aligning', editing: 'Cutting', patching: 'Patching holes', meshediting: 'Editing mesh', fusing: 'Building mesh', done: 'Done', error: 'Error' };

async function refreshJobs() {
  try { jobs = await getJSON('/api/jobs'); } catch { return; }
  renderModelList();
}

// Model list: every job, with the open job's scans nested under it.
function renderModelList() {
  const ul = $('jobList');
  if (!jobs.length) { ul.innerHTML = '<li class="empty">No jobs yet. Click <b>New Merge</b>.</li>'; return; }
  ul.innerHTML = jobs.map((j) => {
    const open = j.id === currentId;
    const status = open && current ? current.status : j.status;
    let html = `<li><div class="mrow ${open && selScan === null ? 'sel' : ''}" data-id="${j.id}">
      <svg class="ico"><use href="#i-model"/></svg>
      <span class="nm" title="${esc(j.name)}">${esc(j.name)}</span>
      <span class="badge ${status}">${STATUS_LABEL[status] || status}</span>
      <button class="eye del" data-del-job="${j.id}" title="Delete this whole job and its files"><svg><use href="#i-trash"/></svg></button></div>`;
    if (open && current?.id === j.id) {
      html += current.scans.map((s, i) => `<div class="mrow child ${selScan === i ? 'sel' : ''}" data-scan="${i}">
        <span class="swatch" style="background:${hex(PALETTE[i % PALETTE.length])}"></span>
        <span class="nm" title="${esc(s.original || s.name)}">${esc(s.name)}</span>
        ${i === 0 && current.scans.length > 1 ? '<span class="ref-tag">Reference</span>' : ''}
        <button class="eye" data-eye="${i}" title="${visible[i] !== false ? 'Hide' : 'Show'} in viewer">${visible[i] !== false ? '◉' : '○'}</button>
        <button class="eye del" data-del-scan="${i}" title="${current.scans.length > 1 ? 'Delete this scan from the job (Delete key)' : 'Last scan: deleting it deletes the whole job'}"><svg><use href="#i-trash"/></svg></button></div>`).join('');
    }
    return html + '</li>';
  }).join('');
}

async function deleteJob(id, name, why = '') {
  if (!confirm(`${why}Delete job "${name}" and all its files? This cannot be undone.`)) return;
  try {
    await api(`/api/jobs/${id}`, { method: 'DELETE' });
    if (id === currentId) {
      if (cut) endCut();
      if (pick) endPick();
      if (patch) endPatch();
      currentId = null; current = null; selScan = null; clearContent();
    }
    toast(`Deleted ${name}`);
    await refreshJobs();
    renderPanel();
  } catch (error) { toast(error.message, true); }
}

async function deleteScan(index) {
  const state = current;
  if (!state || !state.scans[index]) return;
  if (state.scans.length < 2) {   // a job cannot be empty: the last scan goes with its job
    if (RUNNING.has(state.status)) { toast('Wait until the current step has finished', true); return; }
    deleteJob(state.id, state.name, `"${state.scans[index].name}" is the only scan left in this job, so deleting it deletes the whole job.\n\n`);
    return;
  }
  if (RUNNING.has(state.status)) { toast('Wait until the current step has finished', true); return; }
  const name = state.scans[index].name;
  const extra = index === 0 ? `\n\nIt is the reference: ${state.scans[1].name} becomes the new reference (alignment is kept).` : '';
  if (!confirm(`Delete scan "${name}" from this job? Its files are removed; this cannot be undone.${extra}${state.result ? '\n\nRebuild the merged mesh afterwards to drop it from the result.' : ''}`)) return;
  try {
    await api(`/api/jobs/${state.id}/scans/${index}`, { method: 'DELETE' });
    // Later scans move up one place: shift the per-scan view settings with them.
    const shifted = {};
    Object.entries(visible).forEach(([k, v]) => { const i = +k; if (i < index) shifted[i] = v; else if (i > index) shifted[i - 1] = v; });
    visible = shifted;
    selScan = null; shownKey = ''; typed = {};
    toast(`Deleted ${name}`);
    await refreshCurrent();
    refreshJobs();
  } catch (error) { toast(error.message, true); }
}

$('jobList').addEventListener('click', (ev) => {
  const delJob = ev.target.closest('[data-del-job]');
  if (delJob) {
    const job = jobs.find((j) => j.id === delJob.dataset.delJob);
    if (job && RUNNING.has(job.id === currentId && current ? current.status : job.status)) { toast('Wait until the current step has finished', true); return; }
    if (job) deleteJob(job.id, job.name);
    return;
  }
  const del = ev.target.closest('[data-del-scan]');
  if (del) { deleteScan(+del.dataset.delScan); return; }
  const eye = ev.target.closest('[data-eye]');
  if (eye) { const i = +eye.dataset.eye; visible[i] = visible[i] === false; shownKey = ''; renderPanel(); renderViewer(); return; }
  const scan = ev.target.closest('[data-scan]');
  if (scan) { const i = +scan.dataset.scan; selScan = selScan === i ? null : i; renderPanel(); return; }
  const row = ev.target.closest('[data-id]');
  if (!row) return;
  if (row.dataset.id === currentId) { selScan = null; if (tool === 'import') tool = null; renderPanel(); }
  else { tool = null; selectJob(row.dataset.id); }
});

async function selectJob(id) {
  if (pick) endPick();
  if (cut) endCut();
  if (patch) endPatch();
  currentId = id; current = null; shownKey = ''; fittedFor = ''; visible = {}; selScan = null;
  clearContent();
  renderModelList();
  await refreshCurrent();
}

async function refreshCurrent() {
  if (!currentId) return;
  let state;
  try { state = await getJSON(`/api/jobs/${currentId}`); } catch (error) { toast(error.message, true); return; }
  const wasStatus = current?.status;
  current = state;
  if (wasStatus && wasStatus !== state.status) {
    refreshJobs();
    if (tool !== 'import' && !RUNNING.has(state.status)) tool = null;   // follow the job to its next step
    if (state.status === 'done' && wasStatus === 'fusing') { view = 'mesh'; toast('Merged mesh ready'); }
    if (state.status === 'aligned' && wasStatus === 'preparing') view = 'aligned';
    if (state.status === 'aligned' && wasStatus === 'realigning') toast('Re-alignment finished');
    if (state.status === 'done' && wasStatus === 'meshediting') toast(`Mesh updated: ${state.result?.holes_open ?? 0} opening(s). Use Fill Holes to close them.`);
    if (state.status === 'aligned' && wasStatus === 'editing' && /specks/.test(state.progress || ''))
      toast(`Edge specks removed: ${fmt(state.specks_last_run || 0)} points. Rebuild the merged mesh to see the result.`);
    if (state.error) toast(state.error, true);
  }
  if (!wasStatus) view = state.status === 'done' ? 'mesh' : 'aligned';
  renderPanel();
  if (!pick && !cut) renderViewer();
}

// ------------------------------------------------------------------ panel
function stepState(status) {
  const order = { queued: 1, preparing: 1, error: 1, aligned: 2, realigning: 2, editing: 2, fusing: 3, patching: 3, meshediting: 3, done: 4 };
  const active = order[status] || 1;
  document.querySelectorAll('#steps li').forEach((li) => {
    const n = +li.dataset.step;
    li.classList.toggle('done', n < active || (status === 'done' && n === 4));
    li.classList.toggle('active', n === active && status !== 'done');
  });
}

function scanCard(scan, i, state, busy) {
  const r = scan.report || {}, a = r.alignment || {};
  const single = state.scans.length === 1;
  const fit = i === 0 ? '<span class="fit ref">Reference</span>'
    : a.fitness === undefined ? '' : `<span class="fit ${a.poor ? 'poor' : 'good'}" title="Share of this scan's points that overlap the others after alignment">${a.poor ? 'POOR ' : ''}${(a.fitness * 100).toFixed(0)}% overlap</span>`;
  const removed = [];
  if (r.plane_points_removed) removed.push(`table −${fmt(r.plane_points_removed)} pts`);
  if (r.debris_parts_removed) removed.push(`debris −${fmt(r.debris_parts_removed)} pieces`);
  if (r.debris_points_removed) removed.push(`debris −${fmt(r.debris_points_removed)} pts`);
  if (r.outlier_points_removed) removed.push(`outliers −${fmt(r.outlier_points_removed)} pts`);
  if (r.manual_points_removed) removed.push(`<b>cut by hand −${fmt(r.manual_points_removed)} pts</b>`);
  if (r.specks_removed) removed.push(`edge specks −${fmt(r.specks_removed)} pts`);
  const kept = r.points_after_clean !== undefined ? `${fmt(r.points_after_clean)} of ${fmt(r.points)} points kept` : '';
  const on = visible[i] !== false;
  const stale = scan.needs_realign ? '<div class="meta" style="color:var(--accent2)">Points changed: press <b>Auto realign</b> when you have finished cutting.</div>' : '';
  return `<div class="scan ${a.poor ? 'poor' : ''} ${selScan === i ? 'selected' : ''}" data-pick-scan="${i}">${stale}
    <div class="row"><span class="swatch" style="background:${hex(PALETTE[i % PALETTE.length])}"></span>
      <span class="nm" title="${esc(scan.original || scan.name)}">${esc(scan.name)}</span>${fit}
      <button class="icon" data-eye="${i}" title="${on ? 'Hide' : 'Show'} in viewer">${on ? '◉' : '○'}</button></div>
    <div class="meta">${esc(r.kind || '')}${kept ? ' · ' + kept : ''}${removed.length ? '<br>' + removed.join(' · ') : ''}
      ${a.method && i > 0 ? `<br>aligned ${esc(a.method)}${a.rmse !== undefined ? `, RMS ${a.rmse.toFixed(3)} mm` : ''}${a.picked_residual !== undefined ? `, picked-point error ${a.picked_residual} mm` : ''}` : ''}</div>
    <div class="actions">
      <button class="secondary" data-cut="${i}" ${busy ? 'disabled' : ''} title="Draw loops around leftover junk (supports, putty, fixtures) to delete it">✂ Cut junk</button>
      ${r.manual_points_removed ? `<button class="secondary" data-reset="${i}" ${busy ? 'disabled' : ''} title="Undo all hand cuts on this scan">Reset cuts</button>` : ''}</div>
    ${i > 0 && !single ? `<div class="actions">
      <button class="${scan.needs_realign ? 'primary' : 'secondary'}" data-auto="${i}" ${busy ? 'disabled' : ''} title="Try automatic alignment again with more attempts">Auto realign</button>
      <button class="secondary" data-manual="${i}" ${busy ? 'disabled' : ''} title="Click 3+ matching points on this scan and the others">Manual align</button></div>` : ''}
  </div>`;
}

const TOOLS = { import: ['New Merge', 'i-import'], align: ['Alignment', 'i-align'], mesh: ['Mesh', 'i-mesh'], export: ['Export', 'i-export'] };
const autoTool = (state) => (state.status === 'done' ? 'export' : 'align');

function renderPanel() {
  const state = current;
  const t = !state ? 'import' : tool || autoTool(state);
  $('toolTitle').textContent = TOOLS[t][0];
  $('toolIcon').firstElementChild.setAttribute('href', '#' + TOOLS[t][1]);
  document.querySelectorAll('.rbtn[data-tool]').forEach((b) => b.classList.toggle('on', b.dataset.tool === t));
  $('toolImport').hidden = t !== 'import';
  $('toolJob').hidden = t === 'import' || !state;
  $('emptyState').hidden = !!state;
  $('docTitle').textContent = state ? state.name : 'No job open';
  setOverlays();
  updateRibbon();
  renderModelList();
  renderProps();
  renderStatus();
  if (!state) { stepState(''); return; }
  stepState(state.status);
  $('jobTitle').textContent = state.name;
  $('jobStatus').textContent = STATUS_LABEL[state.status] || state.status;
  $('jobStatus').className = 'badge ' + state.status;
  $('jobError').hidden = !state.error;
  $('jobError').textContent = state.error || '';
  const busy = RUNNING.has(state.status);
  $('progress').hidden = !busy;
  $('progressText').textContent = state.progress || 'Working…';
  const log = $('logText');
  const atBottom = log.scrollTop + log.clientHeight >= log.scrollHeight - 4;
  log.textContent = state.log || '';
  if (atBottom) log.scrollTop = log.scrollHeight;
  $('deleteBtn').disabled = busy;
  const aligned = !!state.voxel && state.scans.every((s) => s.transform);
  $('viewAligned').disabled = !aligned;
  $('viewMesh').disabled = !state.result;
  $('viewAligned').classList.toggle('on', view === 'aligned');
  $('viewMesh').classList.toggle('on', view === 'mesh');

  let html = '';
  if (t === 'align' && !aligned) {
    html += `<p class="empty-tool">${busy || state.status === 'queued' ? 'Cleaning and aligning the scans… the colour-coded result appears here and in the view when it is ready.' : 'The scans are not aligned yet.'}</p>`;
    if (state.status === 'error' && !state.voxel) html += '<div class="actions"><button class="primary" id="retryBtn" style="width:100%">↻ Retry clean &amp; align</button></div>';
  }
  if (t === 'mesh' && !aligned) html += '<p class="empty-tool">Clean and align the scans first; then build the merged mesh here.</p>';
  if (t === 'export' && !state.result) html += `<p class="empty-tool">No merged mesh yet. Open <b>Mesh</b> and build it${aligned ? '' : ' once the scans are aligned'}.</p>`;
  if (aligned && t === 'align') {
    const poor =state.scans.filter((s, i) => i > 0 && s.report?.alignment?.poor).length;
    html += `<div class="section"><h2>${state.scans.length > 1 ? 'Alignment' : 'Cleaned scan'}</h2>
      ${state.scans.length > 1 ? `<p>${poor ? `<b style="color:var(--bad)">${poor} scan(s) look poorly aligned.</b> ` : ''}Rotate the view and check the colours interleave cleanly with no doubled walls. Fix a scan with <i>Auto realign</i> or <i>Manual align</i>.</p>
      <div class="actions" style="display:flex;gap:6px;align-items:center">
        <button class="secondary" id="specksBtn" style="flex:1" ${busy ? 'disabled' : ''} title="On every scan: removes small bits floating off the surface, and trims the noisy strip along each scan's border where another scan also measured that surface. Nothing only one scan saw is lost. Undo per scan with Reset cuts.">🧹 Remove edge specks (all scans)</button>
        <label class="meta" title="Width of the noisy strip trimmed along each scan's border (only where another scan covers it). 0 = specks only.">trim <input id="specksTrim" type="number" step="0.1" min="0" max="10" value="${state.options?.edge_trim ?? 0.8}" style="width:52px;background:var(--bg);border:1px solid var(--line);border-radius:5px;padding:3px 5px;color:var(--text)"> mm</label></div>` : ''}
      ${state.scans.map((s, i) => scanCard(s, i, state, busy)).join('')}</div>`;
  }
  if (aligned && t === 'mesh') {
    const o = state.options || {};
    html += `<div class="section"><h2>${state.result ? 'Rebuild merged mesh' : 'Build merged mesh'}</h2>
      <label class="field">Merge method <select id="fMethod">
        <option value="auto">Auto (${state.scans.length > 1 || state.scans[0].kind !== 'mesh' ? 'blended surface' : 'keep original triangles'})</option>
        <option value="poisson">Blended single surface (Poisson)</option>
        <option value="concat">Keep original triangles (overlaps not blended)</option></select></label>
      <label class="field">Fill holes up to <span><input id="fHoles" type="number" step="0.5" min="-1" value="${o.fill_holes ?? 0}"> mm · 0 = auto (${(5 * state.voxel).toFixed(1)} mm), −1 = off</span></label>
      <label class="field">Smoothing <span><input id="fSmooth" type="number" step="1" min="0" max="50" value="${o.smooth ?? 0}"> passes (Taubin, keeps size)</span></label>
      <label class="field">Max triangles <span><input id="fMax" type="number" step="100000" min="0" value="${o.max_triangles ?? 1500000}"> 0 = no limit</span></label>
      <details><summary>Advanced</summary>
        <label class="field">Surface detail spacing <span><input id="fDetail" type="number" step="0.05" min="0" value="${o.detail ?? 0}"> mm · 0 = auto (${(state.voxel / 2).toFixed(2)})</span></label>
        <label class="field">Trim invented surface beyond <span><input id="fTrim" type="number" step="0.1" min="0" value="${o.trim ?? 0}"> mm · 0 = auto</span></label>
        <label class="field">Poisson depth <span><input id="fDepth" type="number" step="1" min="0" max="12" value="${o.depth ?? 0}"> 0 = auto</span></label>
      </details>
      <div class="note">Fuses the aligned scans into one surface, fills small holes and limits the triangle count. Leave a value at 0 to use the automatic setting for this job.</div>
      <button class="primary" id="fuseBtn" ${busy ? 'disabled' : ''}>${state.result ? 'Rebuild merged mesh' : 'Build merged mesh'}</button></div>`;
  }
  if (state.result && t === 'export') {
    const r = state.result, d = r.dimensions || [];
    html += `<div class="section"><h2>Result</h2><dl class="stats">
      <dt>Triangles</dt><dd>${fmt(r.triangles)}</dd>
      <dt>Size</dt><dd>${d.map((v) => v.toFixed(1)).join(' × ')} mm</dd>
      <dt>Parts</dt><dd>${r.parts}</dd>
      <dt>Watertight</dt><dd>${r.watertight ? 'yes' : 'no (open where never scanned)'}</dd>
      <dt>Holes</dt><dd>${r.holes_filled ?? 0} auto-filled${state.patched_holes ? `, ${state.patched_holes} patched` : ''}, ${r.holes_open ?? r.holes_left_open ?? 0} open</dd>
      ${r.small_parts_removed ? `<dt>Debris</dt><dd>${fmt(r.small_parts_removed)} pieces removed</dd>` : ''}
      </dl>
      <a class="primary" href="/api/jobs/${state.id}/files/merged.stl" download>Download merged STL</a>
      <a class="secondary" href="/api/jobs/${state.id}/files/merged.report.json" download>Download report (JSON)</a>
      <button class="secondary" id="patchBtn" ${busy || state.status !== 'done' ? 'disabled' : ''} title="Pick holes in the merged mesh and close them with a smooth patch">🩹 Patch holes${r.holes_open ? ` (${r.holes_open} open)` : ''}</button>
      <button class="secondary" id="sendBtn" ${busy ? 'disabled' : ''}>Send to CAD dashboard (port 8300)</button></div>`;
  }
  const body = $('panelBody');
  const sameJob = body.dataset.job === state.id;
  const openDetails = sameJob && body.querySelector('details')?.open;
  if (!sameJob) typed = {};
  else body.querySelectorAll('input,select').forEach((el) => { if (el.id) typed[el.id] = el.value; });
  const keep = typed;
  body.innerHTML = html;
  body.dataset.job = state.id;
  // Keep what the user typed across progress refreshes and tool switches of the same job.
  Object.entries(keep).forEach(([id, v]) => { const el = $(id); if (el) el.value = v; });
  const method = $('fMethod');
  if (method && !keep.fMethod) method.value = state.options?.fuse || 'auto';
  if (openDetails && body.querySelector('details')) body.querySelector('details').open = true;
}

let typed = {};

$('panelBody').addEventListener('click', async (ev) => {
  const t = ev.target.closest('button');
  const card = ev.target.closest('[data-pick-scan]');
  if (!t && card && current) { selScan = +card.dataset.pickScan; renderPanel(); return; }
  if (!t || !current) return;
  try {
    if (t.dataset.eye !== undefined) {
      const i = +t.dataset.eye; visible[i] = visible[i] === false; shownKey = ''; renderPanel(); renderViewer();
    } else if (t.dataset.auto !== undefined) {
      await postJSON(`/api/jobs/${current.id}/realign`, { index: +t.dataset.auto, mode: 'auto' });
      await refreshCurrent();
    } else if (t.dataset.manual !== undefined) {
      startPick(+t.dataset.manual);
    } else if (t.dataset.cut !== undefined) {
      startCut(+t.dataset.cut);
    } else if (t.dataset.reset !== undefined) {
      if (!confirm('Undo all hand cuts on this scan?')) return;
      await postJSON(`/api/jobs/${current.id}/reset/${+t.dataset.reset}`);
      await refreshCurrent();
    } else if (t.id === 'retryBtn') {
      await postJSON(`/api/jobs/${current.id}/retry`);
      await refreshCurrent();
    } else if (t.id === 'fuseBtn') {
      await postJSON(`/api/jobs/${current.id}/fuse`, {
        fuse: $('fMethod').value, fill_holes: +$('fHoles').value || 0, smooth: +$('fSmooth').value || 0,
        max_triangles: Math.round(+$('fMax').value || 0), detail: +$('fDetail').value || 0,
        trim: +$('fTrim').value || 0, depth: Math.round(+$('fDepth').value || 0),
      });
      await refreshCurrent();
    } else if (t.id === 'specksBtn') {
      await postJSON(`/api/jobs/${current.id}/specks`, { trim: Math.max(0, +$('specksTrim').value || 0) });
      await refreshCurrent();
    } else if (t.id === 'patchBtn') {
      startPatch();
    } else if (t.id === 'sendBtn') {
      await sendToCad(t);
    }
  } catch (error) { toast(error.message, true); renderPanel(); }
});

async function sendToCad(button) {
  button.disabled = true;
  const label = button.querySelector('span') || button;
  label.textContent = 'Sending…';
  try {
    const r = await postJSON(`/api/jobs/${current.id}/send-to-dashboard`);
    toast('Sent. Opening the CAD dashboard…');
    window.open(r.url, '_blank');
  } finally {
    if (button.id === 'rSend') label.textContent = 'To CAD';
    renderPanel();
  }
}

// ------------------------------------------------------------------ ribbon, model properties, status bar
function setOverlays() {
  const modal = !!(pick || cut || patch);
  $('toolbar').hidden = !current || modal;
  $('colorPill').hidden = !current || modal || view !== 'aligned' || !isAligned(current);
  document.querySelectorAll('#colorPill button').forEach((b) => b.classList.toggle('on', b.dataset.color === colorMode));
  setHints();
  updateRibbon();
  renderStrip();
}

function setHints() {
  const rows = cut ? cutHints()
    : pick ? [['Pick point', 'Left-click'], ['Rotate', 'Left-drag'], ['Move', 'Wheel-drag / Right-drag'], ['Cancel', 'Esc']]
    : patch ? [['Select hole', 'Left-click a dot'], ['Rotate', 'Left-drag'], ['Move', 'Wheel-drag / Right-drag'], ['Cancel', 'Esc']]
    : current ? [['Rotate', 'Left-drag'], ['Move', 'Wheel-drag / Right-drag'], ['Zoom', 'Wheel'], ['Fit view', 'F / Space']] : [];
  $('hints').innerHTML = rows.map(([a, b]) => `<div><span>${a}:</span> ${b}</div>`).join('');
}

function updateRibbon() {
  const s = current, busy = !!s && RUNNING.has(s.status), aligned = isAligned(s), multi = !!s && s.scans.length > 1;
  const modal = !!(pick || cut || patch);
  const set = (id, off) => { $(id).disabled = !!off; };
  set('rAlign', !s); set('rMesh', !s); set('rExport', !s);
  set('rAuto', !aligned || !multi || busy || modal);
  set('rManual', !aligned || !multi || busy || modal);
  set('rCut', (!aligned && !s?.result) || busy || modal);
  set('rSpecks', !aligned || !multi || busy || modal);
  set('rHoles', !s?.result || s.status !== 'done' || modal);
  set('rSmooth', !s?.result || s.status !== 'done' || modal);
  set('rEven', !s?.result || s.status !== 'done' || modal);
  const lastEdit = s?.mesh_history?.at(-1);
  set('rUndo', !lastEdit || s.status !== 'done' || modal);
  $('rUndo').title = lastEdit ? `Undo ${lastEdit.label} (Ctrl+Z)` : 'Nothing to undo';
  set('rSend', !s?.result || busy);
}

// The scan a ribbon command acts on: the one selected in the Model list.
function targetScan(needsNonReference) {
  const n = current.scans.length;
  if (selScan !== null && (!needsNonReference || selScan > 0)) return selScan;
  if (needsNonReference && n === 2) return 1;
  if (!needsNonReference && n === 1) return 0;
  toast(needsNonReference ? 'Select a scan (not the reference) in the Model list first' : 'Select a scan in the Model list first', true);
  return null;
}

function renderProps() {
  const s = current, dl = $('props');
  const rows = [];
  if (!s) rows.push(['Jobs', jobs.length]);
  else if (selScan !== null && s.scans[selScan]) {
    const scan = s.scans[selScan], r = scan.report || {}, a = r.alignment || {};
    rows.push(['Scan', scan.name], ['File', scan.original || scan.name], ['Type', r.kind || '—']);
    if (r.points !== undefined) rows.push(['Points', fmt(r.points)]);
    if (r.points_after_clean !== undefined) rows.push(['Kept', fmt(r.points_after_clean)]);
    if (selScan === 0 && s.scans.length > 1) rows.push(['Role', 'Reference']);
    if (a.fitness !== undefined && selScan > 0) rows.push(['Overlap', `${(a.fitness * 100).toFixed(0)}%${a.poor ? ' (poor)' : ''}`]);
    if (a.rmse !== undefined && selScan > 0) rows.push(['RMS', `${a.rmse.toFixed(3)} mm`]);
    if (a.method && selScan > 0) rows.push(['Aligned', a.method]);
    if (r.manual_points_removed) rows.push(['Cut by hand', `${fmt(r.manual_points_removed)} pts`]);
  } else {
    rows.push(['Job', s.name], ['Status', STATUS_LABEL[s.status] || s.status], ['Scans', s.scans.length]);
    if (s.voxel) rows.push(['Resolution', `${(+s.voxel).toFixed(2)} mm`]);
    const pts = s.scans.reduce((n, x) => n + (x.report?.points_after_clean || 0), 0);
    if (pts) rows.push(['Points', fmt(pts)]);
    if (s.result) {
      const d = s.result.dimensions || [];
      rows.push(['Triangles', fmt(s.result.triangles)], ['Size', `${d.map((v) => v.toFixed(1)).join(' × ')} mm`],
        ['Watertight', s.result.watertight ? 'Yes' : 'No']);
    }
  }
  dl.innerHTML = rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd title="${esc(v)}">${esc(v)}</dd>`).join('');
}

function renderStatus() {
  const s = current;
  $('statusText').textContent = !s ? 'Ready' : RUNNING.has(s.status) ? (s.progress || 'Working…')
    : s.status === 'error' ? 'Error: ' + (s.error || 'see log') : `${s.name}: ${STATUS_LABEL[s.status] || s.status}`;
}

document.querySelectorAll('[data-tool]').forEach((b) => b.addEventListener('click', () => {
  tool = b.dataset.tool;
  // Make sure the tool panel is visible (it may have been collapsed with the › tab).
  if ($('main').classList.contains('hide-right')) $('toggleRight').click();
  if (tool === 'import') {
    selScan = null;
    renderPanel();
    fileInput.click();   // straight to choosing scan files; the form stays open for options
    return;
  }
  renderPanel();
}));
$('rAuto').addEventListener('click', async () => {
  const i = targetScan(true); if (i === null) return;
  tool = 'align';
  try { await postJSON(`/api/jobs/${current.id}/realign`, { index: i, mode: 'auto' }); await refreshCurrent(); }
  catch (error) { toast(error.message, true); }
});
$('rManual').addEventListener('click', () => { const i = targetScan(true); if (i !== null) { tool = 'align'; renderPanel(); startPick(i); } });
$('rCut').addEventListener('click', () => beginSelection('lasso'));
$('rSpecks').addEventListener('click', async () => {
  tool = 'align';
  const trim = $('specksTrim') ? +$('specksTrim').value : (current.options?.edge_trim ?? 0.8);
  try { await postJSON(`/api/jobs/${current.id}/specks`, { trim: Math.max(0, trim || 0) }); await refreshCurrent(); }
  catch (error) { toast(error.message, true); }
});
$('rHoles').addEventListener('click', () => { tool = 'export'; renderPanel(); startPatch(); });
async function undoMeshEdit() {
  const s = current, lastEdit = s?.mesh_history?.at(-1);
  if (!lastEdit || s.status !== 'done' || pick || cut || patch) return;
  try {
    await postJSON(`/api/jobs/${s.id}/mesh-undo`);
    view = 'mesh';
    toast(`Undoing ${lastEdit.label}…`);
    await refreshCurrent();
  } catch (error) { toast(error.message, true); }
}
$('rUndo').addEventListener('click', undoMeshEdit);
window.addEventListener('keydown', (e) => {
  if (!(e.ctrlKey || e.metaKey) || (e.key !== 'z' && e.key !== 'Z') || e.shiftKey) return;
  if (pick || cut || patch || !$('projects').hidden) return;   // selection tools have their own Ctrl+Z
  if (/^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement?.tagName || '')) return;
  e.preventDefault();
  undoMeshEdit();
});
$('rEven').addEventListener('click', async () => {
  view = 'mesh';
  await beginSelection('brush');
  if (cut) toast('Paint the bumpy edge red, then click ▭ Even red in the bar below');
});
$('rSmooth').addEventListener('click', async () => {
  view = 'mesh';                       // smoothing works on the merged mesh
  await beginSelection('brush');
  if (cut) toast('Paint the area red, then in the bar below: ▭ Even red for bumpy edges (keeps them sharp), 〰 Smooth red for rough patches');
});
$('rSend').addEventListener('click', (ev) => sendToCad(ev.currentTarget).catch((error) => toast(error.message, true)));
$('rFull').addEventListener('click', () => {
  if (document.fullscreenElement) document.exitFullscreen(); else document.documentElement.requestFullscreen?.();
});
$('colorPill').addEventListener('click', (ev) => {
  const b = ev.target.closest('[data-color]');
  if (!b || b.dataset.color === colorMode) return;
  colorMode = b.dataset.color; shownKey = ''; setOverlays(); renderViewer();
});
$('toggleLeft').addEventListener('click', () => {
  const hidden = $('main').classList.toggle('hide-left');
  $('toggleLeft').textContent = hidden ? '›' : '‹';
});
$('toggleRight').addEventListener('click', () => {
  const hidden = $('main').classList.toggle('hide-right');
  $('toggleRight').textContent = hidden ? '‹' : '›';
});

// Right-hand strip: standard views.
function setView(direction) {
  const d = new THREE.Vector3(...direction).normalize();
  camera.up.set(0, 1, 0);
  camera.position.copy(controls.target).add(d);
  fitView();
}
$('sFit').addEventListener('click', fitView);
document.querySelectorAll('#strip [data-view]').forEach((b) => b.addEventListener('click', () => setView({
  front: [0, 0, 1], top: [0, 1, 0.0001], right: [1, 0, 0], iso: [1, 0.8, 1.2],
}[b.dataset.view])));

$('deleteBtn').addEventListener('click', () => { if (current) deleteJob(current.id, current.name); });

// ------------------------------------------------------------------ viewer modes
$('fitBtn').addEventListener('click', fitView);
$('viewAligned').addEventListener('click', () => { view = 'aligned'; shownKey = ''; renderPanel(); renderViewer(); });
$('viewMesh').addEventListener('click', () => { view = 'mesh'; shownKey = ''; renderPanel(); renderViewer(); });

async function renderViewer() {
  const state = current;
  if (!state || pick || cut) return;  // (patch mode keeps showing the mesh)
  const aligned = !!state.voxel && state.scans.every((s) => s.transform);
  const mode = view === 'mesh' && state.result ? 'mesh' : aligned ? 'aligned' : 'none';
  const key = mode === 'mesh' ? `${state.id}/mesh/${state.result.triangles}/${state.fusion?.points}/${state.updated}`
    : mode === 'aligned' ? `${state.id}/aligned/${JSON.stringify(state.scans.map((s) => [s.transform, s.preview_version]))}/${JSON.stringify(visible)}/${colorMode}` : `${state.id}/none`;
  if (key === shownKey) return;
  if (mode === 'mesh' && RUNNING.has(state.status) && shownKey.includes('/mesh/')) return;
  shownKey = key;
  const id = state.id;
  try {
    const group = new THREE.Group();
    if (mode === 'aligned') {
      for (let i = 0; i < state.scans.length; i++) {
        if (visible[i] === false) continue;
        const points = makePoints(await preview(id, i), scanColour(i));
        points.matrixAutoUpdate = false;
        points.matrix.copy(matrixOf(state.scans[i].transform));
        group.add(points);
      }
    } else if (mode === 'mesh') {
      const buffer = await (await api(`/api/jobs/${id}/files/preview.stl?t=${state.updated}`)).arrayBuffer();
      const geometry = new STLLoader().parse(buffer);
      // Outside blue; inside amber, so openings (never-scanned areas) stand out.
      group.add(new THREE.Mesh(geometry, new THREE.MeshStandardMaterial({ color: 0x1f6fd1, roughness: 0.5, metalness: 0.05 })));
      group.add(new THREE.Mesh(geometry, new THREE.MeshStandardMaterial({ color: 0xb87a3a, roughness: 0.8, side: THREE.BackSide })));
    }
    if (shownKey !== key || currentId !== id || pick || cut) { if (pick || cut) shownKey = ''; return; } // superseded while loading
    clearContent();
    content.add(group);
    const fitKey = `${id}/${mode}`;
    if (fittedFor !== fitKey) { fitView(); fittedFor = fitKey; }
    captureThumbnail(id, key);
  } catch (error) {
    shownKey = '';
    toast(`Viewer: ${error.message}`, true);
  }
}

// ------------------------------------------------------------------ manual alignment (point picking)
const raycaster = new THREE.Raycaster();
let downAt = null;
renderer.domElement.addEventListener('pointerdown', (e) => { downAt = [e.clientX, e.clientY]; });
renderer.domElement.addEventListener('pointerup', (e) => {
  if (!pick || !downAt || e.button !== 0) return;
  if (Math.hypot(e.clientX - downAt[0], e.clientY - downAt[1]) > 5) return; // that was an orbit drag
  const rect = renderer.domElement.getBoundingClientRect();
  const ndc = new THREE.Vector2(((e.clientX - rect.left) / rect.width) * 2 - 1, -((e.clientY - rect.top) / rect.height) * 2 + 1);
  raycaster.setFromCamera(ndc, camera);
  raycaster.params.Points.threshold = pick.threshold;
  scene.updateMatrixWorld(true);
  const hits = raycaster.intersectObjects([...pick.refObjects, pick.scanObject], false);
  if (!hits.length) return;
  const hit = hits[0];
  if (hit.object === pick.scanObject) {
    const local = pick.scanGroup.worldToLocal(hit.point.clone());
    pick.src.push(local.toArray());
    pick.order.push('src');
    pick.srcMarkers.push(addMarker(pick.scanGroup, local, pick.src.length));
  } else {
    pick.ref.push(hit.point.toArray());
    pick.order.push('ref');
    pick.refMarkers.push(addMarker(content, hit.point, pick.ref.length));
  }
  renderPickbar();
});

function addMarker(parent, position, number) {
  const colour = PICK_COLORS[(number - 1) % PICK_COLORS.length];
  const marker = new THREE.Group();
  marker.position.copy(position);
  const sphere = new THREE.Mesh(new THREE.SphereGeometry(pick.markerSize, 16, 12), new THREE.MeshBasicMaterial({ color: colour, depthTest: false }));
  sphere.renderOrder = 10;
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 64;
  const g = canvas.getContext('2d');
  g.fillStyle = colour; g.beginPath(); g.arc(32, 32, 28, 0, Math.PI * 2); g.fill();
  g.fillStyle = '#111'; g.font = 'bold 34px Segoe UI, sans-serif'; g.textAlign = 'center'; g.textBaseline = 'middle';
  g.fillText(String(number), 32, 34);
  const label = new THREE.Sprite(new THREE.SpriteMaterial({ map: new THREE.CanvasTexture(canvas), depthTest: false }));
  label.scale.setScalar(pick.markerSize * 4);
  label.position.set(0, pick.markerSize * 3, 0);
  label.renderOrder = 11;
  marker.add(sphere, label);
  parent.add(marker);
  return marker;
}

async function startPick(index) {
  const state = current;
  const id = state.id;
  try {
    const group = new THREE.Group();
    const refObjects = [];
    for (let j = 0; j < state.scans.length; j++) {
      if (j === index) continue;
      const points = makePoints(await preview(id, j), REFERENCE_GREY);
      points.matrixAutoUpdate = false;
      points.matrix.copy(matrixOf(state.scans[j].transform));
      group.add(points);
      refObjects.push(points);
    }
    const scanObject = makePoints(await preview(id, index), PALETTE[index % PALETTE.length], 2.5);
    const scanGroup = new THREE.Group();
    scanGroup.matrixAutoUpdate = false;
    scanGroup.add(scanObject);
    clearContent();
    content.add(group, scanGroup);
    scene.updateMatrixWorld(true);
    const refBox = new THREE.Box3().setFromObject(group);
    const base = matrixOf(state.scans[index].transform);
    const scanBox = scanObject.geometry.boundingBox ?? (scanObject.geometry.computeBoundingBox(), scanObject.geometry.boundingBox);
    const worldBox = scanBox.clone().applyMatrix4(base);
    const refSize = refBox.getSize(new THREE.Vector3()), scanSize = worldBox.getSize(new THREE.Vector3());
    const diagonal = Math.max(refSize.length(), scanSize.length());
    pick = {
      index, refObjects, scanObject, scanGroup, base, src: [], ref: [], order: [], srcMarkers: [], refMarkers: [],
      rotation: new THREE.Matrix4(), centre: worldBox.getCenter(new THREE.Vector3()),
      offset: refBox.getCenter(new THREE.Vector3()).add(new THREE.Vector3((refSize.x + scanSize.x) / 2 * 1.15 + diagonal * 0.05, 0, 0)),
      threshold: Math.max(state.voxel * 1.5, diagonal * 0.002), markerSize: diagonal * 0.008, name: state.scans[index].name,
    };
    updateScanMatrix();
    fitView();
    fittedFor = '';
    setOverlays();
    renderPickbar();
  } catch (error) { toast(error.message, true); pick = null; }
}

function updateScanMatrix() {
  // display = translate(offset) · rotation · translate(-centre) · scanTransform
  const m = new THREE.Matrix4().makeTranslation(pick.offset.x, pick.offset.y, pick.offset.z)
    .multiply(pick.rotation)
    .multiply(new THREE.Matrix4().makeTranslation(-pick.centre.x, -pick.centre.y, -pick.centre.z))
    .multiply(pick.base);
  pick.scanGroup.matrix.copy(m);
  pick.scanGroup.matrixWorldNeedsUpdate = true;
}

function renderPickbar() {
  const bar = $('pickbar');
  if (!pick) { bar.hidden = true; return; }
  const nr = pick.ref.length, ns = pick.src.length;
  const ready = nr >= 3 && nr === ns;
  const next = nr <= ns
    ? `Click point <b>${nr + 1}</b> on the <b>grey reference</b>`
    : `Click the <b>same spot ${nr}</b> on the <b>coloured scan</b>`;
  bar.hidden = false;
  bar.innerHTML = `
    <div class="msg">Manual align <b>${esc(pick.name)}</b> · ${next}<br>
      <small style="color:var(--muted)">Pairs: ${Math.min(nr, ns)} (need 3+, spread far apart on distinct features). Drag to orbit, right-drag to pan.</small></div>
    <div class="group">Turn scan <button class="secondary" data-rot="x">X 90°</button><button class="secondary" data-rot="y">Y 90°</button><button class="secondary" data-rot="z">Z 90°</button></div>
    <button class="secondary" data-act="undo" ${pick.order.length ? '' : 'disabled'}>Undo</button>
    <button class="secondary" data-act="cancel">Cancel</button>
    <button class="primary" data-act="apply" ${ready ? '' : 'disabled'}>Align from ${Math.min(nr, ns)} pair${Math.min(nr, ns) === 1 ? '' : 's'}</button>`;
}

$('pickbar').addEventListener('click', async (ev) => {
  const t = ev.target.closest('button');
  if (!t || !pick) return;
  if (t.dataset.rot) {
    const axis = { x: new THREE.Vector3(1, 0, 0), y: new THREE.Vector3(0, 1, 0), z: new THREE.Vector3(0, 0, 1) }[t.dataset.rot];
    pick.rotation.premultiply(new THREE.Matrix4().makeRotationAxis(axis, Math.PI / 2));
    updateScanMatrix();
  } else if (t.dataset.act === 'undo') {
    const last = pick.order.pop();
    const marker = last === 'src' ? (pick.src.pop(), pick.srcMarkers.pop()) : (pick.ref.pop(), pick.refMarkers.pop());
    marker.parent.remove(marker);
    renderPickbar();
  } else if (t.dataset.act === 'cancel') {
    endPick();
  } else if (t.dataset.act === 'apply') {
    const index = pick.index, source = pick.src, reference = pick.ref;
    try {
      t.disabled = true;
      await postJSON(`/api/jobs/${current.id}/realign`, { index, mode: 'manual', source_points: source, reference_points: reference });
      endPick();
      await refreshCurrent();
    } catch (error) { toast(error.message, true); t.disabled = false; }
  }
});

function endPick() {
  pick = null;
  $('pickbar').hidden = true;
  setOverlays();
  shownKey = ''; fittedFor = '';
  clearContent();
  renderViewer();
}
window.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && pick) endPick();
  if (e.key === 'Escape' && patch) endPatch();
  const typing = /^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement?.tagName || '');
  if (cut) return;   // the selection tools have their own keys (see below)
  if (e.key === 'Delete' && !cut && !pick && !patch && !typing && selScan !== null && $('projects').hidden) { deleteScan(selScan); e.preventDefault(); }
  if ((e.key === 'f' || e.key === 'F' || e.key === ' ') && !typing && !e.ctrlKey && !e.metaKey && current) {
    if (e.key === ' ' && document.activeElement?.tagName === 'BUTTON') return;
    fitView(); e.preventDefault();
  }
});

// ------------------------------------------------------------------ selection tools (scan points and merged mesh)
// One editing session at a time (`cut`): the points of one scan, or the triangles of the merged
// mesh (each triangle is selected by its centre). Tools on the right strip: polygon, lasso,
// brush, invert, delete. Ctrl + select removes from the selection. Every action is a step; undo
// drops the last one and the result is recomputed from the steps, so it is always exact.
const lasso = document.createElement('canvas');
lasso.className = 'lasso';
viewer.appendChild(lasso);
const lassoCtx = lasso.getContext('2d');
let drawing = null;        // lasso or brush stroke in progress
let polygon = null;        // polygon being clicked: { pts, removing }
let hover = null;          // cursor position over the view (brush ring, polygon rubber band)
let selectTool = 'lasso';  // 'navigate' | 'polygon' | 'lasso' | 'brush'
let brushRadius = 24;      // px
let visibleOnly = true;    // select only the surface in front, not through the part
const SEL_RED = [1, 0.15, 0.15];

function sizeLasso() {
  lasso.width = viewer.clientWidth; lasso.height = viewer.clientHeight;
  drawOverlay();
}
new ResizeObserver(sizeLasso).observe(viewer);

function insidePolygon(x, y, poly, box) {
  if (x < box[0] || x > box[2] || y < box[1] || y > box[3]) return false;
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i], [xj, yj] = poly[j];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}
function polygonBox(poly) {
  const xs = poly.map((p) => p[0]), ys = poly.map((p) => p[1]);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

// --- what is on screen and in front: one depth render of the edited object, read back once
const depthTarget = new THREE.WebGLRenderTarget(1, 1);
const DEPTH_FRAGMENT = `
  void main() {
    float v = floor(gl_FragCoord.z * 16777215.0);
    float r = floor(v / 65536.0);
    float g = floor((v - r * 65536.0) / 256.0);
    float b = v - r * 65536.0 - g * 256.0;
    gl_FragColor = vec4(r, g, b, 255.0) / 255.0;
  }`;
const depthMeshMaterial = new THREE.ShaderMaterial({
  vertexShader: 'void main() { gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
  fragmentShader: DEPTH_FRAGMENT, side: THREE.DoubleSide });
const depthPointsMaterial = new THREE.ShaderMaterial({
  uniforms: { size: { value: 3 } },
  vertexShader: 'uniform float size; void main() { gl_PointSize = size; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
  fragmentShader: DEPTH_FRAGMENT });

function depthSnapshot() {
  const size = renderer.getDrawingBufferSize(new THREE.Vector2());
  const w = size.x, h = size.y;
  depthTarget.setSize(w, h);
  const hidden = [], swapped = [];
  content.traverse((o) => {
    if (!(o.isMesh || o.isPoints)) return;
    if (!cut.targets.includes(o)) { if (o.visible) { o.visible = false; hidden.push(o); } return; }
    swapped.push([o, o.material]);
    o.material = o.isPoints ? depthPointsMaterial : depthMeshMaterial;
  });
  depthPointsMaterial.uniforms.size.value = 3 * renderer.getPixelRatio();
  const holesShown = holeGroup.visible;
  holeGroup.visible = false;
  const clear = renderer.getClearColor(new THREE.Color()), alpha = renderer.getClearAlpha();
  renderer.setRenderTarget(depthTarget);
  renderer.setClearColor(0xffffff, 1);
  renderer.clear();
  renderer.render(scene, camera);
  const buffer = new Uint8Array(w * h * 4);
  renderer.readRenderTargetPixels(depthTarget, 0, 0, w, h, buffer);
  renderer.setRenderTarget(null);
  renderer.setClearColor(clear, alpha);
  swapped.forEach(([o, m]) => { o.material = m; });
  hidden.forEach((o) => { o.visible = true; });
  holeGroup.visible = holesShown;
  return { buffer, w, h, ratio: w / Math.max(1, renderer.domElement.clientWidth) };
}

// Screen position of every selectable item (not deleted, on screen, and in front if visibleOnly).
function projectItems() {
  camera.updateMatrixWorld();
  const m = camera.projectionMatrix.clone().multiply(camera.matrixWorldInverse).multiply(cut.matrix).elements;
  const n = cut.n, p = cut.pos, w = lasso.width, h = lasso.height;
  const sx = new Float32Array(n), sy = new Float32Array(n), ok = new Uint8Array(n);
  const depth = visibleOnly ? depthSnapshot() : null;
  const near = camera.near, far = camera.far;
  const linear = (d) => (near * far) / (far - d * (far - near));
  for (let i = 0; i < n; i++) {
    if (cut.deleted[i]) continue;
    const x = p[i * 3], y = p[i * 3 + 1], z = p[i * 3 + 2];
    const cw = m[3] * x + m[7] * y + m[11] * z + m[15];
    if (cw <= 1e-9) continue;
    const nx = (m[0] * x + m[4] * y + m[8] * z + m[12]) / cw;
    const ny = (m[1] * x + m[5] * y + m[9] * z + m[13]) / cw;
    if (nx < -1 || nx > 1 || ny < -1 || ny > 1) continue;
    const px = (nx + 1) * 0.5 * w, py = (1 - ny) * 0.5 * h;
    if (depth) {
      const nz = (m[2] * x + m[6] * y + m[10] * z + m[14]) / cw;
      const bx = Math.min(depth.w - 1, Math.max(0, Math.floor(px * depth.ratio)));
      const by = Math.min(depth.h - 1, Math.max(0, Math.floor((h - py) * depth.ratio)));
      const k = (by * depth.w + bx) * 4, b = depth.buffer;
      const front = linear((b[k] * 65536 + b[k + 1] * 256 + b[k + 2]) / 16777215);
      const mine = linear(nz * 0.5 + 0.5);
      if (mine > front + Math.max(cut.tolerance, mine * 0.003)) continue;   // hidden behind the surface
    }
    sx[i] = px; sy[i] = py; ok[i] = 1;
  }
  return { sx, sy, ok };
}

function markShape(test, removing) {
  const { sx, sy, ok } = projectItems();
  const hits = [];
  for (let i = 0; i < cut.n; i++) if (ok[i] && test(sx[i], sy[i])) hits.push(i);
  if (!hits.length) {
    toast('Nothing selectable inside that shape' + (visibleOnly ? ' (only the visible surface is selected)' : ''));
    return;
  }
  cut.steps.push({ mark: Uint32Array.from(hits), remove: removing });
  recomputeCut();
}

function brushAt(point) {
  const { sx, sy, ok } = drawing.proj, r2 = brushRadius * brushRadius, hit = drawing.hit;
  let changed = false;
  for (let i = 0; i < cut.n; i++) {
    if (!ok[i] || hit[i]) continue;
    const dx = sx[i] - point[0], dy = sy[i] - point[1];
    if (dx * dx + dy * dy <= r2) { hit[i] = 1; drawing.list.push(i); paintItem(i, !drawing.removing); changed = true; }
  }
  if (changed) cut.colourAttr.needsUpdate = true;
}

// Points of this scan farther than `gap` from every other scan: things only this scan saw,
// such as the supports it stood on. Isolated specks are left alone (minimum cluster size).
function onlyThisScan(gap) {
  const key = gap.toFixed(3);
  if (cut.uniqueCache[key]) return cut.uniqueCache[key];
  const cellKey = (x, y, z) => (x + 50000) * 1e10 + (y + 50000) * 1e5 + (z + 50000);
  const grid = new Map();
  const world = new THREE.Vector3();
  const others = [];
  for (const { data, matrix } of cut.others) {
    for (let i = 0; i < data.length; i += 6) {
      world.set(data[i], data[i + 1], data[i + 2]).applyMatrix4(matrix);
      const k = cellKey(Math.floor(world.x / gap), Math.floor(world.y / gap), Math.floor(world.z / gap));
      let list = grid.get(k);
      if (!list) grid.set(k, (list = []));
      list.push(others.length);
      others.push(world.x, world.y, world.z);
    }
  }
  const n = cut.n, d = cut.data, unique = new Uint8Array(n), gap2 = gap * gap;
  const own = new Float32Array(n * 3);
  const distance = new Float32Array(n);   // to the nearest other-scan point, capped at gap
  for (let i = 0; i < n; i++) {
    world.set(d[i * 6], d[i * 6 + 1], d[i * 6 + 2]).applyMatrix4(cut.matrix);
    own[i * 3] = world.x; own[i * 3 + 1] = world.y; own[i * 3 + 2] = world.z;
    const cx = Math.floor(world.x / gap), cy = Math.floor(world.y / gap), cz = Math.floor(world.z / gap);
    let best = gap2;
    for (let a = -1; a <= 1; a++) for (let b = -1; b <= 1; b++) for (let c = -1; c <= 1; c++) {
      const list = grid.get(cellKey(cx + a, cy + b, cz + c));
      if (!list) continue;
      for (const o of list) {
        const dx = others[o] - world.x, dy = others[o + 1] - world.y, dz = others[o + 2] - world.z;
        const q = dx * dx + dy * dy + dz * dz;
        if (q < best) best = q;
      }
    }
    distance[i] = Math.sqrt(best);
    if (best >= gap2) unique[i] = 1;
  }
  // Keep only clusters of unique points big enough to be an object (connected through cells).
  const cell = 2 * gap, parent = new Map(), members = new Map();
  const find = (k) => { while (parent.get(k) !== k) { parent.set(k, parent.get(parent.get(k))); k = parent.get(k); } return k; };
  for (let i = 0; i < n; i++) if (unique[i]) {
    const k = cellKey(Math.floor(own[i * 3] / cell), Math.floor(own[i * 3 + 1] / cell), Math.floor(own[i * 3 + 2] / cell));
    if (!parent.has(k)) parent.set(k, k);
    (members.get(k) || members.set(k, []).get(k)).push(i);
  }
  for (const k of parent.keys()) {
    const z = k % 1e5, y = Math.floor(k / 1e5) % 1e5, x = Math.floor(k / 1e10);
    for (let a = -1; a <= 1; a++) for (let b = -1; b <= 1; b++) for (let c = -1; c <= 1; c++) {
      const other = (x + a) * 1e10 + (y + b) * 1e5 + (z + c);
      if (other !== k && parent.has(other)) { const ra = find(k), rb = find(other); if (ra !== rb) parent.set(ra, rb); }
    }
  }
  const size = new Map();
  for (const [k, list] of members) { const r = find(k); size.set(r, (size.get(r) || 0) + list.length); }
  // Supports and putty are compact lumps. A big region only this scan saw is far more likely to
  // be real surface the other scans missed, so it is left alone (the user can loop it).
  const minimum = Math.max(60, Math.round(n * 0.002)), maximum = Math.round(n * 0.10);
  const skipped = new Set(), blocked = new Uint8Array(n);
  for (const [k, list] of members) {
    const s = size.get(find(k));
    if (s > maximum) { skipped.add(find(k)); for (const i of list) blocked[i] = 1; }
    if (s < minimum || s > maximum) for (const i of list) unique[i] = 0;
  }
  cut.skippedLarge = skipped.size;
  // Grow each found object down to where it meets the part (hysteresis): follow neighbouring
  // points while they stay off the other scans' surface (farther than the alignment noise).
  // This takes the support's stub too, but stops on surface the other scans also saw.
  const low = Math.min(cut.lowGap, gap * 0.6), step = cut.spacing * 2.5, step2 = step * step;
  const near = new Map();
  for (let i = 0; i < n; i++) {
    const k = cellKey(Math.floor(own[i * 3] / step), Math.floor(own[i * 3 + 1] / step), Math.floor(own[i * 3 + 2] / step));
    (near.get(k) || near.set(k, []).get(k)).push(i);
  }
  // A stub is about `gap` tall (seeds start that far from the surface), so growth is capped.
  const hops = new Uint16Array(n), maxHops = Math.ceil((2 * gap) / step) + 2;
  const queue = [];
  for (let i = 0; i < n; i++) if (unique[i]) queue.push(i);
  for (let head = 0; head < queue.length; head++) {   // breadth-first, so hops = distance
    const i = queue[head];
    if (hops[i] >= maxHops) continue;
    const cx = Math.floor(own[i * 3] / step), cy = Math.floor(own[i * 3 + 1] / step), cz = Math.floor(own[i * 3 + 2] / step);
    for (let a = -1; a <= 1; a++) for (let b = -1; b <= 1; b++) for (let c = -1; c <= 1; c++) {
      const list = near.get(cellKey(cx + a, cy + b, cz + c));
      if (!list) continue;
      for (const j of list) {
        if (unique[j] || blocked[j] || distance[j] <= low) continue;
        const dx = own[j * 3] - own[i * 3], dy = own[j * 3 + 1] - own[i * 3 + 1], dz = own[j * 3 + 2] - own[i * 3 + 2];
        if (dx * dx + dy * dy + dz * dz <= step2) { unique[j] = 1; hops[j] = hops[i] + 1; queue.push(j); }
      }
    }
  }
  return (cut.uniqueCache[key] = unique);
}


function autoMark() {
  const gap = +($('autoGap')?.value) || cut.autoGap;
  if (!cut.others?.length) { toast('Auto-mark needs at least two scans', true); return; }
  cut.autoGap = gap;
  cut.steps.push({ auto: gap });
  recomputeCut();
  const large = cut.skippedLarge ? ` Left ${cut.skippedLarge} large region(s) alone: only this scan saw them, but they are big enough to be real surface - select them by hand if they are junk.` : '';
  if (!cut.markedCount) toast(`No compact junk found (farther than ${gap} mm from the other scans).${large}`);
  else toast(`Marked ${fmt(cut.markedCount)} points. Check the red, Ctrl+select anything real to unmark it, then Delete.${large}`);
}

function recomputeCut() {
  const n = cut.n, deleted = new Uint8Array(n), marked = new Uint8Array(n);
  for (const step of cut.steps) {
    if (step.mark) {
      const v = step.remove ? 0 : 1;
      for (const i of step.mark) if (!deleted[i]) marked[i] = v;
    } else if (step.invert) {
      for (let i = 0; i < n; i++) if (!deleted[i]) marked[i] ^= 1;
    } else if (step.clear) {
      marked.fill(0);
    } else if (step.auto) {
      const unique = onlyThisScan(step.auto);
      for (let i = 0; i < n; i++) if (unique[i] && !deleted[i]) marked[i] = 1;
    } else if (step.delete) {
      for (let i = 0; i < n; i++) if (marked[i]) { deleted[i] = 1; marked[i] = 0; }
    }
  }
  cut.deleted = deleted; cut.marked = marked;
  let nDeleted = 0, nMarked = 0;
  for (let i = 0; i < n; i++) { if (deleted[i]) nDeleted++; else if (marked[i]) nMarked++; }
  cut.deletedCount = nDeleted; cut.markedCount = nMarked;
  paintAll();
  renderCutbar();
  renderStrip();
}

// Colours / visibility. Points: one vertex each. Mesh: three vertices per triangle (non-indexed).
function paintItem(i, on) {
  const per = cut.kind === 'mesh' ? 9 : 3, o = i * per, c = cut.colourAttr.array, base = cut.baseColour;
  for (let k = 0; k < per; k += 3) {
    if (on) { c[o + k] = SEL_RED[0]; c[o + k + 1] = SEL_RED[1]; c[o + k + 2] = SEL_RED[2]; }
    else { c[o + k] = base[o + k]; c[o + k + 1] = base[o + k + 1]; c[o + k + 2] = base[o + k + 2]; }
  }
}

function paintAll() {
  const mesh = cut.kind === 'mesh', per = mesh ? 9 : 3;
  const p = cut.positionAttr.array, bp = cut.basePosition;
  for (let i = 0; i < cut.n; i++) {
    const o = i * per;
    if (cut.deleted[i]) {
      if (mesh) {   // collapse the triangle onto one corner: nothing is drawn
        for (let k = 3; k < 9; k += 3) { p[o + k] = bp[o]; p[o + k + 1] = bp[o + 1]; p[o + k + 2] = bp[o + 2]; }
        p[o] = bp[o]; p[o + 1] = bp[o + 1]; p[o + 2] = bp[o + 2];
      } else p[o] = NaN;   // NaN = point not drawn
      continue;
    }
    for (let k = 0; k < per; k++) p[o + k] = bp[o + k];
    paintItem(i, cut.marked[i] === 1);
  }
  cut.colourAttr.needsUpdate = true;
  cut.positionAttr.needsUpdate = true;
}

function deleteMarked() { if (cut?.markedCount) { cut.steps.push({ delete: true }); recomputeCut(); } }
function invertMarked() { if (cut) { cut.steps.push({ invert: true }); recomputeCut(); } }
function clearMarked() { if (cut?.markedCount) { cut.steps.push({ clear: true }); recomputeCut(); } }
function undoCut() { if (cut?.steps.length) { cut.steps.pop(); recomputeCut(); } }

// Auto-mark distances from how well the scans line up: seeds must be clearly off the other
// scans (6x alignment RMS); growth stops at surface within 2.5x RMS of the other scans.
function autoGaps(state) {
  const rms = Math.max(0.05, ...state.scans.map((s) => s.report?.alignment?.rmse || 0));
  const gap = Math.min(3, Math.max(1, Math.round(6 * rms * 10) / 10));
  return { autoGap: gap, lowGap: Math.max(0.3, 2.5 * rms) };
}

async function startCut(index) {
  const state = current;
  if (cut) endCut();
  try {
    const data = await preview(state.id, index);
    const group = new THREE.Group();
    const others = [];
    for (let j = 0; j < state.scans.length; j++) {
      if (j === index) continue;
      const otherData = await preview(state.id, j);
      const other = makePoints(otherData, [0.32, 0.35, 0.4], 1);
      other.matrixAutoUpdate = false;
      other.matrix.copy(matrixOf(state.scans[j].transform));
      group.add(other);
      others.push({ data: otherData, matrix: matrixOf(state.scans[j].transform) });
    }
    const points = makePoints(data, PALETTE[index % PALETTE.length], 2.5);
    points.matrixAutoUpdate = false;
    const matrix = matrixOf(state.scans[index].transform);
    points.matrix.copy(matrix);
    group.add(points);
    const n = data.length / 6, pos = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) { pos[i * 3] = data[i * 6]; pos[i * 3 + 1] = data[i * 6 + 1]; pos[i * 3 + 2] = data[i * 6 + 2]; }
    const empty = !content.children.length;
    clearContent();
    content.add(group);
    const colourAttr = points.geometry.getAttribute('color'), positionAttr = points.geometry.getAttribute('position');
    cut = { kind: 'points', index, data, pos, n, points, targets: [points], matrix, others, steps: [],
      deleted: new Uint8Array(n), marked: new Uint8Array(n), deletedCount: 0, markedCount: 0, uniqueCache: {},
      version: state.scans[index].preview_version || 1,
      ...autoGaps(state),
      spacing: state.voxel / 2,   // preview point spacing
      tolerance: state.voxel * 1.5,
      colourAttr, positionAttr, baseColour: colourAttr.array.slice(), basePosition: positionAttr.array.slice(),
      name: state.scans[index].name };
    if (empty) { fittedFor = ''; fitView(); }
    setTool(selectTool === 'navigate' ? 'lasso' : selectTool);
    setOverlays();
    recomputeCut();
  } catch (error) { toast(error.message, true); cut = null; setOverlays(); }
}

async function startMeshEdit() {
  const state = current;
  if (cut) endCut();
  try {
    const buffer = await (await api(`/api/jobs/${state.id}/files/preview.stl?t=${state.updated}`)).arrayBuffer();
    const geometry = new STLLoader().parse(buffer);
    const positionAttr = geometry.getAttribute('position');
    const n = positionAttr.count / 3, p = positionAttr.array;
    const pos = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) {
      const o = i * 9;
      pos[i * 3] = (p[o] + p[o + 3] + p[o + 6]) / 3;
      pos[i * 3 + 1] = (p[o + 1] + p[o + 4] + p[o + 7]) / 3;
      pos[i * 3 + 2] = (p[o + 2] + p[o + 5] + p[o + 8]) / 3;
    }
    const blue = new THREE.Color(0x1f6fd1), colours = new Float32Array(n * 9);
    for (let k = 0; k < colours.length; k += 3) { colours[k] = blue.r; colours[k + 1] = blue.g; colours[k + 2] = blue.b; }
    geometry.setAttribute('color', new THREE.BufferAttribute(colours, 3));
    const front = new THREE.Mesh(geometry, new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.5, metalness: 0.05 }));
    const back = new THREE.Mesh(geometry, new THREE.MeshStandardMaterial({ color: 0xb87a3a, roughness: 0.8, side: THREE.BackSide }));
    const empty = !content.children.length;
    clearContent();
    content.add(front, back);
    // Typical triangle size, so "in front" tolerates the surface's own thickness.
    let edge = 0;
    for (let i = 0; i < Math.min(n, 2000); i++) {
      const o = Math.floor(i * n / Math.min(n, 2000)) * 9;
      edge += Math.hypot(p[o] - p[o + 3], p[o + 1] - p[o + 4], p[o + 2] - p[o + 5]);
    }
    edge /= Math.max(1, Math.min(n, 2000));
    const colourAttr = geometry.getAttribute('color');
    cut = { kind: 'mesh', n, pos, targets: [front], matrix: new THREE.Matrix4(), steps: [],
      deleted: new Uint8Array(n), marked: new Uint8Array(n), deletedCount: 0, markedCount: 0,
      version: state.mesh_version, tolerance: Math.max(edge * 2, (state.voxel || 0) * 1.5),
      colourAttr, positionAttr, baseColour: colours.slice(), basePosition: p.slice(), name: 'merged mesh' };
    view = 'mesh';
    if (empty) { fittedFor = ''; fitView(); }
    setTool(selectTool === 'navigate' ? 'lasso' : selectTool);
    setOverlays();
    recomputeCut();
  } catch (error) { toast(error.message, true); cut = null; setOverlays(); }
}

// Strip button pressed: switch tool, or open an editing session on what the view shows.
async function beginSelection(name) {
  if (cut) { setTool(name); return; }
  if (name === 'navigate') return;
  if (!current) { toast('Open a job first', true); return; }
  if (pick || patch) return;
  if (RUNNING.has(current.status)) { toast('Wait until the current step has finished', true); return; }
  selectTool = name;
  if (view === 'mesh' && current.result) {
    if (current.status !== 'done') { toast('The merged mesh is out of date: rebuild it (Mesh) before editing it', true); return; }
    await startMeshEdit();
  } else if (isAligned(current)) {
    const i = targetScan(false);
    if (i === null) return;
    await startCut(i);
  } else {
    toast('Nothing to edit yet: wait for cleaning and alignment', true);
  }
}

function setTool(name) {
  selectTool = name;
  polygon = null; drawing = null;
  const selecting = !!cut && name !== 'navigate';
  // While selecting, the left button selects; right rotates; wheel-button drag moves; wheel zooms.
  controls.mouseButtons = selecting
    ? { LEFT: null, MIDDLE: THREE.MOUSE.PAN, RIGHT: THREE.MOUSE.ROTATE }
    : { LEFT: THREE.MOUSE.ROTATE, MIDDLE: THREE.MOUSE.PAN, RIGHT: THREE.MOUSE.PAN };
  renderer.domElement.style.cursor = selecting ? 'crosshair' : '';
  drawOverlay();
  renderStrip();
  renderCutbar();
  setHints();
}

function cutHints() {
  return {
    navigate: [['Rotate', 'Left-drag'], ['Move', 'Wheel-drag / Right-drag'], ['Select', 'pick a tool on the right']],
    polygon: [['Add corner', 'Left-click'], ['Close', 'Double-click / Enter'], ['Deselect', 'Ctrl + polygon'], ['Rotate', 'Right-drag'], ['Move', 'Wheel-drag']],
    lasso: [['Select', 'Left-drag'], ['Deselect', 'Ctrl + Left-drag'], ['Rotate', 'Right-drag'], ['Move', 'Wheel-drag']],
    brush: [['Paint', 'Left-drag'], ['Erase', 'Ctrl + Left-drag'], ['Brush size', '[  /  ]'], ['Rotate', 'Right-drag'], ['Move', 'Wheel-drag']],
  }[selectTool];
}

function renderStrip() {
  const s = current;
  const can = !!s && !pick && !patch && !RUNNING.has(s.status) && (isAligned(s) || !!s.result);
  document.querySelectorAll('#strip [data-sel]').forEach((b) => {
    b.classList.toggle('on', cut ? b.dataset.sel === selectTool : b.dataset.sel === 'navigate');
    b.disabled = b.dataset.sel !== 'navigate' && !cut && !can;
  });
  $('sInvert').disabled = !cut;
  $('sDelete').disabled = !cut?.markedCount;
}

function renderCutbar() {
  const bar = $('pickbar');
  if (!cut) { if (!pick && !patch) bar.hidden = true; return; }
  bar.hidden = false;
  const what = cut.kind === 'mesh' ? 'triangles' : 'points';
  const help = {
    navigate: 'Left-drag rotates. Pick a selection tool on the right.',
    polygon: '<b>Polygon</b>: click the corners · double-click, Enter or click the first corner to close',
    lasso: '<b>Lasso</b>: left-drag around what to select',
    brush: '<b>Brush</b>: left-drag to paint the selection · <b>[ ]</b> changes the size',
  }[selectTool];
  const field = 'width:58px;background:var(--field);border:1px solid var(--line);border-radius:3px;padding:3px 5px;color:var(--text)';
  bar.innerHTML = `
    <div class="msg">Editing <b>${esc(cut.name)}</b> · ${help}<br>
      <small style="color:var(--muted)">${fmt(cut.markedCount)} selected (red) · ${fmt(cut.deletedCount)} ${what} deleted · Right-drag rotates · wheel-drag moves · Ctrl + select removes from the selection · Del deletes red · Ctrl+Z undo</small></div>
    <label class="group" title="On: only the surface you can see is selected. Off: shapes cut through the whole part, back side included."><input type="checkbox" id="selVisible" ${visibleOnly ? 'checked' : ''}> Visible surface only</label>
    ${selectTool === 'brush' ? `<label class="group">Size <input id="brushSize" type="range" min="4" max="160" value="${brushRadius}"></label>` : ''}
    ${cut.kind === 'points' && cut.others.length ? `<div class="group" title="Marks what only this scan saw (supports, putty, fixtures): points farther than this from every other scan. Check the red before deleting.">
      <button class="secondary" data-act="auto">✨ Auto-mark junk</button> farther than
      <input id="autoGap" type="number" step="0.1" min="0.2" value="${cut.autoGap}" style="${field}"> mm</div>` : ''}
    ${cut.kind === 'mesh' ? `<button class="secondary" data-act="smooth" ${cut.markedCount && !cut.deletedCount ? '' : 'disabled'} title="${cut.deletedCount ? 'Save or undo your deletions first' : 'Rebuilds the red area as a smooth surface that carries on the surrounding shape. For rough patches on a face: it rounds off edges inside the red.'}">〰 Smooth red</button>
    <div class="group" title="For bumpy edges and rims: evens out the bumps but keeps edges sharp and in place. No point moves farther than this."><button class="secondary" data-act="even" ${cut.markedCount && !cut.deletedCount ? '' : 'disabled'}>▭ Even red</button> max move
      <input id="evenMax" type="number" step="0.05" min="0.05" max="5" value="${evenMax}" style="${field}"> mm</div>` : ''}
    <button class="secondary danger-btn" data-act="delete" ${cut.markedCount ? '' : 'disabled'} title="Delete key">Delete ${cut.markedCount ? fmt(cut.markedCount) + ' red' : 'red'}</button>
    <button class="secondary" data-act="clear" ${cut.markedCount ? '' : 'disabled'}>Clear</button>
    <button class="secondary" data-act="undo" ${cut.steps.length ? '' : 'disabled'} title="Ctrl+Z">Undo</button>
    <button class="secondary" data-act="cancel">Cancel</button>
    <button class="primary" data-act="save" ${cut.deletedCount || cut.markedCount ? '' : 'disabled'}>Save${cut.deletedCount ? ` (${fmt(cut.deletedCount)} deleted)` : ''}</button>`;
}

$('pickbar').addEventListener('click', (ev) => {
  const t = ev.target.closest('button');
  if (!t || !cut) return;
  const act = t.dataset.act;
  if (act === 'auto') autoMark();
  else if (act === 'delete') deleteMarked();
  else if (act === 'clear') clearMarked();
  else if (act === 'undo') undoCut();
  else if (act === 'cancel') { if (!cut.deletedCount || confirm('Leave without saving? Your deletions will be discarded.')) endCut(); }
  else if (act === 'save') saveCuts(t);
  else if (act === 'smooth') smoothMarked(t);
  else if (act === 'even') smoothMarked(t, 'even');
});

let evenMax = 0.3;   // mm: Even's limit on how far a point may move
async function smoothMarked(button, mode = 'smooth') {
  if (mode === 'even') evenMax = Math.min(5, Math.max(0.05, +$('evenMax').value || 0.3));
  if (!cut?.markedCount || cut.deletedCount) return;
  const bits = new Uint8Array(Math.ceil(cut.n / 8));
  for (let i = 0; i < cut.n; i++) if (cut.marked[i] && !cut.deleted[i]) bits[i >> 3] |= 1 << (i & 7);
  let binary = '';
  for (let i = 0; i < bits.length; i += 0x8000) binary += String.fromCharCode(...bits.subarray(i, i + 0x8000));
  try {
    button.disabled = true;
    await postJSON(`/api/jobs/${current.id}/mesh-smooth`, { selected: btoa(binary), mesh_version: cut.version, mode, max_shift: evenMax });
    endCut();
    view = 'mesh';
    await refreshCurrent();
  } catch (error) { toast(error.message, true); button.disabled = false; }
}
$('pickbar').addEventListener('input', (ev) => {
  if (cut && ev.target.id === 'brushSize') { brushRadius = +ev.target.value; drawOverlay(); }
});
$('pickbar').addEventListener('change', (ev) => {
  if (cut && ev.target.id === 'selVisible') visibleOnly = ev.target.checked;
});

async function saveCuts(button) {
  const what = cut.kind === 'mesh' ? 'triangles' : 'points';
  if (cut.markedCount && confirm(`${fmt(cut.markedCount)} ${what} are still marked red but not deleted.\n\nOK = delete them too and save\nCancel = save without them`)) {
    deleteMarked();
  }
  if (!cut.deletedCount) { endCut(); return; }
  if (cut.deletedCount >= cut.n) { toast(`That would delete the whole ${cut.kind === 'mesh' ? 'mesh' : 'scan'}`, true); return; }
  // Send exactly what disappeared on screen: one bit per preview point / preview triangle.
  const bits = new Uint8Array(Math.ceil(cut.n / 8));
  for (let i = 0; i < cut.n; i++) if (cut.deleted[i]) bits[i >> 3] |= 1 << (i & 7);
  let binary = '';
  for (let i = 0; i < bits.length; i += 0x8000) binary += String.fromCharCode(...bits.subarray(i, i + 0x8000));
  try {
    button.disabled = true;
    const kind = cut.kind;
    if (kind === 'mesh') await postJSON(`/api/jobs/${current.id}/mesh-edit`, { deleted: btoa(binary), mesh_version: cut.version });
    else await postJSON(`/api/jobs/${current.id}/edit`, { index: cut.index, deleted: btoa(binary), preview_version: cut.version });
    endCut();
    if (kind === 'mesh') view = 'mesh';
    await refreshCurrent();
  } catch (error) { toast(error.message, true); button.disabled = false; }
}

function endCut() {
  cut = null; drawing = null; polygon = null;
  setTool(selectTool);   // restores the normal mouse buttons
  $('pickbar').hidden = true;
  setOverlays();
  // Keep the camera where the user left it.
  shownKey = '';
  fittedFor = current ? `${current.id}/${view === 'mesh' && current.result ? 'mesh' : 'aligned'}` : '';
  clearContent();
  renderViewer();
}

// --- mouse
const viewPoint = (e) => { const r = renderer.domElement.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };

renderer.domElement.addEventListener('pointerdown', (e) => {
  if (!cut || e.button !== 0 || selectTool === 'navigate') return;
  const p = viewPoint(e), removing = e.ctrlKey || e.metaKey;
  if (selectTool === 'lasso') {
    drawing = { kind: 'lasso', pts: [p], removing };
    renderer.domElement.setPointerCapture(e.pointerId);
  } else if (selectTool === 'brush') {
    drawing = { kind: 'brush', removing, proj: projectItems(), hit: new Uint8Array(cut.n), list: [] };
    renderer.domElement.setPointerCapture(e.pointerId);
    brushAt(p);
  } else if (selectTool === 'polygon') {
    if (!polygon) polygon = { pts: [p], removing };
    else {
      const first = polygon.pts[0], last = polygon.pts[polygon.pts.length - 1];
      if (polygon.pts.length >= 3 && Math.hypot(p[0] - first[0], p[1] - first[1]) < 10) finishPolygon();
      else if (Math.hypot(p[0] - last[0], p[1] - last[1]) > 3) polygon.pts.push(p);
    }
  }
  drawOverlay();
});
renderer.domElement.addEventListener('dblclick', () => { if (cut && polygon) finishPolygon(); });
renderer.domElement.addEventListener('pointermove', (e) => {
  if (!cut) return;
  hover = viewPoint(e);
  if (drawing?.kind === 'lasso') {
    const last = drawing.pts[drawing.pts.length - 1];
    if (Math.hypot(hover[0] - last[0], hover[1] - last[1]) >= 4) drawing.pts.push(hover);
  } else if (drawing?.kind === 'brush') brushAt(hover);
  drawOverlay();
});
renderer.domElement.addEventListener('pointerleave', () => { hover = null; drawOverlay(); });
// Finish wherever the button is released (the orbit controls may hold pointer capture).
['pointerup', 'pointercancel'].forEach((type) => window.addEventListener(type, finishStroke));
renderer.domElement.addEventListener('lostpointercapture', finishStroke);

function finishStroke() {
  if (!cut || !drawing) return;
  const stroke = drawing;
  drawing = null;
  if (stroke.kind === 'lasso') {
    if (stroke.pts.length >= 3) {
      const box = polygonBox(stroke.pts);
      markShape((x, y) => insidePolygon(x, y, stroke.pts, box), stroke.removing);
    }
  } else if (stroke.kind === 'brush') {
    if (stroke.list.length) cut.steps.push({ mark: Uint32Array.from(stroke.list), remove: stroke.removing });
    recomputeCut();
  }
  drawOverlay();
}

function finishPolygon() {
  const shape = polygon;
  polygon = null;
  if (shape && shape.pts.length >= 3) {
    const box = polygonBox(shape.pts);
    markShape((x, y) => insidePolygon(x, y, shape.pts, box), shape.removing);
  }
  drawOverlay();
}

function drawOverlay() {
  const g = lassoCtx;
  g.clearRect(0, 0, lasso.width, lasso.height);
  if (!cut) return;
  const removing = drawing ? drawing.removing : polygon ? polygon.removing : false;
  const stroke = removing ? '#4dd2ff' : '#ff5a5f', fill = removing ? '#4dd2ff22' : '#ff5a5f22';
  g.lineWidth = 1.5; g.strokeStyle = stroke; g.fillStyle = fill;
  if (drawing?.kind === 'lasso') {
    g.setLineDash([6, 4]);
    g.beginPath();
    drawing.pts.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
    g.closePath(); g.fill(); g.stroke();
  }
  if (polygon) {
    const pts = hover ? [...polygon.pts, hover] : polygon.pts;
    g.setLineDash([]);
    if (pts.length >= 3) {
      g.beginPath(); pts.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y))); g.closePath(); g.fill();
    }
    g.beginPath(); pts.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y))); g.stroke();
    g.fillStyle = stroke;
    polygon.pts.forEach(([x, y]) => g.fillRect(x - 3, y - 3, 6, 6));
    const [fx, fy] = polygon.pts[0];
    if (hover && polygon.pts.length >= 3 && Math.hypot(hover[0] - fx, hover[1] - fy) < 10) {
      g.beginPath(); g.arc(fx, fy, 8, 0, Math.PI * 2); g.stroke();
    }
  }
  if (selectTool === 'brush' && hover) {
    g.setLineDash([]);
    g.strokeStyle = drawing?.removing ? '#4dd2ff' : '#ff5a5f';
    g.beginPath(); g.arc(hover[0], hover[1], brushRadius, 0, Math.PI * 2); g.stroke();
  }
}

// --- keys while editing
window.addEventListener('keydown', (e) => {
  if (!cut) return;
  const el = document.activeElement;
  if (/^(INPUT|SELECT|TEXTAREA)$/.test(el?.tagName || '') && !/^(checkbox|range)$/.test(el.type)) return;
  const k = e.key, ctrl = e.ctrlKey || e.metaKey;
  if (k === 'Escape') {
    if (polygon) { polygon = null; drawOverlay(); }
    else if (!cut.deletedCount || confirm('Leave without saving? Your deletions will be discarded.')) endCut();
  } else if (k === 'Enter' && polygon) finishPolygon();
  else if (k === 'Backspace' && polygon) { polygon.pts.pop(); if (!polygon.pts.length) polygon = null; drawOverlay(); }
  else if (k === 'Delete' || k === 'Backspace') deleteMarked();
  else if ((k === 'z' || k === 'Z') && ctrl) undoCut();
  else if ((k === 'i' || k === 'I') && ctrl) invertMarked();
  else if (k === '[' || k === ']') {
    brushRadius = Math.min(160, Math.max(4, brushRadius + (k === ']' ? 4 : -4)));
    drawOverlay();
    if ($('brushSize')) $('brushSize').value = brushRadius;
  } else if ((k === 'f' || k === 'F' || k === ' ') && !ctrl) fitView();
  else return;
  e.preventDefault();
});

// --- right strip
document.querySelectorAll('#strip [data-sel]').forEach((b) => b.addEventListener('click', () => beginSelection(b.dataset.sel)));
$('sInvert').addEventListener('click', invertMarked);
$('sDelete').addEventListener('click', deleteMarked);

// ------------------------------------------------------------------ hole patching
const holeGroup = new THREE.Group();
scene.add(holeGroup);
const HOLE_OPEN = new THREE.Color('#ffb366'), HOLE_PICKED = new THREE.Color('#47c27a');

function dotTexture() {
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 64;
  const g = canvas.getContext('2d');
  g.fillStyle = '#ffffff'; g.beginPath(); g.arc(32, 32, 26, 0, Math.PI * 2); g.fill();
  g.strokeStyle = '#111'; g.lineWidth = 6; g.stroke();
  return new THREE.CanvasTexture(canvas);
}
const DOT = dotTexture();

async function startPatch() {
  const state = current;
  try {
    const listing = await getJSON(`/api/jobs/${state.id}/holes`);
    if (!listing.holes.length) { toast('No open holes: the mesh is closed'); return; }
    view = 'mesh'; shownKey = '';
    await renderViewer();
    holeGroup.clear();
    const markers = [];
    for (const hole of listing.holes) {
      const outline = new THREE.LineLoop(
        new THREE.BufferGeometry().setFromPoints(hole.outline.map((p) => new THREE.Vector3(...p))),
        new THREE.LineBasicMaterial({ color: HOLE_OPEN, depthTest: false, transparent: true, opacity: 0.9 }));
      outline.renderOrder = 20;
      const dot = new THREE.Sprite(new THREE.SpriteMaterial({ map: DOT, color: HOLE_OPEN, depthTest: false, sizeAttenuation: false }));
      dot.scale.setScalar(0.022);
      dot.position.set(...hole.centre);
      dot.renderOrder = 21;
      dot.userData.hole = hole;
      holeGroup.add(outline, dot);
      markers.push({ hole, outline, dot });
    }
    const sizes = listing.holes.map((h) => h.size);
    patch = { version: listing.mesh_version, markers, selected: new Set(), maxSize: Math.min(10, Math.ceil(Math.max(...sizes))),
              largest: Math.max(...sizes) };
    setOverlays();
    renderPatchbar();
  } catch (error) { toast(error.message, true); }
}

function setPicked(marker, on) {
  if (on) patch.selected.add(marker.hole.id); else patch.selected.delete(marker.hole.id);
  const colour = on ? HOLE_PICKED : HOLE_OPEN;
  marker.dot.material.color.copy(colour);
  marker.outline.material.color.copy(colour);
}

function renderPatchbar() {
  const bar = $('pickbar');
  if (!patch) { bar.hidden = true; return; }
  const picked = patch.markers.filter((m) => patch.selected.has(m.hole.id));
  const biggest = picked.length ? Math.max(...picked.map((m) => m.hole.size)) : 0;
  bar.hidden = false;
  bar.innerHTML = `
    <div class="msg">🩹 Patch holes · <b>${patch.markers.length}</b> open (up to ${patch.largest.toFixed(1)} mm) · <b>click a dot</b> to select (green), click again to drop · Ctrl+A selects all<br>
      <small style="color:var(--muted)">Orange outlines show every opening, through the part. Big openings are usually areas the scanner never saw: a patch there is a smooth guess, not measured surface.${biggest > 20 ? ' <b style="color:var(--warn)">You selected a large opening.</b>' : ''}</small></div>
    <div class="group">Select all up to <input id="patchMax" type="number" step="0.5" min="0" value="${patch.maxSize}" style="width:58px;background:var(--bg);border:1px solid var(--line);border-radius:5px;padding:3px 5px;color:var(--text)"> mm
      <button class="secondary" data-act="upto">Select</button></div>
    <button class="secondary" data-act="clear" ${picked.length ? '' : 'disabled'}>Clear</button>
    <button class="secondary" data-act="cancel">Cancel</button>
    <button class="primary" data-act="patch" ${picked.length ? '' : 'disabled'}>Patch ${picked.length} hole${picked.length === 1 ? '' : 's'}</button>`;
}

$('pickbar').addEventListener('click', async (ev) => {
  const t = ev.target.closest('button');
  if (!t || !patch) return;
  if (t.dataset.act === 'upto') {
    patch.maxSize = +$('patchMax').value || 0;
    for (const m of patch.markers) setPicked(m, m.hole.size <= patch.maxSize);
    renderPatchbar();
  } else if (t.dataset.act === 'clear') {
    for (const m of patch.markers) setPicked(m, false);
    renderPatchbar();
  } else if (t.dataset.act === 'cancel') {
    endPatch();
  } else if (t.dataset.act === 'patch') {
    try {
      t.disabled = true;
      await postJSON(`/api/jobs/${current.id}/patch`, { holes: [...patch.selected], mesh_version: patch.version });
      endPatch();
      await refreshCurrent();
    } catch (error) { toast(error.message, true); t.disabled = false; }
  }
});

renderer.domElement.addEventListener('pointerup', (e) => {
  if (!patch || !downAt || e.button !== 0) return;
  if (Math.hypot(e.clientX - downAt[0], e.clientY - downAt[1]) > 5) return;   // orbit drag
  const rect = renderer.domElement.getBoundingClientRect();
  const ndc = new THREE.Vector2(((e.clientX - rect.left) / rect.width) * 2 - 1, -((e.clientY - rect.top) / rect.height) * 2 + 1);
  raycaster.setFromCamera(ndc, camera);
  const hits = raycaster.intersectObjects(patch.markers.map((m) => m.dot), false);
  if (!hits.length) return;
  const marker = patch.markers.find((m) => m.dot === hits[0].object);
  setPicked(marker, !patch.selected.has(marker.hole.id));
  renderPatchbar();
});

window.addEventListener('keydown', (e) => {
  if (!patch || !(e.ctrlKey || e.metaKey) || (e.key !== 'a' && e.key !== 'A')) return;
  if (/^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement?.tagName || '')) return;   // let Ctrl+A work in the mm box
  e.preventDefault();   // not the browser's "select all page text"
  for (const m of patch.markers) setPicked(m, true);
  renderPatchbar();
});

function endPatch() {
  patch = null;
  holeGroup.traverse((o) => { o.geometry?.dispose(); o.material?.dispose(); });
  holeGroup.clear();
  $('pickbar').hidden = true;
  setOverlays();
}

// ------------------------------------------------------------------ projects page
const thumbShot = {};   // job id -> view key last captured
function captureThumbnail(id, key) {
  if (thumbShot[id] === key) return;
  setTimeout(() => {
    if (currentId !== id || shownKey !== key || pick || cut || patch || !$('projects').hidden) return;
    renderer.render(scene, camera);                    // the drawing buffer is only valid right after a render
    const src = renderer.domElement, out = document.createElement('canvas');
    out.width = 450; out.height = 300;
    const ctx = out.getContext('2d');
    ctx.fillStyle = '#2b2b2b'; ctx.fillRect(0, 0, out.width, out.height);
    const scale = Math.max(out.width / src.width, out.height / src.height);
    const w = src.width * scale, h = src.height * scale;
    ctx.drawImage(src, (out.width - w) / 2, (out.height - h) / 2, w, h);
    thumbShot[id] = key;
    out.toBlob(async (blob) => {
      if (!blob) return;
      try { await api(`/api/jobs/${id}/thumbnail`, { method: 'PUT', headers: { 'Content-Type': 'image/jpeg' }, body: blob }); }
      catch { delete thumbShot[id]; }
    }, 'image/jpeg', 0.82);
  }, 700);   // after the camera has settled
}

function ago(seconds) {
  const s = Date.now() / 1000 - (seconds || 0);
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  if (s < 86400 * 7) return `${Math.round(s / 86400)} day${s < 86400 * 1.5 ? '' : 's'} ago`;
  return new Date(seconds * 1000).toLocaleDateString();
}

function renderProjects() {
  const grid = $('projectGrid');
  const q = $('projectSearch').value.trim().toLowerCase();
  const sort = $('projectSort').value;
  const list = jobs.filter((j) => !q || j.name.toLowerCase().includes(q));
  list.sort((a, b) => sort === 'name' ? a.name.localeCompare(b.name, undefined, { numeric: true })
    : (b[sort] || 0) - (a[sort] || 0));
  $('projectsClose').hidden = !currentId;
  const cards = list.map((j) => {
    const dims = j.dimensions ? j.dimensions.map((d) => d.toFixed(1)).join(' × ') + ' mm' : '';
    const status = j.id === currentId && current ? current.status : j.status;
    const thumb = j.thumbnail ? `style="background-image:url('/api/jobs/${j.id}/thumbnail?t=${j.updated}')"` : '';
    return `<div class="pcard ${j.id === currentId ? 'open' : ''}" data-open="${j.id}" title="Open ${esc(j.name)}">
      <div class="thumb" ${thumb}>${j.thumbnail ? '' : '<svg viewBox="0 0 32 32"><use href="#i-mesh"/></svg>'}</div>
      <div class="acts"><button data-rename="${j.id}">Rename</button><button data-remove="${j.id}">Delete</button></div>
      <div class="body">
        <div class="title"><span class="nm">${esc(j.name)}</span><span class="badge ${status}">${STATUS_LABEL[status] || status}</span></div>
        <div class="meta">${j.scans} scan${j.scans === 1 ? '' : 's'}${j.triangles ? ` · ${fmt(j.triangles)} triangles` : ''}${j.watertight ? ' · watertight' : ''}</div>
        <div class="meta">${dims ? dims + ' · ' : ''}changed ${ago(j.updated || j.created)}</div>
      </div></div>`;
  });
  grid.innerHTML = `<div class="pcard new" data-new title="Start a new project from your scan files"><b>+</b>New project</div>`
    + (cards.length ? cards.join('') : `<p class="none">${q ? 'No project matches that search.' : 'No projects yet: click <b>New project</b> and add your scans.'}</p>`);
}

async function showProjects() {
  if (pick) endPick();
  if (cut) endCut();
  if (patch) endPatch();
  $('projects').hidden = false;
  $('rProjects').classList.add('on');
  renderProjects();
  await refreshJobs();
  renderProjects();
}

function hideProjects() {
  $('projects').hidden = true;
  $('rProjects').classList.remove('on');
}

$('rProjects').addEventListener('click', () => { if ($('projects').hidden) showProjects(); else if (currentId) hideProjects(); });
$('projectsClose').addEventListener('click', hideProjects);
$('projectSearch').addEventListener('input', renderProjects);
$('projectSort').addEventListener('change', renderProjects);
window.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && !$('projects').hidden && currentId) hideProjects();
});
$('projectGrid').addEventListener('click', async (ev) => {
  const rename = ev.target.closest('[data-rename]'), remove = ev.target.closest('[data-remove]');
  if (rename) {
    const job = jobs.find((j) => j.id === rename.dataset.rename);
    const name = prompt('Project name', job?.name || '');
    if (!name || !name.trim() || name.trim() === job?.name) return;
    try {
      await api(`/api/jobs/${job.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: name.trim() }) });
      await refreshJobs();
      if (job.id === currentId) await refreshCurrent();
      renderProjects();
    } catch (error) { toast(error.message, true); }
    return;
  }
  if (remove) {
    const job = jobs.find((j) => j.id === remove.dataset.remove);
    if (job) { await deleteJob(job.id, job.name); renderProjects(); }
    return;
  }
  if (ev.target.closest('[data-new]')) {
    // Stay on Projects until scan files are actually chosen; cancelling the picker changes nothing.
    newProject = { tool };
    fileInput.click();
    return;
  }
  const card = ev.target.closest('[data-open]');
  if (!card) return;
  hideProjects();
  if (card.dataset.open !== currentId) await selectJob(card.dataset.open);
  if (current?.result) view = 'mesh';
  renderPanel();
  renderViewer();
});

// ------------------------------------------------------------------ start
async function init() {
  try {
    const info = await getJSON('/api/info');
    defaults = info.defaults;
    $('disk').textContent = `Data: ${info.data_dir} · ${info.free_gb} GB free`;
    $('disk').title = info.data_dir;
  } catch { $('disk').textContent = 'Server not reachable'; }
  renderFiles();
  await refreshJobs();
  renderPanel();
  showProjects();
  let tick = 0;
  setInterval(async () => {
    tick++;
    if (current && (RUNNING.has(current.status) || current.status === 'queued')) await refreshCurrent();
    if (tick % 4 === 0) { await refreshJobs(); if (!$('projects').hidden) renderProjects(); }
  }, 1500);
}
init();
