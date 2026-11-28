import * as THREE from "three";

const colors = [0x7fcbff,0x64efb6,0xffc47d];
const number = (value, digits=3) => (Math.abs(value) < .5*10**-digits ? 0 : value).toFixed(digits);

export function assemblyGuides(scene, own) {
  const group = new THREE.Group();
  group.visible = false;
  scene.add(group);
  const axes = own(new THREE.AxesHelper(2.4));
  axes.material.depthTest = false;
  axes.renderOrder = 20;
  group.add(axes);
  const markGeometry = own(new THREE.SphereGeometry(.085,12,8));
  const items = colors.map(color => {
    const box = own(new THREE.Box3Helper(new THREE.Box3(),color));
    const origin = new THREE.Mesh(markGeometry,own(new THREE.MeshBasicMaterial({color,depthTest:false})));
    box.material.depthTest = false;
    box.renderOrder = origin.renderOrder = 21;
    group.add(box,origin);
    return {box,origin};
  });
  return {
    get active() { return group.visible; },
    toggle(value) { group.visible = value; },
    update(snapshot) {
      for (const [i,part] of [snapshot.body,...snapshot.bogies].entries()) {
        const {box,origin}=items[i];
        box.box.min.fromArray(part.min);
        box.box.max.fromArray(part.max);
        origin.position.fromArray(part.origin);
      }
    },
  };
}

export function updateAssemblyPanel(panel, status, state, otherState) {
  if (!state?.nominal) return;
  const {nominal,current,reference} = state;
  const failureGroups = [nominal,otherState?.nominal].filter(Boolean).flatMap((item,i)=>
    item.check.failures.map(([label,value])=>[i ? `复算${label}` : label,value]));
  const summary = failureGroups.length ? `装配偏差：${failureGroups.map(([label,value])=>`${label} ${value===null ? "无法核查" : `${number(value,2)} mm`}`).join(" · ")}` :
    `静态装配正常 · 二系间隙 ${nominal.check.local.map(item=>number(item.gapM*1000,1)).join(" / ")} mm`;
  if (status.textContent !== summary) status.textContent = summary;
  status.classList.toggle("assembly-warning",Boolean(failureGroups.length));
  if (panel.hidden || !current) return;
  panel.querySelector("strong").textContent = otherState ? "装配包围盒 · 基准当前帧" : "装配包围盒 · 当前帧";
  const vector = values => values.map(value=>number(value)).join(" / ");
  for (const [i,part] of [current.body,...current.bogies].entries()) {
    const row = panel.querySelectorAll(".assembly-bounds")[i];
    for (const key of ["min","max","center","origin"]) row.querySelector(`[data-bound=${key}]`).textContent = vector(part[key]);
  }
  const source = reference.asset;
  panel.dataset.nominal = JSON.stringify(nominal);
  panel.dataset.current = JSON.stringify(current);
  panel.dataset.reference = JSON.stringify(reference);
  panel.querySelector("#assembly-units").textContent =
    `转向架 ${source ? `GLB ${source.unit} → m · 比例 ${number(source.scale)} · 原轴线为 glTF Y 向上` : "程序化几何 · m"}` +
    `；车体 ${reference.carbodyScale ? `GLB m → m · X 比例 ${number(reference.carbodyScale)}，Y/Z 比例 1` : "程序化几何 · m"}`;
  panel.querySelector("#assembly-residuals").textContent = nominal.check.local.map((item,i)=>
    `${i ? "后架" : "前架"} 间隙 ${number(item.gapM*1000,2)} mm，偏差 ${number(item.verticalMm,2)} mm，Y 偏差 ${number(item.lateralMm,2)} mm，`+
    `踏面偏差 ${item.treadMm.map(value=>value===null ? "—" : number(value,2)).join(" / ")} mm`).join("。")+
    `。定距偏差 ${number(nominal.check.spacingMm,2)} mm。轮缘几何最低点见包围盒 min Z。`;
}
