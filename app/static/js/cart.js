"use strict";
(function () {
  const layout = document.querySelector('.cart-layout');
  if (!layout) return;
  const meta = document.querySelector('meta[name="csrf-token"]');
  const token = meta ? meta.content : '';
  let updating = false;
  function feedback(message) {
    let region = layout.querySelector('[data-cart-feedback]');
    if (!region) {
      region = document.createElement('p');
      region.setAttribute('data-cart-feedback', '');
      region.setAttribute('role', 'alert');
      region.className = 'text-danger small';
      layout.querySelector('.cart-items').prepend(region);
    }
    region.textContent = message;
  }
  function updateSummary(data) {
    [['[data-sum-subtotal]', data.subtotal_display], ['[data-sum-total]', data.total_display]].forEach(function (entry) {
      const field = layout.querySelector(entry[0]);
      if (field && entry[1] !== undefined) field.textContent = entry[1];
    });
    document.querySelectorAll('header [data-cart-count]').forEach(function (badge) {
      badge.textContent = data.count;
      badge.classList.toggle('d-none', !data.count);
    });
    if (!data.count) window.location.reload();
  }
  function setItem(id, quantity) {
    if (updating) return;
    updating = true;
    feedback('');
    const controls = layout.querySelectorAll('[data-qty] button, [data-qty-input], [data-cart-remove]');
    controls.forEach(function (control) { control.disabled = true; });
    layout.setAttribute('aria-busy', 'true');
    fetch('/cart/item/' + id, {
      method: 'POST', credentials: 'same-origin',
      headers: { 'X-Requested-With': 'XMLHttpRequest', 'X-CSRFToken': token, 'Content-Type': 'application/x-www-form-urlencoded' },
      body: 'quantity=' + encodeURIComponent(quantity)
    }).then(function (response) {
      if (!response.ok) throw new Error('Chưa cập nhật được giỏ hàng. Vui lòng tải lại trang và thử lại.');
      return response.json();
    }).then(function (data) {
      const row = layout.querySelector('[data-cart-row="' + id + '"]');
      if (row && data.removed) row.remove();
      else if (row) {
        row.querySelector('[data-qty-input]').value = data.quantity;
        row.querySelector('[data-cart-line]').textContent = data.line_total_display;
        const warning = row.querySelector('[data-cart-warn]');
        warning.textContent = data.warning || '';
        warning.hidden = !data.warning;
      }
      if (data.warning && window.tfToast) window.tfToast(data.warning);
      updateSummary(data);
    }).catch(function (error) { feedback(error.message || 'Mất kết nối. Vui lòng thử lại.'); })
      .finally(function () {
        updating = false;
        layout.removeAttribute('aria-busy');
        controls.forEach(function (control) { control.disabled = false; });
      });
  }
  layout.addEventListener('click', function (event) {
    const decrease = event.target.closest('[data-qty-dec]');
    const increase = event.target.closest('[data-qty-inc]');
    const remove = event.target.closest('[data-cart-remove]');
    if (decrease || increase) {
      const input = event.target.closest('[data-qty]').querySelector('[data-qty-input]');
      setItem(input.dataset.productId, Math.max(0, (parseInt(input.value, 10) || 0) + (increase ? 1 : -1)));
    } else if (remove && window.confirm('Xóa sản phẩm này khỏi giỏ hàng?')) setItem(remove.dataset.cartRemove, 0);
  });
  layout.addEventListener('change', function (event) {
    const input = event.target.closest('[data-qty-input]');
    if (!input) return;
    if (!/^\d{1,2}$/.test(input.value)) { feedback('Vui lòng nhập số lượng nguyên từ 0 đến 20.'); return; }
    setItem(input.dataset.productId, Number(input.value));
  });
})();
