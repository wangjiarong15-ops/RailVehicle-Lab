import * as THREE from "three";

// Illustrative local metres, X forward, Y left, Z up. Solver pose remains the only motion input.
export const vehicleAssembly = Object.freeze({
  shell: {width:2.92,roof:1.16,floor:-.84},
  secondarySeat: {lateral:1.16,vertical:-.90},
  // Schematic metres. Keep the vertical damper outside the bellows envelope
  // and inside the transverse underframe support (half-length .34 m).
  secondaryDamper: {upperX:.285, lowerX:.30, barrelRadius:.041, rodRadius:.022},
  links: [
    {id:"traction_link",kind:"traction",upper:[.58,0,-.90],lower:[-.42,0,.17],radius:.044},
    {id:"lateral_damper",kind:"damper",upper:[.35,.56,-.90],lower:[.35,-.54,.21],radius:.048},
    {id:"yaw_damper",kind:"damper",upper:[.82,1.46,-.78],lower:[-.80,1.46,.21],radius:.051},
    {id:"antiroll_link",kind:"bar",upper:[-.58,1.04,-.86],lower:[-.53,1.00,.22],radius:.027},
  ],
});

export function installCarbody(parent, asset, own) {
  const envelope = new THREE.Group();
  const model = asset.root.clone(true);
  envelope.add(model);
  parent.add(envelope);
  const shell = model.getObjectByName("coach_shell");
  const equipment = model.getObjectByName("coach_underfloor_equipment");
  const transparent = new Map();
  return {
    setLength(halfLength, bogieSpacing, bogieHalfLength) {
      envelope.scale.x = halfLength / asset.halfLength;
      // Leave the bogie sweep free of the removable central cabinets on short display configurations.
      equipment.visible = bogieSpacing - bogieHalfLength >= asset.equipmentHalfLength * envelope.scale.x + .20;
    },
    setTransparency(enabled) {
      shell.traverse(piece => {
        if (!piece.isMesh) return;
        const original = piece.userData.opaqueMaterial ?? piece.material;
        piece.userData.opaqueMaterial = original;
        // Skin panes use a single thin lit shell in inspection mode, with glazing and trim hidden.
        const skin = /^(body_paint|beltrail|roof_metal)$/.test(original.name);
        piece.visible = !enabled || skin;
        if (enabled && skin && !transparent.has(original)) {
          const ghost = own(original.clone());
          ghost.transparent = true;
          ghost.opacity = .23;
          ghost.depthWrite = false;
          transparent.set(original, ghost);
        }
        piece.material = enabled && skin ? transparent.get(original) : original;
      });
    },
  };
}

// These seats follow the sprung body while their longitudinal positions follow the solver's bogie spacing.
export function addBogieMounts(root, spacing, put, cube, seatBottom=vehicleAssembly.secondarySeat.vertical,
                               seatHalfSpan=vehicleAssembly.secondarySeat.lateral) {
  const crossmembers = [-1,1].map(sign => {
    const mount = new THREE.Group();
    mount.position.x = sign*spacing;
    root.add(mount);
    put(mount,cube,"frame",[0,0,-.80],[.68,2.70,.18]);
    put(mount,cube,"steel",[0,0,-.92],[.25,.32,.13]);
    const seats = [-1,1].map(side=>
      put(mount,cube,"steel",[0,side*seatHalfSpan,(-.84+seatBottom)/2],
        [.46,.47,-.84-seatBottom]));
    return {mount,sign,seats};
  });
  return {
    moveTo(nextSpacing) {
      for (const {mount,sign} of crossmembers) mount.position.x = sign*nextSpacing;
    },
    seat(bogieSign,side) { return crossmembers[bogieSign===1 ? 1 : 0].seats[side===1 ? 1 : 0]; },
  };
}

// Closed coach envelope lofted through transverse sections, in local SI metres.
// Straight waist over the glazing, tumblehome above it and a shallow roof crown.
export function carbodyShell(span) {
  const {width,roof,floor}=vehicleAssembly.shell;
  const half=width/2;
  const stations=[[-span,.79,.86],[-span+.38,.94,.96],[-span+.90,1,1],
    [span-.90,1,1],[span-.38,.94,.96],[span,.79,.86]];
  const section=[[-half+.18,floor+.11],[half-.18,floor+.11],[half-.03,-.51],
    [half,-.30],[half,.75],[half-.07,.91],[half-.22,1.05],[half-.49,1.13],
    [0,roof],[-half+.49,1.13],[-half+.22,1.05],[-half+.07,.91],[-half,.75],
    [-half,-.30],[-half+.03,-.51]];
  const points=[],indices=[],n=section.length;
  for(const [i,[x,lateral,vertical]] of stations.entries()){
    for(const [y,z] of section)points.push(x,y*lateral,z>0?z*vertical:z);
    if(i)for(let j=0;j<n;j++){
      const a=(i-1)*n+j,b=(i-1)*n+(j+1)%n;
      indices.push(a,b,b+n,a,b+n,a+n);
    }
  }
  const last=(stations.length-1)*n;
  for(let j=1;j<n-1;j++)indices.push(0,j+1,j,last,last+j,last+j+1);
  const mesh=new THREE.BufferGeometry();
  mesh.setAttribute("position",new THREE.Float32BufferAttribute(points,3));
  mesh.setIndex(indices);
  mesh.computeVertexNormals();
  return mesh;
}

export function skinInstances(root,geometry,material,locations,own) {
  const model=own(new THREE.InstancedMesh(geometry,material,locations.length));
  const transform=new THREE.Object3D();
  locations.forEach(({at,scale},i)=>{
    transform.position.fromArray(at);
    transform.scale.fromArray(scale);
    transform.updateMatrix();
    model.setMatrixAt(i,transform.matrix);
  });
  model.computeBoundingSphere();
  root.add(model);
  return model;
}

export function addCarbodyDetails(root,span,spacing,put,cube,materials,own) {
  const glazing=[];
  const half=vehicleAssembly.shell.width/2, floor=vehicleAssembly.shell.floor;
  for(const side of [-1,1]){
    for(let i=0;i<9;i++)glazing.push({at:[(i-4)*span/5,side*(half-.003),.51],scale:[span*.145,.026,.43]});
    glazing.push({at:[side*(span+.003),0,.47],scale:[.012,1.79,.42]});
    put(root,cube,"bodyEdge",[0,side*1.46,-.23],[2*span-1.41,.021,.067]);
    put(root,cube,"frame",[0,side*1.29,floor+.01],[2*span-1.13,.12,.20]);
  }
  skinInstances(root,cube,materials.glass,glazing,own);
  addBogieMounts(root,spacing,put,cube);
  for(const sign of [-1,1]){
    put(root,cube,"frame",[sign*(span-.18),0,-.75],[.42,1.89,.16]);
    put(root,cube,"steel",[sign*(span+.10),0,-.80],[.41,.19,.16]);
  }
}
