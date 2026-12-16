// CPU geometry check using the shipped GLB, the actual loader and Three.js transforms.
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import {registerHooks} from "node:module";

const viewer=new URL("../rail_vehicle/assets/bogie_viewer/",import.meta.url);
const three=new URL("vendor/three.module.min.js",viewer);
registerHooks({resolve(id,context,next){
  return id==="three"?{url:three.href,shortCircuit:true}:next(id,context);
}});
const THREE=await import(three);
const {loadDetailedModel}=await import(new URL("model-loader.js",viewer));
const {wheelRailFrameParts,wheelRailScene}=await import(new URL("wheelrail-scene.js",viewer));
const {sampleAt,displayedPoses,helixVertex}=await import(new URL("wheelrail-motion.js",viewer));
globalThis.self=globalThis;
globalThis.fetch=async id=>{
  assert(["./bogie.glb","./model_contract.json"].includes(id));
  return new Response(await readFile(new URL(id,viewer)));
};
const glb=await loadDetailedModel();
assert.equal(glb.parts.size,54);
const parts=wheelRailFrameParts(glb);
const matrixFor=id=>parts.find(part=>part.id===id).matrix;
assert(matrixFor("wheel_a_l").elements[13]>0);
assert(matrixFor("wheel_a_r").elements[13]<0);
assert(Math.abs(matrixFor("axle_a").determinant()-1)<1e-5);
assert.equal(parts.find(part=>part.id==="disc_a_l").carrier,"spin");
assert.equal(parts.find(part=>part.id==="caliper_a_l").carrier,"bearing");

const dom=new EventTarget();
dom.getRootNode=()=>dom;
dom.style={};
const route={rails:[[[0,.75,0],[0,-.75,0]],[[1,.75,0],[1,-.75,0]]]};
const dims={radius:.46,half_gauge:.75,bogie_half_spacing:7.5,half_wheelbase:1.3};
const display=wheelRailScene(dom,()=>{},null,route,dims,parts);
const poses=[[0,0,2.45],[7.5,0,.95],[-7.5,0,.95],[8.8,0,.46],[6.2,0,.46],
  [-6.2,0,.46],[-8.8,0,.46]].map(x=>[...x,0,0,0]);
const forces=Array.from({length:4},()=>[1000,1000]);
const data={pose:[poses],contact_heading:[[0,0,0,0]],contact_bank:[[0,0,0,0]],
  contact:[poses.slice(3).map(([x])=>[[x,.75,0],[x,-.75,0]])],
  tread_normal_n:[forces],tread_longitudinal_n:[forces],tread_lateral_n:[forces]};
let scene;
const renderer={render(value){scene=value;}};
const instance=(id,i)=>{
  const part=parts.find(item=>item.id===id);
  const mesh=scene.children.find(item=>item.isInstancedMesh && item.geometry===part.geometry);
  const matrix=new THREE.Matrix4();
  mesh.getMatrixAt(i,matrix);
  return matrix;
};
display.draw(renderer,data,0,0,true);
// Bounding cylinders in the neutral pose, not wheel/rail manufacturing tolerances.
for(let i=0;i<4;i++){
  const spring=scene.getObjectByName("suspension-"+i);
  const barrel=scene.getObjectByName("damper-"+i);
  const rod=scene.getObjectByName("rod-"+i);
  const radius=spring.scale.x*Math.max(...spring.geometry.parameters.points.map(point=>point.x));
  for(const mesh of [barrel,rod]){
    for(const end of [-.5,.5]){
      const tip=mesh.localToWorld(new THREE.Vector3(0,end,0));
      assert(Math.hypot(tip.x-spring.position.x,tip.y-spring.position.y) > radius+mesh.scale.x,
        "secondary damper intersects bellows envelope");
    }
  }
  const top=rod.localToWorld(new THREE.Vector3(0,.5,0));
  const bottom=barrel.localToWorld(new THREE.Vector3(0,-.5,0));
  assert(Math.abs(top.z-(2.45-.88))<1e-6 && Math.abs(bottom.z-(.95+.17))<1e-6);
}
const left=instance("wheel_a_l",0), caliper=instance("caliper_a_l",0);
assert(Math.abs(left.elements[13]-dims.half_gauge)<1e-5);
assert(Math.abs(left.elements[12]-8.8)<1e-5);
assert(Math.abs(instance("wheel_a_r",3).elements[12]+8.8)<1e-5);
display.draw(renderer,data,0,Math.PI/2,true);
assert(!instance("wheel_a_l",0).equals(left));
assert(instance("caliper_a_l",0).equals(caliper));
const actuator=display.controls.target.clone();
display.focus("front_primary");
display.draw(renderer,data,0,Math.PI/2,true);
assert(display.controls.target.distanceTo(actuator)>1);
assert(display.controls.target.y>0 && display.camera.position.y>0);
display.camera.updateMatrixWorld();
function checkAnchor(id, xyz) {
  const expected=new THREE.Vector3(...xyz).project(display.camera);
  assert(display.projectProbe(id).distanceTo(expected)<1e-8, "incorrect projected probe "+id);
}
checkAnchor("body",[0,0,2.45]);
checkAnchor("frame",[7.5,0,.95]);
checkAnchor("wheel",[8.8,.75,0]);
checkAnchor("primary",[8.8,1.18,(.95-.10+.46+.14)/2]);
checkAnchor("secondary",[7.5,1.16,(2.45-.90+.95+.17)/2]);
const moved=poses.map(row=>row.slice());
moved[0][2]+=.02;
display.draw(renderer,{...data,pose:[moved]},0,Math.PI,true);
display.camera.updateMatrixWorld();
checkAnchor("secondary",[7.5,1.16,(2.47-.90+.95+.17)/2]);
display.dispose();
assert.equal(scene.children.length,0);

const heading=.4, cant=.13;
const side=[-Math.sin(heading)*Math.cos(cant), Math.cos(heading)*Math.cos(cant), Math.sin(cant)];
const up=[Math.sin(heading)*Math.sin(cant),-Math.cos(heading)*Math.sin(cant),Math.cos(cant)];
const reference=[8,3,2,.13,0,.4];
const displaced=reference.map((value,i)=>value+(i<3 ? .004*side[i]+.002*up[i] : .001));
const motion={pose:[[reference],[displaced]],reference_pose:[[reference],[reference]],
  reference_heading:[[heading],[heading]],reference_bank:[[cant],[cant]]};
const snapshot=JSON.stringify(motion);
assert.equal(sampleAt(motion.pose,0),motion.pose[0]);
assert.equal(displayedPoses(motion,1)[0],displaced);
const midpoint=displayedPoses(motion,.5,[20,10,5])[0];
for (let i=0;i<6;i++) {
  const expected=reference[i]+(i<3 ? .04*side[i]+.01*up[i] : .0025);
  assert(Math.abs(midpoint[i]-expected)<1e-12);
}
assert.deepEqual(displayedPoses(motion,0,[50,50,50])[0],reference);
assert.equal(JSON.stringify(motion),snapshot);
for (const length of [.12,.22,.52]) {
  const t=.39, phase=1.7, radius=.064, wire=.0081, turns=5;
  const {point,normal}=helixVertex(t,phase,length,radius,wire,turns);
  const neutral=helixVertex(t,phase,length,radius,0,turns).point;
  assert(Math.abs(Math.hypot(...point.map((value,i)=>value-neutral[i]))-wire)<1e-12);
  assert(Math.abs(Math.hypot(...normal)-1)<1e-12);
}
console.log(JSON.stringify({parts:glb.parts.size,primitives:parts.length,axles:4,
  left_m:left.elements[13],caliper_stationary:true,disposed:true, fractional_pose:true, fixed_wire_diameter:true}));
