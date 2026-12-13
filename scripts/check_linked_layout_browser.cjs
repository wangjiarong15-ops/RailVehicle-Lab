const assert = require("node:assert/strict");
const {mkdir} = require("node:fs/promises");
const {join} = require("node:path");
const {chromium} = require(process.env.RAIL_PLAYWRIGHT_MODULE || "playwright");

const url = new URL(process.argv[2]);
assert.equal(url.hostname, "127.0.0.1");
url.searchParams.set("rail_page", "联动分析");
url.searchParams.set("embed_options", "dark_theme");
const output = process.argv[3];
const explanation = "请先在零件清单或模型中选中零件";
const widget = (page, key) => page.locator(".st-key-bogie_" + key).first();
const iframe = page => page.frameLocator("iframe[title*=bogie_viewer]").first();

async function expectReady(page) {
  await iframe(page).locator('#workbench[data-model="glb"][data-compact-toolbar]').waitFor();
}

async function pickDemo(page) {
  await page.goto(url.href);
  await page.getByRole("heading", {name:"联动分析", exact:true}).waitFor();
  await widget(page,"source").getByRole("combobox").click();
  await page.getByRole("option", {name:"内置虚构演示", exact:true}).click();
  await page.getByText("虚构演示数据 · 非实际测量", {exact:true}).first().waitFor();
  await page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]').waitFor();
  await page.getByRole("heading", {name:"观测读数", exact:true}).waitFor();
  await expectReady(page);
}

async function assertFirstScreen(page, width, height) {
  await page.getByTestId("stMain").evaluate(node => { node.scrollTop = 0; });
  const scene = await page.locator("iframe[title*=bogie_viewer]").first().boundingBox();
  const readings = await widget(page, "status_card").boundingBox();
  const transport = await widget(page, "transport").boundingBox();
  const parameters = await widget(page, "parameters").boundingBox();
  const evidence = await widget(page, "demo_evidence").boundingBox();
  assert(scene && readings && transport && parameters && evidence);
  assert.equal(await page.getByText("对照未超阈值样本", {exact:true}).count(), 1);
  for (const [name, box] of [["scene", scene], ["readings", readings]]) {
    assert(box.y >= 0 && box.y + box.height <= height, `First screen cuts off ${name}: ${JSON.stringify(box)}`);
    assert(box.x >= 0 && box.x + box.width <= width, `Horizontal overflow of ${name}`);
  }
  assert(readings.x >= scene.x + scene.width && Math.abs(scene.y - readings.y) < 40);
  assert(scene.y - (transport.y + transport.height) < 55 && scene.y >= transport.y);
  assert(evidence.x > parameters.x + parameters.width / 2);
  const views = await page.locator("iframe[title*=bogie_viewer]").all();
  for (const view of views) {
    const toolbar = view.contentFrame().locator("#inspection-toolbar");
    await toolbar.waitFor();
    const buttons = await toolbar.evaluate(node => {
      const rect = node.getBoundingClientRect();
      const children = [...node.children].filter(group => !group.hidden).map(group => group.getBoundingClientRect());
      return {fits:node.scrollWidth <= node.clientWidth + 1,
              singleRow:children.every(box => box.y >= rect.y - 1 && box.bottom <= rect.bottom + 1)};
    });
    assert(buttons.fits && buttons.singleRow, "3D toolbar must fit on one row");
  }
  console.log(`${width}×${height}: scene bottom ${Math.round(scene.y + scene.height)}, readings bottom ${Math.round(readings.y + readings.height)}`);
}

async function toolsMenu(frame) {
  const more = frame.locator("#more-tools");
  if (await more.isVisible() && await more.getAttribute("open") === null)
    await more.locator("summary").click();
}

async function audit(browser, width, height) {
  const page = await browser.newPage({viewport:{width,height}, acceptDownloads:true});
  page.setDefaultTimeout(25000);
  try {
    await pickDemo(page);
    await page.screenshot({path:join(output, `linked-${width}.png`)});
    await assertFirstScreen(page, width, height);
    const frame = iframe(page);
    const more = frame.locator("#more-tools");
    assert.equal(await more.isVisible(), width === 1366);
    await toolsMenu(frame);
    for (const id of ["focus","hide","restore"]) {
      assert(await frame.locator("#" + id).isDisabled());
      assert.equal(await frame.locator(`.tool-hint:has(#${id})`).getAttribute("title"), explanation);
    }
    if (width === 1366) {
      await frame.locator(".tool-hint:has(#hide)").hover();
      await page.screenshot({path:join(output, "linked-more-tools.png")});
    }
    await frame.locator("#browse-parts").click();
    await frame.locator("#part-query").fill("coil_a_l");
    await frame.locator('.part-row[data-part="coil_a_l"]').click();
    const workbench = frame.locator("#workbench");
    assert.equal(await workbench.getAttribute("data-selected"), "coil_a_l");
    if (width === 1920) {
      await page.setViewportSize({width:1366,height:768});
      await more.waitFor();
      assert.equal(await workbench.getAttribute("data-selected"), "coil_a_l");
      await page.setViewportSize({width,height});
      await more.waitFor({state:"hidden"});
      assert.equal(await workbench.getAttribute("data-selected"), "coil_a_l");
    }
    await toolsMenu(frame);
    await frame.locator("#focus").click();
    await frame.locator("#hide").click();
    assert.equal(await workbench.getAttribute("data-hidden"), "1");
    await frame.locator("#restore").click();
    assert.equal(await workbench.getAttribute("data-hidden"), "0");
    await frame.locator("#measure").click();
    assert.equal(await frame.locator("#measure").getAttribute("aria-pressed"), "true");
    await toolsMenu(frame);
    await frame.locator("#measure").click();
    await toolsMenu(frame);
    await frame.locator("#section-toggle").click();
    await frame.locator("#section-controls:not([hidden])").waitFor();
    await frame.locator("#copilot-inspection").click();
    await page.getByText(/已记录第 1 条检查/).waitFor();
    await frame.locator("#copilot-inspection").click();
    await page.getByText(/已记录第 2 条检查/).waitFor();
    const [download] = await Promise.all([page.waitForEvent("download"),frame.locator("#export-inspection").click()]);
    assert.equal(download.suggestedFilename(), "railvehicle-bogie-inspection.png");
    // The initial row also appears during playback. Confirm each rerun reached
    // the viewer and the readings before sending the next transport command.
    const status = widget(page, "status_card");
    const idle = page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]');
    await widget(page,"play").getByRole("button").click();
    await frame.locator('#workbench[data-playing="true"]').waitFor();
    await status.getByText(/第 (?:[2-9]|\d{2,})\/120 条/).waitFor();
    await widget(page,"pause").getByRole("button").click();
    await frame.locator('#workbench[data-playing="false"]').waitFor();
    await idle.waitFor();
    await widget(page,"reset").getByRole("button").click();
    await status.getByText(/第 1\/120 条/).waitFor();
    await widget(page,"playback_progress").getByText(/^0\.00 \//).waitFor();
    await idle.waitFor();
    await page.getByText(/^定位超阈值区段（/).click();
    await page.getByRole("button",{name:"下一异常起点",exact:true}).click();
    await status.getByText("横向加速度超阈值",{exact:true}).waitFor();
    await status.getByText(/第 31\/120 条/).waitFor();
    await widget(page,"playback_progress").getByText(/^30\.00 \//).waitFor();
    await frame.locator('#workbench[data-playing="false"][data-highlighted]:not([data-highlighted=""])').waitFor();
    await idle.waitFor();
    await widget(page,"compare").getByText("对照未超阈值样本",{exact:true}).click();
    const comparison = page.locator("iframe[title*=bogie_viewer]").nth(1).contentFrame();
    await comparison.locator('#workbench[data-model="glb"][data-compact-toolbar]').waitFor({timeout:45000});
    await page.getByTestId("stMain").evaluate(node => { node.scrollTop = 0; });
    await page.screenshot({path:join(output, `linked-comparison-${width}.png`)});
    await assertFirstScreen(page, width, height);
    await comparison.locator("#more-tools summary").click();
    await page.getByRole("button",{name:/AI 助手$/}).first().click();
    const chat = page.getByTestId("stChatInputTextArea");
    await chat.fill("查看当前三维检查状态");
    await chat.press("Enter");
    await page.getByText(/已记录的三维检查.*一系螺旋弹簧.*剖切 X = 0 m/).first().waitFor();
    assert.equal(await page.getByTestId("stException").count(),0);
  } catch (error) {
    await page.screenshot({path:join(output, `linked-error-${width}.png`)}).catch(() => {});
    throw error;
  } finally {
    await page.close();
  }
}

(async () => {
  await mkdir(output,{recursive:true});
  const browser = await chromium.launch({executablePath:process.env.RAIL_BROWSER_PATH,headless:true,
    args:["--use-angle=swiftshader","--enable-unsafe-swiftshader"]});
  try {
    for (const [width,height] of [[1920,1080],[1366,768]]) await audit(browser,width,height);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
