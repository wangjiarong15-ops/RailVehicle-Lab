import * as THREE from "three";
import {OrbitControls} from "./vendor/OrbitControls.js";
import {addBogieMounts, installCarbody} from "./vehicle-details.js";
import {assessAssembly, expandDisplayedBounds, resolveVehicleAssembly, vehicleAssemblyConfig as spec, visibleBounds} from "./vehicle-assembly.js";
import {assemblyGuides} from "./vehicle-assembly-debug.js";

const Y = new THREE.Vector3(0, 1, 0);
const views = {"整体视图":[.43,-1,.42], "侧视图":[0,-1,0], "正视图":[1,0,0],
  "俯视图":[0,-1e-6,1], "底视图":[0,-1e-6,-1]};
const restQ = Array(19).fill(0);

export function vehicleOverview(canvas, invalidate, environment, dimensionsSpec, frameParts, carbodyAsset) {
  const scene = new THREE.Scene();
  scene.environment = environment;
  scene.environmentIntensity = .65;
  const camera = new THREE.OrthographicCamera(-15, 15, 8, -8, .05, 150);
  camera.up.set(0, 0, 1);
  const controls = new OrbitControls(camera, canvas);
  controls.enableDamping = true;
  controls.minZoom = .55;
  controls.maxZoom = 6;
  controls.enabled = false;
  controls.addEventListener("change", invalidate);
  const materials = {};
  for (const [name, color, metalness, roughness] of [
    ["paint",0x476988,.38,.43], ["roof",0x748492,.5,.55], ["glass",0x162737,.22,.31],
    ["frame",0x264c63,.4,.52], ["steel",0x818c95,.66,.36], ["spring",0x56797e,.48,.5],
    ["rubber",0x20292e,.02,.95], ["rail",0x657686,.56,.56], ["tie",0x414f58,.1,.88],
    ["accent",0x74a4b0,.25,.53],
  ]) materials[name] = new THREE.MeshStandardMaterial({color, metalness, roughness});
  scene.add(new THREE.HemisphereLight(0xd1e7ff, 0x65717a, 2.0));
  const key = new THREE.DirectionalLight(0xffebd9, 2.7);
  key.position.set(5, -7, 10);
  const fill = new THREE.DirectionalLight(0xb7d7ff, .70);
  fill.position.set(-8, 6, 4);
  scene.add(key, fill);

  const owned = new Set();
  const own = resource => { owned.add(resource); return resource; };
  const debug = assemblyGuides(scene,own);
  const reference = resolveVehicleAssembly(dimensionsSpec,frameParts);
  const boxGeometry = new THREE.BoxGeometry(1, 1, 1);
  const {flange_radius:flange, axlebox_centres:boxesAcross,
    side_beam_centres:beamSpan, frame_length:frameLength, side_beam_width:beamWidth} = dimensionsSpec;
  const tread = reference.wheelDiameterM/2, wheelCenter = reference.railGaugeM/2;
  const boxCenter = boxesAcross/2, beamCenter = beamSpan/2;
  const wheelGeometry = new THREE.CylinderGeometry(tread, tread, .145, 32);
  const flangeGeometry = new THREE.CylinderGeometry(flange, flange, .024, 32);
  const lineGeometry = new THREE.CylinderGeometry(1, 1, 1, 12);
  class PrimaryHelix extends THREE.Curve {
    getPoint(t, point = new THREE.Vector3()) {
      const angle = t*8*Math.PI;
      return point.set(.87*Math.cos(angle),t-.5,.87*Math.sin(angle));
    }
  }
  const coilGeometry = own(new THREE.TubeGeometry(new PrimaryHelix(),36,.11,5));
  const airGeometry = own(new THREE.LatheGeometry([
    [.77,-.5],[.94,-.47],[1.04,-.30],[1.04,-.15],[.96,0],[1.04,.15],[1.04,.30],[.94,.47],[.77,.5],
  ].map(([r,h])=>new THREE.Vector2(r,h)),18));
  const bodySurface = new THREE.Shape();
  bodySurface.moveTo(-.97,-1.40); bodySurface.lineTo(.97,-1.40);
  bodySurface.lineTo(1,-1.06); bodySurface.lineTo(1,1.06); bodySurface.lineTo(.97,1.40);
  bodySurface.lineTo(-.97,1.40); bodySurface.lineTo(-1,1.06); bodySurface.lineTo(-1,-1.06);
  bodySurface.closePath();
  const shellGeometry = new THREE.ExtrudeGeometry(bodySurface, {
    depth:1.78, bevelEnabled:true, bevelSize:.07, bevelThickness:.07, bevelSegments:2, steps:1,
  });
  const body = new THREE.Group();
  const bodySkin = new THREE.Group();
  bodySkin.position.z = -spec.bodyCgAboveMountM-spec.bodyMountPlaneInAssetM;
  body.add(bodySkin);
  scene.add(body);
  function mesh(root, geometry, material, x=0, y=0, z=0) {
    const object = new THREE.Mesh(geometry, materials[material]);
    object.position.set(x, y, z);
    root.add(object);
    return object;
  }
  function box(root, material, shape, x=0, y=0, z=0) {
    const object = mesh(root, boxGeometry, material, x, y, z);
    object.scale.set(...shape);
    return object;
  }
  const shell = mesh(bodySkin, shellGeometry, "paint", 0, 0, -.76);
  const roof = box(bodySkin, "roof", [1,2.62,.09], 0,0,1.04);
  const skirt = box(bodySkin, "glass", [1,2.52,.16], 0,0,spec.bodyMountPlaneInAssetM+.08);
  const stripes = [], windows = [];
  for (const side of [-1,1]) {
    stripes.push(box(bodySkin, "accent", [1,.02,.07],0,side*1.475,-.12));
    for (let i=0;i<10;i++) windows.push(box(bodySkin,"glass",[1,.021,.40],0,side*1.475,.43));
  }
  for (const side of [-1,1]) box(bodySkin,"glass",[.022,1.48,.42],side*10,0,.43).userData.end = side;
  const shellMaterials = new Map(bodySkin.children.map(piece=>[piece,piece.material]));
  const sculpted = carbodyAsset ? installCarbody(bodySkin,carbodyAsset,own) : null;
  const mounts = addBogieMounts(bodySkin,0,(root,geometry,material,at,size)=>
    box(root,material,size,...at),boxGeometry,spec.bodyMountPlaneInAssetM,beamCenter);
  if (sculpted) for (const piece of shellMaterials.keys()) piece.visible = false;
  const translucent = new Map(Object.values(materials).map(material=>[material,material.clone()]));
  for (const material of translucent.values()) {
    material.transparent = true;
    material.opacity = .18;
    material.depthWrite = false;
  }

  const ties = own(new THREE.InstancedMesh(boxGeometry, materials.tie, 80));
  const fasteners = own(new THREE.InstancedMesh(boxGeometry, materials.rail, 160));
  scene.add(ties);
  const rails = [-1,1].flatMap(side => spec.railProfile.map(([width,height,drop,material]) =>
    box(scene,material,[30,width,height],0,side*wheelCenter,spec.railTopM-drop)));
  scene.add(fasteners);
  const linkGroups = [];
  function connector(geometry, material) {
    let group = linkGroups.find(entry => entry.geometry === geometry && entry.material === material);
    if (!group) {
      group = {geometry,material,links:[]};
      linkGroups.push(group);
    }
    const link = new THREE.Object3D();
    group.links.push(link);
    return link;
  }
  const bogies = [[1,0],[-1,1]].map(([sign,i]) => {
    const frame = new THREE.Group();
    frame.rotation.order = "ZYX";
    scene.add(frame);
    const framePaint = new Map();
    function colourFrame(piece) {
      const base = piece.material;
      if (!framePaint.has(base)) framePaint.set(base,own(base.clone()));
      piece.material = framePaint.get(base);
    }
    if (frameParts.length) {
      for (const part of frameParts.filter(part => part.carrier === "frame")) {
        const piece = new THREE.Mesh(part.geometry,part.material);
        piece.matrix.multiplyMatrices(reference.frameTransform,part.matrix);
        piece.matrixAutoUpdate = false;
        frame.add(piece);
        if (part.id.startsWith("side_beam") || part.id === "cross_members") colourFrame(piece);
      }
    } else {
      for (const side of [-1,1]) colourFrame(box(frame,"frame",[frameLength,beamWidth,.27],0,side*beamCenter,
        spec.frameTopAbovePivotM-spec.frameSeatRiserM-.27/2));
      colourFrame(box(frame,"frame",[.54,beamSpan,.24]));
    }
    const secondary = [-1,1].map(side => ({
      side, bellows:connector(airGeometry,"rubber"), collar:connector(lineGeometry,"steel"),
      top:connector(lineGeometry,"steel"), rollLink:connector(lineGeometry,"accent"),
      frameSeat:box(frame,"steel",[.41,.41,spec.frameSeatRiserM],0,side*beamCenter,
        spec.frameTopAbovePivotM-spec.frameSeatRiserM/2),
    }));
    box(frame,"steel",[.08,1.85,.08],spec.antiroll.shaftX,0,spec.antiroll.frameZ);
    for (const side of [-1,1]) box(frame,"steel",[.25,.065,.065],spec.antiroll.armX,
      side*spec.antiroll.halfSpan,spec.antiroll.frameZ);
    const wheels = [[1,0],[-1,1]].map(([end,j]) => {
      const carrier = new THREE.Group(), axle = new THREE.Group();
      scene.add(carrier);
      carrier.add(axle);
      if (!frameParts.length) box(axle,"steel",[.115,boxesAcross+.1,.115]);
      const springs = [-1,1].map(side => {
        const treadMesh = frameParts.length ? null : mesh(axle,wheelGeometry,"steel",0,side*wheelCenter);
        if (treadMesh) {
          mesh(axle,flangeGeometry,"rail",0,side*(wheelCenter-.084));
          box(axle,"accent",[.12,.023,.05],.26,side*(wheelCenter+.079),0);
          box(carrier,"frame",[.29,.22,.26],0,side*boxCenter,.02);
        }
        return {side,treadMesh,spring:connector(coilGeometry,"spring"),damper:connector(lineGeometry,"frame"),
          rod:connector(lineGeometry,"steel")};
      });
      return {carrier, axle, end, springs, j:2*i+j};
    });
    return {frame, framePaint, wheels, secondary, sign, i};
  });
  const wheelsets = bogies.flatMap(bogie=>bogie.wheels);
  const linkBatches = linkGroups.map(({geometry,material,links})=>{
    const batch = own(new THREE.InstancedMesh(geometry,materials[material],links.length));
    batch.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
    batch.frustumCulled = false;
    scene.add(batch);
    return {batch,links};
  });
  const wheelBatches = frameParts.filter(part=>part.carrier!=="frame").map(part=>{
    const batch=own(new THREE.InstancedMesh(part.geometry,part.material,wheelsets.length));
    batch.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
    batch.frustumCulled=false;
    scene.add(batch);
    return {batch,rest:reference.wheelTransform.clone().multiply(part.matrix),
      treadBand:part.id.startsWith("wheel_") && part.material.name==="polished",
      carriers:wheelsets.map(wheel=>part.carrier==="spin"?wheel.axle:wheel.carrier)};
  });
  const wheelMatrix = new THREE.Matrix4();
  let lastHalf, aspect = 1, preset = "整体视图";
  const from = new THREE.Vector3(), to = new THREE.Vector3(), direction = new THREE.Vector3();
  function link(object, radius, start, end, begin=0, finish=1) {
    const length = direction.subVectors(end, start).length();
    object.position.copy(start).lerp(end, (begin+finish)/2);
    object.quaternion.setFromUnitVectors(Y, direction.multiplyScalar(1/Math.max(1e-6,length)));
    object.scale.set(radius, length*(finish-begin), radius);
    object.updateMatrix();
  }
  function dimensions(half) {
    if (half === lastHalf) return false;
    lastHalf = half;
    reference.spacingM = 2*half;
    const length = half+spec.bodyEndOverhangM;
    reference.carbodyScale = carbodyAsset ? length/carbodyAsset.halfLength : null;
    sculpted?.setLength(length,half,frameLength/2);
    mounts.moveTo(half);
    shell.scale.x = length;
    roof.scale.x = 2*length*.963;
    skirt.scale.x = 2*length*.963;
    for (const stripe of stripes) stripe.scale.x = 2*length*.945;
    windows.forEach((window,i) => {
      window.position.x = (((i%10)+.5)/5-1)*length*.94;
      window.scale.x = length*.153;
    });
    bodySkin.children.filter(item => item.userData.end).forEach(item => {
      item.position.x = length*.965*item.userData.end;
    });
    const trackLength = 2*(length+spec.trackEndAllowanceM);
    for (const rail of rails) rail.scale.x = trackLength;
    const tie = new THREE.Object3D();
    ties.count = Math.min(80,Math.floor(trackLength/spec.sleeper.spacing)+1);
    fasteners.count = 2*ties.count;
    for (let i=0;i<ties.count;i++) {
      const x = (i/(ties.count-1)-.5)*trackLength;
      tie.scale.set(spec.sleeper.width,boxesAcross+spec.sleeper.overhang,spec.sleeper.height);
      tie.position.set(x,0,spec.sleeper.centerZ);
      tie.updateMatrix();
      ties.setMatrixAt(i, tie.matrix);
      for (const [side,sign] of [-1,1].entries()) {
        tie.scale.set(spec.fastener.length,spec.fastener.width,spec.fastener.height);
        tie.position.set(x,sign*wheelCenter,spec.fastener.centerZ);
        tie.updateMatrix();
        fasteners.setMatrixAt(2*i+side,tie.matrix);
      }
    }
    for (const part of [ties,fasteners]) {
      part.instanceMatrix.needsUpdate = true;
      part.computeBoundingSphere();
    }
    reset(preset);
    return true;
  }
  function resize(width,height) {
    if (!height) return;
    aspect = width/height;
    const extent = (lastHalf ?? spec.defaultBogieSpacingM/2)+3.55;
    const depth = 1.65, heightExtent = 2.21;
    const eye = new THREE.Vector3(...views[preset]).normalize();
    const right = new THREE.Vector3().crossVectors(camera.up,eye).normalize();
    const up = new THREE.Vector3().crossVectors(eye,right);
    const projected = v => Math.abs(v.x)*extent+Math.abs(v.y)*depth+Math.abs(v.z)*heightExtent;
    const vertical = 1.072*Math.max(2.38,projected(right)/aspect,projected(up));
    camera.left = -vertical*aspect; camera.right = vertical*aspect;
    camera.top = vertical; camera.bottom = -vertical;
    camera.updateProjectionMatrix();
  }
  function reset(view="整体视图") {
    preset = views[view] ? view : "整体视图";
    controls.enableDamping = false;
    controls.update();
    controls.target.set(0,0,1.80);
    camera.position.fromArray(views[preset]).normalize().multiplyScalar(42).add(controls.target);
    camera.zoom = 1;
    resize(aspect,1);
    controls.update();
    controls.enableDamping = true;
    invalidate();
  }
  const low = new THREE.Color(0x2f74b4), high = new THREE.Color(0xe99446);
  let nominal, current;
  const fromContact = new THREE.Vector3(), toContact = new THREE.Vector3(), renderedEnd = new THREE.Vector3();
  const frameBox = new THREE.Box3(), objectBox = new THREE.Box3(), vertex = new THREE.Vector3();
  const primaryBounds = [[coilGeometry,"spring"],[lineGeometry,"damper"],[lineGeometry,"rod"]];
  const reportBox = (box, root) => ({min:box.min.toArray(),max:box.max.toArray(),
    center:box.getCenter(new THREE.Vector3()).toArray(),origin:root.getWorldPosition(new THREE.Vector3()).toArray()});
  function snapshot() {
    const bodyReport = reportBox(visibleBounds(body,objectBox,vertex),body);
    const partReports = bogies.map(({frame,wheels,secondary,sign})=>{
      visibleBounds(frame,frameBox,vertex);
      const bounds = frameBox.clone();
      const treadZ = wheels.map(({j,carrier,springs})=>{
        const bandBounds = new THREE.Box3();
        for (const {batch,treadBand} of wheelBatches) {
          batch.getMatrixAt(j,wheelMatrix);
          expandDisplayedBounds(bounds,batch.geometry,wheelMatrix,vertex);
          if (treadBand) expandDisplayedBounds(bandBounds,batch.geometry,wheelMatrix,vertex);
        }
        bounds.union(visibleBounds(carrier,objectBox,vertex));
        for (const spring of springs) {
          for (const [geometry,key] of primaryBounds) expandDisplayedBounds(bounds,geometry,spring[key].matrix,vertex);
          if (spring.treadMesh) expandDisplayedBounds(bandBounds,spring.treadMesh.geometry,spring.treadMesh.matrixWorld,vertex);
        }
        return bandBounds.isEmpty() ? null : bandBounds.min.z;
      });
      const joints = secondary.map(({side,frameSeat,collar,top})=>{
        frameSeat.localToWorld(fromContact.set(0,0,.5));
        mounts.seat(sign,side).localToWorld(toContact.set(0,0,-.5));
        const lowerGap = renderedEnd.set(0,-.5,0).applyMatrix4(collar.matrix).distanceTo(fromContact);
        const upperGap = renderedEnd.set(0,.5,0).applyMatrix4(top.matrix).distanceTo(toContact);
        return {gapMm:1000*Math.max(lowerGap,upperGap), lengthM:fromContact.distanceTo(toContact),
          from:fromContact.toArray(),to:toContact.toArray()};
      });
      return {...reportBox(bounds,frame),frameTopZ:frameBox.max.z,bodySeatZ:joints[1].to[2],treadZ,joints,
        jointMm:Math.max(...joints.map(item=>item.gapMm)),
        wheelCenters:wheels.map(({carrier})=>carrier.position.toArray())};
    });
    const railTopZ = rails[0].position.z+rails[0].scale.z/2;
    return {body:bodyReport,bogies:partReports,railTopZ,check:assessAssembly(bodyReport,partReports,reference,railTopZ)};
  }

  function project({q,y,gain,half,span,travel}, wheelAngle, heat) {
      // Solver pose offsets all use the same nominal track reference. The body pivot is
      // the configured CG and each visible connection is recomputed from its two hosts.
      body.position.set(0,q[10]*gain,reference.bodyPivotM+q[0]*gain);
      body.rotation.set(q[11]*gain,-q[1]*gain,q[12]*gain,"ZYX");
      body.updateMatrixWorld();
      for (const {frame,framePaint,wheels,secondary,sign,i} of bogies) {
        for (const [base,paint] of framePaint) {
          paint.color.copy(heat && travel ? low : base.color);
          if (heat && travel) paint.color.lerp(high, Math.min(1,Math.abs(travel[i])/.02));
        }
        const center = sign*half, f=2+2*i, lateral=13+i*3;
        frame.position.set(center,q[lateral]*gain,reference.framePivotM+q[f]*gain);
        frame.rotation.set(q[lateral+1]*gain,-q[f+1]*gain,q[lateral+2]*gain,"ZYX");
        frame.updateMatrixWorld();
        for (const {side,bellows,collar,top,rollLink,frameSeat} of secondary) {
          frameSeat.localToWorld(from.set(0,0,.5));
          mounts.seat(sign,side).localToWorld(to.set(0,0,-.5));
          link(bellows,.195,from,to,.04,.95);
          link(collar,.216,from,to,0,.08);
          link(top,.214,from,to,.94,1);
          frame.localToWorld(from.set(spec.antiroll.endpointX,side*spec.antiroll.halfSpan,spec.antiroll.frameZ));
          body.localToWorld(to.set(center+spec.antiroll.endpointX,side*spec.antiroll.halfSpan,-spec.bodyCgAboveMountM));
          link(rollLink,.028,from,to);
        }
        for (const {carrier,axle,end,springs,j} of wheels) {
          carrier.position.set(center+end*span,y[j]*gain,reference.axlePivotM+q[6+j]*gain);
          axle.rotation.y = wheelAngle;
          carrier.updateMatrixWorld(true);
          for (const {side,spring,damper,rod} of springs) {
            from.set(carrier.position.x,carrier.position.y+side*boxCenter,carrier.position.z+spec.primary.wheelSeatM);
            frame.localToWorld(to.set(end*span,side*boxCenter,spec.primary.frameSeatM));
            link(spring,.088,from,to);
            from.x += end*spec.primary.damperLowX;
            frame.localToWorld(to.set(end*(span+spec.primary.damperHighX),side*(boxCenter+spec.primary.damperHighY),
              spec.primary.damperHighZ));
            link(damper,.042,from,to,0,.65);
            link(rod,.023,from,to,.57,1);
          }
        }
      }
      for (const {batch,rest,carriers} of wheelBatches) {
        for (const [i,carrier] of carriers.entries())
          batch.setMatrixAt(i,wheelMatrix.multiplyMatrices(carrier.matrixWorld,rest));
        batch.instanceMatrix.needsUpdate = true;
      }
      for (const {batch,links} of linkBatches) {
        for (const [i,link] of links.entries()) batch.setMatrixAt(i,link.matrix);
        batch.instanceMatrix.needsUpdate = true;
      }
  }
  return {
    controls, camera, resize, reset,
    setAssemblyDebug(enabled) {
      if (debug.active === enabled) return;
      debug.toggle(enabled);
      current = null;
      invalidate();
    },
    assemblyState() { return {reference,nominal,current}; },
    setShellTransparency(value) {
      if (sculpted) sculpted.setTransparency(value);
      else for (const [piece, original] of shellMaterials) piece.material = value ? translucent.get(original) : original;
      invalidate();
    },
    draw(renderer, pose, wheelAngle, heat=false, cameraSource=null) {
      if (dimensions(pose.half)) {
        project({...pose,q:restQ,y:restQ,gain:1},0,false);
        nominal = snapshot();
      }
      if (cameraSource) {
        camera.position.copy(cameraSource.camera.position);
        camera.zoom = cameraSource.camera.zoom;
        camera.left = cameraSource.camera.left;
        camera.right = cameraSource.camera.right;
        camera.top = cameraSource.camera.top;
        camera.bottom = cameraSource.camera.bottom;
        camera.updateProjectionMatrix();
        controls.target.copy(cameraSource.controls.target);
      }
      project(pose,wheelAngle,heat);
      if (debug.active) {
        current = snapshot();
        debug.update(current);
      }
      controls.update();
      renderer.render(scene,camera);
    },
    dispose() {
      controls.dispose();
      for (const geometry of [boxGeometry,wheelGeometry,flangeGeometry,lineGeometry,shellGeometry]) geometry.dispose();
      for (const material of Object.values(materials)) material.dispose();
      for (const material of translucent.values()) material.dispose();
      for (const resource of owned) resource.dispose();
      scene.clear();
    },
  };
}
