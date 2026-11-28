const assert = require("node:assert/strict");
const {mkdir, writeFile} = require("node:fs/promises");
const {resolve} = require("node:path");
const {chromium} = require(process.env.RAIL_PLAYWRIGHT_MODULE || "playwright");

const url = new URL(process.argv[2]);
assert.equal(url.hostname,"127.0.0.1");
url.searchParams.set("rail_page","数字孪生工作台");
url.searchParams.set("embed_options","dark_theme");
const output = resolve(process.argv[3]);
const near = (actual, expected, tolerance=1e-5) => {
  assert(Number.isFinite(actual) && Math.abs(actual-expected)<tolerance, `${actual} vs ${expected}`);
};

async function audit(browser,width,height,fixture=null) {
  const page = await browser.newPage({viewport:{width,height}});
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*",route=>/^(blob:|data:)/.test(route.request().url()) || new URL(route.request().url()).origin === url.origin
    ? route.continue() : route.abort());
  if (fixture === "offsets") {
    await page.route("**/vehicle-overview.js",async route=>{
      const response = await route.fetch();
      const body = await response.text();
      assert(body.includes("frame.position.set(center,q[lateral]*gain"));
      await route.fulfill({response,body:body.replace("frame.position.set(center,q[lateral]*gain",
        "frame.position.set(center+(i===0?0.006:0),q[lateral]*gain+(i===1?0.002:0)")
        .replace("reference.bodyPivotM+q[0]*gain", "reference.bodyPivotM+0.006+q[0]*gain")});
    });
  }
  if (fixture === "missing-bogie") await page.route("**/bogie.glb",route=>route.fulfill({status:404}));
  const frame = page.frameLocator('iframe[title*="bogie_viewer"]').first();
  const studio = frame.locator("#workbench");
  const panel = frame.locator("#assembly-panel");
  const badge = frame.locator("#assembly-check");
  const toggle = frame.locator("#assembly-debug");
  const slider = frame.locator("#sim-time");
  const capture = async name=>{
    await studio.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    await studio.screenshot({path:resolve(output,`${width}-${name}.png`)});
  };
  try {
    await page.goto(url.href);
    await frame.locator('#workbench[data-vehicle-overview="true"]').waitFor({timeout:30000});
    if (fixture === "offsets") {
      await frame.getByText(/装配偏差：.*定距 6.00 mm/).waitFor();
      assert.match(await badge.textContent(),/后架横向 2.00 mm/);
      assert.match(await badge.textContent(),/前架垂向 6.00 mm/);
      assert(await badge.evaluate(node=>node.classList.contains("assembly-warning")));
      assert(+await studio.getAttribute("data-triangles") > 1000);
      assert.deepEqual(errors,[]);
      console.log("Injected errors of X +6, Y +2 and Z +6 mm produced orange warnings; model stayed visible.");
      return;
    }
    await frame.getByText(/静态装配正常/).waitFor();
    assert.equal(await toggle.getAttribute("aria-pressed"),"false");
    assert.equal(await panel.isVisible(),false);
    await frame.locator("#sim-reset").click();
    assert.equal(+await slider.inputValue(),0);
    if (!fixture) await capture("overall");
    await toggle.click();
    await panel.locator("#assembly-units").filter({hasText:fixture ? "程序化几何" : "GLB m → m · 比例 1.000"}).waitFor();
    const data = await panel.evaluate(node=>Object.fromEntries(["nominal","current","reference"].map(key=>[key,JSON.parse(node.dataset[key])])));
    const {nominal,current,reference} = data;
    near(reference.wheelDiameterM,.84);
    near(reference.railGaugeM,1.76);
    near(reference.bodyBottomM,reference.frameTopM+reference.secondaryStaticHeightM);
    near(nominal.railTopZ,0);
    near(nominal.body.origin[2],reference.bodyPivotM);
    near(current.body.origin[2],reference.bodyPivotM);
    near(nominal.check.spacingMm,0);
    assert.deepEqual(nominal.check.failures,[]);
    for (const [i,bogie] of nominal.bogies.entries()) {
      near(bogie.center[0],(i ? -1 : 1)*reference.spacingM/2);
      near(bogie.center[1],0);
      near(bogie.bodySeatZ,reference.bodyBottomM);
      near(bogie.frameTopZ,reference.frameTopM);
      assert(bogie.min[2] < -.03); // Flange extends below the running tread on both assets.
      for (const treadZ of bogie.treadZ) near(treadZ,0);
      near(bogie.jointMm,0);
      for (const joint of bogie.joints) {
        near(joint.from[0],bogie.origin[0]);
        near(joint.to[0],bogie.origin[0]);
        near(joint.lengthM,reference.secondaryStaticHeightM);
      }
    }
    if (fixture) {
      assert.equal(reference.asset,null);
      assert.deepEqual(errors,[]);
      console.log("Missing bogie GLB fell back to aligned procedural wheels and frame.");
      return;
    }
    assert.equal(reference.asset.unit,"m");
    assert.equal(reference.asset.scale,1);
    await writeFile(resolve(output,`${width}-static.json`),JSON.stringify(data,null,2));
    for (const [name,view,short] of [["end","正视图","正视"],["side","侧视图","侧视"],["top","俯视图","俯视"]]) {
      await frame.getByRole("button",{name:short,exact:true}).click();
      assert.equal(await frame.locator("#view").inputValue(),view);
      await capture(name);
    }
    await frame.locator("#view").selectOption("整体视图");
    await frame.locator("#lateral-peak").click();
    await panel.evaluate(node=>new Promise((done,fail)=>{
      const end=performance.now()+8000;
      function check() {
        const state=JSON.parse(node.dataset.current);
        if (Math.abs(state.body.origin[1])>1e-5 && state.bogies.some(bogie=>Math.abs(bogie.origin[1])>1e-5)) return done();
        if (performance.now()>end) return fail(Error("峰值时刻未更新装配位姿"));
        requestAnimationFrame(check);
      }
      check();
    }));
    const peak = JSON.parse(await panel.getAttribute("data-current"));
    assert(peak.bogies.some(bogie=>Math.abs(bogie.origin[1]-peak.body.origin[1])>1e-5));
    for (const bogie of peak.bogies) {
      near(bogie.jointMm,0);
      for (const [i,treadZ] of bogie.treadZ.entries()) near(treadZ,bogie.wheelCenters[i][2]-reference.wheelDiameterM/2,.001);
    }
    await writeFile(resolve(output,`${width}-peak.json`),JSON.stringify(peak,null,2));
    await frame.locator("#vehicle-shell").click();
    await frame.locator("#vehicle-heat").click();
    await frame.locator("#twin-heat-note:not([hidden])").waitFor();
    await capture("moving-anchors");
    await frame.locator("#sim-reset").click();
    await frame.locator("#sim-play").click();
    await panel.evaluate(node=>new Promise((done,fail)=>{
      let samples=0, previous="";
      const deadline=performance.now()+8000;
      function check() {
        const data=node.dataset.current;
        if(data!==previous){
          previous=data;
          const {bogies}=JSON.parse(data);
          if(bogies.some(item=>item.jointMm>.05 || item.joints.some(joint=>joint.lengthM<.20 || joint.lengthM>.45)))
            return fail(Error("播放中的二系连接面脱开或错接"));
          if(++samples>=8) return done();
        }
        if(performance.now()>deadline)return fail(Error("播放未更新足够的装配帧"));
        requestAnimationFrame(check);
      }
      check();
    }));
    await frame.getByRole("button",{name:"暂停",exact:true}).click();
    const paused = await slider.inputValue();
    await frame.locator("#vehicle-overview").click();
    assert.equal(await toggle.isVisible(),false);
    assert.equal(await panel.isVisible(),false);
    await frame.locator("#vehicle-overview").click();
    assert.equal(await slider.inputValue(),paused);
    assert.deepEqual(errors,[]);
    console.log(`${width}×${height}: t=0 bounds, orthographic views, solver motion, anchor closure and inspection switch passed.`);
  } finally { await page.close(); }
}

(async()=>{
  await mkdir(output,{recursive:true});
  const browser = await chromium.launch({executablePath:process.env.RAIL_BROWSER_PATH,
    args:["--use-angle=swiftshader","--enable-unsafe-swiftshader"]});
  try {
    await audit(browser,1920,1080);
    await audit(browser,1366,768);
    await audit(browser,1366,768,"offsets");
    await audit(browser,1366,768,"missing-bogie");
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
