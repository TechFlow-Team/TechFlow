"use strict";
// Mục 7 — menu mobile (hamburger). Không phụ thuộc framework.
(function () {
  var toggle = document.querySelector("[data-nav-toggle]");
  var nav = document.getElementById("store-nav");
  if (!toggle || !nav) return;
  function closeMenu(restoreFocus) {
    nav.classList.remove('is-open');
    toggle.setAttribute('aria-expanded', 'false');
    toggle.setAttribute('aria-label', 'Mở menu');
    if (restoreFocus) toggle.focus();
  }
  toggle.addEventListener("click", function () {
    var open = nav.classList.toggle("is-open");
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
    toggle.setAttribute("aria-label", open ? "Đóng menu" : "Mở menu");
  });
  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && nav.classList.contains('is-open')) closeMenu(true);
  });
  document.addEventListener('click', function (event) {
    if (nav.classList.contains('is-open') && !nav.contains(event.target) && !toggle.contains(event.target)) closeMenu(false);
  });
  nav.addEventListener('click', function (event) { if (event.target.closest('a')) closeMenu(false); });
})();
