// Offline V8 strong-reference path summary for isolated synthetic browser fixtures.
const {readFileSync}=require("node:fs");
const {snapshot,nodes,edges,strings,locations}=JSON.parse(readFileSync(process.argv[2],"utf8"));
const meta=snapshot.meta, nf=meta.node_fields, ef=meta.edge_fields;
const width=nf.length, stride=ef.length, count=nodes.length/width;
const name=nf.indexOf("name"), detached=nf.indexOf("detachedness");
const edgeCount=nf.indexOf("edge_count"), edgeName=ef.indexOf("name_or_index");
const offsets=new Uint32Array(count+1);
for(let i=0;i<count;i++)offsets[i+1]=offsets[i]+nodes[i*width+edgeCount]*stride;
const types=meta.edge_types[ef.indexOf("type")];
const parents=new Int32Array(count).fill(-1), links=new Uint32Array(count);
const queue=new Uint32Array(count);let head=0,tail=1;
parents[0]=0;
while(head<tail){
  const parent=queue[head++];
  for(let e=offsets[parent];e<offsets[parent+1];e+=stride){
    const type=types[edges[e+ef.indexOf("type")]];
    const edgeKey=edges[e+edgeName];
    if(type==="weak"||(type==="internal" && strings[edgeKey]?.includes(" / part of key ")))continue;
    const child=edges[e+ef.indexOf("to_node")]/width;
    if(parents[child]!==-1)continue;
    parents[child]=parent;links[child]=e;queue[tail++]=child;
  }
}
const paths=new Map();
const functionSources=new Map();
const lf=meta.location_fields;
for(let k=0;k<locations.length;k+=lf.length){
  const si=locations[k+lf.indexOf("script_object_index")];
  if(si!==undefined && si>0 && lf.includes("script_object_index")){
    const file=strings[nodes[si+name]];
    functionSources.set(locations[k],file.split("/").pop()+":"+locations[k+lf.indexOf("line")]+":"+locations[k+lf.indexOf("column")]);
  }
}
const source=at=>{
  if(functionSources.has(at*width))return functionSources.get(at*width);
  // V8 closure -> SharedFunctionInfo -> Script -> script name.
  for(const field of ["shared","script_or_debug_info","name"]){
    let hit;
    for(let e=offsets[at];e<offsets[at+1];e+=stride){
      if(strings[edges[e+edgeName]]===field){hit=edges[e+ef.indexOf("to_node")]/width;break;}
    }
    if(hit===undefined)return "";
    at=hit;
  }
  return strings[nodes[at*width+name]].split("/").pop();
};
for(let i=0;i<count;i++){
  const label=strings[nodes[i*width+name]];
  if(parents[i]===-1||nodes[i*width+detached]%4!==2||!label.startsWith('<div data-testid="stLayoutWrapper"'))continue;
  const path=[];
  for(let at=i;at!==0;at=parents[at]){
    const e=links[at],type=types[edges[e]],key=edges[e+edgeName];
    const node=strings[nodes[at*width+name]];
    const file=meta.node_types[0][nodes[at*width]]==="closure"?source(at):"";
    path.push([type==="element"||type==="hidden"?"#":strings[key],node.split(" ")[0],file].filter(Boolean));
  }
  const signature=JSON.stringify(path.reverse());
  paths.set(signature,(paths.get(signature)||0)+1);
}
console.log(JSON.stringify([...paths].map(([path,nodes])=>({nodes,path:JSON.parse(path)})),null,2));
