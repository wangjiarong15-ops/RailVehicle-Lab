const assert = require("node:assert/strict");
const {mkdir,readFile,writeFile} = require("node:fs/promises");
const {resolve} = require("node:path");
const {chromium} = require(process.env.RAIL_PLAYWRIGHT_MODULE || "playwright");

const address=new URL(process.argv[2]);
assert.equal(address.hostname,"127.0.0.1");
const output=resolve(process.argv[3]);

async function download(page,name) {
  const ready=page.waitForEvent("download");
  await page.getByRole("button",{name,exact:true}).click();
  return readFile(await (await ready).path());
}

function iframe(page) {
  return page.frameLocator('iframe[title*="bogie_viewer"]').first();
}

async function verifyTrack(frame) {
  const viewport=frame.locator('#workbench[data-wheelrail="true"]');
  await viewport.waitFor({timeout:45000});
  assert.equal(await viewport.getAttribute("data-carbody"),"blender");
  assert.equal(await viewport.getAttribute("data-wheelrail-glb"),"true");
  const slider=frame.locator("#sim-time");
  await slider.evaluate(node=>{
    node.value="225";
    node.dispatchEvent(new Event("input",{bubbles:true}));
  });
  await viewport.evaluate(node=>new Promise((done,fail)=>{
    const end=performance.now()+10000;
    function check() {
      if (Math.abs(+node.dataset.wheelrailStation-35.2)<1e-8
          && +node.dataset.wheelrailHeading>0 && +node.dataset.triangles>1000) return done();
      if (performance.now()>end) return fail(Error("线路里程、姿态或网格未跟随求解帧更新 "+JSON.stringify({...node.dataset})));
      requestAnimationFrame(check);
    }
    check();
  }));
  assert(Math.abs(+await frame.locator("#response-cursor").getAttribute("x1")-750)<.01);
  const normal=(await viewport.getAttribute("data-wheelrail-normal")).split(",").map(Number);
  assert.equal(normal.length,2);
  assert(normal.every(x=>x>1000));
  await frame.locator("#sim-next").click();
  assert.equal(+await slider.inputValue(),226);
  await frame.locator("#sim-reset").click();
  assert.equal(+await slider.inputValue(),0);
  await frame.locator("#sim-play").click();
  await slider.evaluate(node=>new Promise((done,fail)=>{
    const end=performance.now()+8000;
    function check() {
      if (+node.value>3) return done();
      if (performance.now()>end) return fail(Error("播放未推进求解帧"));
      requestAnimationFrame(check);
    }
    check();
  }));
  await frame.locator("#sim-play").click();
  await slider.evaluate(node=>{
    node.value="225";
    node.dispatchEvent(new Event("input"));
  });
  return viewport;
}

async function verifyPresentation(frame, viewport, capture, record) {
  const scale=frame.locator("#wheelrail-scale");
  const raw=await frame.locator("#sim-values").innerText();
  const current=()=>viewport.evaluate(node=>({...node.dataset}));
  const trueState=await current();
  await scale.selectOption("amplified");
  await frame.getByLabel("横向动画倍率").selectOption("20");
  await frame.getByLabel("垂向动画倍率").selectOption("10");
  await frame.getByLabel("角位移动画倍率").selectOption("5");
  await frame.locator('#workbench[data-wheelrail-mode="20,10,5"]').waitFor();
  const amplified=await current();
  for (const key of ["wheelrailNormal","wheelrailStation","wheelrailSample"]) assert.equal(amplified[key],trueState[key]);
  assert.notEqual(amplified.wheelrailDisplay,trueState.wheelrailDisplay);
  assert.equal(await frame.locator("#sim-values").innerText(),raw);
  await capture("amplified-20-10-5");
  await scale.selectOption("engineering");
  await frame.locator('#workbench[data-wheelrail-mode="engineering"]').waitFor();
  assert.equal((await current()).wheelrailDisplay,trueState.wheelrailDisplay);
  await frame.getByText(/前轴左 \/ 右减载/).first().waitFor();
  await capture("engineering");
  if (record) {
    const canvas=frame.locator("#surface canvas").first();
    await canvas.evaluate(node=>{
      const stream=node.captureStream(20);
      const recorder=new MediaRecorder(stream,{mimeType:"video/webm;codecs=vp8"});
      const chunks=[];
      const data=new Promise(resolve=>{
        recorder.ondataavailable=event=>chunks.push(event.data);
        recorder.onstop=()=>{
          stream.getTracks().forEach(track=>track.stop());
          const reader=new FileReader();
          reader.onload=()=>resolve(reader.result);
          reader.readAsDataURL(new Blob(chunks,{type:"video/webm"}));
        };
      });
      node.wheelRailRecording={recorder,data};
      recorder.start();
    });
    await frame.locator("#sim-reset").click();
    await frame.locator("#sim-play").click();
    const trace=await viewport.evaluate(node=>new Promise(resolve=>{
      const frames=[];
      const start=performance.now();
      function tick(now) {
        frames.push([now-start,+node.dataset.wheelrailSample,node.dataset.resources]);
        if (now-start>=2300) resolve(frames);
        else requestAnimationFrame(tick);
      }
      requestAnimationFrame(tick);
    }));
    assert(trace.some(([,sample])=>sample>0 && !Number.isInteger(sample)));
    assert(trace.at(-1)[1]>trace[0][1]);
    await frame.locator("#sim-play").click();
    const encoded=await canvas.evaluate(node=>{
      const {recorder,data}=node.wheelRailRecording;
      delete node.wheelRailRecording;
      recorder.stop();
      return data;
    });
    const video=Buffer.from(encoded.split(",")[1],"base64");
    assert.equal(video.subarray(0,4).toString("hex"),"1a45dfa3");
    assert(video.length>4096);
    await writeFile(resolve(output,"wheelrail-live-edge.webm"),video);
    await writeFile(resolve(output,"wheelrail-live-telemetry.json"), JSON.stringify({edge:await current(),trace},null,2));
  }
  await scale.selectOption("true");
}

async function verifyLoop(frame,viewport) {
  const slider=frame.locator("#sim-time");
  const play=frame.locator("#sim-play");
  const rate=frame.locator("#sim-rate");
  const loop=frame.locator("#wheelrail-loop");
  const plot=frame.locator("#response-plot");
  await plot.scrollIntoViewIfNeeded();
  const {width,height}=await plot.boundingBox();
  await plot.click({position:{x:Math.round(width/2),y:Math.round(height/2)}});
  assert(Math.abs(+await slider.inputValue()-150)<=1);
  await slider.evaluate(node=>{
    node.value=String(+node.max-2);
    node.dispatchEvent(new Event("input",{bubbles:true}));
  });
  await rate.selectOption(".25");
  await loop.check();
  await play.click();
  await viewport.evaluate(node=>new Promise((resolve,reject)=>{
    const limit=performance.now()+6000;
    function check() {
      if (node.dataset.playing==="true" && +node.dataset.wheelrailSample<80) return resolve();
      if (performance.now()>limit) return reject(Error("慢速循环未回到首段"));
      requestAnimationFrame(check);
    }
    check();
  }));
  await play.click();
  await loop.uncheck();
  await rate.selectOption("1");
}

async function audit(browser,width,height,theme) {
  const page=await browser.newPage({viewport:{width,height},acceptDownloads:true});
  const errors=[];
  page.on("pageerror",error=>errors.push(error.message));
  await page.route("**/*",route=>new URL(route.request().url()).origin===address.origin ||
    /^(blob:|data:)/.test(route.request().url()) ? route.continue() : route.abort());
  const capture=name=>page.screenshot({path:resolve(output,`${width}-${theme}-${name}.png`)});
  const url=new URL(address);
  url.searchParams.set("rail_page","动力学仿真");
  url.searchParams.set("embed_options",theme+"_theme");
  try {
    await page.goto(url.href);
    await page.getByRole("combobox",{name:"计算工况"}).click();
    await page.getByText("高级轮轨动力学（31 自由度）",{exact:true}).click();
    await page.getByRole("heading",{name:"高级轮轨动力学",exact:true}).waitFor();
    const frame=iframe(page);
    const viewport=await verifyTrack(frame);
    await frame.locator("#surface").scrollIntoViewIfNeeded();
    await capture("curve-3d");
    await verifyPresentation(frame,viewport,capture,width===1920);
    await verifyLoop(frame,viewport);
    await frame.locator("#wheelrail-target").selectOption("vehicle");
    await frame.locator("#inspect-travel").click();
    assert.equal(await frame.locator("#wheelrail-target").inputValue(),"front_secondary");
    assert.equal(await frame.locator("#lateral-signal").inputValue(),"support_side_l_m");
    assert.equal(await frame.locator("#sim-rate").inputValue(),".25");
    const peakTime = await frame.locator("#sim-time").inputValue();
    assert(+peakTime > 0);
    const reading = await frame.locator("#sim-values").innerText();
    await frame.locator("#surface").evaluate(el=>el.scrollIntoView({block:"center"}));
    await frame.locator("#surface").evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve()))));
    await capture("travel-peak");
    await frame.locator("#wheelrail-scale").selectOption("true");
    assert.equal(await frame.locator("#sim-values").innerText(),reading);
    assert.equal(await frame.locator("#sim-time").inputValue(),peakTime);
    await frame.locator("#sim-rate").selectOption("1");
    await frame.locator("#wheelrail-target").selectOption("vehicle");
    await frame.locator("#wheelrail-forces").click();
    await frame.locator("#wheelrail-focus").click();
    assert.equal(await frame.locator("#wheelrail-focus").getAttribute("aria-pressed"),"true");
    await frame.locator("#wheelrail-vector-note:not([hidden])").waitFor();
    await capture("wheel-rail-contact");
    if(width===1366) {
      await page.getByRole("button",{name:"将轮轨工况交给 AI 助手",exact:true}).click();
      const chat=page.getByTestId("stChatInputTextArea");
      await chat.fill("建立曲线通过试验，速度 20 m/s，曲线半径 450 m，比较左右悬挂不对称，二系垂向行程不超过 35 mm，预算 6 次，独立复算并生成报告。");
      await chat.press("Enter");
      await page.getByRole("button",{name:"生成轮轨试验审批计划",exact:true}).click();
      await page.getByText(/待审批 · 1 个速度与半径组合 · 至多 6 次求解/).waitFor();
      assert.equal(await page.getByRole("heading",{name:"曲线试验证据",exact:true}).count(),0);
      await page.getByRole("button",{name:"批准执行轮轨试验",exact:true}).click();
      await page.getByRole("heading",{name:"曲线试验证据",exact:true}).waitFor({timeout:150000});
      const archive=JSON.parse((await download(page,"下载轮轨试验证据 JSON")).toString());
      assert.equal(archive.solves,6);
      assert.equal(archive.plan.max_travel_mm,35);
      assert(archive.comparison.qualified);
      assert(archive.comparison.candidate.rows.every(row=>row.solver.method==="RK45"));
      assert.equal((await download(page,"下载轮轨试验 PDF")).subarray(0,5).toString(),"%PDF-");
      await page.getByText("打开复算双视窗",{exact:true}).click();
      await frame.locator("#twin-panes:not([hidden])").waitFor({timeout:55000});
      await verifyTrack(frame);
      const comparison=frame.locator('#workbench[data-wheelrail="true"]');
      assert.notEqual(await comparison.getAttribute("data-wheelrail-other"),"");
      await frame.locator("#surface").scrollIntoViewIfNeeded();
      await capture("verified-comparison");
    } else {
      await page.getByRole("combobox",{name:"同线路悬挂双工况"}).click();
      await page.getByText("对照 · 右二系刚度及阻尼 80%",{exact:true}).click();
      await frame.locator("#twin-panes:not([hidden])").waitFor({timeout:55000});
      await verifyTrack(frame);
      await frame.locator("#surface").scrollIntoViewIfNeeded();
      await capture("live-case-comparison");
      const speed=page.getByRole("spinbutton",{name:"运行速度（m/s）"});
      await speed.fill("55");
      await page.getByRole("button",{name:"计算轮轨响应",exact:true}).click();
      const boundary=page.getByText(/^触及实验模型小位移范围，积分在 \d+\.\d{6} s 终止。body_y = -65\.000 mm。$/);
      await boundary.waitFor({timeout:55000});
      const stopTime=Number((await boundary.innerText()).match(/积分在 (\d+\.\d+) s/)[1]);
      assert(stopTime>0 && stopTime<3,"The limit must interrupt the requested 3 s window");
      // The error and removal of stale iframe content are separate Streamlit deltas.
      await page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]').waitFor();
      await page.locator('[data-stale="true"]').first().waitFor({state:"detached"});
      assert.equal(await frame.locator('#workbench[data-wheelrail="true"]').count(),0);
      await capture("outside-model-range");
    }
    assert.equal(await page.getByTestId("stException").count(),0);
    assert.deepEqual(errors,[]);
    console.log(`${width}x${height} ${theme}: wheel-rail station, frame cursor, playback, vectors and close-up passed.`);
  } catch(error) {
    await capture("failure");
    throw error;
  } finally { await page.close(); }
}

(async()=>{
  await mkdir(output,{recursive:true});
  const browser=await chromium.launch({executablePath:process.env.RAIL_BROWSER_PATH,
    args:["--use-angle=swiftshader","--enable-unsafe-swiftshader"]});
  try{
    await audit(browser,1366,768,"dark");
    await audit(browser,1920,1080,"light");
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
