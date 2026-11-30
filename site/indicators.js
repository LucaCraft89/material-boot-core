// The loading indicators of the boot splash on this page: a wavy ring round a cookie and a wavy bar, the same code the editor uses (indicator.js).
import { WavyProgress } from "./indicator.js";

const fills = [];
document.querySelectorAll(".ind").forEach((el) => {
  const ring = el.dataset.ind === "ring";
  const wp = new WavyProgress(ring ? { ring: true, size: Number(el.dataset.size) || 84 } : Number(el.dataset.width) || 320);
  el.prepend(wp.svg);
  if (el.dataset.value) wp.set(Number(el.dataset.value));
  else if (el.dataset.fill) fills.push(wp); // fills from 0 to 100 % and starts again
  else wp.set(null);
});
if (fills.length) {
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const t0 = performance.now();
  const loop = (now) => {
    const f = still ? 0.55 : Math.min(1, (((now - t0) / 1000) % 7) / 5.5);
    fills.forEach((w) => w.set(f));
    if (!still) requestAnimationFrame(loop);
  };
  requestAnimationFrame(loop);
}
