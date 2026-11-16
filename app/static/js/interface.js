"use strict";
(function () {
  const filters = document.querySelector('[data-catalog-filter]');
  const mobile = window.matchMedia('(max-width: 767px)');
  if (filters) {
    function resizeFilters() { filters.open = !mobile.matches; }
    resizeFilters();
    mobile.addEventListener('change', resizeFilters);
  }
  const tray = document.getElementById('compare-bar');
  if (tray) {
    function syncTray() { document.body.classList.toggle('has-compare-items', !tray.hidden); }
    new MutationObserver(syncTray).observe(tray, { attributes: true, attributeFilter: ['hidden'] });
    syncTray();
  }
  document.querySelectorAll('form[data-safe-submit]').forEach(function (form) {
    form.addEventListener('submit', function () {
      if (!form.checkValidity()) return;
      const button = form.querySelector('button[type=submit]');
      if (!button) return;
      button.disabled = true;
      button.setAttribute('aria-busy', 'true');
      button.dataset.originalLabel = button.textContent;
      button.textContent = 'Đang xử lý…';
    });
  });
  window.addEventListener('pageshow', function () {
    document.querySelectorAll('button[aria-busy=true]').forEach(function (button) { button.disabled = false; button.removeAttribute('aria-busy'); if (button.dataset.originalLabel) button.textContent = button.dataset.originalLabel; });
  });
})();
