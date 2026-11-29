/* One-click 60-second engineering tour. Every step drives the real handlers
   (demo load, event click, replay transport, workspace switch); the clock only
   paces them. Judges can pause, skip ahead, restart or exit at any time. */

const $ = (s) => document.querySelector(s);

const STEPS = [
  {
    title: "载入示例运行数据", dur: 7,
    text: "浏览器本地解析虚构演示批次：120 样本、双通道加速度，校验与统计口径同完整 Python 版。",
    enter: async ({go, getAnalysis}) => { go("analysis"); await getAnalysis()?.loadDemo(0); },
  },
  {
    title: "统计与异常检测", dur: 8,
    text: "均值、RMS、超阈值点数由当前样本直接计算；阈值 |a| > 1 m/s² 分轴统计，规则可改可复算。",
    enter: ({go}) => { go("analysis"); }, target: "#sec-stats",
  },
  {
    title: "定位异常并回查原始行号", dur: 8,
    text: "真实点击第一项异常事件：游标定位到起始样本，证据面板给出起止观测、峰值与原始 CSV 行号。",
    enter: ({go}) => { go("analysis"); $("#sec-events-body .event-item")?.click(); $("#sec-detail").open = true; },
    target: "#sec-detail",
  },
  {
    title: "三维转向架同步回放", dur: 14,
    text: "统一时间轴驱动三维视图：构架与轮对按事件类别做教学示意运动，相关结构高亮（类别 C，非实车运动重建）。",
    enter: ({go}) => { go("analysis"); const rate = $("#tl-rate"); if (rate) rate.value = "2"; const play = $("#tl-play"); if (play?.getAttribute("aria-pressed") !== "true") play?.click(); },
    target: "#stage",
  },
  {
    title: "31 自由度轮轨动力学成果", dur: 10,
    text: "完整 Python 引擎（3 车体 × 5 + 4 轮对 × 4 自由度）对直线/曲线/反曲线与悬挂衰减工况的真实求解结果，附证据 ID 与独立复算偏差。",
    enter: async ({go, getLab}) => { go("lab"); await getLab()?.ready; }, target: "#lab-case-tabs",
  },
  {
    title: "AI Copilot 与完整版实拍", dur: 8,
    text: "Copilot 工程工具链的真实离线规划输出，以及完整工程版实际运行截图、827 项回归等质量记录。",
    enter: ({getLab}) => { getLab()?.scrollTo("#lab-copilot"); },
  },
  {
    title: "复现与下载入口", dur: 6,
    text: "GitHub 仓库、Windows 一键安装与 RC3 便携包构建路径、本页数据复现命令都在「工程成果」页底部。",
    enter: ({getLab}) => { getLab()?.scrollTo("#lab-links"); },
  },
];

const TOTAL = STEPS.reduce((s, x) => s + x.dur, 0);

export function createQuickDemo({go, getAnalysis, getLab}) {
  const bar = $("#quick-demo");
  const idxEl = $("#qd-index"), titleEl = $("#qd-title"), textEl = $("#qd-text"), timerEl = $("#qd-timer");
  const progressEl = $("#qd-progress"), pauseBtn = $("#qd-pause");
  let running = false, paused = false, index = 0, elapsed = 0, stepElapsed = 0, last = 0, raf = 0, highlighted = null;

  function clearHighlight() {
    if (highlighted) highlighted.classList.remove("guide-target");
    highlighted = null;
  }
  function highlight(sel) {
    clearHighlight();
    if (!sel) return;
    const node = $(sel);
    if (!node) return;
    node.classList.add("guide-target");
    highlighted = node;
    node.scrollIntoView({block: "nearest", behavior: "smooth"});
  }
  function render() {
    const step = STEPS[index];
    idxEl.textContent = `${index + 1} / ${STEPS.length}`;
    titleEl.textContent = step.title;
    textEl.textContent = step.text;
    timerEl.textContent = `${Math.max(0, Math.ceil(TOTAL - elapsed))}s`;
    progressEl.style.width = `${Math.min(100, (elapsed / TOTAL) * 100).toFixed(1)}%`;
  }
  async function enterStep() {
    render();
    await STEPS[index].enter({go, getAnalysis, getLab});
    highlight(STEPS[index].target);
  }
  function tick(now) {
    if (!running || paused) return;
    const dt = (now - last) / 1000; last = now;
    elapsed += dt; stepElapsed += dt;
    if (stepElapsed >= STEPS[index].dur) {
      if (index < STEPS.length - 1) { index += 1; stepElapsed = 0; enterStep(); }
      else { finish(); return; }
    }
    render();
    raf = requestAnimationFrame(tick);
  }
  function finish() {
    running = false;
    titleEl.textContent = "演示完成";
    textEl.textContent = "60 秒闭环走完：数据 → 异常 → 行号证据 → 三维联动 → 31 自由度求解 → 完整版证据。现在可自由操作每个面板，或重新播放。";
    idxEl.textContent = "完成";
    timerEl.textContent = "0s";
    progressEl.style.width = "100%";
    clearHighlight();
  }
  async function start() {
    running = true; paused = false; index = 0; elapsed = 0; stepElapsed = 0;
    bar.hidden = false;
    pauseBtn.textContent = "暂停";
    last = performance.now();
    await enterStep();
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(tick);
  }
  function exit() {
    running = false; paused = false;
    cancelAnimationFrame(raf);
    bar.hidden = true;
    clearHighlight();
  }
  function togglePause() {
    if (!running) return;
    paused = !paused;
    pauseBtn.textContent = paused ? "继续" : "暂停";
    if (!paused) { last = performance.now(); raf = requestAnimationFrame(tick); }
  }
  async function skip() {
    if (!running) return start();
    if (index < STEPS.length - 1) {
      elapsed += stepElapsed = 0;
      for (let i = 0; i < index; i++) elapsed += STEPS[i].dur;
      index += 1;
      await enterStep();
      last = performance.now();
    } else finish();
    return undefined;
  }

  pauseBtn.addEventListener("click", togglePause);
  $("#qd-next").addEventListener("click", skip);
  $("#qd-restart").addEventListener("click", start);
  $("#qd-exit").addEventListener("click", exit);

  return {
    start, exit, skip, togglePause,
    get running() { return running && !paused; },
    get index() { return index; },
    get elapsed() { return elapsed; },
  };
}
