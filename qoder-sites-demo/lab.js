/* Engineering-results page: renders the real 31-DOF solver export
   (assets/wheelrail-lab.json, produced by qoder-sites-demo/tools/export_lab_data.py
   from the full Python engine) plus captured evidence from the local edition.
   Nothing here is computed live in the browser: every card is explicitly tagged
   离线预计算 / 完整版真实输出 / 本地实际运行采集. */

const $ = (s) => document.querySelector(s);

const CHANNELS = [
  {key: "body_lat_m_s2", label: "车体横向加速度", unit: "m/s²", color: "#82bbf6"},
  {key: "body_vert_m_s2", label: "车体垂向加速度", unit: "m/s²", color: "#50d3c3"},
  {key: "secondary_travel_max_mm", label: "二系最大行程", unit: "mm", color: "#fca549"},
  {key: "wheel_unload_max", label: "最大轮重减载率", unit: "—", color: "#ff7a6b"},
];

const METRIC_ROWS = [
  ["body_y_rms_m_s2", "车体横向 RMS", "m/s²", 4],
  ["body_z_rms_m_s2", "车体垂向 RMS", "m/s²", 4],
  ["roll_peak_mrad", "峰值侧滚", "mrad", 2],
  ["secondary_travel_peak_mm", "二系峰值行程", "mm", 2],
  ["wheel_unloading", "最大轮重减载率", "—", 3],
  ["tread_lateral_peak_kn", "踏面横向力峰值", "kN", 2],
  ["flange_proxy_peak_kn", "轮缘力代理峰值", "kN", 2],
  ["separated_samples", "失载样本数", "个", 0],
];

const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));

function drawPlot(canvas, series, caseLabel) {
  const dpr = Math.min(devicePixelRatio || 1, 2);
  const w = canvas.clientWidth || 900, h = canvas.clientHeight || 300;
  canvas.width = w * dpr; canvas.height = h * dpr;
  const ctx = canvas.getContext("2d");
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, w, h);
  const padL = 46, padR = 12, padT = 16, padB = 26, gap = 18;
  const panelH = (h - padT - padB - gap) / 2;
  const t = series.t_s;
  const xOf = (v) => padL + (v / t[t.length - 1]) * (w - padL - padR);
  const panels = [
    {keys: ["body_lat_m_s2", "body_vert_m_s2"], top: padT, label: "加速度 m/s²"},
    {keys: ["secondary_travel_max_mm", "wheel_unload_max"], top: padT + panelH + gap, label: "行程 mm ／ 减载率 —"},
  ];
  ctx.font = "11px Cascadia Mono, Consolas, monospace";
  for (const panel of panels) {
    let lo = Infinity, hi = -Infinity;
    for (const key of panel.keys) for (const v of series[key]) { if (v < lo) lo = v; if (v > hi) hi = v; }
    if (hi - lo < 1e-9) { hi += 1; lo -= 1; }
    const pad = (hi - lo) * .08; lo -= pad; hi += pad;
    const yOf = (v) => panel.top + panelH - ((v - lo) / (hi - lo)) * panelH;
    ctx.strokeStyle = "#1d3048"; ctx.lineWidth = 1;
    ctx.strokeRect(padL, panel.top, w - padL - padR, panelH);
    ctx.fillStyle = "#7d92a8";
    ctx.fillText(panel.label, padL + 6, panel.top + 13);
    ctx.fillText(lo.toFixed(2), 6, panel.top + panelH);
    ctx.fillText(hi.toFixed(2), 6, panel.top + 10);
    if (lo < 0 && hi > 0) {
      ctx.strokeStyle = "#2c4258"; ctx.setLineDash([3, 3]);
      ctx.beginPath(); ctx.moveTo(padL, yOf(0)); ctx.lineTo(w - padR, yOf(0)); ctx.stroke();
      ctx.setLineDash([]);
    }
    for (const key of panel.keys) {
      const ch = CHANNELS.find((c) => c.key === key);
      ctx.strokeStyle = ch.color; ctx.lineWidth = 1.5; ctx.beginPath();
      series[key].forEach((v, i) => (i ? ctx.lineTo(xOf(t[i]), yOf(v)) : ctx.moveTo(xOf(t[i]), yOf(v))));
      ctx.stroke();
    }
  }
  ctx.fillStyle = "#7d92a8";
  const ticks = 6;
  for (let i = 0; i <= ticks; i++) {
    const tv = (t[t.length - 1] * i) / ticks;
    ctx.fillText(`${tv.toFixed(1)}s`, xOf(tv) - 12, h - 8);
  }
  ctx.fillStyle = "#a8bbce";
  ctx.fillText(`工况：${caseLabel} · 100 Hz 求解 · 150 点抽稀展示`, padL, h - 8);
}

const fmt = (v, digits) => (v === null || v === undefined ? "—" : Number(v).toFixed(digits));

export function createLab() {
  let payload = null, current = "curve";
  const tabsEl = $("#lab-case-tabs"), legendEl = $("#lab-legend"), metricsEl = $("#lab-metrics");
  const canvas = $("#lab-curve");

  function renderCase() {
    const item = current === "degraded" ? payload.degraded : payload.cases[current];
    drawPlot(canvas, item.series, item.label);
    metricsEl.innerHTML = `<table class="cap-table"><thead><tr><th>指标</th><th>数值</th><th>单位</th></tr></thead><tbody>${
      METRIC_ROWS.map(([key, label, unit, d]) =>
        `<tr><td>${label}</td><td class="mono">${fmt(item.metrics[key], d)}</td><td>${unit}</td></tr>`).join("")
    }</tbody></table>
    <p class="note mono">evidence ${esc(item.evidence_id)} · solve ${item.solve_seconds}s · ${item.samples} 样本</p>`;
    tabsEl.querySelectorAll("button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.case === current)));
  }

  function tabs() {
    const items = Object.entries(payload.cases).map(([k, v]) => [k, v.label])
      .concat([["degraded", payload.degraded.label]]);
    tabsEl.innerHTML = items.map(([k, label]) =>
      `<button type="button" role="tab" data-case="${k}" aria-selected="false">${esc(label)}</button>`).join("");
    tabsEl.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => { current = b.dataset.case; renderCase(); }));
  }

  function meta() {
    $("#lab-meta").innerHTML = [
      `模型 ${payload.model} · 31 自由度（3 车体 × 5 + 4 轮对 × 4）`,
      `导出 ${payload.generated_at} · 提交 ${String(payload.git_revision).slice(0, 8)}`,
      `20 m/s · 3 s 时窗 · 100 Hz 输出网格`,
      `来源：${payload.source}（实验性教学模型，非实车数据）`,
    ].map((t) => `<span class="lab-chip mono">${esc(t)}</span>`).join("");
  }

  function degradedCard() {
    const base = payload.cases.curve.metrics, deg = payload.degraded.metrics;
    const rows = [["body_y_rms_m_s2", "车体横向 RMS m/s²", 4], ["secondary_travel_peak_mm", "二系峰值行程 mm", 2],
      ["wheel_unloading", "最大轮重减载率", 3], ["flange_proxy_peak_kn", "轮缘力代理峰值 kN", 2]];
    $("#lab-degraded").innerHTML = `<table class="cap-table"><thead><tr><th>指标</th><th>名义</th><th>衰减 20%</th></tr></thead><tbody>${
      rows.map(([k, l, d]) => `<tr><td>${l}</td><td class="mono">${fmt(base[k], d)}</td><td class="mono">${fmt(deg[k], d)}</td></tr>`).join("")
    }</tbody></table><p class="note">${esc(payload.degraded.note)}。差异只描述声明模型在声明工况下的计算响应，不构成故障判定。</p>`;
  }

  function solverCard() {
    const c = payload.solver_check;
    const ok = c.body_y_rms_delta_m_s2 <= c.tolerance.body_y_rms_m_s2
      && c.travel_peak_delta_mm <= c.tolerance.secondary_travel_peak_mm;
    $("#lab-solver-check").innerHTML = `<p>${esc(c.method)}。</p>
      <ul class="plain-list">
        <li>车体横向 RMS 偏差 <b class="mono">${c.body_y_rms_delta_m_s2.toFixed(5)}</b> m/s²（容差 ${c.tolerance.body_y_rms_m_s2}）</li>
        <li>二系行程峰值偏差 <b class="mono">${c.travel_peak_delta_mm.toFixed(4)}</b> mm（容差 ${c.tolerance.secondary_travel_peak_mm}）</li>
      </ul>
      <p><span class="badge ${ok ? "local" : "fiction"}">${ok ? "交叉复算在声明容差内一致" : "超出容差，见完整工程版记录"}</span></p>
      <p class="note mono">独立复算 evidence ${esc(c.evidence_id)}</p>`;
  }

  function copilotCard() {
    const cp = payload.copilot;
    $("#lab-copilot").innerHTML = `<p class="note">${esc(cp.note)}。</p>` + cp.plans.map((p) => `<div class="lab-plan">
      <p class="lab-prompt">“${esc(p.prompt)}”</p>
      <ol>${p.steps.map((s) => `<li><span class="mono">${esc(s.tool)}</span> <code>${esc(JSON.stringify(s.args ?? {}))}</code></li>`).join("")}</ol>
    </div>`).join("");
  }

  function gallery() {
    const shots = [
      ["01-overview", "运行总览：车辆、批次、速度/加速度通道与异常区段同屏"],
      ["02-linked", "联动分析：异常事件驱动三维回放与仪表读数"],
      ["03b-wheelrail31", "高级轮轨动力学（31 自由度）完整版求解界面"],
      ["04-vibration", "振动与频谱：FFT/PSD 与平稳性指标页面"],
      ["05b-copilot-answer", "AI Copilot 工作台：离线工具链真实应答（无密钥模式）"],
      ["06-report", "分析报告页：PDF 导出与证据溯源"],
    ];
    $("#lab-gallery").innerHTML = shots.map(([file, cap]) => `<figure class="lab-shot">
      <img src="assets/evidence/${file}.webp" alt="${esc(cap)}" loading="lazy">
      <figcaption>${esc(cap)}</figcaption></figure>`).join("")
      + `<p class="note">截图由自动化浏览器于 2026-11-29 从本地完整工程版（公开虚构演示数据）实际运行界面采集，采集脚本见 tools/capture_full_app.cjs；画面内容为教学演示，非实车数据。</p>`;
  }

  function qualityCard() {
    $("#lab-quality").innerHTML = `<ul class="plain-list">
      <li>全量回归：合并独立临时目录复跑后 <b>827 项 pytest 通过、0 失败</b>（本机 Python 3.13 记录，2026-11-29）。</li>
      <li>Python 完整版：隔离虚构数据上通过 <b>9 组 Edge 浏览器流程</b>（CSV 校验、采样、频谱、转向架、联动与孪生、31 自由度、复算恢复、多轮 Copilot、PDF）。</li>
      <li>在线参赛版：静态站点通过 <b>56/56 项浏览器单测</b>，三个视口完成 GLB 与回放检查（tests/index.html 可复跑）。</li>
      <li>数值验证：31 自由度曲线工况经 DOP853 与 RK45 同工况容差复算（见上）；CSV 49 MiB 内存校验约 5.6 s（单机基准）。</li>
    </ul><p class="note">以上为开发机自测记录，非第三方或工业认证；实车验证未开展。</p>`;
  }

  function linksCard() {
    $("#lab-links").innerHTML = `<ul class="plain-list">
      <li>源码与全部提交历史：<a href="https://github.com/wangjiarong15-ops/RailVehicle-Lab" target="_blank" rel="noopener">github.com/wangjiarong15-ops/RailVehicle-Lab</a>（main 分支，含 evolution I–XII 演进分支与 RC3 冻结记录）。</li>
      <li>本地完整版：仓库内 <code>setup_windows.bat</code> + <code>start_windows.bat</code> 一键安装启动；V1.0-RC3 Windows x64 便携包（约 172 MB）按 <code>packaging/</code> 流程从提交 <code>ec7e9d8e</code> 构建，含 SHA-256 清单。</li>
      <li>本页数据复现：<code>.venv/Scripts/python.exe qoder-sites-demo/tools/export_lab_data.py</code>（需完整依赖环境）。</li>
      <li>在线版与完整版的判定规则同源：异常口径基线由 <code>qoder-sites-demo/tests/expected.json</code> 对齐。</li>
    </ul>`;
  }

  const ready = fetch("assets/wheelrail-lab.json")
    .then((r) => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
    .then((json) => {
      payload = json;
      meta(); tabs(); renderCase(); degradedCard(); solverCard(); copilotCard(); gallery(); qualityCard(); linksCard();
      legendEl.innerHTML = CHANNELS.map((c) =>
        `<span><i style="background:${c.color}"></i>${c.label}（${c.unit}）</span>`).join("");
      window.addEventListener("resize", () => drawPlot(canvas, (current === "degraded" ? payload.degraded : payload.cases[current]).series,
        (current === "degraded" ? payload.degraded : payload.cases[current]).label));
      return json;
    })
    .catch((e) => { $("#lab-meta").innerHTML = `<span class="lab-chip">工程成果数据加载失败：${esc(e.message)}</span>`; });

  return {
    get data() { return payload; },
    ready,
    selectCase(key) { if (payload && payload.cases[key] || key === "degraded") { current = key; renderCase(); } },
    scrollTo(id) { const el = $(id); el?.scrollIntoView({behavior: "smooth", block: "start"}); },
  };
}
