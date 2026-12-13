const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const {chromium} = require(process.env.RAIL_PLAYWRIGHT_MODULE || "playwright");
const {reveal} = require("./workspace_navigation.cjs");
const [url, out] = process.argv.slice(2);
assert.equal(new URL(url).hostname,"127.0.0.1");

async function main(){
  const browser = await chromium.launch({executablePath:process.env.RAIL_BROWSER_PATH});
  await fs.mkdir(out,{recursive:true});
  const page = await browser.newPage({viewport:{width:1366,height:768}});
  const button = name => page.getByRole("button",{name,exact:true});
  const text = name => page.getByText(name,{exact:true});
  const save = name => page.screenshot({path:path.join(out,name+".png")});
  async function nav(label){
    await reveal(page,label);
    await page.getByTestId("stSidebar").getByRole("button",{name:new RegExp(label+"$")}).click();
  }
  async function download(label,file){
    const [receipt] = await Promise.all([page.waitForEvent("download"), button(label).click()]);
    await receipt.saveAs(path.join(out,file));
    return fs.readFile(path.join(out,file));
  }
  try {
    await page.goto(url+"?embed_options=dark_theme");
    await nav("实测数据实验室");
    const csv = "time_ms,ay\n"+Array.from({length:128},(_,i)=>i*10+","+(i%2)).join("\n");
    await page.getByTestId("stFileUploader").first().locator("input").setInputFiles({
      name:"synthetic.csv",mimeType:"text/csv",buffer:Buffer.from(csv)});
    await button("确认映射并登记").click();
    await text("请先核实每个加速度通道的原始单位。").waitFor();
    await page.getByRole("combobox",{name:"ay · 单位"}).click();
    await page.getByRole("option",{name:"g",exact:true}).click();
    await button("确认映射并登记").click();
    await page.getByText(/已登记 synthetic.csv/).waitFor();
    const manifest=JSON.parse(await download("下载来源清单","source.json"));
    assert.equal(manifest.time_unit,"ms");
    assert.equal(manifest.source_kind,"unknown");
    await button("计算所选窗口").click();
    await page.getByText(/采样率估计 100 Hz/).waitFor();
    await nav("AI 助手");
    await button("复算振动记录").click();
    await page.getByText(/本地复算一致/).waitFor();
    const checked=JSON.parse(await download("导出复算记录","verified.json"));
    assert(Math.abs(checked.rms.ay-9.80665/Math.sqrt(2))<1e-8);
    await nav("实测数据实验室");
    await button("载入两段合成振动").click();
    await page.getByText(/已登记 合成 · 局部振动增强/).waitFor();
    await button("用此记录做状态监测").click();
    await button("运行状态筛查").click();
    await page.getByText(/目标 · .*有效 32 窗/).waitFor();
    await save("screening");
    const proof = JSON.parse(await download("下载检测证据 JSON","window.json"));
    assert.equal(proof.summary.both,2);
    assert.equal(proof.windows[18].group,"both");
    assert.notEqual(proof.settings.reference.sha256,proof.settings.target.sha256);
    assert.equal((await download("下载状态分析 PDF","report.pdf")).subarray(0,5).toString(),"%PDF-");
    await nav("AI 助手");
    await button("复核数据质量与诊断证据").waitFor();
    assert.equal(await button("复算振动记录").count(),0);
    const chat=page.getByTestId("stChatInputTextArea");
    await chat.fill("复算当前监测窗口");
    await chat.press("Enter");
    await page.getByText(/本地复算一致/).waitFor();
    const audit=JSON.parse(await download("导出复算记录","audit.json"));
    const match=proof.windows.find(w=>w.evidence_id===audit.evidence_id);
    assert(match && match.rms[0]===audit.rms.ay);
    await page.getByTestId("stMain").evaluate(n=>n.scrollTop=0);
    await save("review");
    assert.equal(await page.getByTestId("stException").count(),0);
    console.log("Local CSV mapping, SI conversion, pair reuse, PDF, and local window replay passed",audit.evidence_id);
  } catch (error) {
    await save("failure");
    throw error;
  } finally {await browser.close();}
}
main().catch(error=>{console.error(error);process.exitCode=1;});
