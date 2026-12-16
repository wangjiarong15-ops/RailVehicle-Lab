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

async function archive(page) {
  const ready=page.waitForEvent("download");
  await button(page,"导出研究证据 JSON").click();
  const data=await ready;
  return JSON.parse((await readFile(await data.path())).toString());
}

async function prepare(page,theme) {
  await page.route("**/*",r=>new URL(r.request().url()).origin===address.origin ||
    /^(data:|blob:)/.test(r.request().url())?r.continue():r.abort());
  const url=new URL(address);
  url.searchParams.set("embed_options",theme+"_theme");
  await page.goto(url.href);
  await heading(page,"工程工作台").waitFor();
}

(async()=>{
  await mkdir(output,{recursive:true});
  const browser=await chromium.launch({executablePath:process.env.RAIL_BROWSER_PATH,
    args:native?[]:["--use-angle=swiftshader","--enable-unsafe-swiftshader"]});
  const page=await browser.newPage({viewport:{width:1366,height:768},acceptDownloads:true});
  const shot=name=>page.screenshot({path:resolve(output,name+".png")});
  page.setDefaultTimeout(22000);
  try {
    await prepare(page,"dark");
    await page.getByTestId("stSidebar").getByRole("button",{name:/AI 助手$/}).click();
    const chat=page.getByTestId("stChatInput").locator("textarea").first();
    await chat.fill("研究减振器阻尼下降对车辆振动的影响");
    await chat.press("Enter");
    await heading(page,"待审批结构化计划").waitFor();
    await page.getByRole("spinbutton",{name:"速度（m/s）",exact:true}).fill("24");
    await button(page,"更新试验计划").click();
    await page.getByText(/待批准 · 24 m\/s/).waitFor();
    await shot("approval");
    await button(page,"批准并加入本地队列").click();
    const replay=button(page,"同步回放基线与衰退工况");
    await replay.waitFor({timeout:140000});
    await heading(page,"阻尼对照实验").evaluate(el=>el.scrollIntoView({block:"start"}));
    await shot("result");
    const data=await archive(page);
    await writeFile(resolve(output,"proof.json"),JSON.stringify(data));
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
    await shot("paired");
    await button(page,"返回 AI 研究与报告").click();
    await replay.waitFor();
    assert.deepEqual((await archive(page)).tools,tools);
    assert.equal(await page.getByTestId("stException").count(),0);
    console.log("OK: approved study, alternate integrator, twin and report");
  } catch (e) {
    await shot("failure");
    console.error((await page.locator("body").innerText()).slice(-650));
    throw e;
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
