/* Mobile menu: on narrow screens the section links collapse behind a hamburger button. */
(() => {
  "use strict";
  document.addEventListener("DOMContentLoaded", () => {
    const header = document.querySelector(".nav");
    const btn = header && header.querySelector(".menu-toggle");
    const nav = header && header.querySelector("nav");
    if (!btn || !nav) return;
    const set = (open) => {
      header.classList.toggle("open", open);
      btn.setAttribute("aria-expanded", String(open));
      btn.setAttribute("aria-label", open ? "Close menu" : "Open menu");
    };
    btn.addEventListener("click", (e) => { e.stopPropagation(); set(btn.getAttribute("aria-expanded") !== "true"); });
    nav.addEventListener("click", (e) => { if (e.target.closest("a")) set(false); });
    document.addEventListener("click", (e) => { if (header.classList.contains("open") && !header.contains(e.target)) set(false); });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && header.classList.contains("open")) { set(false); btn.focus(); }
    });
    matchMedia("(min-width: 861px)").addEventListener("change", (m) => { if (m.matches) set(false); });
  });
})();
