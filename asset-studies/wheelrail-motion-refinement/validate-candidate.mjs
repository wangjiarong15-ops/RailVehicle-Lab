import assert from "node:assert/strict";
import {readFile, writeFile} from "node:fs/promises";
import {registerHooks} from "node:module";
import {performance} from "node:perf_hooks";

const viewer = new URL("../../rail_vehicle/assets/bogie_viewer/", import.meta.url);
const three = new URL("vendor/three.module.min.js", viewer);
registerHooks({resolve(id, context, next) {
  return id === "three" ? {url: three.href, shortCircuit: true} : next(id, context);
}});
const THREE = await import(three);
const {loadCarbody, loadDetailedModel} = await import(new URL("model-loader.js", viewer));
const {wheelRailFrameParts} = await import(new URL("wheelrail-scene.js", viewer));
const {resolveVehicleAssembly} = await import(new URL("vehicle-assembly.js", viewer));
const {installCarbody} = await import(new URL("vehicle-details.js", viewer));
globalThis.self = globalThis;

const jsonHeader = bytes => JSON.parse(bytes.subarray(20, 20 + bytes.readUInt32LE(12)));
function damperEnvelopes(bytes) {
  const header = jsonHeader(bytes);
  return Object.fromEntries(header.nodes.filter(node => node.extras?.rail_damper_segment)
    .map(node => [node.name, header.meshes[node.mesh].primitives.map(primitive => {
      const points = header.accessors[primitive.attributes.POSITION];
      return [header.materials[primitive.material].name, points.min, points.max];
    }).sort(([first], [second]) => first.localeCompare(second))]));
}
const metrics = bytes => {
  const header = jsonHeader(bytes);
  assert.equal(header.scenes.length, 1);
  assert.equal(header.scenes[0].nodes.length, 1);
  assert(!(header.images?.length));
  assert(!(header.animations?.length));
  assert(!(header.extensionsRequired?.length));
  const primitives = header.meshes.flatMap(mesh => mesh.primitives);
  return {
    bytes: bytes.length,
    meshes: header.meshes.length,
    primitives: primitives.length,
    triangles: primitives.reduce((sum, primitive) => sum + header.accessors[primitive.indices].count / 3, 0),
    materials: header.materials.length,
  };
};
async function inspect(folder) {
  const bytes = Object.fromEntries(await Promise.all(["carbody.glb", "bogie.glb"].map(async name =>
    [name, await readFile(new URL(folder + "/" + name, import.meta.url))])));
  const contract = await readFile(new URL("model_contract.json", viewer));
  globalThis.fetch = async id => {
    assert(["./model_contract.json", "./bogie.glb", "./carbody.glb"].includes(id));
    return new Response(id.endsWith(".json") ? contract : bytes[id.slice(2)]);
  };
  const signal = new AbortController().signal;
  const start = performance.now();
  const [coach, bogie] = await Promise.all([loadCarbody(signal), loadDetailedModel(signal)]);
  const decodeMs = performance.now() - start;
  assert(coach && bogie, folder + " failed the production loaders");
  assert.equal(bogie.parts.size, 54);
  const parts = wheelRailFrameParts(bogie);
  const assembly = resolveVehicleAssembly(bogie.dimensions, parts);
  const attached = new THREE.Group();
  const detail = installCarbody(attached, coach, object => object);
  detail.setLength(11.1, 8.5, 2.1);
  const shell = attached.getObjectByName("coach_shell");
  const equipment = attached.getObjectByName("coach_underfloor_equipment");
  assert(equipment.visible);
  detail.setLength(11.1, 5.5, 2.1);
  assert.equal(equipment.visible, false);
  detail.setTransparency(true);
  let ghost = 0, masked = 0;
  shell.traverse(mesh => {
    if (!mesh.isMesh) return;
    if (mesh.visible) {
      assert(mesh.material.transparent && mesh.material.opacity === .23);
      ghost++;
    } else masked++;
  });
  assert(ghost && masked);
  detail.setTransparency(false);
  shell.traverse(mesh => { if (mesh.isMesh) assert(mesh.visible && !mesh.material.transparent); });
  return {
    coach, bogie, parts, assembly, damperEnvelopes: damperEnvelopes(bytes["bogie.glb"]),
    stats: {carbody: metrics(bytes["carbody.glb"]), bogie: metrics(bytes["bogie.glb"]),
      firstLoadAndParseMs: Math.round(decodeMs * 10) / 10, ghost, masked},
  };
}

const before = await inspect("original");
const after = await inspect("export");
assert.equal(Object.keys(after.damperEnvelopes).length, 8);
for (const [name, expected] of Object.entries(before.damperEnvelopes)) {
  const actual = after.damperEnvelopes[name];
  assert.equal(actual.length, expected.length, name);
  expected.forEach(([material, min, max], index) => {
    assert.equal(actual[index][0], material, name);
    for (const [bound, observed] of [[min, actual[index][1]], [max, actual[index][2]]]) {
      assert(bound.every((value, i) => Math.abs(value - observed[i]) < 1e-5), name + ": " + material);
    }
  });
}
assert.equal(after.coach.halfLength, before.coach.halfLength);
const partRows = [];
for (const [id, entry] of before.bogie.parts) {
  const next = after.bogie.parts.get(id);
  assert(next, id);
  assert.equal(next.spec.group, entry.spec.group, id);
  assert.equal(next.node.parent.name, entry.node.parent.name, id);
  const shift = next.node.getWorldPosition(new THREE.Vector3())
    .distanceTo(entry.node.getWorldPosition(new THREE.Vector3()));
  assert(shift <= 1e-5, id + " pivot: " + shift);
  assert.equal(Boolean(next.damperRod), Boolean(entry.damperRod), id);
  const beforeCarriers = [...new Set(before.parts.filter(part => part.id === id).map(part => part.carrier))].sort();
  const afterCarriers = [...new Set(after.parts.filter(part => part.id === id).map(part => part.carrier))].sort();
  assert.deepEqual(afterCarriers, beforeCarriers, id);
  partRows.push({id, layer: next.node.parent.name, group: next.spec.group, pivot_m: next.spec.origin,
    maxPivotShiftM: shift, carriers: afterCarriers});
}
for (const key of ["wheelDiameterM", "railGaugeM", "frameTopM", "bodyBottomM", "spacingM"]) {
  assert(Math.abs(before.assembly[key] - after.assembly[key]) <= 1e-5, key);
}
const report = {before: before.stats, after: after.stats,
  damperSegmentCount: Object.keys(after.damperEnvelopes).length,
  partCount: partRows.length, maxPivotShiftM: Math.max(...partRows.map(row => row.maxPivotShiftM)),
  assembly: {wheelDiameterM: after.assembly.wheelDiameterM, gaugeM: after.assembly.railGaugeM,
    nominalBogieSpacingM: after.assembly.spacingM, bodyBottomM: after.assembly.bodyBottomM,
    frameTopM: after.assembly.frameTopM}, parts: partRows};
await writeFile(new URL("compatibility.json", import.meta.url), JSON.stringify(report, null, 2) + "\n");
console.log(JSON.stringify({...report, parts: undefined}, null, 2));
