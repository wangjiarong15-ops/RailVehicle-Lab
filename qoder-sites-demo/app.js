import * as THREE from "three";
import {OrbitControls} from "three/addons/controls/OrbitControls.js";
import {RoomEnvironment} from "three/addons/environments/RoomEnvironment.js";
import {loadBogie, loadViewerData, buildRig} from "./core.js";
import {createInspector, createSensors} from "./interactions.js";
import {createAnalysisWorkspace} from "./workspace.js";
import {createDemoGuide} from "./demo-guide.js";
import {createViewerDock} from "./viewer-dock.js";
import {createLab} from "./lab.js";
import {createQuickDemo} from "./quick-demo.js";

const canvas = document.querySelector("#scene");
const stage = document.querySelector("#stage");
const panelBody = document.querySelector("#panel-body");
const loading = document.querySelector("#loading");
const errorBox = document.querySelector("#error");
const errorText = document.querySelector("#error-text");
const hint = document.querySelector("#hint");
const motionControls = document.querySelector("#motion-controls");
const sensorLayer = document.querySelector("#sensor-layer");
const app = document.querySelector("#app");
const barInspect = document.querySelector("#bar-inspect");
const barAnalysis = document.querySelector("#bar-analysis");
const barContent = document.querySelector("#bar-content");
const contentTitle = document.querySelector("#content-title");
const contentSub = document.querySelector("#content-sub");
const homeSection = document.querySelector("#home");
const aboutSection = document.querySelector("#about");
const labSection = document.querySelector("#lab");
const panel = document.querySelector("#panel");
const panelToggle = document.querySelector("#panel-toggle");
const toolbar = document.querySelector("#toolbar");
const analysisPanel = document.querySelector("#analysis-panel");
const chartsSection = document.querySelector("#charts");
const timeline = document.querySelector("#timeline");
const sceneChip = document.querySelector("#scene-chip");

const renderer = new THREE.WebGLRenderer({canvas, antialias: true});
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
renderer.toneMapping = THREE.ACESFilmicToneMapping;

const scene = new THREE.Scene();
scene.background = new THREE.Color(0x0b1521);
scene.fog = new THREE.Fog(0x0b1521, 16, 40);

const camera = new THREE.PerspectiveCamera(45, 1, 0.1, 200);
camera.up.set(0, 0, 1); // 与装配一致的工程 Z-up 视角
const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true;
controls.dampingFactor = .08;
controls.minDistance = 2;
controls.maxDistance = 30;
let userMoved = false;
controls.addEventListener("start", () => { userMoved = true; touchIdle(); });

const pmrem = new THREE.PMREMGenerator(renderer);
const room = new RoomEnvironment();
scene.environment = pmrem.fromScene(room, 0.04).texture;
room.dispose();
pmrem.dispose();
scene.add(new THREE.HemisphereLight(0x9fb8d8, 0x1c2a3a, 0.7));
const key = new THREE.DirectionalLight(0xe8f2ff, 1.6); key.position.set(6, 7, 9); scene.add(key);
const rim = new THREE.DirectionalLight(0x50d3c3, 0.5); rim.position.set(-7, -5, 4); scene.add(rim);
const fill = new THREE.DirectionalLight(0xfca549, 0.32); fill.position.set(5, -6, 2.5); scene.add(fill);
const fog = scene.fog;
const grid = new THREE.GridHelper(24, 48, 0x34485e, 0x1d3048);
grid.rotation.x = Math.PI / 2;
grid.material.transparent = true; grid.material.opacity = .5;
scene.add(grid);

const viewAnim = {from: null, to: null, t: 1, radius: 5, center: new THREE.Vector3(0, 0, .8)};
function homeSpot(scale = 1) {
  const r = viewAnim.radius;
  return new THREE.Vector3(r * 1.4, -r * 1.5, r * .85).multiplyScalar(scale);
}
function aspectScale() {
  const {clientWidth: w, clientHeight: h} = stage;
  if (!w || !h) return 1;
  const aspect = w / h;
  return aspect < 1 ? Math.min(1 / aspect, 1.6) : 1;
}
function setView(name) {
  const r = viewAnim.radius, c = viewAnim.center;
  const spots = {
    home: homeSpot(aspectScale()),
    side: new THREE.Vector3(0.05, -r * 2.6, r * .25),
    front: new THREE.Vector3(r * 2.6, 0.05, r * .25),
    top: new THREE.Vector3(0.05, 0.05, r * 2.8),
  };
  viewAnim.from = camera.position.clone();
  viewAnim.to = spots[name].clone();
  controls.target.copy(c);
  viewAnim.t = 0;
  document.querySelectorAll("#toolbar [data-view]").forEach((b) =>
    b.classList.toggle("primary", b.dataset.view === name));
}
function focusOn(box) {
  if (box.isEmpty()) return;
  const center = box.getCenter(new THREE.Vector3());
  const size = box.getSize(new THREE.Vector3()).length();
  const distance = Math.min(Math.max(size * 2.6, 1.6), viewAnim.radius * 3);
  const direction = camera.position.clone().sub(controls.target).normalize();
  viewAnim.center = center;
  viewAnim.from = camera.position.clone();
  viewAnim.to = center.clone().add(direction.multiplyScalar(distance));
  viewAnim.t = 0;
  controls.target.copy(center);
}

let rig = null, inspector = null, sensors = null, data = null, analysis = null, guide = null, dock = null, lab = null, quick = null;
let mode = "parts", playing = false, scenario = "normal", workspaceName = "analysis";

function setAutoRotate(on) {
  controls.autoRotate = on;
  if (on) controls.autoRotateSpeed = Number(document.querySelector("#dk-speed").value) || 1.2;
  document.querySelector("#auto-rotate").setAttribute("aria-pressed", String(on));
  document.querySelector("#dk-auto").setAttribute("aria-pressed", String(on));
}

/* static baked contact shadow: one canvas gradient, never recomputed per frame */
function addContactShadow(size) {
  const pad = document.createElement("canvas");
  pad.width = pad.height = 256;
  const ctx = pad.getContext("2d");
  const gradient = ctx.createRadialGradient(128, 128, 12, 128, 128, 126);
  gradient.addColorStop(0, "rgba(0,0,0,.52)");
  gradient.addColorStop(.6, "rgba(0,0,0,.26)");
  gradient.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = gradient;
  ctx.fillRect(0, 0, 256, 256);
  const shadow = new THREE.Mesh(
    new THREE.PlaneGeometry(size.x * 1.7, size.y * 1.7),
    new THREE.MeshBasicMaterial({map: new THREE.CanvasTexture(pad), transparent: true, depthWrite: false, opacity: .7}));
  shadow.position.set(0, 0, .015);
  shadow.renderOrder = -1;
  scene.add(shadow);
}

/* ---- atmosphere: drifting dust + idle camera drift (single loop, baked textures) ---- */
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
const Z_AXIS = new THREE.Vector3(0, 0, 1);
const PARTICLE_COUNT = 700;
let atmosphere = null, driftOn = true, lastInteract = performance.now();
function touchIdle() { lastInteract = performance.now(); }
function setDrift(on) { driftOn = on; }
function addAtmosphere() {
  let seed = 42;
  const rand = () => (seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296;
  const positions = new Float32Array(PARTICLE_COUNT * 3);
  for (let i = 0; i < PARTICLE_COUNT; i++) {
    positions[i * 3] = (rand() - .5) * 13;
    positions[i * 3 + 1] = (rand() - .5) * 13;
    positions[i * 3 + 2] = rand() * 4.2;
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  const points = new THREE.Points(geometry, new THREE.PointsMaterial({
    color: 0x82bbf6, size: .035, transparent: true, opacity: .3,
    blending: THREE.AdditiveBlending, depthWrite: false, sizeAttenuation: true,
  }));
  points.geometry.setDrawRange(0, Math.round(PARTICLE_COUNT * .6));
  scene.add(points);
  return points;
}

function describePart(id) {
  const entry = rig.parts.get(id);
  const spec = entry?.spec;
  const description = data.descriptions[spec.group] ?? "";
  const origin = spec.origin.map((v) => v.toFixed(2)).join(", ");
  return `<h2>${spec.label}</h2>
    <p class="group">${spec.group}${spec.spin ? " · 绕车轴旋转件" : ""}</p>
    <p>${description}</p>
    <p class="coords">装配原点 XYZ（${origin}）m</p>
    <div class="panel-actions">
      <button type="button" data-act="focus">聚焦观察</button>
      <button type="button" data-act="isolate">仅看此件</button>
      <button type="button" data-act="showall">显示全部</button>
      <button type="button" data-act="ghost" aria-pressed="false">构架透明</button>
    </div>`;
}
function describeSensor(sensor) {
  return `<h2>${sensor.label}</h2><p class="group">传感器测点 · 示意</p>
    <p>${sensor.note}</p>
    <ul>${sensor.channels.map((c) => `<li>${c.name}方向</li>`).join("")}</ul>`;
}
function defaultPanel() {
  return `<h2>双轴铁路转向架</h2>
    <p>模型与 Three.js 均为本地资源，不依赖外部 CDN。零件说明与装配原点取自工程模型契约。</p>
    <dl>
      <div><dt>零部件</dt><dd>点击零件查看名称、作用与安装位置，可聚焦或仅看该件。</dd></div>
      <div><dt>传感器</dt><dd>展示横/垂向测点与正方向，均为教学示意位置。</dd></div>
      <div><dt>教学动画</dt><dd>预设运动示意，非真实故障诊断或实车测量结果。</dd></div>
    </dl>
    <p class="note">仅用于三维展示与交互演示，参数不代表实车测量数据。</p>`;
}
function showPanel(html) { panelBody.innerHTML = html; }

function setMode(next) {
  mode = next;
  document.querySelectorAll("#modes [data-mode]").forEach((b) =>
    b.setAttribute("aria-selected", String(b.dataset.mode === next)));
  sensors?.setVisible(next === "sensors");
  motionControls.hidden = next !== "motion";
  hint.textContent = next === "parts" ? "左键拖拽旋转 · 滚轮缩放 · 右键平移 · 点击零件查看详情"
    : next === "sensors" ? "点击测点标签查看说明 · 箭头为测量正方向（示意）"
    : "选择场景后播放，观察构架与轮对的简化运动";
  if (next !== "parts") inspector?.select(null);
  if (next !== "motion") { playing = false; updatePlay(); }
  applyScenarioAlerts();
  showPanel(defaultPanel());
}

function updatePlay() {
  const button = document.querySelector("#play");
  button.textContent = playing ? "暂停" : "播放";
  button.setAttribute("aria-pressed", String(playing));
}

function applyScenarioAlerts() {
  if (!rig || !inspector) return;
  const dampers = mode === "motion" && scenario === "fault"
    ? [...rig.parts.keys()].filter((id) => id.startsWith("damper_")) : [];
  inspector.setAlerts(dampers);
}

function setWorkspace(name) {
  workspaceName = name;
  app.dataset.workspace = name;
  document.querySelectorAll("#rail [data-ws]").forEach((b) =>
    b.setAttribute("aria-selected", String(b.dataset.ws === name)));
  const isAnalysis = name === "analysis";
  const isContent = name === "home" || name === "about" || name === "lab";
  const is3D = !isContent;
  barContent.hidden = !(isContent || name === "motion");
  if (isContent) {
    contentTitle.textContent = name === "home" ? "工作台" : name === "about" ? "项目说明" : "工程成果";
    contentSub.textContent = name === "home"
      ? "无需 Python · 无需账号 · 无需 API 密钥"
      : name === "about" ? "架构 · 双版本区别 · 证据口径" : "完整 Python 版真实求解 · 明确标记数据来源";
  } else if (name === "motion") {
    contentTitle.textContent = "教学仿真";
    contentSub.textContent = "工况示意 · 动画控制 · 非实车测量与诊断";
  }
  barInspect.hidden = name !== "inspect";
  barAnalysis.hidden = !isAnalysis;
  homeSection.hidden = name !== "home";
  aboutSection.hidden = name !== "about";
  labSection.hidden = name !== "lab";
  stage.hidden = !is3D;
  toolbar.hidden = isContent;
  panel.hidden = isContent;
  panelToggle.hidden = isContent;
  panelBody.hidden = isAnalysis || isContent;
  analysisPanel.hidden = !isAnalysis;
  chartsSection.hidden = !isAnalysis;
  timeline.hidden = !isAnalysis;
  sceneChip.hidden = !isAnalysis;
  if (isAnalysis) {
    sensors?.setVisible(false);
    motionControls.hidden = true;
    if (inspector) { inspector.showAll(); inspector.setGhost(false); inspector.select(null); }
    hint.textContent = "点击曲线或拖动时间轴定位 · 点击异常事件查看证据 · 三维运动为预设教学示意";
    analysis?.enter();
  } else {
    analysis?.leave();
    sensors?.setVisible(false);
    if (name === "motion") { setMode("motion"); applyScenarioAlerts(); }
    else if (name === "inspect") { setMode(mode === "motion" ? "parts" : mode); applyScenarioAlerts(); }
    else motionControls.hidden = true;
  }
  dock?.syncDisplay();
  resize();
}
document.querySelectorAll("#rail [data-ws]").forEach((b) =>
  b.addEventListener("click", () => setWorkspace(b.dataset.ws)));

function onSelectPart(id) {
  if (workspaceName === "analysis") { analysis?.showPart(id); return; }
  if (mode !== "parts") return;
  if (!id) { showPanel(defaultPanel()); return; }
  showPanel(describePart(id));
  if (window.innerWidth <= 720) openDrawer();
}

/* panel action delegation */
panelBody.addEventListener("click", (event) => {
  const act = event.target.dataset?.act;
  if (!act) return;
  const id = inspector.selected;
  if (act === "focus" && id) focusOn(inspector.boxOf(id));
  if (act === "isolate" && id) inspector.isolate(id);
  if (act === "showall") inspector.showAll();
  if (act === "ghost") {
    const on = event.target.getAttribute("aria-pressed") !== "true";
    event.target.setAttribute("aria-pressed", String(on));
    inspector.setGhost(on);
    dock?.syncDisplay();
  }
});

/* motion envelope per scenario, matching the workbench illustration */
const envelopes = {normal: [0, 0, 0], lateral: [.075, 0, 0], vertical: [0, .065, 0], fault: [.075, .065, .049]};
const envelope = [0, 0, 0];
let phase = 0;

/* ---- boot (retryable) ---- */
function start() {
  if (rig) return;
  loading.hidden = false;
  errorBox.hidden = true;
  Promise.all([loadViewerData(), loadBogie((stage) => { loading.textContent = stage; })])
    .then(([viewerData, root]) => {
      data = viewerData;
      rig = buildRig(root, data);
      scene.add(root);
      const box = new THREE.Box3().setFromObject(root);
      const size = box.getSize(new THREE.Vector3());
      viewAnim.radius = Math.max(size.x, size.y, size.z) * .8;
      viewAnim.center = new THREE.Vector3(0, 0, size.z * .4);
      controls.target.copy(viewAnim.center);
      camera.position.copy(viewAnim.center).add(homeSpot(aspectScale()));
      controls.update();

      inspector = createInspector(rig, camera, canvas, onSelectPart);
      scene.updateMatrixWorld(true);
      sensors = createSensors(rig, scene, camera, data, sensorLayer, (sensor) => {
        showPanel(describeSensor(sensor));
        if (window.innerWidth <= 720) openDrawer();
      });
      analysis = createAnalysisWorkspace({
        elements: {
          curveCanvas: document.querySelector("#curve-canvas"),
          scrub: document.querySelector("#scrub"),
          threshold: document.querySelector("#threshold"),
          source: document.querySelector("#data-source"),
          csvFile: document.querySelector("#csv-file"),
          importButton: document.querySelector("#import-csv"),
          reset: document.querySelector("#analysis-reset"),
          dataBadge: document.querySelector("#data-badge"),
          secSourceBody: document.querySelector("#sec-source-body"),
          secStatsBody: document.querySelector("#sec-stats-body"),
          secEventsBody: document.querySelector("#sec-events-body"),
          secDetailBody: document.querySelector("#sec-detail-body"),
          secDetail: document.querySelector("#sec-detail"),
          eventCount: document.querySelector("#event-count"),
          play: document.querySelector("#tl-play"),
          back: document.querySelector("#tl-back"),
          forward: document.querySelector("#tl-forward"),
          tlReset: document.querySelector("#tl-reset"),
          rate: document.querySelector("#tl-rate"),
          tlTime: document.querySelector("#tl-time"),
          tlElapsed: document.querySelector("#tl-elapsed"),
          tlSample: document.querySelector("#tl-sample"),
          tlRow: document.querySelector("#tl-row"),
          sceneChip,
        },
        rig, inspector,
        partIdsForGroups: (groups) => [...rig.parts.values()]
          .filter((entry) => groups.includes(entry.spec.group)).map((entry) => entry.id),
        focusGroup: (group) => {
          const entry = [...rig.parts.values()].find((item) => item.spec.group === group);
          if (!entry) return;
          inspector.select(entry.id);
          focusOn(inspector.boxOf(entry.id));
        },
        focusPart: (id) => focusOn(inspector.boxOf(id)),
        describePart,
        openDrawer,
      });
      addContactShadow(size);
      atmosphere = addAtmosphere();
      dock = createViewerDock({
        renderer, scene, camera, controls, rig, inspector, grid,
        lights: {key, rim, fill}, fog,
        points: atmosphere, particleCount: PARTICLE_COUNT, sensors, setDrift,
        onResize: resize, onResetView: () => setView("home"),
        onUserCamera: () => { userMoved = true; }, setAutoRotate, onUserInteract: touchIdle,
      });
      showPanel(defaultPanel());
      loading.hidden = true;
      setWorkspace(workspaceName);
      analysis.loadDemo(0).catch(() => {});
    }).catch((cause) => {
      console.error(cause);
      loading.hidden = true;
      setWorkspace("analysis");
      errorBox.hidden = false;
      errorText.textContent = `三维视图不可用：${cause?.message ?? "加载失败"}`;
    });
}
document.querySelector("#error-retry").addEventListener("click", start);
start();

/* ---- guided demo + home quick starts ---- */
guide = createDemoGuide({go: setWorkspace, getAnalysis: () => analysis, openDrawer});
lab = createLab();
quick = createQuickDemo({go: setWorkspace, getAnalysis: () => analysis, getLab: () => lab});
document.querySelector("#home-quick").addEventListener("click", () => quick.start());
document.querySelector("#top-quick").addEventListener("click", () => quick.start());
async function enterWithDemo() {
  if (analysis) await analysis.loadDemo(0);
  setWorkspace("analysis");
}
document.querySelector("#home-demo").addEventListener("click", enterWithDemo);
document.querySelector("#home-guide").addEventListener("click", () => guide.start());
document.querySelector("#home-import").addEventListener("click", () => {
  setWorkspace("analysis");
  document.querySelector("#import-csv").click();
});
document.querySelectorAll("#home [data-go]").forEach((b) => b.addEventListener("click", async () => {
  const go = b.dataset.go;
  if (go === "about") { setWorkspace("about"); return; }
  await enterWithDemo();
  if (go === "event" || go === "evidence") {
    document.querySelector("#sec-events-body .event-item")?.click();
    if (go === "evidence") document.querySelector("#sec-detail").open = true;
  }
}));

/* ---- toolbar wiring ---- */
document.querySelectorAll("#toolbar [data-view]").forEach((b) =>
  b.addEventListener("click", () => setView(b.dataset.view)));
document.querySelector("#reset-view").addEventListener("click", () => setView("home"));
const autoRotate = document.querySelector("#auto-rotate");
autoRotate.addEventListener("click", () => setAutoRotate(!controls.autoRotate));
document.querySelectorAll("#modes [data-mode]").forEach((b) =>
  b.addEventListener("click", () => setMode(b.dataset.mode)));
document.querySelector("#play").addEventListener("click", () => { playing = !playing; updatePlay(); });
document.querySelector("#anim-reset").addEventListener("click", () => { phase = 0; });
document.querySelector("#scenario").addEventListener("change", (e) => {
  scenario = e.target.value;
  applyScenarioAlerts();
  showPanel(scenario === "fault"
    ? `<h2>悬挂异常示意</h2><p class="group">预设动画 · 非诊断结论</p>
       <p>高亮一系减振器，叠加横向、垂向与摇头的简化运动，用于说明悬挂衰减异常时的车体姿态表现。</p>
       <p class="note">该动画为教学示意，不代表真实故障诊断或实车测量结果。</p>`
    : defaultPanel());
});

/* ---- mobile drawer ---- */
const drawerToggle = document.querySelector("#panel-toggle");
const drawerScrim = document.querySelector("#drawer-scrim");
function openDrawer() { document.body.classList.add("drawer-open"); drawerToggle.setAttribute("aria-expanded", "true"); }
function closeDrawer() { document.body.classList.remove("drawer-open"); drawerToggle.setAttribute("aria-expanded", "false"); }
drawerToggle.addEventListener("click", () => {
  const open = document.body.classList.toggle("drawer-open");
  drawerToggle.setAttribute("aria-expanded", String(open));
});
drawerScrim.addEventListener("click", closeDrawer);
window.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });

/* ---- hover feedback for pickable parts ---- */
let hoverAt = null;
canvas.addEventListener("pointerdown", touchIdle);
canvas.addEventListener("wheel", touchIdle, {passive: true});
canvas.addEventListener("pointermove", (event) => { hoverAt = [event.clientX, event.clientY]; });
canvas.addEventListener("pointerleave", () => { hoverAt = null; canvas.style.cursor = ""; });

/* ---- resize & loop ---- */
function resize() {
  const {clientWidth: w, clientHeight: h} = stage;
  if (!w || !h) return;
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
  if (rig && !userMoved) {
    camera.position.copy(viewAnim.center).add(homeSpot(aspectScale()));
    controls.target.copy(viewAnim.center);
    controls.update();
  }
}
new ResizeObserver(resize).observe(stage);
resize();

const ease = (t) => 1 - Math.pow(1 - t, 3);
let last = performance.now();
renderer.setAnimationLoop((now) => {
  const dt = Math.min((now - last) / 1000, .1); last = now;
  if (viewAnim.to && viewAnim.t < 1) {
    viewAnim.t = Math.min(1, viewAnim.t + dt * 2.2);
    camera.position.lerpVectors(viewAnim.from, viewAnim.to, ease(viewAnim.t));
  }
  if (rig) {
    if (workspaceName === "analysis" && analysis) {
      analysis.tick(now / 1000);
    } else if (workspaceName === "inspect" || workspaceName === "motion") {
      const target = mode === "motion" ? envelopes[scenario] : [0, 0, 0];
      for (let i = 0; i < 3; i++) envelope[i] += (target[i] - envelope[i]) * (1 - Math.exp(-dt * 5));
      if (playing && data) phase += dt * Math.PI * 2 / data.motion.period * Number(document.querySelector("#rate").value);
      rig.pose(phase,
        envelope[0] * Math.sin(phase), envelope[1] * Math.sin(phase), envelope[2] * Math.cos(phase));
    }
    if (hoverAt && inspector && workspaceName === "inspect" && mode === "parts") {
      canvas.style.cursor = inspector.hover(hoverAt[0], hoverAt[1]) ? "pointer" : "";
    }
    sensors?.update(stage.clientWidth, stage.clientHeight);
  }
  if (atmosphere && !reducedMotion) {
    atmosphere.rotation.z += dt * .012;
    atmosphere.position.z = Math.sin(now * .00012) * .12;
  }
  if (driftOn && !reducedMotion && !controls.autoRotate &&
      (workspaceName === "inspect" || workspaceName === "motion") &&
      now - lastInteract > 6000) {
    const offset = camera.position.clone().sub(controls.target);
    offset.applyAxisAngle(Z_AXIS, dt * .05);
    camera.position.copy(controls.target).add(offset);
  }
  controls.update();
  renderer.render(scene, camera);
});

/* test hook: deterministic inspection from the acceptance harness */
window.__railLab = {
  get analysis() { return analysis; },
  get rig() { return rig; },
  get inspector() { return inspector; },
  get sensors() { return sensors; },
  get guide() { return guide; },
  get dock() { return dock; },
  get lab() { return lab; },
  get quick() { return quick; },
  get workspace() { return workspaceName; },
  get mode() { return mode; },
  setWorkspace, setMode, renderer, scene, camera, controls, grid,
  lights: {key, rim, fill},
};
