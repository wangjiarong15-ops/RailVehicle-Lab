// Control experiments on a local synthetic workspace. No API or device traffic.
const assert=require("node:assert/strict");
const {writeFile}=require("node:fs/promises");
const {openSync,writeSync,closeSync}=require("node:fs");
const {chromium}=require(process.env.RAIL_PLAYWRIGHT_MODULE||"playwright");
const [address,output,count]=process.argv.slice(2);
assert.equal(new URL(address).hostname,"127.0.0.1");
const rounds=Number(count);
assert(Number.isInteger(rounds)&&rounds>=2&&rounds<=60);

async function run(browser,start,away){
  const page=await browser.newPage({viewport:{width:1366,height:768}});
  const session=await page.context().newCDPSession(page);
  const scripts=new Map();
  session.on("Debugger.scriptParsed",s=>scripts.set(s.scriptId,s.url.split("/").pop()));
  await session.send("Debugger.enable");
  await session.send("Performance.enable");
  await session.send("DOM.enable");
  async function visit(name){
    await require("./workspace_navigation.cjs").reveal(page,name);
    await page.getByTestId("stSidebar").getByRole("button",{name,exact:true}).click();
    if(name==="三维转向架")await page.frameLocator("iframe[title*=bogie_viewer]").first().locator("#workbench[data-status=ready]").waitFor();
    else await page.locator("iframe[title*=bogie_viewer]").waitFor({state:"detached"});
    await page.locator('[data-testid="stApp"][data-test-script-state="notRunning"]').waitFor();
  }
  async function sample(){
    await session.send("HeapProfiler.collectGarbage");
    const dom=await session.send("Memory.getDOMCounters");
    const {metrics}=await session.send("Performance.getMetrics");
    const listeners={};
    for(const expression of ["window","document"]){
      const {result}=await session.send("Runtime.evaluate",{expression,objectGroup:"listeners"});
      const {listeners:entries}=await session.send("DOMDebugger.getEventListeners",{objectId:result.objectId});
      for(const entry of entries){
        const key=[expression,entry.type,scripts.get(entry.scriptId),entry.lineNumber,entry.columnNumber].join(":");
        listeners[key]=(listeners[key]||0)+1;
      }
    }
    await session.send("Runtime.releaseObjectGroup",{objectGroup:"listeners"});
    return {...dom,heap:metrics.find(m=>m.name==="JSHeapUsedSize").value,listeners};
  }
  try{
    await page.goto(address);
    await page.getByRole("heading",{name:"工程工作台",exact:true}).waitFor();
    await visit(start);
    const samples=[await sample()];
    for(let i=0;i<rounds;i++){
      await visit(away);await visit(start);
      if((i+1)%5===0||i+1===rounds)samples.push(await sample());
    }
    await page.waitForTimeout(5500);
    samples.push(await sample());
    if(process.env.RAIL_RETENTION_SNAPSHOT && away==="三维转向架"){
      // The fixture is synthetic. Keep this browser heap locally, outside release files.
      const fd=openSync(process.env.RAIL_RETENTION_SNAPSHOT,"wx");
      const append=({chunk})=>writeSync(fd,chunk);
      session.on("HeapProfiler.addHeapSnapshotChunk",append);
      try { await session.send("HeapProfiler.takeHeapSnapshot",{reportProgress:false}); }
      finally { session.off("HeapProfiler.addHeapSnapshotChunk",append);closeSync(fd); }
    }
    return {start,away,samples};
  }finally{await page.close();}
}
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.RAIL_BROWSER_PATH});
  try{
    const rows=[];
    for(const [a,b] of [["车辆管理","三维转向架"],["车辆管理","工作台首页"]]){
      rows.push(await run(browser,a,b));
      await writeFile(output,JSON.stringify(rows,null,2));
    }
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
