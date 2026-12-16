import {sampleAt} from "./wheelrail-motion.js";

// Anchors are on the left viewport. Generalized coordinates are not offset accelerometer readings.
const points = {
  body:["车体", "body_z_accel_m_s2", "accel_m_s2", "body_y_m", "body_z_m", "body_roll_rate_rad_s", "roll_rad"],
  frame:["前构架", "frame_z_accel_m_s2", "frame_y_accel_m_s2", "front_frame_yaw_rad"],
  primary:["左一系", "front_primary_m"],
  secondary:["左二系", "support_side_l_m"],
  wheel:["左轮轨", "front_left_normal_kn", "front_left_lateral_kn"]
};

export function solverProbes(get, select, refresh, jump, format) {
  const layer=get("probe-overlay"), toggle=get("probe-toggle"), strip=get("probe-strip");
  const delta=get("probe-delta"), reading=get("probe-readout"), freq=get("probe-frequency");
  let key, dataset, peak, label;
  const buttons=Object.entries(points).map(([id,[name,...channels]])=>{
    const button=document.createElement("button");
    button.type="button";
    button.id="probe-"+id;
    button.textContent=name;
    button.title=channels.map(k=>select.querySelector('[value="'+k+'"]').textContent).join(" / ");
    button.onclick=()=>{
      const next=(channels.indexOf(select.value)+1)%channels.length;
      select.value=channels[next];
      select.dispatchEvent(new Event("change"));
    };
    layer.append(button);
    return {id,button,channels};
  });
  function visible(on) {
    toggle.setAttribute("aria-pressed",String(on));
    layer.hidden=strip.hidden=!on;
    key=null;
  }
  toggle.onclick=()=>{visible(layer.hidden);refresh();};
  delta.onclick=()=>{if(Number.isInteger(peak))jump(peak);};
  function history(data, channel) {
    key=channel;
    dataset=data;
    for(const {button,channels} of buttons) button.setAttribute("aria-pressed",String(channels.includes(key)));
    const spectrum=data.advanced.spectra[key === "travel_m" ? "support_side_l_m" : key];
    const hz=spectrum?.peak_hz;
    freq.textContent=hz ? "基线主频 "+hz.toFixed(2)+" Hz" : "无可辨主频";
    const shape=spectrum?.shape ?? [];
    get("probe-spectrum").firstElementChild.setAttribute("d",shape.map((v,i)=>
      (i?"L":"M")+(120*i/(shape.length-1)).toFixed(2)+" "+(27-26*v).toFixed(2)).join(""));
    const a=data.channels[key], b=data.alternative?.channels[key];
    peak=null;
    if (b && !data.alternative.advanced.estimated) {
      let best=0;
      for(let i=0;i<a.length;i++){
        const gap=Math.abs(b[i]-a[i]);
        if(gap>best){best=gap;peak=i;}
      }
    }
    delta.hidden=peak===null;
    get("probe-difference").hidden=!b || Boolean(data.alternative?.advanced?.estimated);
    label=select.selectedOptions[0].textContent;
  }
  return {
    reset(data) {
      visible(false);
      dataset=null;
      toggle.hidden=!data?.advanced?.spectra;
    },
    project(scene, width) {
      if(layer.hidden)return;
      const w=layer.clientWidth*width,h=layer.clientHeight,used=[];
      for(const {id,button} of buttons) {
        const point=scene.projectProbe(id);
        const x=(1+point.x)*w/2, y=(1-point.y)*h/2;
        button.hidden=x<0 || x>w || y<0 || y>h || Math.abs(point.z)>1;
        if(button.hidden)continue;
        const left=Math.min(w-30, Math.max(30,x));
        let top=Math.min(h-16,Math.max(16,y));
        const dir=top>h/2?-1:1;
        while(used.some(([a,b])=>Math.abs(left-a)<63&&Math.abs(top-b)<27))top+=dir*28;
        used.push([left,top]);
        button.style.left=left+"px";
        button.style.top=top+"px";
        const leader=Math.hypot(x-left,y-top);
        button.style.setProperty("--line",leader+"px");
        button.style.setProperty("--angle",Math.atan2(y-top,x-left)+"rad");
      }
    },
    update(data, channel, t, scale, symbol) {
      if(layer.hidden)return;
      if(key!==channel || data!==dataset)history(data,channel);
      const factor=scale, unit=symbol;
      const a=sampleAt(data.channels[key],t)*factor;
      const est=data.alternative?.advanced?.estimated;
      const b=est ? est[key] : data.alternative?.channels[key];
      let text="仿真 · "+data.sample_hz+" Hz　"+label+" "+format(a)+" "+unit;
      if(b && Number.isFinite(b[Math.floor(t)]) && Number.isFinite(b[Math.ceil(t)])) {
        const v=sampleAt(b,t)*factor;
        text+=(est?"　估计 ":"　方案 ")+format(v)+"　Δ "+format(v-a)+" "+unit;
      } else if(est)text+="　无估计";
      reading.textContent=text;
    }
  };
}
