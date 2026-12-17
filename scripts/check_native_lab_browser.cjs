const assert = require("node:assert/strict");
const {mkdir,readFile,writeFile} = require("node:fs/promises");
const {resolve} = require("node:path");
const {chromium} = require(process.env.RAIL_PLAYWRIGHT_MODULE || "playwright");
const address = new URL(process.argv[2]);
assert.equal(address.hostname,"127.0.0.1");
const output = resolve(process.argv[3]);
const button = (page,name) => page.getByRole("button",{name,exact:true});
const heading = (page,name) => page.getByRole("heading",{name,exact:true});
const nav = (page,name) => page.getByTestId("stSidebar").getByRole("button",{name,exact:true});
const native = process.env.RAIL_IX_NATIVE==="1";

async function archive(page,filename) {
  const ready=page.waitForEvent("download");
  await button(page,"导出研究证据 JSON").click();
  const data=await ready;
  // Preserve Python float tokens and negative zeros for independent receipt verification.
  const bytes=await readFile(await data.path());
  if(filename)await writeFile(resolve(output,filename),bytes);
  return JSON.parse(bytes);
}

async function prepare(page,theme) {
  await page.route("**/*",r=>new URL(r.request().url()).origin===address.origin ||
    /^(data:|blob:)/.test(r.request().url())?r.continue():r.abort());
  const url=new URL(address);
  url.searchParams.set("embed_options",theme+"_theme");
  await page.goto(url.href);
  await heading(page,"工程工作台").waitFor();
}

// Independent trajectory oracle for the 8 m straight + 24 m transition + R2000 arc.
async function checkUpperSpeed(browser) {
  const p=await browser.newPage({viewport:{width:1920,height:1080},acceptDownloads:true});
  try {
    await prepare(p,"light");
    await p.getByTestId("stSidebar").getByRole("button",{name:/AI 助手$/}).click();
    const input=p.getByTestId("stChatInput").locator("textarea").first();
    await input.fill("研究二系垂向阻尼下降 20%，速度 198 km/h，半径 2000 m");
    await input.press("Enter");
    await p.getByText(/待批准 · 55 m\/s/).waitFor();
    await button(p,"批准并加入本地队列").click();
    const replay=button(p,"同步回放基线与衰退工况");
    const stop=p.getByText(/本轮阻尼对照未完成.*小位移范围.*body_y/);
    await stop.waitFor({timeout:140000});
    assert.equal(await replay.count(),0);
    await stop.evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
    await p.screenshot({path:resolve(output,"limit.png"),animations:"disabled"});
    await p.getByRole("textbox",{name:"本轮目标",exact:true}).fill("速度改为 144 km/h");
    await button(p,"生成本轮计划").click();
    await p.getByText(/待批准 · 40 m\/s/).waitFor();
    await button(p,"批准并加入本地队列").click();
    await replay.waitFor({timeout:140000});
    const {tools,task}=await archive(p,"upper-speed.json");
    assert.equal(task.rounds.length,2);
    const failure=tools.r0_base;
    assert.equal(failure.status,"failed");
    assert.equal(failure.error_type,"DisplacementLimit");
    assert.equal(failure.dof,"body_y");
    assert(Math.abs(failure.value_si+.065)<1e-10);
    assert.equal(tools.r0_pair.status,"skipped");
    assert(tools.r8_verify.output.metrics.passed);
    const r=tools.r8_base.output.response;
    assert.equal(r.case.speed_m_s,40);
    assert.equal(r.case.route.sections.at(-1).end_curvature_m_inv,1/2000);
    await replay.click();
    const frame=p.frameLocator('iframe[title*="bogie_viewer"]').first();
    const root=frame.locator("#workbench[data-wheelrail-glb=true]");
    await root.waitFor();
    await frame.locator("#wheelrail-target").selectOption("vehicle");
    await root.scrollIntoViewIfNeeded();
    // Streamlit sets the component theme on <html>, not on the workbench node.
    const note=frame.locator("#wheelrail-display-note");
    assert.equal(await note.evaluate(el=>getComputedStyle(el).color),"rgb(66, 89, 106)");
    const samples=[];
    for(const i of [20,55,120,250,300]){
      await frame.locator("#sim-time").evaluate((node,n)=>{
        node.value=String(n);node.dispatchEvent(new Event("input"));
      },i);
      await frame.locator('[data-wheelrail-sample="'+i+'"]').waitFor();
      const station=+await root.getAttribute("data-wheelrail-station");
      const heading=+await root.getAttribute("data-wheelrail-heading");
      const bearing=station<=8?0:station<=32?(station-8)**2/(48*2000):(station-20)/2000;
      assert(Math.abs(station-(40*i/100+r.station_m[0][0]))<1e-9);
      assert(Math.abs(heading-(bearing+r.q[i][4]))<1e-10);
      assert(Math.abs(+await frame.locator("#response-cursor").getAttribute("x1")-i/300*1000)<.001);
      samples.push({t_s:i/100,station_m:station,heading_rad:heading,bearing_rad:bearing,yaw_rad:r.q[i][4]});
      if(i===250)await p.screenshot({path:resolve(output,"upper.png"),animations:"disabled"});
    }
    await writeFile(resolve(output,"trajectory.json"),JSON.stringify({
      evidence:r.evidence_id,case:r.case,termination:failure,verification:tools.r8_verify.output.metrics,samples
    },null,2));
  } catch(error) {
    console.error((await p.locator("body").innerText()).slice(-1200));
    await p.screenshot({path:resolve(output,"upper-error.png")});
    throw error;
  } finally {await p.close();}
}

(async()=>{
  await mkdir(output,{recursive:true});
  const browser=await chromium.launch({executablePath:process.env.RAIL_BROWSER_PATH,
    args:native?[]:["--use-angle=swiftshader","--enable-unsafe-swiftshader"]});
  const page=await browser.newPage({viewport:{width:1366,height:768},acceptDownloads:true});
  const shot=name=>page.screenshot({animations:"disabled",path:resolve(output,name+".png")});
  page.setDefaultTimeout(22000);
  try {
    await prepare(page,"dark");
    await page.getByTestId("stSidebar").getByRole("button",{name:/AI 助手$/}).click();
    const chat=page.getByTestId("stChatInput").locator("textarea").first();
    await chat.fill("研究减振器阻尼下降对车辆振动的影响");
    await chat.press("Enter");
    await heading(page,"待审批结构化计划").waitFor();
    const edit=page.getByText("调整工况参数",{exact:true});
    await page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]').waitFor();
    await edit.click();
    const speedInput=page.getByRole("spinbutton",{name:"速度（m/s）",exact:true});
    await speedInput.fill("23");
    await speedInput.press("Tab");
    await button(page,"批准并加入本地队列").click();
    await page.getByText(/参数已变更，未执行求解/).waitFor();
    await page.getByText(/待批准 · 23 m\/s/).waitFor();
    assert.equal(await button(page,"同步回放基线与衰退工况").count(),0);
    if(!await speedInput.isVisible()) await edit.click();
    await speedInput.fill("24");
    await speedInput.press("Tab");
    await button(page,"更新试验计划").click();
    await page.getByText(/待批准 · 24 m\/s/).waitFor();
    if(await page.getByRole("spinbutton",{name:"速度（m/s）",exact:true}).isVisible()) await edit.click();
    await page.getByRole("spinbutton",{name:"速度（m/s）",exact:true}).waitFor({state:"hidden"});
    await button(page,"批准并加入本地队列").evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
    await shot("approval");
    await button(page,"批准并加入本地队列").click();
    const replay=button(page,"同步回放基线与衰退工况");
    await replay.waitFor({timeout:140000});
    await heading(page,"阻尼对照实验").evaluate(el=>el.scrollIntoView({block:"start"}));
    await shot("result");
    const data=await archive(page,"proof.json");
    const tools=data.tools;
    const a=tools.r0_base.output.response, b=tools.r0_worn.output.response;
    assert.equal(a.solver.method,"DOP853");
    assert.equal(tools.r0_repeat.output.response.solver.method,"RK45");
    assert(tools.r0_verify.output.metrics.passed);
    assert.notDeepEqual(a.ddq,b.ddq);
    assert(Math.abs(a.station_m.at(-1)[0]-a.station_m[0][0]-72)<1e-6);
    const download=page.waitForEvent("download");
    await button(page,"导出工程任务 PDF").click();
    const pdf=await readFile(await (await download).path());
    assert.equal(pdf.subarray(0,4).toString(),"%PDF");
    await writeFile(resolve(output,"research.pdf"),pdf);
    await page.setViewportSize({width:1920,height:1080});
    await replay.click();
    const frame=page.frameLocator('iframe[title*="bogie_viewer"]').first();
    const root=frame.locator("#workbench[data-wheelrail-glb=true]");
    await root.waitFor();
    await frame.locator("#twin-panes:not([hidden])").waitFor();
    await root.scrollIntoViewIfNeeded();
    assert.equal(await frame.locator("#lateral-signal").inputValue(),"body_z_accel_m_s2");
    assert.match(await frame.locator("#sim-reading").innerText(),/车体垂向加速度 基准/);
    await shot("paired");
    const el=id=>frame.locator("#"+id);
    await el("probe-toggle").click();
    await el("probe-secondary").click();
    assert.equal(await el("lateral-signal").inputValue(),"support_side_l_m");
    await el("probe-delta").click();
    const travel=(r,i)=>(r.mount_z_m[i][0]-r.mount_z_m[0][0])*1000;
    const gap=i=>Math.abs(travel(a,i)-travel(b,i));
    const peak=a.time_s.reduce((best,_,i)=>gap(i)>gap(best)?i:best,0);
    assert.equal(+await el("sim-time").inputValue(),peak);
    const read=await el("probe-readout").innerText();
    assert(read.includes(String(+travel(a,peak).toPrecision(4))),read);
    assert(read.includes(String(+travel(b,peak).toPrecision(4))),read);
    await el("wheelrail-scale").selectOption("amplified");
    assert.equal(await el("probe-readout").innerText(),read);
    await el("wheelrail-forces").click();
    await root.scrollIntoViewIfNeeded();
    await el("probe-difference").click();
    assert((await el("response-scale").innerText()).includes("方案 − 基线"));
    assert.equal(await el("rear-path").getAttribute("d"),"");
    const d=await el("response-path").getAttribute("d");
    assert.equal(d.split(/[ML]/)[peak+1].split(" ")[1],travel(b,peak)>travel(a,peak)?"1.00":"63.00");
    await el("sim-reset").click();
    await el("lateral-peak").click();
    assert.equal(+await el("sim-time").inputValue(),peak);
    assert.match(await el("sim-values").innerText(),/方案 − 基线/);
    await shot("probes");
    await el("probe-difference").click();
    assert(await el("rear-path").getAttribute("d"));
    await el("wheelrail-target").selectOption("vehicle");
    await el("sim-time").evaluate(node=>{node.value="162";node.dispatchEvent(new Event("input"));});
    await el("sim-next").click();
    await frame.locator('[data-wheelrail-sample="163"]').waitFor();
    const station=+await root.getAttribute("data-wheelrail-station");
    assert.equal(station,a.station_m[163][0]);
    assert(Math.abs(+await el("response-cursor").getAttribute("x1")-163/300*1000)<.001);
    await el("probe-body").click();
    assert.equal(await el("lateral-signal").inputValue(),"body_z_accel_m_s2");
    const body=await el("probe-readout").innerText();
    assert(body.includes(String(+a.ddq[163][1].toPrecision(4))),body);
    assert((await el("sim-values").innerText()).includes("车体垂向加速度 基准 "+Number(a.ddq[163][1].toPrecision(4))+" m/s²"));
    await shot("vehicle");
    await el("sim-rate").selectOption(".25");
    const video=await el("surface").locator("canvas").evaluate(async canvas=>{
      const player=document.getElementById("sim-play");
      const chunks=[],stream=canvas.captureStream(20);
      const recorder=new MediaRecorder(stream,{mimeType:"video/webm;codecs=vp8"});
      recorder.ondataavailable=e=>chunks.push(e.data);
      const done=new Promise(resolve=>{recorder.onstop=resolve;});
      player.click();recorder.start();
      await new Promise(resolve=>setTimeout(resolve,3300));
      recorder.stop();player.click();await done;
      stream.getTracks().forEach(t=>t.stop());
      const reader=new FileReader();
      return new Promise(resolve=>{reader.onload=()=>resolve(reader.result.split(",")[1]);
        reader.readAsDataURL(new Blob(chunks,{type:"video/webm"}));});
    });
    const end=+await el("sim-time").inputValue();
    assert(end>163&&end<300);
    const clip=Buffer.from(video,"base64");
    assert(clip.length>1000);
    await writeFile(resolve(output,"solver.webm"),clip);
    await writeFile(resolve(output,"check.json"),JSON.stringify({peak,read,body,station,end},null,2));
    const talk=page.getByPlaceholder(/本地回放指令/);
    await talk.fill("查看轮轨，1.25 秒暂停");
    await button(page,"执行指令").click();
    await frame.locator('[data-wheelrail-sample="125"][data-wheelrail-focus="front_wheel"]').waitFor();
    await el("probe-wheel").click();
    const force=await el("probe-readout").innerText();
    assert(force.includes(String(+(a.contact.normal[125][0][0]/1000).toPrecision(4))),force);
    await shot("contact");
    await button(page,"返回 AI 研究与报告").click();
    await replay.waitFor();
    assert.deepEqual((await archive(page)).tools,tools);
    await page.getByRole("textbox",{name:"本轮目标",exact:true}).fill("速度改为 90 km/h，半径改为 600 m，车体改为 30 t");
    await button(page,"生成本轮计划").click();
    await page.getByText(/待批准 · 25 m\/s · 30000 kg/).waitFor();
    await button(page,"批准并加入本地队列").click();
    await page.getByText(/待复核 · 2\/4 轮/).waitFor({timeout:140000});
    const revised=await archive(page,"revision.json");
    assert.deepEqual(revised.tools.r0_base,tools.r0_base);
    const next=revised.tools.r8_worn.output.response;
    assert.equal(next.case.speed_m_s,25);
    assert.equal(next.case.vehicle.body_mass_kg,30000);
    assert(revised.tools.r8_verify.output.metrics.passed);
    assert.notEqual(a.configuration_sha256,next.configuration_sha256);
    const followup=page.waitForEvent("download");
    await button(page,"导出工程任务 PDF").click();
    const updated=await readFile(await (await followup).path());
    assert(!pdf.equals(updated));
    await writeFile(resolve(output,"revision.pdf"),updated);
    await replay.click();
    await root.waitFor();
    await el("sim-time").evaluate(node=>{node.value="200";node.dispatchEvent(new Event("input"));});
    await frame.locator('[data-wheelrail-sample="200"]').waitFor();
    assert.equal(+await root.getAttribute("data-wheelrail-station"),next.station_m[200][0]);
    await root.scrollIntoViewIfNeeded();
    await shot("revised");
    await button(page,"转入虚拟传感器").click();
    await button(page,"生成并打开观测").click();
    await page.getByText(/来源 · 阻尼对照 .*r8_repeat · RK45 · 25 m\/s/).waitFor();
    await button(page,"接收或恢复实时播放").click();
    await page.getByText("301 / 301",{exact:true}).waitFor();
    const estimate=page.waitForEvent("download");
    await button(page,"下载状态估计证据").click();
    const sensorBytes=await readFile(await (await estimate).path());
    const log=JSON.parse(sensorBytes);
    const receipt=revised.tools.r8_repeat;
    assert.equal(log.inputs.study.receipt,receipt.proof);
    assert.equal(log.inputs.solution,receipt.output.response.evidence_id);
    assert.equal(log.inputs.add_noise,false);
    assert.equal(log.history[162].observations.body_accel_z,receipt.output.response.ddq[162][1]);
    assert(!("body_accel_z" in log.history[163].observations));
    await writeFile(resolve(output,"sensor.json"),sensorBytes);
    await shot("sensor");
    await button(page,"返回阻尼研究").click();
    await replay.waitFor();
    assert.equal(await page.getByTestId("stException").count(),0);
    await checkUpperSpeed(browser);
    console.log("OK: approved study, alternate integrator, twin and report");
  } catch (e) {
    await shot("failure");
    console.error((await page.locator("body").innerText()).slice(-650));
    throw e;
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
