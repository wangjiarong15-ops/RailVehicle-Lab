const assert = require("node:assert/strict");
const {mkdir, readFile} = require("node:fs/promises");
const {resolve} = require("node:path");
const {chromium} = require(process.env.RAIL_PLAYWRIGHT_MODULE || "playwright");

const address=new URL(process.argv[2]);
assert.equal(address.hostname,"127.0.0.1");
address.searchParams.set("rail_page","数字孪生工作台");
const output=resolve(process.argv[3]);

async function download(page,name) {
  const ready=page.waitForEvent("download");
  await page.getByRole("button",{name,exact:true}).click();
  return readFile(await (await ready).path());
}

// Capture the unmodified Python payload and compare the live DOM against it.
async function checkReading(frame, {peak=false, dual=false}={}) {
  const state=await frame.locator("#workbench").evaluate(async root=>{
    await new Promise(requestAnimationFrame);
    const sim=window.twinPayload;
    const el=id=>document.getElementById(id);
    const select=el("lateral-signal"), option=select.selectedOptions[0];
    const key=select.value==="travel_m"?"secondary_y_m":select.value;
    const unit=key.endsWith("_rad")?"mrad":key.includes("accel")?"m/s²":key.includes("velocity")?"m/s":"mm";
    const values=sim.channels[key];
    const sample=Number(el("response-cursor").getAttribute("x1"))*(values.length-1)/1000;
    const at=xs=>{
      const i=Math.floor(sample), j=Math.ceil(sample);
      return xs[i]+(sample-i)*(xs[j]-xs[i]);
    };
    const scale=["mm","mrad"].includes(unit)?1000:1;
    return {key,unit,label:option.text,actual:el("sim-reading").innerText,scale:el("response-scale").innerText,
      value:at(values)*scale, other:sim.alternative?at(sim.alternative.channels[key])*scale:null,
      sample,index:+el("sim-time").value,seconds:sample/sim.sample_hz,
      peak:values.reduce((best,v,i)=>Math.abs(v)>Math.abs(values[best])?i:best,0),
      measured:!!sim.observed?.[key], trace:el("observation-path").getAttribute("d"),
      pose:root.dataset.vehicleBody.split(",").map(Number),
      expectedPose:[0,1,10,11,12].map(k=>at(sim.coupled.q.map(row=>row[k]))),
      sizes:[el("surface").clientHeight,el("sim-time").clientWidth]};
  });
  const {actual,key,value,label,unit}=state;
  const reading=(prefix,n)=>{
    const number=Number(actual.split(prefix+" ")[1]?.split(" ")[0]);
    assert(Math.abs(number-n)<=Math.max(1e-9,Math.abs(n)*.00051),key+" "+n+" vs "+actual);
    assert(actual.split(prefix+" ")[1].split(" ")[1].startsWith(unit),actual);
  };
  assert(actual.startsWith(state.seconds.toFixed(3)+" s　"+label+" "),actual);
  assert(state.scale.includes(label)&&state.scale.includes(unit),state.scale);
  reading(dual?"基准":"计算",value);
  if(dual)reading("方案",state.other);
  if(peak)assert.equal(state.index,state.peak);
  assert.equal(state.index,Math.round(state.sample));
  assert.equal(Boolean(state.trace),state.measured);
  if(!dual&&!state.measured)assert.match(actual,/未提供该通道观测/);
  for(let i=0;i<state.pose.length;i++)
    assert(Math.abs(state.pose[i]-state.expectedPose[i])<1e-10,"pose/clock mismatch "+actual);
  return state;
}

async function exercisePlayback(frame,capture) {
  const el=id=>frame.locator("#"+id);
  const select=el("lateral-signal");
  const keys=await select.evaluate(e=>Array.from(e.options).filter(o=>!o.hidden).map(o=>o.value));
  assert(keys.includes("body_z_accel_m_s2")&&keys.includes("travel_m"));
  let sizes;
  for(const key of keys){
    await select.selectOption(key);
    await el("lateral-peak").click();
    const state=await checkReading(frame,{peak:true});
    sizes??=state.sizes;
    assert.deepEqual(state.sizes,sizes);
    if(key==="body_z_accel_m_s2"){
      await capture("vertical-peak");
      for(const gain of [1,4,2]){
        await el("twin-gain").selectOption(String(gain));
        const changed=await checkReading(frame,{peak:true});
        assert.equal(changed.actual,state.actual);
        assert.deepEqual(changed.pose,state.pose);
        const limit=await el("workbench").evaluate(()=>window.twinPayload.coupled.display_gain);
        assert.equal(+(await el("response").getAttribute("data-display-gain")),+Math.min(gain,limit).toFixed(4));
      }
    }
    if(key==="roll_rad"||key==="travel_m")assert(state.actual.includes(state.unit+" · ")&&state.actual.includes("CSV 第"),state.actual);
  }
  await select.selectOption("body_z_accel_m_s2");
  await el("sim-reset").click();
  await el("sim-rate").selectOption(".25");
  await el("sim-play").click();
  await frame.locator('#workbench[data-playing="true"]').waitFor();
  await el("response").evaluate(node=>new Promise((resolve,reject)=>{
    const deadline=performance.now()+8000;
    function moved(){
      if(+node.dataset.sample>8)resolve();
      else if(performance.now()>deadline)reject(Error("播放时钟未推进"));
      else requestAnimationFrame(moved);
    }
    moved();
  }));
  await select.selectOption("body_z_velocity_m_s");
  await checkReading(frame);
  await select.selectOption("body_z_accel_m_s2");
  await el("sim-play").click();
  await frame.locator('#workbench[data-playing="false"]').waitFor();
  const paused=await checkReading(frame);
  assert(paused.index>8);
  await el("sim-next").click();
  assert.equal((await checkReading(frame)).index,paused.index+1);
  await el("sim-prev").click();
  assert.equal((await checkReading(frame)).index,paused.index);
  await el("sim-time").evaluate(e=>{e.value=e.max;e.dispatchEvent(new Event("input"));});
  await checkReading(frame);
  await el("sim-play").click();
  await frame.locator('#workbench[data-playing="true"]').waitFor();
  assert((await checkReading(frame)).index<paused.index+10);
  await el("sim-reset").click();
  assert.equal((await checkReading(frame)).index,0);
}

async function audit(browser,width,height,theme) {
  const page=await browser.newPage({viewport:{width,height},acceptDownloads:true});
  await page.addInitScript(()=>window.addEventListener("message",e=>{
    if(e.source===parent&&e.data?.type==="streamlit:render"&&e.data.args?.simulation)
      window.twinPayload=e.data.args.simulation;
  }));
  const errors=[];
  page.on("pageerror",error=>errors.push(error.message));
  await page.route("**/*",route=>new URL(route.request().url()).origin===address.origin ||
    /^(blob:|data:)/.test(route.request().url()) ? route.continue() : route.abort());
  const center=frame=>frame.locator("#workbench").evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
  const capture=name=>page.screenshot({path:resolve(output,`${width}-${theme}-${name}.png`)});
  const url=new URL(address);
  url.searchParams.set("embed_options",theme+"_theme");
  try {
    await page.goto(url.href);
    await page.getByText(/离线虚构演示/).waitFor();
    const frame=()=>page.frameLocator('iframe[title*="bogie_viewer"]').first();
    const svg=frame().locator('#observation-path[d^="M"]');
    await svg.waitFor({state:"attached"});
    assert((await svg.getAttribute("d")).length>300);
    await frame().locator("#lateral-peak").click();
    assert(+await frame().locator("#sim-time").inputValue()>1);
    await center(frame());
    await capture("paired-observations");
    await frame().locator('#workbench[data-vehicle-overview="true"][data-vehicle-body]').waitFor();
    await exercisePlayback(frame(),capture);
    {
      await page.getByText("下载虚构原始记录",{exact:true}).click();
      const fields=[["tw_train_csv","辨识观测 CSV","train.csv"],["tw_train_meta","辨识元数据 JSON","train.json"],
        ["tw_train_case","辨识动力学工况 JSON","train-case.json"],["tw_val_csv","验证观测 CSV","valid.csv"],
        ["tw_val_meta","验证元数据 JSON","valid.json"],["tw_val_case","验证动力学工况 JSON","valid-case.json"]];
      for (const field of fields) field.push(await download(page,field[1]));
      // Keep the original round trip at 1366. At 1920 add synthetic high-rate sensors and a known dropout.
      let firstLine;
      if(width===1920){
        const meta=JSON.parse(fields[1][3]);
        const binding={version:1,offset_s:0,clock_scale:1};
        meta.channels.body_z_accel={...binding,sensor:"synthetic-z",unit:"m/s^2",mapping:"body.cg.+z.dynamic"};
        meta.channels.secondary_rear_y={...binding,sensor:"synthetic-r",unit:"mm",mapping:"secondary.rear.body-minus-bogie.+y"};
        const lines=fields[0][3].toString().trimEnd().split(/\r?\n/);
        firstLine=lines.length+1;
        for(let i=0;i<=400;i++)if(i<=100||i>=200)lines.push([i/400,"body_z_accel",i/1000,"m/s^2"].join(","));
        for(let i=0;i<5;i++)lines.push([i/4,"secondary_rear_y",i+1,"mm"].join(","));
        fields[0][3]=Buffer.from(lines.join("\n")+"\n");
        fields[1][3]=Buffer.from(JSON.stringify(meta));
      }
      await page.getByText("工程记录",{exact:true}).click();
      for (const [key,,name,buffer] of fields) {
        const widget=page.locator(`.st-key-${key}`);
        const request=page.waitForResponse(response=>response.request().method()==="PUT"
          && response.url().includes("/_stcore/upload_file/") && response.ok());
        await widget.locator("input[type=file]").setInputFiles({name,mimeType:name.endsWith(".csv")?"text/csv":"application/json",buffer});
        await request;
        await widget.getByText(name,{exact:true}).waitFor();
        await page.getByTestId("stStatusWidget").waitFor({state:"hidden"});
      }
      await page.getByRole("button",{name:"下载与验证工况绑定的元数据模板",exact:true}).waitFor();
      await page.getByRole("button",{name:"核对并绑定观测",exact:true}).click();
      await page.getByRole("button",{name:"解除配对记录绑定",exact:true}).waitFor();
      await page.getByRole("heading",{name:"观测与计算回放",exact:true}).waitFor();
      if(width===1920){
        const el=id=>frame().locator("#"+id);
        await frame().locator('#workbench[data-vehicle-overview="true"][data-vehicle-body]').waitFor();
        await el("lateral-signal").selectOption("body_z_accel_m_s2");
        const goto=async index=>el("sim-time").evaluate((e,i)=>{e.value=i;e.dispatchEvent(new Event("input"));},index);
        await goto(50);
        const vertical=await checkReading(frame());
        assert.equal(vertical.trace.split("M").length-1,302);
        assert(vertical.actual.includes("邻近观测 0.1 m/s² · 0.25 s · CSV 第 "+(firstLine+100)+" 行"),vertical.actual);
        await goto(75);
        assert.match((await checkReading(frame())).actual,/此刻无匹配观测/);
        await goto(201);
        assert.match((await checkReading(frame())).actual,/此刻无匹配观测/);
        await goto(100);
        await center(frame());
        await capture("vertical-import");
        await el("lateral-signal").selectOption("secondary_rear_y_m");
        assert.match((await checkReading(frame())).actual,/邻近观测 3 mm/);
      }
      await page.getByText("虚构试验",{exact:true}).click();
    }

    await page.getByRole("button",{name:"将当前观测交给 AI 助手",exact:true}).click();
    await page.getByText(/已连接数字孪生工作台/).waitFor();
    const chat=page.getByTestId("stChatInputTextArea");
    await chat.fill("请校准当前车辆动力学模型，二系横向刚度 85–260 kN/m，侧滚不超过 4 mrad，完成参数优化、复算和报告。");
    await chat.press("Enter");
    await page.getByRole("button",{name:"生成可审查计划",exact:true}).click();
    await page.getByText(/等待批准/).waitFor();
    await page.getByText(/侧滚上限 4 mrad/).waitFor();
    assert.equal(await page.getByRole("heading",{name:"工程任务结果",exact:true}).count(),0);
    await page.getByRole("button",{name:"批准并执行工程任务",exact:true}).click();
    await page.getByRole("heading",{name:"工程任务结果",exact:true}).waitFor({timeout:90000});
    await page.getByText(/独立验证归一化 RMSE/).waitFor();
    const archive=JSON.parse((await download(page,"下载工程证据 JSON")).toString());
    assert.equal(archive.identification.rank,3);
    assert(archive.identification.validation_normalized_rmse<.05);
    assert.equal(archive.optimization.plan.max_roll_mrad,4);
    assert.deepEqual(archive.optimization.plan.bounds.secondary_y_k_n_m,[85000,260000]);
    assert(archive.optimization.pareto.length>0);
    assert(archive.optimization.pareto.every(row=>row.substeps===10 && !row.violations.length));
    assert.equal((await download(page,"下载工程任务 PDF")).subarray(0,5).toString(),"%PDF-");
    const view=frame().locator('#workbench[data-vehicle-overview="true"]');
    await view.waitFor();
    await frame().locator("#twin-panes:not([hidden])").waitFor();
    await frame().locator("#lateral-peak").click();
    const currentTime=+await frame().locator("#sim-time").inputValue();
    await view.evaluate(node=>new Promise((done,fail)=>{
      const end=performance.now()+10000;
      function check() {
        const body=Number(node.dataset.vehicleBody?.split(",")[2]);
        const other=Number(node.dataset.twinAlternative);
        if (Number.isFinite(body) && Number.isFinite(other) && Math.abs(body-other)>1e-8 && +node.dataset.triangles>1000) return done();
        if (performance.now()>end) return fail(Error("比较两侧未绘制所对应的不同姿态"));
        requestAnimationFrame(check);
      }
      check();
    }));
    const cursor=frame().locator("#response-cursor");
    assert(Math.abs(+await cursor.getAttribute("x1")-1000*currentTime/(+await frame().locator("#sim-time").getAttribute("max")))<1e-6);
    await frame().locator("#lateral-signal").selectOption("body_z_accel_m_s2");
    await frame().locator("#lateral-peak").click();
    await checkReading(frame(),{peak:true,dual:true});
    await frame().locator("#vehicle-shell").click();
    await frame().locator("#vehicle-heat").click();
    await frame().locator("#twin-heat-note:not([hidden])").waitFor();
    await center(frame());
    await capture("pareto-3d");
    await page.getByRole("button",{name:"归档工程任务",exact:true}).click();
    await page.getByText("工程任务已归档。",{exact:true}).waitFor();
    await capture("archived-task");
    if (width===1366) {
      // Restore on a completely fresh WebSocket session.
      const fresh=await browser.newPage({viewport:{width,height}});
      try {
        await fresh.goto(url.href);
        await fresh.getByText("审批与任务",{exact:true}).click();
        await fresh.getByText("历史工程任务",{exact:true}).click();
        await fresh.getByRole("button",{name:"恢复归档并准备复算",exact:true}).click();
        await fresh.getByRole("button",{name:"批准并执行工程任务",exact:true}).click();
        await fresh.getByText("归档复算摘要一致。",{exact:true}).waitFor({timeout:90000});
      } finally { await fresh.close(); }
    }
    assert.equal(await page.getByTestId("stException").count(),0);
    assert.deepEqual(errors,[]);
    console.log(`${width}x${height} ${theme}: observation timestamps, Copilot approval, independent fit, Pareto split, evidence/PDF, archival passed.`);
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
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
