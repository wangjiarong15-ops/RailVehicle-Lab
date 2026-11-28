const assert = require("node:assert/strict");
const {writeFile} = require("node:fs/promises");
const {chromium} = require(process.env.RAIL_PLAYWRIGHT_MODULE || "playwright");

const address = new URL(process.argv[2]);
assert.equal(address.hostname,"127.0.0.1");
address.searchParams.set("rail_page","数字孪生工作台");
const output = process.argv[3];
const duration = Number(process.argv[4] || 180)*1000;
assert(Number.isFinite(duration) && duration >= 5000 && duration <= 1800000);
const viewer = 'iframe[title*="bogie_viewer"]';

async function play(page, dual) {
  const frame = page.frameLocator(viewer).first();
  const root = frame.locator('#workbench[data-vehicle-overview="true"][data-carbody="blender"]');
  await root.waitFor({timeout:90000});
  assert.equal(await frame.locator("#twin-panes").isVisible(),dual);
  await frame.getByRole("button",{name:"播放",exact:true}).click();
  await frame.locator('#workbench[data-playing="true"]').waitFor();
  const result = await root.locator("canvas").evaluate(async (canvas,milliseconds)=>{
    const root = canvas.closest("#workbench"), gl = canvas.getContext("webgl2");
    const debug = gl.getExtension("WEBGL_debug_renderer_info");
    const video = document.createElement("video");
    const stream = canvas.captureStream();
    const frames = [], samples = [];
    let handle, timer, replayTimer, replays = 0;
    video.muted = true;
    video.srcObject = stream;
    video.style.cssText = "position:absolute;top:0;left:0;width:42px;height:28px;z-index:5";
    root.append(video);
    const onFrame = time => { frames.push(time); handle = video.requestVideoFrameCallback(onFrame); };
    try {
      handle = video.requestVideoFrameCallback(onFrame);
      await video.play();
      const started = performance.now(), first = Number(root.dataset.frames);
      const sample = () => ({seconds:(performance.now()-started)/1000,
        heap_bytes:performance.memory?.usedJSHeapSize ?? null,
        resources:root.dataset.resources ? JSON.parse(root.dataset.resources) : null,
        submitted:Number(root.dataset.frames)-first,captured:frames.length,replays});
      timer = setInterval(()=>samples.push(sample()),30000);
      const play = root.querySelector("#sim-play");
      // Observation clips intentionally stop at the last sample. Restart only through the real UI.
      replayTimer = setInterval(()=>{
        if (play.textContent === "播放") { play.click(); replays++; }
      },120);
      await new Promise(resolve=>setTimeout(resolve,milliseconds));
      const deltas = frames.slice(1).map((stamp,i)=>stamp-frames[i]).sort((a,b)=>a-b);
      const p = q => deltas[Math.floor((deltas.length-1)*q)] ?? null;
      return {renderer:root.dataset.renderer,adapter:debug ? gl.getParameter(debug.UNMASKED_RENDERER_WEBGL) : null,
        p50_ms:p(.5),p95_ms:p(.95),p99_ms:p(.99),samples:[...samples,sample()]};
    } finally {
      clearInterval(timer);
      clearInterval(replayTimer);
      video.cancelVideoFrameCallback(handle);
      stream.getTracks().forEach(track=>track.stop());
      video.remove();
    }
  },duration);
  assert(result.samples.at(-1).captured > 100 && result.samples.at(-1).submitted > 100);
  if (duration >= 30000) assert(result.samples.at(-1).replays >= 2);
  const pause = frame.getByRole("button",{name:"暂停",exact:true});
  if (await pause.isVisible()) await pause.click();
  return result;
}

(async()=>{
  const browser = await chromium.launch({executablePath:process.env.RAIL_BROWSER_PATH});
  try {
    const page = await browser.newPage({viewport:{width:1366,height:768}});
    const errors = [];
    page.on("pageerror",error=>errors.push(error.message));
    await page.route("**/*",route=>new URL(route.request().url()).origin===address.origin ||
      /^(blob:|data:)/.test(route.request().url()) ? route.continue() : route.abort());
    const cdp = await page.context().newCDPSession(page);
    await cdp.send("Performance.enable");
    async function afterUnload() {
      await page.locator(viewer).waitFor({state:"detached"});
      await cdp.send("HeapProfiler.collectGarbage");
      const {metrics} = await cdp.send("Performance.getMetrics");
      return {...await cdp.send("Memory.getDOMCounters"),heap_bytes:metrics.find(row=>row.name==="JSHeapUsedSize").value};
    }
    await page.goto(address.href);
    const single = await play(page,false);
    await page.getByText("工程优化中心",{exact:true}).first().click();
    const afterSingle = await afterUnload();
    await page.getByRole("button",{name:"运行有界优化",exact:true}).click();
    const dual = await play(page,true);
    await page.getByTestId("stSidebar").getByRole("button",{name:"工作台首页",exact:true}).click();
    const afterDual = await afterUnload();
    assert.deepEqual(errors,[]);
    await writeFile(output,JSON.stringify({scope:"synthetic twin single/dual; captured frames and post-GC page state",
      dimensions:[1366,768],single,afterSingle,dual,afterDual,dedicated_vram_measured:false},null,2));
    console.log(`${single.samples.at(-1).captured} captured single frames; ${dual.samples.at(-1).captured} captured dual frames.`);
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
