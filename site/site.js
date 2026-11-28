// The page's few behaviours: theme switch, install tabs, copy buttons, the gallery chips, reveal on scroll. No dependencies, no network.
(() => {
  const root = document.documentElement;
  try { const t = localStorage.getItem("mb-theme"); if (t) root.dataset.theme = t; } catch (e) { /* private window: the system theme applies */ }
  document.getElementById("theme").addEventListener("click", () => {
    const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    root.dataset.theme = dark ? "light" : "dark";
    try { localStorage.setItem("mb-theme", root.dataset.theme); } catch (e) { /* not remembered */ }
  });

  const tabs = [...document.querySelectorAll('.tabs [role="tab"]')];
  const select = (tab) => {
    tabs.forEach((t) => { const on = t === tab; t.setAttribute("aria-selected", on); t.tabIndex = on ? 0 : -1; document.getElementById(t.getAttribute("aria-controls")).hidden = !on; });
    tab.focus();
  };
  tabs.forEach((t, i) => {
    t.addEventListener("click", () => select(t));
    t.addEventListener("keydown", (e) => { const d = { ArrowRight: 1, ArrowLeft: -1 }[e.key]; if (d) { e.preventDefault(); select(tabs[(i + d + tabs.length) % tabs.length]); } });
  });

  document.querySelectorAll(".copy").forEach((b) => b.addEventListener("click", async () => {
    const text = b.parentElement.querySelector("code").textContent.replace(/^\$\s*/, "").trim();
    try { await navigator.clipboard.writeText(text); } catch (e) {
      const r = document.createRange(); r.selectNodeContents(b.parentElement.querySelector("code")); const s = getSelection(); s.removeAllRanges(); s.addRange(r);
      b.textContent = "Select + copy"; return;
    }
    b.textContent = "Copied"; b.classList.add("done");
    setTimeout(() => { b.textContent = "Copy"; b.classList.remove("done"); }, 1600);
  }));

  const chips = [...document.querySelectorAll(".chip")];
  chips.forEach((c) => c.addEventListener("click", () => {
    chips.forEach((x) => { x.classList.toggle("on", x === c); x.setAttribute("aria-selected", x === c); });
    document.querySelectorAll(".gallery").forEach((g) => { g.hidden = g.dataset.g !== c.dataset.g; });
  }));

  const els = document.querySelectorAll(".reveal");
  if ("IntersectionObserver" in window) {
    const io = new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); } }), { threshold: 0.12 });
    els.forEach((e) => io.observe(e));
  } else els.forEach((e) => e.classList.add("in"));
})();
