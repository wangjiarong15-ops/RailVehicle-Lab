import {solverProbes} from "./solver-probes.js";
import {sampleAt, trueScale} from "./wheelrail-motion.js";

function formatTwinReading(value) {
  if (!Number.isFinite(value)) return "—";
  const magnitude = Math.abs(value);
  if (magnitude < 1e-9) return "0";
  if (magnitude < 1e-3 || magnitude > 1e6) {
    const [mantissa, exponent] = value.toExponential(3).split("e");
    const n = Number(exponent);
    return mantissa + "e" + (n < 0 ? "-" : "+") + String(Math.abs(n)).padStart(2, "0");
  }
  const rounded = Number(value.toPrecision(4));
  const places = Math.max(0, 3 - Math.floor(Math.log10(Math.abs(rounded))));
  return String(Number(rounded.toFixed(places)));
}

// Same nearest-neighbour rule as twin_data.fuse, on the actual playback clock.
// Keep the earlier observation at a tie and never bridge a gap or extrapolate.
function observationAt(points, time) {
  const times = points.time_s;
  if (!times.length || time < times[0]-1e-8 || time > times.at(-1)+1e-8) return null;
  let lo = 0, hi = times.length-1;
  while (lo < hi) {
    const mid = (lo+hi) >> 1;
    if (times[mid] < time) lo = mid+1;
    else hi = mid;
  }
  if (lo && time-times[lo-1] <= times[lo]-time) lo--;
  return Math.abs(times[lo]-time) <= points.tolerance_s ? lo : null;
}

/** A shared sample coordinate drives the model pose, readout and curve cursor. */
export function responsePlayer(invalidate) {
  const get = id => document.getElementById(id);
  const panel = get("response"), slider = get("sim-time"), play = get("sim-play");
  const svg = get("response-plot"), cursor = get("response-cursor");
  const reading = get("sim-reading"), pose = get("sim-pose");
  const axleSignal = get("axle-signal");
  const lateralSignal = get("lateral-signal");
  const twinGain = get("twin-gain");
  const poseGain = () => result.twin ? Math.min(+twinGain.value, result.coupled.display_gain) : result.coupled.display_gain;
  twinGain.onchange = () => { updateReadout(); invalidate(); };
  const mode = get("wheelrail-scale"), gainControls = get("wheelrail-gains");
  const displayNote = get("wheelrail-display-note");
  const gains = ["横向", "垂向", "角位移"].map(label => {
    const select = document.createElement("select");
    select.setAttribute("aria-label", label + "动画倍率");
    for (const factor of [1, 2, 5, 10, 20, 50]) select.add(new Option(label + " " + factor + "×", factor));
    select.value = "5";
    select.onchange = changePresentation;
    gainControls.append(select);
    return select;
  });
  function presentation() {
    return {gains: mode.value === "amplified" ? gains.map(select => +select.value) : trueScale,
      engineering: mode.value === "engineering"};
  }
  function changePresentation() {
    const settings = presentation();
    gainControls.hidden = mode.value !== "amplified";
    displayNote.textContent = mode.value === "amplified"
      ? "仅姿态显示 · 横/垂/角 " + settings.gains.join("× / ") + "×；放大接触间隙仅供观察"
      : settings.engineering
        ? "1× · 浅线为静平衡参考及轮对轨迹；色标为车体 |横向加速度| 0–1 m/s²"
        : "姿态按 1× 显示；力箭头按标尺";
    invalidate();
  }
  mode.onchange = changePresentation;
  const limitTravel = value => Math.max(-.04, Math.min(.04, value));
  let result, index = 0, position = 0, last = null, running = false;
  let plottedSeries;
  const difference=get("probe-difference");
  difference.onclick=()=>{
    difference.setAttribute("aria-pressed",String(difference.getAttribute("aria-pressed")!=="true"));
    drawSeries(); updateReadout();
  };
  const probes = solverProbes(get, lateralSignal, ()=>{
                                difference.setAttribute("aria-pressed","false");
                                drawSeries(); updateReadout(); invalidate();
                              },
                              i=>{pause();seek(i);}, formatTwinReading);
  const signalKey = () => result?.coupled && lateralSignal.value === "travel_m" ? "secondary_y_m" : lateralSignal.value;
  const estimates = () => result.alternative?.advanced?.estimated;
  function signalUnit() {
    const key = signalKey();
    if(key.endsWith("_rad_s")) return "rad/s";
    return key.endsWith("_kn") ? "kN" : key.endsWith("_percent") ? "%" :
      key.endsWith("_rad") ? "mrad" : key.includes("accel") ? "m/s²" : key.includes("velocity") ? "m/s" : "mm";
  }
  const multiplier = unit => unit === "mm" || unit === "mrad" ? 1000 : 1;
  function pause() {
    running = false;
    last = null;
    play.textContent = "播放";
  }
  function seek(sample, interpolate = false) {
    index = Math.max(0, Math.min(Number(slider.max), Math.round(sample)));
    position = interpolate ? Math.max(0, Math.min(+slider.max,sample)) : index;
    slider.value = index;
    const x = 1000*position/Math.max(1,Number(slider.max));
    cursor.setAttribute("x1", x);
    cursor.setAttribute("x2", x);
    updateReadout();
    panel.dataset.sample = index;
    invalidate();
  }
  function channelReading() {
    const key = signalKey(), unit = signalUnit(), factor = multiplier(unit);
    const seconds = position/result.sample_hz;
    const value = v => formatTwinReading(v * factor) + " " + unit;
    const at = series => value(sampleAt(series, position));
    const label = lateralSignal.selectedOptions[0].textContent;
    const prefix = seconds.toFixed(3) + " s　" + label + " ";
    if (plottedSeries !== result.channels[key]) return prefix + "方案 − 基线 " + at(plottedSeries);
    const base = at(result.channels[key]);
    const estimate = estimates()?.[key];
    if (estimate) {
      const valid = Number.isFinite(estimate[Math.floor(position)]) && Number.isFinite(estimate[Math.ceil(position)]);
      return prefix + "仿真 " + base + (valid ? "　估计 " + at(estimate) : "　无估计 · 右窗名义参考");
    }
    if (result.observed) {
      const points = result.observed[key];
      const calculation = prefix + "计算 " + base;
      if (!points) return calculation + "　未提供该通道观测";
      const i = observationAt(points, seconds);
      if (i === null) return calculation + "　此刻无匹配观测";
      return calculation + "　邻近观测 " + value(points.values[i]) + " · " +
        Number(points.time_s[i].toFixed(6)) + " s · CSV 第 " + points.csv_lines[i] + " 行";
    }
    const other = result.alternative?.channels[key];
    if (estimates()) return prefix + "仿真 " + base + "　此通道无估计";
    if (other) return prefix + "基准 " + base + "　方案 " + at(other);
    return prefix + base;
  }
  function updateReadout() {
    const c = result.channels;
    const format = (value, digits) => result.twin ? formatTwinReading(value) : value.toFixed(digits);
    const mm = v => format(v*1000, 2);
    if (result.advanced || result.coupled || result.lateral_model) reading.textContent = channelReading();
    if (result.advanced) {
      probes.update(result, signalKey(), position, multiplier(signalUnit()), signalUnit());
      const a=result.advanced,n=sampleAt(a.tread_normal_n,position);
      const focus=get("wheelrail-target").value;
      const mounts=sampleAt(a.mount_travel,position);
      const travel=focus==="front_primary"?"前一系左/右 "+mounts.slice(4,6).map(mm).join("/")+" mm":
        "前架二系左/右 "+mounts.slice(0,2).map(mm).join("/")+" mm";
      pose.textContent = (a.speed_m_s ? a.speed_m_s+" m/s　" : "") + "车体里程 " +
        sampleAt(a.station,position)[0].toFixed(2) + " m　前轴左/右法向 " +
        n[0].map(v=>(v/1000).toFixed(2)).join("/") + " kN　" + travel;
      return;
    }
    if (result.coupled) {
      const q = sampleAt(result.coupled.q,position);
      pose.textContent = "车体 Y/Z " + mm(q[10]) + "/" + mm(q[0]) + " mm　侧滚/点头/摇头 " +
        [q[11], q[1], q[12]].map(mm).join("/") + " mrad　动画 " + format(poseGain(), 2) + "×" +
        (result.twin && poseGain() < +twinGain.value ? "（限幅）" : "");
      return;
    }
    if (result.lateral_model) {
      pose.textContent = "车体横移 " + mm(c.body_y_m[index]) + " mm　侧滚 " + mm(c.roll_rad[index]) +
        " mrad　动画 " + displayGain().toFixed(2) + "×";
      return;
    }
    pose.textContent = "";
    const dual = Boolean(c.front_travel_m) && !result.coupled;
    const front = dual ? c.front_travel_m[index] : c.travel_m[index];
    const rear = dual ? c.rear_travel_m[index] : front;
    const support = dual && axleSignal.value === "support";
    const readout = dual ? (support ? "轨面输入" : "行程") + "　B 端 " +
      mm(support ? c.front_support_m[index] : front) + " mm　A 端 " +
      mm(support ? c.rear_support_m[index] : rear) + " mm　构架点头 " +
      (c.pitch_rad[index]*1000).toFixed(2) + " mrad" : "行程 " + mm(front) + " mm";
    reading.textContent = (index/result.sample_hz).toFixed(2) + " s　" + readout +
      "　构架加速度 " + c.accel_m_s2[index].toFixed(3) + " m/s²" +
      (result.vehicle_model ? "　构架 " + mm(c.frame_m[index]) + " mm　轮对 B/A " +
        mm(c.front_wheel_m[index]) + "/" + mm(c.rear_wheel_m[index]) + " mm　二系 " +
        mm(c.secondary_m[index]) + " mm　动画 " + displayGain().toFixed(2) + "×" :
        Math.max(Math.abs(front), Math.abs(rear)) > .04 ? "　显示行程限于 ±40 mm" : "");
  }
  slider.oninput = () => { pause(); seek(Number(slider.value)); };
  get("sim-reset").onclick = () => { pause(); seek(0); };
  get("sim-prev").onclick = () => { pause(); seek(index-1); };
  get("sim-next").onclick = () => { pause(); seek(index+1); };
  play.onclick = () => {
    if (running) { pause(); return; }
    if (position >= Number(slider.max)) seek(0);
    running = true;
    last = performance.now();
    play.textContent = "暂停";
    invalidate();
  };
  function selectOnPlot(event) {
    const rect = svg.getBoundingClientRect();
    pause();
    seek((event.clientX-rect.left)/rect.width*Number(slider.max));
  }
  svg.onpointerdown = event => { svg.setPointerCapture(event.pointerId); selectOnPlot(event); };
  svg.onpointermove = event => { if (svg.hasPointerCapture(event.pointerId)) selectOnPlot(event); };
  function drawSeries() {
    const c = result.channels;
    const lateral = result.lateral_model || result.coupled || result.advanced;
    const dual = Boolean(c.front_travel_m) && !result.coupled;
    const key = axleSignal.value === "support" ? "support_m" : "travel_m";
    const series = lateral ? c[signalKey()] : dual ? c["front_" + key] : c.travel_m;
    const estimate = estimates()?.[signalKey()];
    const rear = estimate ?? result.alternative?.channels[signalKey()] ?? (dual ? c["rear_" + key] : []);
    const nominal = result.nominal_travel_m ?? [];
    const observations = result.observed?.[signalKey()];
    plottedSeries = series;
    // Both panes and observations share an axis. Keep the readings and peak search absolute.
    const loads = result.advanced?.static_normal_n;
    const staticKN = !loads ? null : signalKey() === "front_left_normal_kn" ? loads[0][0]/1000 :
      signalKey() === "contact_q_min_kn" ? Math.min(...loads.flat())/1000 : null;
    const center = staticKN ?? 0;
    let scale = 0;
    function include(value) {
      if (Number.isFinite(value)) scale = Math.max(scale, Math.abs(value - center));
    }
    for (const values of [series, nominal, rear]) values.forEach(include);
    observations?.values.forEach(include);
    // Scale small displacements and angles to the data, with a finite axis for a flat zero signal.
    if (scale < 1e-9/multiplier(lateral ? signalUnit() : "mm")) scale = staticKN === null ? .001 : .01;
    const ordinate = v => (32 - (v-center)*32/scale).toFixed(2);
    const path = values => values.map((v,i) => !Number.isFinite(v) ? "" :
      (Number.isFinite(values[i-1]) ? "L" : "M") + (i*1000/(values.length-1)).toFixed(2) + " " + ordinate(v)).join("");
    if (result.advanced && !get("probe-strip").hidden && !estimates() &&
        rear.length===series.length && difference.getAttribute("aria-pressed")==="true") {
      const diff=series.map((value,i)=>rear[i]-value);
      plottedSeries = diff;
      const max=diff.reduce((v,d)=>Math.max(v,Math.abs(d)),0);
      const d=diff.map((value,i)=>(i?"L":"M")+(1000*i/(diff.length-1)).toFixed(2)+" "+
        (32-31*value/(max||1)).toFixed(2)).join("");
      get("response-path").setAttribute("d",d);
      for(const id of ["rear-path","observation-path","nominal-path"]) get(id).setAttribute("d","");
      const title=lateralSignal.selectedOptions[0].textContent+" · 方案 − 基线";
      svg.setAttribute("aria-label",title+"曲线，点击定位");
      get("response-scale").textContent=title+"　±"+formatTwinReading(max*multiplier(signalUnit()))+" "+signalUnit();
      return;
    }
    get("response-path").setAttribute("d", path(series));
    get("nominal-path").setAttribute("d", path(nominal));
    get("rear-path").setAttribute("d", path(rear));
    get("observation-path").setAttribute("d", observations ? observations.time_s.map((time,i)=>{
      const x = 1000*time/((series.length-1)/result.sample_hz);
      return "M"+x.toFixed(2)+" "+ordinate(observations.values[i])+"h.15";
    }).join("") : "");
    const label = lateral ? lateralSignal.selectedOptions[0].textContent :
      dual && key === "support_m" ? "轨面输入" : "悬挂行程";
    const unit = lateral ? signalUnit() : "mm";
    const guide = estimate ? (estimate.some(Number.isFinite) ? "虚线估计" : "无可用估计") :
      ["contact_q_min_kn", "wheel_unloading_percent"].includes(signalKey()) ? "虚线混合参考" : "虚线名义参考";
    svg.setAttribute("aria-label", label + "曲线，点击定位");
    get("response-scale").textContent = label +
      (staticKN === null ? "" : " · 静载 " + staticKN.toFixed(3)) +
      " ±" + formatTwinReading(scale*multiplier(unit)) + " " + unit + (dual ? "　实线 B 前轴 · 虚线 A 后轴" :
        estimates() ? "　实线仿真 · " + guide :
        result.alternative ? "　实线基准 · 虚线方案" : nominal.length ? "　虚线：名义刚度" : "") +
        (observations?.time_s.length ? "　蓝点为对齐观测" : "");
  }
  axleSignal.onchange = () => { drawSeries(); updateReadout(); };
  lateralSignal.onchange = () => {
    // A stale option can survive browser form restoration or a change of model.
    if (!lateralSignal.value || lateralSignal.selectedOptions[0].hidden || !result.channels[signalKey()]) {
      lateralSignal.value = "accel_m_s2";
    }
    drawSeries();
    updateReadout();
  };
  get("lateral-peak").onclick = () => {
    const values = plottedSeries;
    const peak = values.reduce((best, value, i) => Math.abs(value) > Math.abs(values[best]) ? i : best, 0);
    pause(); seek(peak);
  };
  get("inspect-travel").onclick = () => {
    difference.setAttribute("aria-pressed","false");
    const target = get("wheelrail-target");
    const primary = target.value === "front_primary" || target.value === "front_wheel";
    target.value = primary ? "front_primary" : "front_secondary";
    target.dispatchEvent(new Event("change"));
    lateralSignal.value = primary ? "front_primary_m" : "support_side_l_m";
    mode.value = "amplified";
    gains.forEach(select => {select.value = "5";});
    changePresentation();
    get("sim-rate").value = ".25";
    drawSeries();
    get("lateral-peak").click();
  };
  function seekCrest(rear) {
    const frontTime = result.bump_start_s + result.bump_length_m/(2*result.parameters.speed_m_s);
    pause();
    seek((frontTime + (rear ? result.axle_delay_s : 0))*result.sample_hz);
  }
  get("front-crest").onclick = () => seekCrest(false);
  get("rear-crest").onclick = () => seekCrest(true);
  function displayGain() {
    const c = result.channels;
    if (result.lateral_model) return Math.min(result.parameters.gain, .04/Math.max(
      Math.abs(c.base_y_m[index]), Math.abs(c.travel_m[index]), ...c.spring_m[index].map(Math.abs), 1e-12));
    return Math.min(result.parameters.gain, .04/Math.max(Math.abs(c.front_wheel_m[index]),
      Math.abs(c.rear_wheel_m[index]), Math.abs(c.frame_m[index]),
      Math.abs(c.front_travel_m[index]), Math.abs(c.rear_travel_m[index]), Math.abs(c.secondary_m[index]), 1e-12));
  }
  return {
    resetClock() { last = null; },
    refreshReadout() {
      if (result?.advanced) updateReadout();
    },
    partResponse(id) {
      if (result?.advanced) return "";
      if (result?.coupled && id) {
        const data = result.coupled, c = result.channels, q = sampleAt(data.q,position), roll = q[14+3*data.index];
        const sign = id.endsWith("_l") ? -1 : id.endsWith("_r") ? 1 : 0;
        if (id.startsWith("air_spring_")) {
          const delta = sampleAt(c.secondary_m,position) + sign*(q[11]-roll)*data.dimensions.side_beam_centres/2;
          return "二系垂向行程 " + (delta*1000).toFixed(2) + " mm · 线性计算";
        }
        const end = id.match(/_[ab](?:_|$)/)?.[0][1];
        if (end && /^(coil|damper|spring_seat)_/.test(id)) {
          const prefix = end === "b" ? "front" : "rear";
          const delta = sampleAt(c[prefix+"_travel_m"],position) + sign*roll*data.dimensions.axlebox_centres/2;
          return "一系行程 " + (delta*1000).toFixed(2) + " mm · 线性计算";
        }
      }
      if (result?.lateral_model && id?.startsWith("air_spring_")) {
        const side = id.endsWith("_l") ? 0 : 1;
        const spring = result.channels.spring_m[index][side];
        return "二系垂向相对变化 " + (1000*spring).toFixed(2) + " mm · 线性计算";
      }
      if (!result?.vehicle_model || !id) return "";
      const c = result.channels;
      const end = id.match(/_[ab](?:_|$)/)?.[0][1];
      const prefix = end === "b" ? "front" : "rear";
      if (id.startsWith("air_spring")) return "二系行程 " + (1000*c.secondary_m[index]).toFixed(2) + " mm";
      if (end && /^(coil|damper|spring_seat)_/.test(id))
        return "一系行程 " + (1000*c[prefix+"_travel_m"][index]).toFixed(2) + " mm";
      if (end && /^(wheel|axle|axlebox)_/.test(id))
        return "轮对垂向 " + (1000*c[prefix+"_wheel_m"][index]).toFixed(2) + " mm";
      return "";
    },
    command(action, seconds) {
      if (!result || !["play", "pause", "reset"].includes(action)) return;
      if (action !== "play" || Number.isFinite(seconds)) pause();
      if (action === "reset") seek(0);
      else if (Number.isFinite(seconds)) seek(seconds*result.sample_hz);
      if (action === "play" && !running) play.onclick();
    },
    projectProbes: probes.project,
    load(next) {
      if (!next) { probes.reset(null); pause(); result = plottedSeries = null; panel.hidden = true; return; }
      if (result && result.vehicle_model === next.vehicle_model && result.lateral_model === next.lateral_model &&
          result.twin === next.twin && result.sample_hz === next.sample_hz &&
          JSON.stringify(result.parameters) === JSON.stringify(next.parameters)) return;
      difference.setAttribute("aria-pressed","false");
      probes.reset(next);
      result = next;
      panel.hidden = false;
      pause();
      twinGain.hidden = !(result.twin && result.coupled);
      get("wheelrail-display").hidden=!result.advanced;
      get("inspect-travel").hidden = !result.advanced || !result.channels.front_primary_m ||
        !result.channels.support_side_l_m;
      changePresentation();
      slider.max = result.channels.travel_m.length-1;
      get("axle-controls").hidden = !result.channels.front_travel_m || Boolean(result.coupled);
      get("sim-step").hidden = !result.vehicle_model && !result.lateral_model;
      get("lateral-controls").hidden = !(result.lateral_model || result.coupled || result.advanced);
      lateralSignal.querySelectorAll("[data-coupled]").forEach(option => {
        option.hidden = !(result.coupled || result.advanced) || !Object.hasOwn(result.channels,option.value);
      });
      // The 31-DOF travel_m is a compatibility alias for the front left support.
      const travel = lateralSignal.querySelector('[value="travel_m"]');
      travel.hidden = Boolean(result.advanced && result.channels.support_side_l_m);
      travel.textContent = result.advanced ? "前架左二系垂向行程" :
        result.coupled ? (result.coupled.index ? "后架" : "前架") + "二系横向相对行程" : "二系横向相对行程";
      lateralSignal.querySelectorAll("[data-wheelrail]").forEach(option => {
        option.hidden = !result.advanced || !Object.hasOwn(result.channels, option.value);
      });
      for (const option of lateralSignal.options) option.disabled = option.hidden;
      if (estimates()) lateralSignal.value = "body_y_m";
      else if (result.coupled || result.advanced) {
        const requested = result.parameters.initial_channel;
        const firstMeasured = result.observed && Object.keys(result.observed)
          .find(key => result.observed[key].time_s.length);
        const initial = requested || firstMeasured || "accel_m_s2";
        lateralSignal.value = initial === "secondary_y_m" ? "travel_m" : initial;
        if (!lateralSignal.value || lateralSignal.selectedOptions[0].disabled) lateralSignal.value = "accel_m_s2";
      } else if (lateralSignal.selectedOptions[0]?.hidden) lateralSignal.value = "body_y_m";
      get("front-crest").hidden = get("rear-crest").hidden = Boolean(result.vehicle_model);
      get("response-duration").textContent = "0 – " + Number(slider.max)/result.sample_hz + " s";
      axleSignal.value = "travel";
      drawSeries();
      seek(0);
    },
    tick(now) {
      if (!result) return null;
      if (running) {
        const elapsed = last === null ? 0 : Math.max(0, now-last)/1000*result.sample_hz*Number(get("sim-rate").value);
        const end=+slider.max, loop=Boolean(result.advanced&&end>0&&get("wheelrail-loop").checked);
        const next = loop ? (position+elapsed)%end : Math.min(end,position+elapsed);
        last = now;
        if (result.advanced || result.coupled) seek(next,true);
        else if (Math.round(next) !== index) seek(next);
        position = next;
        if (next === +slider.max) pause();
      }
      const c = result.channels;
      if (result.advanced) return {running,settling:false,index,position,angle:sampleAt(c.wheel_rad,position),presentation:presentation(),
                                   advanced:result.advanced,alternate:result.alternative?.advanced};
      if (result.coupled) {
        const data = result.coupled, q = sampleAt(data.q,position), y = sampleAt(data.rail_y,position), gain = poseGain();
        const i = data.index, f = 2+2*i, j = 13+3*i, axle = 2*i;
        panel.dataset.displayGain = gain.toFixed(4);
        return {running, settling:false, angle:sampleAt(c.wheel_rad,position), vertical:q[f]*gain, pitch:q[f+1]*gain,
          lateral:q[j]*gain, yaw:q[j+2]*gain, wheelOffsets:q.slice(6+axle, 8+axle).map(v=>v*gain),
          body:{frameRoll:q[j+1]*gain, wheelY:y.slice(axle, axle+2).map(v=>v*gain),
            y:sampleAt(c.secondary_y_m,position)*gain, heave:sampleAt(c.secondary_m,position)*gain, roll:(q[11]-q[j+1])*gain},
          vehicle:{q, y, gain, half:data.half_spacing, span:data.half_wheelbase, travel:data.secondary_y ? sampleAt(data.secondary_y,position) : null},
          alternative:result.alternative ? {
            q:sampleAt(result.alternative.coupled.q,position),y:sampleAt(result.alternative.coupled.rail_y,position),
            half:data.half_spacing,span:data.half_wheelbase,gain,
            travel:sampleAt(result.alternative.coupled.secondary_y,position),
          } : null};
      }
      if (result.lateral_model) {
        const gain = displayGain(), roll = c.roll_rad[index]*gain;
        const y = (c.body_y_m[index]-c.base_y_m[index])*gain + result.parameters.com_height_m*Math.sin(roll);
        panel.dataset.displayGain = gain.toFixed(4);
        return {running, settling:false, angle:c.wheel_rad[index], vertical:0, yaw:0,
          lateral:c.base_y_m[index]*gain,
          body:{y, heave:result.parameters.com_height_m*(1-Math.cos(roll)), roll, rigidSupport:true}};
      }
      if (result.vehicle_model) {
        const front = c.front_wheel_m[index], rear = c.rear_wheel_m[index];
        // Preserve the relative geometry with one common display scale.
        const visibleGain = displayGain();
        panel.dataset.displayGain = visibleGain.toFixed(4);
        return {running, settling:false, angle:c.wheel_rad[index], vertical:c.frame_m[index]*visibleGain,
          pitch:c.pitch_rad[index]*visibleGain, lateral:0, yaw:0, wheelOffsets:[front*visibleGain, rear*visibleGain],
          body:{heave:c.secondary_m[index]*visibleGain}};
      }
      const front = limitTravel((c.front_travel_m ?? c.travel_m)[index]);
      const rear = limitTravel((c.rear_travel_m ?? c.travel_m)[index]);
      return {running, settling:false, angle:c.wheel_rad[index], vertical:(front+rear)/2,
        pitch:result.wheelbase_m ? Math.asin((front-rear)/result.wheelbase_m) : 0,
        lateral:c.lateral_m[index], yaw:c.yaw_rad[index],
        body:c.secondary_travel_m ? {heave:limitTravel(c.secondary_travel_m[index])} : undefined};
    },
  };
}
