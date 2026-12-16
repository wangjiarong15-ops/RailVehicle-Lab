import * as THREE from "three";
import {OrbitControls} from "./vendor/OrbitControls.js";
import {addBogieMounts, addCarbodyDetails, carbodyShell, installCarbody, vehicleAssembly} from "./vehicle-details.js";
import {displayedPoses, helixVertex, sampleAt, trueScale} from "./wheelrail-motion.js";

const Y=new THREE.Vector3(0,1,0);
const UP=new THREE.Vector3(0,0,1);

export function wheelRailFrameParts(detailed) {
  const ids=["side_beam_l","side_beam_r","cross_members","motor_a","motor_b"];
  const wheelParts=["axle_a", ...["wheel","disc","axlebox","caliper"].flatMap(
    name=>["l","r"].map(side=>name+"_a_"+side))];
  if (!detailed || [...ids,...wheelParts].some(id=>!detailed.parts.has(id))) return [];
  // In the inspection contract A and left occupy negative X and Y.
  // In the solver the lead axle and the left rail occupy positive X and Y.
  // A proper rotation preserves handedness, normals and the original GLB pivots.
  const inspectionToVehicle=new THREE.Matrix4().makeRotationZ(Math.PI);
  // Capture rest matrices before the inspection assembly reparents the meshes.
  const axle=detailed.parts.get("axle_a").spec.origin;
  const toAxle=new THREE.Matrix4().makeTranslation(-axle[0],-axle[1],-axle[2]);
  return [...ids,...wheelParts].flatMap(id=>{
    const {spec,meshes}=detailed.parts.get(id);
    const carrier=ids.includes(id)?"frame":spec.spin?"spin":"bearing";
    return meshes.map(mesh=>({carrier,id,geometry:mesh.geometry,material:mesh.material,unit:detailed.unit,
      matrix:inspectionToVehicle.clone().multiply(carrier==="frame"?mesh.matrixWorld:
        toAxle.clone().multiply(mesh.matrixWorld)),
      modelRadius:detailed.dimensions.tread_radius,modelHalfGauge:detailed.dimensions.wheel_centres/2,
      lateral:-spec.origin[1]}));
  });
}

export function wheelRailScene(canvas, invalidate, environment, route, dims, frameParts, carbodyAsset, sensorLayout=[], actuated=false) {
  const scene=new THREE.Scene();
  scene.environment=environment;
  scene.environmentIntensity=.66;
  scene.add(new THREE.HemisphereLight(0xcee4fc,0x4e5868,2));
  const key=new THREE.DirectionalLight(0xffead1,2.2);
  key.position.set(4,-9,13);
  scene.add(key);
  const camera=new THREE.OrthographicCamera(-18,18,8,-8,.05,240);
  camera.up.copy(UP);
  const controls=new OrbitControls(camera,canvas);
  controls.enableDamping=true;
  controls.minZoom=.5;
  controls.maxZoom=6;
  controls.addEventListener("change",invalidate);
  const assets=new Set();
  const own=resource=>{assets.add(resource);return resource;};
  const materials=Object.fromEntries([
    ["steel",0x8194a6,.68],["frame",0x39586d,.44],["cabin",0x64829b,.46],["glass",0x1d2e41,.18],
    ["bodyEdge",0x8ab0bc,.52],["coil",0x5a8b8e,.5],["bellows",0x273742,.19],["tie",0x465264,.24],
    ["motor",0x597079,.42],
    ["focus",0x1faed6,.45],["trackFault",0xe89a34,.16],
  ].map(([k,color,metalness])=>[k,own(new THREE.MeshStandardMaterial({color,metalness,roughness:.48}))]));
  const cube=own(new THREE.BoxGeometry(1,1,1));
  const tube=own(new THREE.CylinderGeometry(1,1,1,12));
  const tread=own(new THREE.CylinderGeometry(dims.radius,dims.radius,.135,36));
  const flange=own(new THREE.CylinderGeometry(dims.radius+.027,dims.radius+.027,.028,36));
  const ring=own(new THREE.CylinderGeometry(dims.radius*.58,dims.radius*.58,.035,24));
  const rings=48, sides=6;
  function springWire() {
    const geometry=own(new THREE.BufferGeometry());
    const indexes=[];
    for(let i=0;i<rings;i++) for(let j=0;j<sides;j++){
      const a=i*sides+j,b=i*sides+(j+1)%sides;
      indexes.push(a,a+sides,b,b,a+sides,b+sides);
    }
    for(const name of ["position","normal"])
      geometry.setAttribute(name,new THREE.BufferAttribute(new Float32Array((rings+1)*sides*3),3)
        .setUsage(THREE.DynamicDrawUsage));
    geometry.setIndex(indexes);
    return geometry;
  }
  function deformSpring(geometry,length) {
    const {position,normal}=geometry.attributes;
    for(let i=0;i<=rings;i++) for(let j=0;j<sides;j++){
      const v=helixVertex(i/rings,2*Math.PI*j/sides,length,.070,.0081,7);
      position.setXYZ(i*sides+j,...v.point);
      normal.setXYZ(i*sides+j,...v.normal);
    }
    position.needsUpdate=normal.needsUpdate=true;
  }
  const bellows=own(new THREE.LatheGeometry([
    [.72,-.5],[1.,-.43],[1.05,-.25],[.88,-.10],[1.05,.08],[1.,.31],[.80,.5]
  ].map(([radius,height])=>new THREE.Vector2(radius,height)),20));
  const dummy=new THREE.Object3D(), from=new THREE.Vector3(),to=new THREE.Vector3(),direction=new THREE.Vector3();
  function put(parent,geometry,colour,at=[0,0,0],size=[1,1,1]) {
    const mesh=new THREE.Mesh(geometry,materials[colour]);
    mesh.position.fromArray(at); mesh.scale.fromArray(size);
    parent.add(mesh); return mesh;
  }
  const z=route.rails;
  for (const side of [0,1]) {
    const shapes=[[.093,.040,-.020],[.024,.058,-.061],[.158,.014,-.090]];
    const rails=shapes.map(()=>own(new THREE.InstancedMesh(cube,materials.steel,z.length-1)));
    let prev=new THREE.Vector3(),next=new THREE.Vector3();
    z.slice(1).forEach(([l,r],i)=>{
      prev.fromArray(z[i][side]);next.fromArray(side? r:l);
      direction.subVectors(next,prev);
      dummy.quaternion.setFromUnitVectors(Y,direction.clone().normalize());
      shapes.forEach(([width,height,offset],j)=>{
        dummy.position.copy(prev).lerp(next,.5).addScaledVector(UP,offset);
        dummy.scale.set(width,direction.length()+.003,height);
        dummy.updateMatrix();rails[j].setMatrixAt(i,dummy.matrix);
      });
    });
    scene.add(...rails);
  }
  const ties=new THREE.InstancedMesh(cube,materials.tie,Math.ceil(z.length/4));
  for(let i=0;i<ties.count;i++){
    const [l,r]=z[4*i];
    from.fromArray(l);to.fromArray(r);
    dummy.position.copy(from).lerp(to,.5).addScaledVector(UP,-.16);
    dummy.quaternion.setFromUnitVectors(Y,direction.subVectors(to,from).normalize());
    dummy.scale.set(.24,2*dims.half_gauge+.53,.13);dummy.updateMatrix();ties.setMatrixAt(i,dummy.matrix);
  }
  scene.add(ties);own(ties);
  for (const [x,y] of route.fault_markers??[]) {
    put(scene,tube,"trackFault",[x,y,.02],[.10,.40,.10]).rotation.x=Math.PI/2;
    put(scene,cube,"trackFault",[x,y,.24],[.16,.16,.10]);
  }
  const roots=Array.from({length:7},()=>new THREE.Group());
  scene.add(...roots);
  if (sensorLayout.length) {
    materials.sensor=own(new THREE.MeshBasicMaterial({color:0xd784fb,depthTest:false,depthWrite:false}));
    const marker=own(new THREE.OctahedronGeometry(.105));
    for (const [root,x,y,z] of sensorLayout) {
      if (roots[root]) put(roots[root],marker,"sensor",[x,y,z]).renderOrder=10;
    }
  }
  const span=dims.bogie_half_spacing+2.5;
  if (carbodyAsset) {
    installCarbody(roots[0],carbodyAsset,own).setLength(span,dims.bogie_half_spacing,1.86);
    addBogieMounts(roots[0],dims.bogie_half_spacing,put,cube);
  } else {
    put(roots[0],own(carbodyShell(span)),"cabin");
    put(roots[0],cube,"glass",[0,0,-.78],[2*span,2.72,.12]);
    addCarbodyDetails(roots[0],span,dims.bogie_half_spacing,put,cube,materials,own);
  }
  for(const root of roots.slice(1,3)) {
    if (frameParts.length) {
      for (const part of frameParts.filter(part=>part.carrier==="frame")) {
        // Geometries are shared with the validated inspection model and owned by that model.
        const mesh=new THREE.Mesh(part.geometry,part.material);
        root.add(mesh);
        mesh.matrix.copy(part.matrix);
        mesh.matrix.elements[14]-=.95;
        mesh.matrixAutoUpdate=false;
      }
    } else {
      for (const sign of [-1,1]) put(root,cube,"frame",[0,sign*1.16,.04],[3.55,.25,.30]);
      put(root,cube,"frame",[0,0,.10],[.63,2.15,.28]);
    }
  }
  const spins=roots.slice(3).map(root=>{
    const node=new THREE.Group();root.add(node);
    if(frameParts.length) return node;
    put(node,tube,"steel",[0,0,0],[.067,2*dims.half_gauge+.56,.067]);
    for(const sign of [-1,1]){
      put(node,tread,"steel",[0,sign*dims.half_gauge,0]);
      put(node,flange,"frame",[0,sign*(dims.half_gauge-.076),0]);
      put(node,ring,"steel",[0,sign*(dims.half_gauge-.26),0]);
      put(node,tube,"steel",[0,sign*(dims.half_gauge+.085),0],[.128,.085,.128]);
      put(node,cube,"bodyEdge",[.24,sign*(dims.half_gauge+.072),0],[.105,.025,.053]);
      put(root,tube,"frame",[0,sign*1.20,.02],[.158,.23,.158]);
      put(root,cube,"motor",[0,sign*(dims.half_gauge-.26),dims.radius*.53],[.14,.090,.135]);
    }
    return node;
  });
  // Four copies share the validated tread, disc and axlebox buffers. Only
  // wheel-fixed parts rotate. The solver owns all four carrier poses.
  const axleInstances=frameParts.filter(part=>part.carrier!=="frame").map(part=>{
    const mesh=own(new THREE.InstancedMesh(part.geometry,part.material,4));
    mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
    mesh.frustumCulled=false;
    scene.add(mesh);
    const radiusScale=dims.radius/part.modelRadius;
    // Bearing centres remain fixed to the frame. Adjust the wheel seat positions
    // to the solver gauge while keeping the axle long enough to meet both boxes.
    const rest=new THREE.Matrix4().makeScale(radiusScale,1,radiusScale).multiply(part.matrix);
    if(part.id.startsWith("wheel_")) rest.elements[13]+=Math.sign(part.lateral)*(dims.half_gauge-part.modelHalfGauge);
    return {mesh,rest,carriers:part.carrier==="spin"?spins:roots.slice(3)};
  });
  const instancePose=new THREE.Matrix4();
  const links=[];
  for(const [high,low,station,secondary] of [[0,1,dims.bogie_half_spacing,true],[0,2,-dims.bogie_half_spacing,true],
      [1,3,dims.half_wheelbase,false],[1,4,-dims.half_wheelbase,false],[2,5,dims.half_wheelbase,false],[2,6,-dims.half_wheelbase,false]]){
    for(const sign of [1,-1]){
      const spec=vehicleAssembly.secondaryDamper;
      const upper=new THREE.Vector3(station+(secondary?spec.upperX:.17),sign*1.16,secondary?-.88:-.08);
      const lower=new THREE.Vector3(secondary?spec.lowerX:.20,sign*(secondary?1.16:1.20),secondary?.17:.14);
      links.push({high,low,station,sign,secondary,upper,lower,
        spring:put(scene,secondary?bellows:springWire(),secondary?"bellows":"coil"),damper:put(scene,tube,"frame"),
        rod:put(scene,tube,"steel")});
    }
  }
  links.forEach(({spring,damper,rod},i)=>{
    spring.name="suspension-"+i;
    damper.name="damper-"+i;
    rod.name="rod-"+i;
  });
  const actuatorArrows=actuated ? links.map(()=>{
    const arrow=new THREE.ArrowHelper(UP,new THREE.Vector3(),.4,0xd093ff);
    scene.add(arrow);
    return own(arrow);
  }) : [];
  // The yaw link is outboard of the air spring. Its lower lug follows the
  // frame and its upper end follows the body, even in a curve.
  const connections = [1,2].flatMap((bogie,i)=>vehicleAssembly.links.flatMap(spec=>{
    const sides = spec.id==="yaw_damper"||spec.id==="antiroll_link"?[-1,1]:[1];
    const station=(1-2*i)*dims.bogie_half_spacing;
    return sides.map(sign=>{
      if(spec.id==="yaw_damper"){
        const [lx,ly,lz]=spec.lower, [ux,uy,uz]=spec.upper;
        put(roots[bogie],cube,"frame",[lx,sign*(ly-.15),lz-.045],[.15,.38,.13]);
        put(roots[0],cube,"frame",[station+ux,sign*(uy-.08),uz],[.17,.24,.13]);
      }
      return {spec,bogie,station,sign,link:put(scene,tube,"steel")};
    });
  }));
  const contactRing=own(new THREE.RingGeometry(.03,.047,16));
  const marks=Array.from({length:8},()=>{
    const normal=new THREE.ArrowHelper(UP,from,1,0x6be2a6,.15,.07);
    const tangent=new THREE.ArrowHelper(UP,from,1,0xffba70,.10,.055);
    const spot=put(scene,contactRing,"focus");
    scene.add(normal,tangent);
    return {normal,tangent,spot};
  });
  const outlineMat=own(new THREE.LineBasicMaterial({color:0x96bcd2,transparent:true,opacity:.6}));
  const references=new THREE.Group();
  const outline=own(new THREE.EdgesGeometry(cube));
  const guides=[[2*span,2.9,2.18],[3.55,2.4,.67],[3.55,2.4,.67]].map(size=>{
    const guide=new THREE.LineSegments(outline,outlineMat);
    guide.scale.fromArray(size);
    references.add(guide);
    return guide;
  });
  const axes=own(new THREE.AxesHelper(.65));
  references.add(axes);
  const path=own(new THREE.BufferGeometry());
  const trajectory=new THREE.Line(path,outlineMat);
  references.add(trajectory);
  scene.add(references);
  let pathData=null;
  const responseTag=put(roots[0],cube,"focus",[0,0,1.27],[.8,.28,.035]);
  responseTag.material=own(materials.focus.clone());
  const cold=new THREE.Color(0x55b8e7), hot=new THREE.Color(0xf18e54);
  function link(obj,lengthScale) {
    const length=direction.subVectors(to,from).length();
    obj.position.copy(from).lerp(to,.5);
    obj.quaternion.setFromUnitVectors(Y,direction.multiplyScalar(1/Math.max(.001,length)));
    obj.scale.set(lengthScale,length,lengthScale);
    return length;
  }
  const presets={
    vehicle:{root:0,height:4.5,vertical:0}, front_frame:{root:1,height:1.85,vertical:.12},
    rear_frame:{root:2,height:1.85,vertical:.12},
    front_wheel:{root:3,height:.87,anchor:[0,dims.half_gauge,-dims.radius*.53]},
    front_primary:{root:1,height:.75,anchor:[dims.half_wheelbase,1.18,-.22]},
    front_secondary:{root:1,height:.85,anchor:[0,1.16,.33]},
  };
  let aspect=1, focus="vehicle", centre=new THREE.Vector3(), chosenView="整体视图";
  const offsets={"整体视图":[13,-26,12],"侧视图":[0,-26,1.2],"正视图":[24,-.08,2.1],
    "俯视图":[0,-.03,30],"底视图":[0,-.02,-26]};
  const pos=new THREE.Vector3();
  function resize(w,h){
    if(!h)return;
    aspect=w/h;
    const preset=presets[focus];
    const height=focus==="vehicle"?Math.max(4.5,span*1.18/aspect):
      Math.max(preset.height,(preset.anchor?1.25:2.45)/aspect);
    camera.left=-height*aspect; camera.right=height*aspect;camera.top=height;camera.bottom=-height;
    camera.updateProjectionMatrix();
  }
  function reset(view=chosenView){
    chosenView=view;
    controls.enableDamping=false;
    controls.update();
    controls.target.copy(centre);
    pos.fromArray(offsets[view]??offsets["整体视图"]).multiplyScalar(focus==="vehicle"?1:.35);
    // The instrumented mounts and the first contact are on +Y (vehicle left).
    if(presets[focus].anchor && (view==="整体视图" || view==="侧视图")) pos.y=Math.abs(pos.y);
    camera.position.copy(centre).add(pos);
    camera.zoom=1;resize(aspect,1);
    controls.update();
    controls.enableDamping=true;
    invalidate();
  }
  reset();
  const old=new THREE.Vector3(),newCentre=new THREE.Vector3(),tan=new THREE.Vector3(),long=new THREE.Vector3();
  const pistonEnd=new THREE.Vector3(),pistonBegin=new THREE.Vector3();
  // Nominal body/rod dimensions match the inspection assembly proportions.
  const damperBodyRatio=.62, pistonRodRatio=.67;
  let pendingFocus=false;
  let shellHidden=false;
  function project(data,index,angle,forces,source=null,{gains=trueScale,engineering=false}={}){
    const p=displayedPoses(data,index,gains);
    const rest=engineering&&data.reference_pose?sampleAt(data.reference_pose,index):null;
    references.visible=Boolean(rest);
    if(rest){
      guides.forEach((guide,i)=>{
        const [x,y,z,roll,pitch,yaw]=rest[i];
        guide.position.set(x,y,z);
        guide.rotation.set(roll,-pitch,yaw,"ZYX");
      });
      axes.position.copy(guides[1].position);
      axes.rotation.copy(guides[1].rotation);
      if(pathData!==data){
        pathData=data;
        path.setFromPoints(data.pose.map(row=>new THREE.Vector3(...row[3].slice(0,3))));
        path.computeBoundingSphere();
      }
    }
    responseTag.visible=engineering&&!shellHidden&&Boolean(data.body_y_accel_m_s2);
    if(responseTag.visible) responseTag.material.color.copy(cold).lerp(hot,
      Math.min(1,Math.abs(sampleAt(data.body_y_accel_m_s2,index))));
    for(const [i,root] of roots.entries()){
      const [x,y,z,roll,pitch,yaw]=p[i];
      root.position.set(x,y,z);
      root.rotation.set(roll,-pitch,yaw,"ZYX");
      root.updateMatrixWorld();
    }
    for(const spin of spins)spin.rotation.y=angle;
    for(const spin of spins)spin.updateWorldMatrix(false,false);
    for(const {mesh,rest,carriers} of axleInstances){
      for(const [i,carrier] of carriers.entries())mesh.setMatrixAt(i,instancePose.multiplyMatrices(carrier.matrixWorld,rest));
      mesh.instanceMatrix.needsUpdate=true;
    }
    const actuatorForce=data.actuator_force_n ? sampleAt(data.actuator_force_n,index) : [];
    const mountHeading=actuatorArrows.length ? sampleAt(data.reference_heading,index) : null;
    const mountBank=actuatorArrows.length ? sampleAt(data.reference_bank,index) : null;
    for(const [i,item] of links.entries()){
      const {high,low,station,sign,secondary,spring,damper,rod}=item;
      roots[high].localToWorld(to.set(station,sign*1.16,secondary?-.90:-.10));
      roots[low].localToWorld(from.set(0,sign*(secondary ? 1.16 : 1.20),secondary ? .17 : .14));
      const length=link(spring,secondary ? .19 : .081);
      const arrow=actuatorArrows[i];
      if(arrow){
        const force=actuatorForce[i] ?? 0;
        arrow.visible=forces&&Math.abs(force)>1;
        if(arrow.visible){
          arrow.position.copy(to);
          const heading=mountHeading[high],bank=mountBank[high];
          direction.set(Math.sin(heading)*Math.sin(bank),-Math.cos(heading)*Math.sin(bank),Math.cos(bank));
          arrow.setDirection(direction.multiplyScalar(Math.sign(force)));
          const magnitude=Math.abs(force)/5000;
          arrow.setLength(magnitude,Math.min(.06,magnitude*.3),Math.min(.035,magnitude*.2));
        }
      }
      if(!secondary){
        spring.frustumCulled=false;
        spring.scale.setScalar(1);
        if(item.span===undefined||Math.abs(item.span-length)>1e-5){
          deformSpring(spring.geometry,length);
          item.span=length;
        }
      }
      roots[high].localToWorld(to.copy(item.upper));
      roots[low].localToWorld(from.copy(item.lower));
      pistonEnd.copy(to);pistonBegin.copy(from);
      const lengthNow=pistonEnd.distanceTo(pistonBegin);
      if(item.damperSpan===undefined){
        const neutral=data.reference_pose?.[0]??data.pose[0];
        function mount(root,point) {
          const [x,y,z,roll,pitch,yaw]=neutral[root];
          return point.applyEuler(new THREE.Euler(roll,-pitch,yaw,"ZYX")).add(new THREE.Vector3(x,y,z));
        }
        item.damperSpan=mount(high,to.copy(item.upper))
          .distanceTo(mount(low,from.copy(item.lower)));
      }
      direction.subVectors(pistonEnd,pistonBegin).divideScalar(Math.max(lengthNow,.001));
      from.copy(pistonBegin);
      to.copy(from).addScaledVector(direction,damperBodyRatio*item.damperSpan);
      link(damper,secondary ? vehicleAssembly.secondaryDamper.barrelRadius : .037);
      direction.subVectors(pistonEnd,pistonBegin).divideScalar(Math.max(lengthNow,.001));
      from.copy(pistonEnd).addScaledVector(direction,-pistonRodRatio*item.damperSpan);
      to.copy(pistonEnd);
      link(rod,secondary ? vehicleAssembly.secondaryDamper.rodRadius : .019);
    }
    for(const {spec,bogie,station,sign,link:part} of connections){
      part.visible=!shellHidden;
      if(!part.visible) continue;
      const [ux,uy,uz]=spec.upper,[lx,ly,lz]=spec.lower;
      roots[0].localToWorld(to.set(station+ux,sign*uy,uz));
      roots[bogie].localToWorld(from.set(lx,sign*ly,lz));
      link(part,spec.radius);
    }
    const normals=sampleAt(data.tread_normal_n,index), fx=sampleAt(data.tread_longitudinal_n,index);
    const fy=sampleAt(data.tread_lateral_n,index),contact=sampleAt(data.contact,index);
    const heading=sampleAt(data.contact_heading,index),bank=sampleAt(data.contact_bank,index);
    for(let i=0;i<marks.length;i++){
      const {normal,tangent,spot}=marks[i], wheel=i>>1,side=i&1,h=heading[wheel],theta=bank[wheel];
      const q=normals[wheel][side];
      spot.visible=engineering&&q>0;
      if(i===0) leftContact.fromArray(contact[wheel][side]);
      if(spot.visible){
        spot.position.fromArray(contact[wheel][side]).addScaledVector(UP,.005);
        spot.rotation.set(theta,0,h,"ZYX");
      }
      normal.visible=tangent.visible=forces&&q>0;
      if(!normal.visible)continue;
      normal.position.fromArray(contact[wheel][side]);tangent.position.copy(normal.position);
      tan.set(-Math.sin(h)*Math.cos(theta),Math.cos(h)*Math.cos(theta),Math.sin(theta));
      long.set(Math.cos(h),Math.sin(h),0);
      direction.crossVectors(long,tan).normalize();
      normal.setDirection(direction);normal.setLength(q/50000,.13,.065);
      direction.copy(long).multiplyScalar(fx[wheel][side]).addScaledVector(tan,fy[wheel][side]);
      const strength=direction.length();
      tangent.visible=strength>50;
      if(tangent.visible){tangent.setDirection(direction.normalize());tangent.setLength(strength/15000,.07,.04);}
    }
    if(source){
      camera.position.copy(source.camera.position);
      camera.zoom=source.camera.zoom;
      controls.target.copy(source.controls.target);camera.updateProjectionMatrix();
    } else {
      const preset=presets[focus];
      old.copy(centre);newCentre.copy(roots[preset.root].position);
      if(preset.anchor)roots[preset.root].localToWorld(newCentre.fromArray(preset.anchor));
      else if(focus==="vehicle") newCentre.z=1.45;
      else newCentre.z+=preset.vertical;
      centre.copy(newCentre);
      if(pendingFocus){pendingFocus=false;reset();}
      else{
        pos.subVectors(centre,old);
        camera.position.add(pos);controls.target.add(pos);
      }
    }
    controls.update();
    return p;
  }
  // Pick points in the rendered configuration, after the common pose transform.
  const leftContact=new THREE.Vector3(), screen=new THREE.Vector3();
  const anchors={body:roots[0].position, frame:roots[1].position, wheel:leftContact,
                 primary:links[4].spring.position, secondary:links[0].spring.position};
  return {controls,camera,resize,reset,
    projectProbe(id){
      return screen.copy(anchors[id]).project(camera);
    },
    setShell(hidden){shellHidden=hidden;roots[0].visible=!hidden;},
    focus(value){
      focus=presets[value]?value:"vehicle";
      for(const item of links){
        const selected=focus==="front_primary"&&item.high===1 ||
          focus==="front_secondary"&&item.secondary&&item.low===1;
        item.spring.material=selected?materials.focus:materials[item.secondary?"bellows":"coil"];
        item.damper.material=selected?materials.focus:materials.steel;
      }
      pendingFocus=true;resize(aspect,1);invalidate();
    },
    draw(renderer,data,index,angle,forces,source,options){
      const pose=project(data,index,angle,forces,source,options);
      renderer.render(scene,camera);
      return pose;
    },
    dispose(){
      controls.dispose();
      for(const {normal,tangent} of marks){normal.dispose();tangent.dispose();}
      for(const asset of assets)asset.dispose();
      scene.clear();
    }};
}
