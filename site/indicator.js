// The boot splash's loading indicator as numbers: a port of the Plymouth part's geometry (theme.point, theme.indicator_dots, the script's bar()). No DOM here,
// so it can be tested against the part's own Python. The editor draws the dots it returns over a still made without the indicator.

export const ramp = (f) => Math.max(0, Math.min(1, f * 12.5)) * Math.max(0, Math.min(1, (1 - f) * 12.5));

// the centre of a dot `length` along the line, pushed `off` outward (the wave). A ring's line is a rounded rectangle run clockwise from the top centre.
export function pointAt(g, length, off = 0) {
  if (!g.ring) return [g.bx + g.stroke / 2 + length, g.by + g.stroke / 2 + off];
  const { ra, rb, rc, rx: cx, ry: cy } = g;
  const sa = ra - rc, sb = rb - rc, q = (rc * Math.PI) / 2;
  let l = ((length % g.L) + g.L) % g.L;
  if (l < sa) return [cx + l, cy - rb - off];
  l -= sa;
  if (l < q) { const th = -Math.PI / 2 + l / rc; return [cx + sa + (rc + off) * Math.cos(th), cy - sb + (rc + off) * Math.sin(th)]; }
  l -= q;
  if (l < 2 * sb) return [cx + ra + off, cy - sb + l];
  l -= 2 * sb;
  if (l < q) { const th = l / rc; return [cx + sa + (rc + off) * Math.cos(th), cy + sb + (rc + off) * Math.sin(th)]; }
  l -= q;
  if (l < 2 * sa) return [cx + sa - l, cy + rb + off];
  l -= 2 * sa;
  if (l < q) { const th = Math.PI / 2 + l / rc; return [cx - sa + (rc + off) * Math.cos(th), cy + sb + (rc + off) * Math.sin(th)]; }
  l -= q;
  if (l < 2 * sb) return [cx - ra - off, cy + sb - l];
  l -= 2 * sb;
  if (l < q) { const th = Math.PI + l / rc; return [cx - sa + (rc + off) * Math.cos(th), cy - sb + (rc + off) * Math.sin(th)]; }
  l -= q;
  return [cx - sa + l, cy - rb - off];
}

// What the script draws, as centres: the wave from s0 for `length` (a ring wraps), the track (the rest of the line, a gap free either side of the wave) and the
// stop dot (a bar only, while the track reaches it). Nothing is drawn under the wave.
export function dots(g, s0, length, ampScale = 1, phase = 0) {
  const wave = [], track = [];
  for (let i = 0; i <= Math.floor(g.L / g.step); i++) {
    const pos = i * g.step;
    let d = pos - s0;
    if (g.ring && d < 0) d += g.L;
    if (d >= 0 && d <= length) wave.push(pointAt(g, pos, g.amp * ampScale * Math.sin((2 * Math.PI * pos) / g.lam - phase)));
  }
  for (let i = 0; i <= Math.floor(g.L / g.tstep); i++) {
    const pos = i * g.tstep;
    let d = pos - s0, shown;
    if (g.ring) { if (d < 0) d += g.L; shown = length + g.gap <= d && d <= g.L - g.gap; }
    else shown = pos < s0 - g.gap || pos > s0 + length + g.gap;
    if (shown) track.push(pointAt(g, pos));
  }
  const stop = g.ring || s0 + length + g.gap >= g.L ? null : pointAt(g, g.L);
  return { wave, track, stop };
}

// The picture at `t` seconds, as the script's bar() has it. mode "progress": the boot fills (here a loop of `fill` seconds and a short rest);
// otherwise an endless wave (every == 0: motion off, a wave of fixed length that does not travel).
export function frameAt(g, t, fill = 5.5, rest = 1.2) {
  let s0 = 0, len, amp = g.amp, scale = 1, phase = 0;
  if (g.every !== 0) phase = t * 2 * Math.PI * g.speed;
  if (g.mode === "progress") {
    const f = Math.min(1, (t % (fill + rest)) / fill);
    len = f * g.L;
    scale = ramp(f);
  } else if (g.every === 0) len = 0.38 * g.L;
  else {
    const u = (t % g.period) / g.period;
    if (g.ring) { s0 = u * g.L; len = (0.18 + 0.42 * (0.5 + 0.5 * Math.sin(u * 2 * Math.PI - 1.2))) * g.L; }
    else { s0 = Math.max(0, u * 1.38 - 0.38) * g.L; len = Math.min(1, u * 1.38) * g.L - s0; }
  }
  return { s0, len, scale, phase, amp };
}

// The track as stretches along the line (parameter ranges; a ring's may run past L: pointAt wraps), and whether the stop dot shows. Same rules as dots().
export function trackRuns(g, s0, length) {
  if (g.ring) { const a = s0 + length + g.gap, b = s0 + g.L - g.gap; return b > a ? [[a, b]] : []; }
  const out = [];
  if (s0 - g.gap > 0) out.push([0, s0 - g.gap]);
  if (s0 + length + g.gap < g.L) out.push([s0 + length + g.gap, g.L]);
  return out;
}
export const stopShows = (g, s0, length) => !g.ring && s0 + length + g.gap < g.L;

// points along [a, b] every `step`, for a smooth SVG line; `wave` pushes each out by the wave
export function samplePath(g, a, b, step, wave) {
  const pts = [];
  for (let l = a; l < b; l += step) pts.push(pointAt(g, l, wave ? wave(l) : 0));
  pts.push(pointAt(g, b, wave ? wave(b) : 0));
  return pts;
}

// Material 3 Expressive wavy progress indicator, a bar or a ring (the same shape as the boot splash's, numbers from indicator.js): the finished part is a travelling
// sine wave, then a gap, then the track for the rest only (a bar ends with a stop dot), the wave flat at 0 and at 100 %.
// value 0..1 (determinate) or null (indeterminate: a wave of changing length sweeps along or turns round).
export class WavyProgress {
  // width: the bar's length; or {ring: true, size} for a ring that fits a box of `size` px (round the icon of a part while it applies)
  constructor(width = 560, opt = {}) {
    const ring = typeof width === "object" ? !!width.ring : !!opt.ring;
    const size = typeof width === "object" ? width.size || 56 : opt.size || 56;
    const stroke = ring ? Math.max(3, size / 14) : 6;
    this.ring = ring;
    this.value = null;
    this.shown = 0;
    this.ns = "http://www.w3.org/2000/svg";
    this.svg = document.createElementNS(this.ns, "svg");
    this.svg.setAttribute("class", ring ? "wavy ring" : "wavy");
    this.svg.setAttribute("role", "progressbar");
    if (ring) {
      const r = size / 2 - stroke * 1.6, amp = stroke * 0.55;
      this.pad = stroke * 1.6;
      this.g = { ring: 1, rx: 0, ry: 0, ra: r, rb: r, rc: r, L: 0, stroke, amp, gap: stroke * 1.4, step: 2, tstep: 2, bx: 0, by: 0 };
      this.g.L = 2 * Math.PI * r;
      const waves = Math.max(3, Math.round(this.g.L / (stroke * 4.2)));
      this.g.lam = this.g.L / waves;
      const v = size / 2 + 2;
      this.svg.setAttribute("viewBox", `${-v} ${-v} ${2 * v} ${2 * v}`);
      this.svg.setAttribute("width", size);
      this.svg.setAttribute("height", size);
    } else {
      this.W = width;
      this.g = { ring: 0, L: width - stroke, stroke, amp: 7, lam: 44, gap: 8 + stroke, step: 3, tstep: 3, bx: 0, by: -stroke / 2 };
      this.svg.setAttribute("viewBox", `0 -14 ${this.W} 28`);
      this.svg.setAttribute("preserveAspectRatio", "none");
    }
    this.track = this.mk("var(--c-secondary-container)", stroke);
    this.wave = this.mk("var(--c-primary)", stroke);
    this.dot = document.createElementNS(this.ns, "circle");
    this.dot.setAttribute("r", stroke / 2);
    this.dot.setAttribute("fill", "var(--c-primary)");
    this.svg.append(this.dot);
    this.raf = null;
    this.t0 = performance.now();
    this.tick = this.tick.bind(this);
    this.raf = requestAnimationFrame(this.tick);
  }
  mk(color, w) {
    const p = document.createElementNS(this.ns, "path");
    p.setAttribute("fill", "none");
    p.setAttribute("stroke", color);
    p.setAttribute("stroke-width", w);
    p.setAttribute("stroke-linecap", "round");
    p.setAttribute("stroke-linejoin", "round");
    this.svg.append(p);
    return p;
  }
  set(v) {
    this.value = v;
    this.svg.setAttribute("aria-valuenow", v == null ? "" : Math.round(v * 100));
  }
  stop() { cancelAnimationFrame(this.raf); }
  // the numbers of one frame: where the wave starts, how long it is, how tall (0..1) and its phase
  frame(t, reduce) {
    const g = this.g, phase = reduce ? 0 : t * 5.2;
    if (this.value == null) {
      const u = (t % 2.4) / 2.4;
      if (g.ring) return { s0: u * g.L, len: (0.18 + 0.42 * (0.5 + 0.5 * Math.sin(u * 2 * Math.PI - 1.2))) * g.L, scale: 1, phase };
      const s0 = Math.max(0, u * 1.38 - 0.38) * g.L;
      return { s0, len: Math.min(1, u * 1.38) * g.L - s0, scale: 1, phase };
    }
    this.shown += (this.value - this.shown) * 0.12; // ease toward the target
    return { s0: 0, len: this.shown * g.L, scale: ramp(this.shown), phase };
  }
  tick(now) {
    const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
    const g = this.g, f = this.frame((now - this.t0) / 1000, reduce);
    const wv = (l) => g.amp * f.scale * Math.sin((2 * Math.PI * l) / g.lam - f.phase);
    const d = (pts) => pts.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(2)).join("");
    this.wave.setAttribute("d", f.len > 0.5 ? d(samplePath(g, f.s0, f.s0 + f.len, 2, wv)) : "M0 0");
    this.track.setAttribute("d", trackRuns(g, f.s0, f.len).map(([a, b]) => d(samplePath(g, a, b, 4))).join("") || "M0 0");
    const showStop = stopShows(g, f.s0, f.len);
    if (showStop) { const [x, y] = pointAt(g, g.L); this.dot.setAttribute("cx", x); this.dot.setAttribute("cy", y); }
    this.dot.style.opacity = showStop ? 1 : 0;
    this.raf = requestAnimationFrame(this.tick);
  }
}

