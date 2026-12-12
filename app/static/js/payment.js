(function () {
  var box = document.getElementById('sepay-payment-box');
  if (!box) return;
  var url = box.getAttribute('data-payment-poll-url');
  if (!url) return;
  var msg = box.querySelector('[data-payment-poll-message]');
  var attempts = 0;
  var maxAttempts = 225; // ~15 minutes at 4s interval

  function poll() {
    attempts += 1;
    if (attempts > maxAttempts) {
      if (msg) msg.textContent = 'Đã tạm dừng tự động kiểm tra. Hãy tải lại trang nếu bạn vừa chuyển khoản.';
      return;
    }
    fetch(url, { credentials: 'same-origin', headers: { 'Accept': 'application/json' } })
      .then(function (res) { return res.ok ? res.json() : null; })
      .then(function (data) {
        if (data && data.payment_status && data.payment_status !== 'pending') {
          window.location.reload();
          return;
        }
        window.setTimeout(poll, 4000);
      })
      .catch(function () {
        window.setTimeout(poll, 6000);
      });
  }

  window.setTimeout(poll, 4000);
})();
