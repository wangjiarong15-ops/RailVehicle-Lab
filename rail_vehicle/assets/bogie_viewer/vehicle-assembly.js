import * as THREE from "three";

// Display dimensions in metres. Illustrative values pending vehicle documentation.
export const vehicleAssemblyConfig = Object.freeze({
  defaultBogieSpacingM: 17,
  wheelDiameterM: .84,
  frameTopM: 1.162,
  secondaryStaticHeightM: .324,
  railGaugeM: 1.76, // Distance between the nominal tread lines of this GLB; not a gauge standard.
  railTopM: 0,
  bodyMountPlaneInAssetM: -.96,
  bodyCgAboveMountM: .85,
  frameTopAbovePivotM: .212,
  frameSeatRiserM: .026,
  bodyEndOverhangM: 2.6,
  trackEndAllowanceM: 2.3,
  railProfile: [[.076,.044,.022,"steel"],[.026,.072,.080,"rail"],[.13,.023,.127,"rail"]],
  sleeper: {spacing:.61, width:.23, overhang:.25, height:.11, centerZ:-.201},
  fastener: {length:.14, width:.20, height:.019, centerZ:-.135},
  primary: {wheelSeatM:.10, frameSeatM:-.05, damperLowX:.23, damperHighX:.13, damperHighY:.04, damperHighZ:-.015},
  antiroll: {endpointX:-.235, shaftX:-.46, armX:-.36, halfSpan:.91, frameZ:.11},
  toleranceMm: {vertical:5, lateral:1, spacing:5, tread:5},
});

function expandGeometryBounds(box, geometry, matrix, scratch) {
  if (!geometry.boundingBox) geometry.computeBoundingBox();
  return box.union(scratch.copy(geometry.boundingBox).applyMatrix4(matrix));
}

export function expandDisplayedBounds(box, geometry, matrix, vertex) {
  const points = geometry.getAttribute("position");
  for (let i=0;i<points.count;i++) box.expandByPoint(vertex.fromBufferAttribute(points,i).applyMatrix4(matrix));
  return box;
}

export function visibleBounds(root, box, vertex) {
  box.makeEmpty();
  root.traverseVisible(node => {
    if (node.isMesh) expandDisplayedBounds(box,node.geometry,node.matrixWorld,vertex);
  });
  return box;
}

export function resolveVehicleAssembly(dimensions, parts, spacingM = vehicleAssemblyConfig.defaultBogieSpacingM) {
  const spec = vehicleAssemblyConfig;
  const wheelDiameterM = 2*(dimensions.tread_radius ?? spec.wheelDiameterM/2);
  const railGaugeM = dimensions.wheel_centres ?? spec.railGaugeM;
  const treadRadius = wheelDiameterM/2;
  const axleHeight = dimensions.axle_height ?? treadRadius;
  const rawTreadZ = axleHeight - treadRadius;
  const raw = new THREE.Box3();
  const frame = new THREE.Box3();
  const scratch = new THREE.Box3(), matrix = new THREE.Matrix4();
  for (const part of parts) {
    if (part.carrier === "frame") expandGeometryBounds(frame, part.geometry, part.matrix, scratch);
    else for (const sign of [-1,1]) {
      matrix.makeTranslation(sign*dimensions.wheelbase/2,0,axleHeight).multiply(part.matrix);
      expandGeometryBounds(raw, part.geometry, matrix, scratch);
    }
  }
  raw.union(frame);
  const center = raw.getCenter(new THREE.Vector3());
  const frameTopM = parts.length ? frame.max.z - rawTreadZ + spec.railTopM : spec.frameTopM;
  const framePivotM = frameTopM-spec.frameTopAbovePivotM;
  const bodyBottomM = frameTopM+spec.secondaryStaticHeightM;
  return {
    spacingM, wheelDiameterM, railGaugeM, frameTopM, framePivotM, bodyBottomM,
    secondaryStaticHeightM:spec.secondaryStaticHeightM,
    bodyPivotM:bodyBottomM+spec.bodyCgAboveMountM,
    axlePivotM:spec.railTopM+treadRadius,
    asset:parts.length ? {unit:parts[0].unit, scale:1, center:[center.x,center.y], rawTreadZ,
      min:raw.min.toArray(), max:raw.max.toArray()} : null,
    frameTransform:new THREE.Matrix4().makeTranslation(-center.x,-center.y,spec.railTopM-rawTreadZ-framePivotM),
    wheelTransform:new THREE.Matrix4().makeTranslation(-center.x,-center.y,0),
  };
}

export function assessAssembly(body, bogies, reference, railTopZ) {
  const mm = value => value*1000;
  const {toleranceMm, railTopM} = vehicleAssemblyConfig;
  const local = bogies.map(bogie => ({
    gapM:bogie.bodySeatZ-bogie.frameTopZ,
    verticalMm:mm(bogie.bodySeatZ-bogie.frameTopZ-reference.secondaryStaticHeightM),
    lateralMm:mm(bogie.origin[1]-body.origin[1]),
    meshLateralMm:mm(bogie.center[1]-bogie.origin[1]),
    treadMm:bogie.treadZ.map(z=>z === null ? null : mm(z-railTopM)),
  }));
  const spacingMm = mm(bogies[0].center[0]-bogies[1].center[0]-reference.spacingM);
  const failures = [];
  const railMm = mm(railTopZ-railTopM);
  if (Math.abs(railMm)>toleranceMm.tread) failures.push(["轨顶基准",railMm]);
  for (const [i,item] of local.entries()) {
    const label = i ? "后架" : "前架";
    if (Math.abs(item.verticalMm)>toleranceMm.vertical) failures.push([`${label}垂向`,item.verticalMm]);
    if (Math.abs(item.lateralMm)>toleranceMm.lateral) failures.push([`${label}横向`,item.lateralMm]);
    if (Math.abs(item.meshLateralMm)>toleranceMm.lateral) failures.push([`${label}包围盒相对原点横向`,item.meshLateralMm]);
    for (const [side,{from,to}] of bogies[i].joints.entries()) {
      const residual = [mm(to[0]-from[0]), mm(to[1]-from[1]), mm(to[2]-from[2]-reference.secondaryStaticHeightM)];
      const limits = [toleranceMm.spacing,toleranceMm.lateral,toleranceMm.vertical];
      for (const [axis,value] of residual.entries())
        if (Math.abs(value)>limits[axis]) failures.push([`${label}${side ? "左" : "右"}二系${"XYZ"[axis]}`,value]);
    }
    for (const [j,treadMm] of item.treadMm.entries())
      if (treadMm === null || Math.abs(treadMm)>toleranceMm.tread) failures.push([`${label}轮对 ${j+1} 踏面`,treadMm]);
  }
  if (Math.abs(spacingMm)>toleranceMm.spacing) failures.push(["转向架定距",spacingMm]);
  return {local,spacingMm,failures};
}
