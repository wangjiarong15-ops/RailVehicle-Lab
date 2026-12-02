/** Viewer-only interpolation and track-local amplification. Payloads stay immutable. */
export const trueScale = Object.freeze([1, 1, 1]);

export function sampleAt(series, sample) {
  const i = Math.floor(sample), fraction = sample - i;
  const first = series[i], next = series[i + 1];
  if (!fraction || next === undefined) return first;
  function interpolate(a, b) {
    return Array.isArray(a) ? a.map((value, j) => interpolate(value, b[j])) : a + fraction * (b - a);
  }
  return interpolate(first, next);
}

export function displayedPoses(data, sample, gains = trueScale) {
  const poses = sampleAt(data.pose, sample);
  if (!data.reference_pose || gains.every(value => value === 1)) return poses;
  const reference = sampleAt(data.reference_pose, sample);
  const headings = sampleAt(data.reference_heading, sample);
  const banks = sampleAt(data.reference_bank, sample);
  return poses.map((pose, i) => {
    const neutral = reference[i], heading = headings[i], cant = banks[i];
    const side = [-Math.sin(heading) * Math.cos(cant), Math.cos(heading) * Math.cos(cant), Math.sin(cant)];
    const up = [Math.sin(heading) * Math.sin(cant), -Math.cos(heading) * Math.sin(cant), Math.cos(cant)];
    const lateral = side.reduce((sum, axis, j) => sum + axis * (pose[j] - neutral[j]), 0);
    const vertical = up.reduce((sum, axis, j) => sum + axis * (pose[j] - neutral[j]), 0);
    return pose.map((value, j) => j < 3
      ? value + side[j] * lateral * (gains[0] - 1) + up[j] * vertical * (gains[1] - 1)
      : neutral[j] + (value - neutral[j]) * gains[2]);
  });
}

/** Tangent-plane cross section of the helical wire, radius independent of span. */
export function helixVertex(t, phase, length, springRadius, wireRadius, turns) {
  const rate = 2 * Math.PI * turns, angle = t * rate;
  const cos = Math.cos(angle), sin = Math.sin(angle);
  const tangentLength = Math.hypot(length, springRadius * rate);
  const b = length / tangentLength, c = springRadius * rate / tangentLength;
  const n = Math.cos(phase), m = Math.sin(phase);
  const normal = [cos * n - sin * b * m, -c * m, sin * n + cos * b * m];
  return {normal, point: [springRadius * cos + wireRadius * normal[0],
    (t - .5) * length + wireRadius * normal[1], springRadius * sin + wireRadius * normal[2]]};
}
