const assert = require("node:assert/strict");
const {mkdir,writeFile} = require("node:fs/promises");
const {resolve} = require("node:path");
const {chromium} = require(process.env.RAIL_PLAYWRIGHT_MODULE || "playwright");
const url = new URL(process.argv[2]), output = resolve(process.argv[3]);
assert.equal(url.origin, "http://127.0.0.1:" + url.port);
url.searchParams.set("rail_page", "三维转向架仿真");
async function captureRenderedModel(page, path) {
  const deadline = Date.now()+5000;
  do {
    const png = await page.screenshot();
    const visible = await page.evaluate(async base64 => {
      const bytes = Uint8Array.from(atob(base64), c => c.charCodeAt(0));
      const image = await createImageBitmap(new Blob([bytes],{type:"image/png"}));
      const context = new OffscreenCanvas(100,80).getContext("2d");
      // Sample the middle of the viewport, excluding toolbars, controls and the response plot.
      context.drawImage(image,image.width*.2,image.height*.2,image.width*.6,image.height*.45,0,0,100,80);
      image.close();
      const pixels = context.getImageData(0,0,100,80).data;
      let steelPixels = 0;
      for (let i=0; i<pixels.length; i+=4)
        if (pixels[i]>65 && pixels[i+1]>65 && pixels[i+2]>65) steelPixels++;
      return steelPixels > 400;
    },png.toString("base64"));
    if (visible) { await writeFile(path,png); return; }
  } while (Date.now()<deadline);
  throw new Error("全屏截图中未显示转向架");
}
async function audit(browser, width, height) {
  const page = await browser.newPage({viewport:{width,height}, locale:"en-US",timezoneId:"UTC"});
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", route => new URL(route.request().url()).origin === url.origin ||
    /^(blob:|data:)/.test(route.request().url()) ? route.continue() : route.abort());
  const capture = name => page.screenshot({path: resolve(output, width+"-"+name+".png")});
  try {
    await page.goto(url.href);
    const sidebar = page.getByTestId("stSidebar");
    await require("./workspace_navigation.cjs").reveal(page, "三维转向架");
    await sidebar.getByRole("button",{name:/三维转向架$/}).click();
    const source = page.locator(".st-key-bogie_source");
    await source.waitFor();
    assert.equal(await source.getByText("简化动力学计算",{exact:true}).count(),0);
    const simulationNav = sidebar.getByRole("button",{name:/动力学仿真$/});
    await simulationNav.click();
    await simulationNav.and(page.getByTestId("stBaseButton-primary")).waitFor();
    const frame = page.frameLocator('iframe[title*=bogie_viewer]').first();
    await frame.locator('#workbench[data-status=ready][data-model=glb]').waitFor();
    await frame.locator("#response:not([hidden])").waitFor();
    const full = frame.locator("#full-screen");
    await full.click();
    await frame.locator("#workbench:fullscreen").waitFor();
    await full.click();
    await frame.locator("#workbench:fullscreen").waitFor({state:"detached"});
    await frame.locator("#response-plot").click({position:{x:130,y:25}});
    const sample = await frame.locator("#response").getAttribute("data-sample");
    assert(+sample > 0);
    assert.equal(await frame.locator("#sim-time").inputValue(),sample);
    const seek = frame.locator("#sim-time");
    await seek.focus();
    await seek.press("ArrowRight");
    assert.equal(+(await seek.inputValue()),+sample+1);
    await frame.locator("#sim-play").click();
    const root = frame.locator("#workbench");
    const startFrames = Number(await root.getAttribute("data-frames"));
    const started = Date.now();
    await page.waitForTimeout(1000);
    const fps = (Number(await root.getAttribute("data-frames"))-startFrames)*1000/(Date.now()-started);
    await frame.locator("#sim-play").click();
    assert(+(await seek.inputValue()) > +sample+1);
    const paused = await seek.inputValue();
    await page.waitForTimeout(150);
    assert.equal(await seek.inputValue(),paused);
    const travelMm = Number((await frame.locator("#sim-values").innerText()).match(/行程 ([-.\d]+) mm/)[1]);
    const vertical = Number((await root.getAttribute("data-pose")).split(",")[1]);
    assert(Math.abs(vertical*1000 - travelMm) < .06, "三维行程与当前计算样本不符");
    const modes = [];
    for (const mode of ["wire","ghost","solid"]) {
      await frame.locator("#surface-mode").selectOption(mode);
      modes.push(await frame.locator("canvas").first().screenshot());
    }
    assert(!modes[0].equals(modes[2]) && !modes[1].equals(modes[2]), "显示模式未改变模型画面");
    await frame.locator("#browse-parts").click();
    await frame.locator("#part-query").fill("damper_a_l");
    await frame.locator(".part-row:visible").first().click();
    await frame.locator('#workbench[data-selected="damper_a_l"]').waitFor();
    await frame.locator("#isolate-part").click();
    await frame.locator('#workbench[data-isolated="damper_a_l"]').waitFor();
    const mounts = frame.locator("#mount-readout");
    await mounts.waitFor();
    assert.match(await mounts.innerText(), /模型安装距.*mm.*装配参考.*mm/);
    await frame.locator("#section-toggle").click();
    await frame.locator("#section-flip").click(); // The A axle lies on the negative X side.
    await mounts.waitFor({state:"hidden"});
    await frame.locator("#section-toggle").click();
    await mounts.waitFor();
    await frame.locator("#mount-overlay .wheel-mount").waitFor();
    await frame.locator("#mount-overlay .frame-mount").waitFor();
    await frame.locator("#workbench").scrollIntoViewIfNeeded();
    await capture("damper-mounts");
    await frame.locator("#isolate-part").click();
    await frame.locator("#browse-parts").click();
    await frame.locator("#reset").click();
    await capture("simulation");
    await frame.locator("#sim-reset").click();
    assert.equal(await seek.inputValue(),"0");
    const caseSelect = page.locator(".st-key-sim_case").getByRole("combobox");
    // The searchable combobox retains the last condition as its input value.
    // Wait for the previous calculation to settle and filter by the desired case.
    const chooseCase = async name => {
      for (let attempt = 0; attempt < 3; attempt++) {
        await page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]').waitFor();
        await caseSelect.evaluate(node=>node.scrollIntoView({block:"center",behavior:"instant"}));
        await caseSelect.click();
        await caseSelect.fill(name);
        try {
          await page.getByRole("option",{name,exact:true}).click({timeout:3500});
          return;
        } catch (error) {
          if (attempt === 2) throw error;
        }
      }
    };
    await chooseCase("悬挂刚度降低");
    await frame.getByText(/虚线：名义刚度/).waitFor();
    assert((await frame.locator("#nominal-path").getAttribute("d")).startsWith("M"));
    await chooseCase("双轴先后通过局部不平顺");
    await frame.locator("#axle-controls").waitFor();
    const signal = frame.locator("#axle-signal");
    const values = frame.locator("#sim-values");
    for (const [crest, expectedSample] of [["front-crest","58"],["rear-crest","102"]]) {
      await frame.locator("#"+crest).click();
      assert.equal(await seek.inputValue(), expectedSample);
      const [,front,rear] = (await values.innerText()).match(/行程\s+B 端 ([-.\d]+) mm\s+A 端 ([-.\d]+) mm/);
      const tilt = (Number(front)-Number(rear))/2600;
      await root.evaluate((node, expected) => new Promise((resolve,reject) => {
        const deadline = performance.now()+3000;
        function check() {
          if (Math.abs(Math.sin(Number(node.dataset.framePitch))-expected) < 5e-6) resolve();
          else if (performance.now() >= deadline) reject(Error("两端行程与三维姿态不一致"));
          else requestAnimationFrame(check);
        }
        check();
      }), tilt);
    }
    const travelPath = await frame.locator("#rear-path").getAttribute("d");
    await signal.selectOption("support");
    assert.equal(await seek.inputValue(),"102");
    assert.match(await values.innerText(),/轨面输入\s+B 端 0\.00 mm\s+A 端 3\.98 mm/);
    assert.notEqual(await frame.locator("#rear-path").getAttribute("d"),travelPath);
    assert.notEqual(await frame.locator("#rear-path").getAttribute("d"),
                    await frame.locator("#response-path").getAttribute("d"));
    await signal.selectOption("travel");
    const frontLabel = frame.locator("#axle-labels .front"), rearLabel = frame.locator("#axle-labels .rear");
    await frontLabel.waitFor();
    await rearLabel.waitFor();
    await frame.locator("#view").selectOption("正视图");
    await rearLabel.waitFor({state:"hidden"});
    assert(await frontLabel.isVisible());
    await frame.locator("#view").selectOption("整体视图");
    await rearLabel.waitFor();
    await full.click();
    await frame.locator("#workbench:fullscreen").waitFor();
    await captureRenderedModel(page,resolve(output,width+"-axle-pass.png"));
    await full.click();
    await frame.locator("#workbench:fullscreen").waitFor({state:"detached"});
    await frame.locator("#sim-rate").selectOption(".5");
    await frame.locator("#sim-play").click();
    const axleFrames = Number(await root.getAttribute("data-frames"));
    const axleStarted = Date.now();
    await page.waitForTimeout(1000);
    const axleFps = Math.round((Number(await root.getAttribute("data-frames"))-axleFrames)*1000/(Date.now()-axleStarted));
    await frame.locator("#sim-play").click();
    const axlePaused = await seek.inputValue();
    assert(Number(axlePaused)>102 && axleFps>0);
    await page.waitForTimeout(150);
    assert.equal(await seek.inputValue(),axlePaused);
    await frame.locator("#sim-reset").click();
    assert.equal(await seek.inputValue(),"0");
    await chooseCase("一系与二系耦合浮沉");
    await frame.locator("#axle-controls").waitFor({state:"hidden"});
    const twoStage = page.getByText("一系与二系计算行程",{exact:true});
    await twoStage.waitFor();
    await seek.focus();
    await page.keyboard.press("End");
    assert.equal(await seek.inputValue(),"600");
    await twoStage.evaluate(node=>node.scrollIntoView({block:"center",behavior:"instant"}));
    await page.getByTestId("stVegaLiteChart").first().waitFor();
    await capture("phase8-two-stage-response");
    await chooseCase("整车垂向与点头（10 自由度）");
    await page.getByRole("heading",{name:"整车垂向与点头试验"}).waitFor();
    await frame.locator("#sim-next").click();
    assert.equal(await seek.inputValue(),"1");
    await seek.fill("142");
    await frame.getByText(/0\.71 s.*轮对 B\/A/).waitFor();
    await root.evaluate(node => new Promise((resolve,reject) => {
      const deadline = performance.now()+5000;
      function painted() {
        const offsets = node.dataset.wheelVertical?.split(",").map(Number) ?? [];
        // The DOM readout updates before requestAnimationFrame moves the GLB.
        if (offsets.length === 2 && offsets.every(value=>Math.abs(value)>1e-5)) resolve();
        else if (performance.now()>=deadline) reject(Error("整车仿真未驱动两个轮对的垂向位移"));
        else requestAnimationFrame(painted);
      }
      painted();
    }));
    await frame.locator("#browse-parts").click();
    await frame.locator("#part-query").fill("air_spring_l");
    await frame.locator(".part-row:visible").first().click();
    await frame.locator("#simulation-part-response").filter({hasText:/二系行程/}).waitFor();
    await frame.locator("#browse-parts").click();
    await frame.locator("#workbench").scrollIntoViewIfNeeded();
    await capture("phase9-vehicle");
    await page.getByText("后转向架",{exact:true}).click();
    await frame.getByText(/^0\.00 s.*轮对 B\/A/).waitFor();
    await frame.locator("#sim-next").click();
    assert.equal(await seek.inputValue(),"1");
    const rearOffsets = (await root.getAttribute("data-wheel-vertical")).split(",").map(Number);
    assert.equal(rearOffsets.length,2);
    // The still-unexcited rear bogie can receive a tiny load through the carbody.
    assert(rearOffsets.every(value=>Number.isFinite(value) && Math.abs(value)<1e-9));
    await require("./workspace_navigation.cjs").reveal(page, "联动分析");
    await sidebar.getByRole("button",{name:/联动分析$/}).click();
    const linkedSource = source.getByRole("combobox");
    if (await linkedSource.inputValue() !== "内置虚构演示") {
      await linkedSource.click();
      await page.getByRole("option",{name:"内置虚构演示",exact:true}).click();
    }
    await frame.locator("#axle-labels").waitFor({state:"hidden"});
    await page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]').waitFor();
    const plotSelector = ".st-key-bogie_curves .js-plotly-plot";
    const plot = page.locator(plotSelector);
    await page.waitForFunction(selector => document.querySelectorAll(selector).length === 1, plotSelector);
    await plot.evaluate(node=>node.scrollIntoView({block:"center",behavior:"instant"}));
    const point = plot.locator(".scatterlayer .trace").first().locator("path.point").nth(15);
    await point.waitFor();
    const selected = page.locator(".st-key-bogie_status_card").getByText(/第 16\/120 条/);
    for (let attempt = 0; attempt < 2; attempt++) {
      // Streamlit can scroll the new page during its first layout pass. Resolve the
      // actual Plotly point at click time, then require a visible sample transition.
      try {
        await point.scrollIntoViewIfNeeded();
        await point.click({force:true});
        await selected.waitFor({timeout:5000});
        break;
      } catch (error) {
        if (attempt === 1) throw error;
      }
    }
    const toggleLinkedParts = async () => {
      const more = frame.locator("#more-tools");
      if (await more.isVisible() && await more.getAttribute("open") === null)
        await more.locator("summary").click();
      await frame.locator("#browse-parts").click();
    };
    await toggleLinkedParts();
    await frame.locator("#part-query").fill("coil_a_l");
    await frame.locator(".part-row:visible").first().click();
    await frame.locator("#channel-context").filter({hasText:/第 16 行.*垂向.*安装点未知/}).waitFor();
    await frame.locator("#part-query").fill("motor_a");
    await frame.locator(".part-row:visible").first().click();
    await frame.getByText("此批次无该部件专用通道",{exact:true}).waitFor();
    await toggleLinkedParts();
    await page.locator(".st-key-bogie_seek").getByRole("slider").focus();
    await page.keyboard.press("End");
    await page.locator(".st-key-bogie_status_card").getByText(/第 120\/120 条/).waitFor();
    await page.waitForFunction(selector => {
      // Wait for the old chart to unmount while Streamlit replaces it on seek.
      const plots = document.querySelectorAll(selector);
      return plots.length === 1 && plots[0].data?.[0]?.customdata?.at(-1) === 119;
    }, plotSelector);
    await plot.evaluate(node => node.scrollIntoView({block:"center"}));
    await capture("observations");
    await require("./workspace_navigation.cjs").reveal(page, "振动与频谱");
    await page.getByTestId("stSidebar").getByRole("button",{name:/振动与频谱$/}).click();
    await page.locator(".st-key-vibration_source").getByText("内置高频虚构信号",{exact:true}).click();
    await page.getByText(/100 Hz、30 秒虚构数据/).waitFor();
    await page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]').waitFor();
    await page.locator(".st-key-vibration_calculate button").click();
    await page.getByText("3000",{exact:true}).waitFor();
    await page.locator(".st-key-vibration_psd .js-plotly-plot").first().waitFor();
    await page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]').waitFor();
    await page.locator(".st-key-vibration_spectrum").getByText("单边 FFT 幅值谱",{exact:true}).click();
    await page.locator(".st-key-vibration_fft .main-svg").first().evaluate(node => node.scrollIntoView({block:"center"}));
    const frequencies = await page.locator(".st-key-vibration_fft .js-plotly-plot").first().evaluate(node =>
      node.data.map(row => row.x[row.y.indexOf(Math.max(...row.y))]));
    assert.deepEqual(frequencies,[1.5,6]);
    await capture("fft");
    assert.equal(await page.getByTestId("stException").count(),0);
    assert.deepEqual(errors,[]);
    console.log(JSON.stringify({width,height,sample:+sample,paused:+paused,observedRows:[16,120],
      softwareFps:Math.round(fps),axlePassFps:axleFps}));
  } catch (e) { await capture("failure"); throw e; } finally { await page.close(); }
}
(async () => {
  await mkdir(output,{recursive:true});
  const browser = await chromium.launch({executablePath:process.env.RAIL_BROWSER_PATH,headless:true,
    args:["--use-gl=angle","--use-angle=swiftshader","--enable-unsafe-swiftshader"]});
  try { for (const [w,h] of [[1366,768],[1920,1080]]) await audit(browser,w,h); }
  finally { await browser.close(); }
})().catch(error => {console.error(error);process.exitCode=1;});
