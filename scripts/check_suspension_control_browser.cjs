const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium } = require(process.env.RAIL_PLAYWRIGHT_MODULE || "playwright");

async function main() {
  const [url, output] = process.argv.slice(2);
  assert.equal(new URL(url).hostname, "127.0.0.1");
  await fs.mkdir(output,{recursive:true});
  const browser = await chromium.launch({executablePath:process.env.RAIL_BROWSER_PATH,headless:true,
    args:["--use-angle=swiftshader","--enable-unsafe-swiftshader"]});
  const page = await browser.newPage({viewport:{width:1440,height:1000}});
  const button = name => page.getByRole("button",{name,exact:true});
  const capture = name => page.screenshot({path:path.join(output,name+".png")});
  async function download(label, name) {
    const [file] = await Promise.all([page.waitForEvent("download"),button(label).click()]);
    const local = path.join(output,name);
    await file.saveAs(local);
    return fs.readFile(local);
  }
  try {
    await page.goto(url);
    await require("./workspace_navigation.cjs").reveal(page, "悬挂控制实验室");
    await page.getByTestId("stSidebar").getByRole("button",{name:/悬挂控制实验室$/}).click();
    await button("运行被动与控制对照").click();
    await page.getByRole("heading",{name:"被动与控制方案"}).waitFor({timeout:120_000});
    await capture("control-results");
    const report = JSON.parse(await download("下载试验与证据 JSON","control.json"));
    assert.equal(report.inputs.control.method,"pid");
    assert.notEqual(report.baseline_id,report.candidate_id);
    assert.equal(report.candidate.observability_rank,6);
    assert.ok(report.candidate.force_peak_n > 0);
    assert.equal((await download("下载控制试验 PDF","control.pdf")).subarray(0,5).toString(),"%PDF-");
    await download("保存可复算配置","control-plan.json");
    await page.getByText("三维同步对比",{exact:true}).click();
    const frame = page.frameLocator('iframe[title*="bogie_viewer"]').first();
    await frame.locator("#sim-next").click();
    assert.equal(await frame.locator("#sim-time").inputValue(),"1");
    assert.deepEqual(await frame.locator("#twin-panes span").allTextContents(),["被动基线","对照控制"]);
    await frame.locator("#wheelrail-forces").click();
    assert.equal(await frame.locator("#wheelrail-forces").getAttribute("aria-pressed"),"true");
    await frame.locator("#sim-time").evaluate(input=>{
      input.value="85";
      input.dispatchEvent(new Event("input",{bubbles:true}));
    });
    await frame.locator("canvas").first().scrollIntoViewIfNeeded();
    await capture("control-twin");
    await page.getByText("Pareto 筛选与独立工况复算",{exact:true}).click();
    await button("扫描六个控制增益").click();
    await page.getByText(/降阶模型门槛/).waitFor();
    await capture("control-pareto");
    const stroke=page.getByRole("spinbutton",{name:"筛选最大行程（mm）"});
    await stroke.fill("10");
    await stroke.press("Enter");
    await page.getByText(/筛选约束已改变/).waitFor();
    await page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]').waitFor();
    await page.locator('[data-stale="true"]').first().waitFor({state:"detached"});
    assert.equal(await button("整车复算并对照独立工况").count(),0);
    await button("在 AI 助手中复核控制试验").click();
    await page.getByText(report.evidence_id,{exact:true}).waitFor();
    const input = page.getByTestId("stChatInputTextArea");
    await input.fill("用Skyhook半主动悬挂控制分析直线18m/s局部冲击");
    await input.press("Enter");
    await button("批准并执行控制试验").waitFor();
    await capture("control-approval");
    await button("批准并执行控制试验").click();
    const freshEvidence = new RegExp("^control\\.(?!"+report.evidence_id.slice(8)+"$)[a-f0-9]{64}$");
    await page.getByText(freshEvidence).waitFor({timeout:120_000});
    await button("打开悬挂控制实验室").click();
    await page.getByText(/已计算 · Skyhook 半主动.*18 m\/s/).waitFor();
    assert.equal(await page.getByText(/降阶模型门槛/).count(),0);
    await page.getByText("从历史配置或证据恢复",{exact:true}).click();
    await page.locator(".st-key-xvi_archive input[type=file]").setInputFiles(path.join(output,"control-plan.json"));
    await button("读取并复算历史配置").click();
    await page.getByText(new RegExp(report.evidence_id)).waitFor({timeout:120_000});
    assert.equal(await page.getByTestId("stException").count(),0);
    console.log("Edge "+browser.version()+": closed-loop, synchronized visualization, Pareto, PDF, Copilot approval and archive restore passed.");
  } catch (error) {
    await capture("failure").catch(()=>{});
    throw error;
  } finally {
    await browser.close();
  }
}

main().catch(error=>{console.error(error);process.exitCode=1;});
