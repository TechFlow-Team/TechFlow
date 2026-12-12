"use strict";

(() => {
  const csrfMeta = document.querySelector('meta[name="csrf-token"]');
  const csrfToken = csrfMeta ? csrfMeta.content : "";

  function showToast(message) {
    let toast = document.querySelector(".tf-toast");
    if (!toast) {
      toast = document.createElement("div");
      toast.className = "tf-toast";
      toast.setAttribute("role", "status");
      toast.setAttribute("aria-live", "polite");
      document.body.appendChild(toast);
    }
    toast.textContent = message;
    toast.classList.add("is-show");
    clearTimeout(toast._timer);
    toast._timer = setTimeout(() => toast.classList.remove("is-show"), 2600);
  }

  // Hydrate relative share URL display with active origin (preserves local port like :8000)
  document.querySelectorAll("[data-share-url-display]").forEach((el) => {
    const raw = el.textContent.trim();
    if (raw.startsWith("/")) {
      el.textContent = new URL(raw, window.location.origin).href;
    }
  });

  // Copy share link buttons (builder, share page, account list)
  document.addEventListener("click", async (event) => {
    const btn = event.target.closest("[data-copy-url]");
    if (!btn) return;
    const rawUrl = btn.getAttribute("data-copy-url");
    if (!rawUrl) return;
    const url = rawUrl.startsWith("/") ? new URL(rawUrl, window.location.origin).href : rawUrl;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(url);
      } else {
        const temp = document.createElement("input");
        temp.value = url;
        document.body.appendChild(temp);
        temp.select();
        document.execCommand("copy");
        temp.remove();
      }
      showToast("Đã sao chép liên kết chia sẻ cấu hình.");
    } catch {
      showToast("Không thể sao chép tự động. Hãy sao chép trực tiếp từ thanh địa chỉ.");
    }
  });

  // Storefront Setup Builder modal picker
  const builderRoot = document.querySelector("[data-setup-builder]");
  const modalEl = document.getElementById("setup-picker-modal");
  if (builderRoot && modalEl) {
    const catalogUrl = builderRoot.getAttribute("data-catalog-url");
    const itemsUrl = builderRoot.getAttribute("data-items-url");
    const titleEl = modalEl.querySelector("[data-picker-title]");
    const qInput = modalEl.querySelector("[data-picker-q]");
    const brandSelect = modalEl.querySelector("[data-picker-brand]");
    const sortSelect = modalEl.querySelector("[data-picker-sort]");
    const stockCheck = modalEl.querySelector("[data-picker-stock]");
    const statusEl = modalEl.querySelector("[data-picker-status]");
    const listEl = modalEl.querySelector("[data-picker-list]");

    let currentCategoryId = "";
    let currentCategoryName = "";
    let changedInModal = false;
    let fetchSeq = 0;
    let debounceTimer = null;

    function createSpecPill(label, value) {
      const span = document.createElement("span");
      span.textContent = label + ": " + value;
      return span;
    }

    function renderProducts(products) {
      listEl.textContent = "";
      if (!products.length) {
        statusEl.textContent = "Không tìm thấy thiết bị phù hợp trong danh mục này.";
        return;
      }
      statusEl.textContent = "Hiển thị " + products.length + " thiết bị.";
      products.forEach((p) => {
        const card = document.createElement("div");
        card.className = "setup-picker-item";

        const img = document.createElement("img");
        img.src = p.image;
        img.alt = p.name;
        img.loading = "lazy";
        card.appendChild(img);

        const info = document.createElement("div");
        info.className = "sb-item__info";

        const nameEl = document.createElement("div");
        nameEl.className = "setup-picker-item__name";
        nameEl.textContent = p.name;
        info.appendChild(nameEl);

        const meta = document.createElement("div");
        meta.className = "sb-item__meta";
        const sku = document.createElement("span");
        sku.className = "sb-sku";
        sku.textContent = p.sku;
        meta.appendChild(sku);
        if (p.brand) {
          const br = document.createElement("span");
          br.textContent = p.brand;
          meta.appendChild(br);
        }
        if (p.warranty_months) {
          const wr = document.createElement("span");
          wr.textContent = "BH " + p.warranty_months + " tháng";
          meta.appendChild(wr);
        }
        const stock = document.createElement("span");
        stock.className = "sb-stock " + (p.available_quantity > 0 ? "sb-stock--ok" : "sb-stock--out_of_stock");
        stock.textContent = p.available_quantity > 0 ? "Sẵn hàng (" + p.available_quantity + ")" : "Tạm hết hàng";
        meta.appendChild(stock);
        info.appendChild(meta);

        if (p.specs && p.specs.length) {
          const specRow = document.createElement("div");
          specRow.className = "sb-item__specs";
          p.specs.forEach((s) => specRow.appendChild(createSpecPill(s.label, s.value)));
          info.appendChild(specRow);
        }
        card.appendChild(info);

        const right = document.createElement("div");
        right.className = "setup-picker-item__right";
        const price = document.createElement("div");
        price.className = "setup-picker-item__price";
        price.textContent = p.price_display;
        right.appendChild(price);

        const addBtn = document.createElement("button");
        addBtn.type = "button";
        addBtn.className = "btn btn-sm " + (p.selected_qty > 0 ? "btn-outline-primary" : "btn-primary");
        addBtn.textContent = p.selected_qty > 0 ? "Đã chọn (" + p.selected_qty + ") · +1" : "+ Chọn";
        addBtn.addEventListener("click", async () => {
          addBtn.disabled = true;
          try {
            const formData = new FormData();
            formData.append("csrf_token", csrfToken);
            formData.append("action", "add");
            formData.append("product_id", String(p.id));
            formData.append("quantity", "1");
            const resp = await fetch(itemsUrl, {
              method: "POST",
              headers: { "X-Requested-With": "XMLHttpRequest", "X-CSRFToken": csrfToken },
              body: formData,
            });
            const data = await resp.json();
            if (!resp.ok) {
              showToast(data.error || "Không thể thêm sản phẩm vào cấu hình.");
            } else {
              changedInModal = true;
              p.selected_qty = (p.selected_qty || 0) + 1;
              addBtn.className = "btn btn-sm btn-outline-primary";
              addBtn.textContent = "Đã chọn (" + p.selected_qty + ") · +1";
              showToast("Đã thêm " + p.name + " vào cấu hình.");
            }
          } catch {
            showToast("Lỗi kết nối khi thêm thiết bị.");
          } finally {
            addBtn.disabled = false;
          }
        });
        right.appendChild(addBtn);
        card.appendChild(right);
        listEl.appendChild(card);
      });
    }

    async function loadCatalog() {
      const seq = ++fetchSeq;
      statusEl.textContent = "Đang tải danh sách thiết bị…";
      const params = new URLSearchParams();
      if (currentCategoryId) params.set("category_id", currentCategoryId);
      if (qInput.value.trim()) params.set("q", qInput.value.trim());
      if (brandSelect.value) params.set("brand", brandSelect.value);
      if (sortSelect.value) params.set("sort", sortSelect.value);
      if (stockCheck.checked) params.set("in_stock", "1");
      try {
        const resp = await fetch(catalogUrl + "?" + params.toString(), {
          headers: { "X-Requested-With": "XMLHttpRequest" },
        });
        if (seq !== fetchSeq) return;
        if (!resp.ok) {
          statusEl.textContent = "Không tải được danh sách thiết bị.";
          return;
        }
        const payload = await resp.json();
        renderProducts(payload.products || []);
      } catch {
        if (seq === fetchSeq) statusEl.textContent = "Lỗi kết nối khi tải danh sách thiết bị.";
      }
    }

    document.addEventListener("click", (event) => {
      const trigger = event.target.closest("[data-setup-open-picker]");
      if (!trigger) return;
      currentCategoryId = trigger.getAttribute("data-category-id") || "";
      currentCategoryName = trigger.getAttribute("data-category-name") || "Thiết bị";
      titleEl.textContent = "Chọn thiết bị · " + currentCategoryName;
      qInput.value = "";
      brandSelect.value = "";
      sortSelect.value = "name";
      stockCheck.checked = false;
      changedInModal = false;
      loadCatalog();
    });

    qInput.addEventListener("input", () => {
      clearTimeout(debounceTimer);
      debounceTimer = setTimeout(loadCatalog, 220);
    });
    brandSelect.addEventListener("change", loadCatalog);
    sortSelect.addEventListener("change", loadCatalog);
    stockCheck.addEventListener("change", loadCatalog);

    modalEl.addEventListener("hidden.bs.modal", () => {
      if (changedInModal) {
        window.location.reload();
      }
    });
  }

  // Business Preset Form: add/remove product rows
  const bizForm = document.querySelector("[data-biz-setup-form]");
  if (bizForm) {
    const rowsWrap = bizForm.querySelector("[data-biz-rows]");
    const tpl = bizForm.querySelector("[data-biz-row-template]");
    const addBtn = bizForm.querySelector("[data-biz-add-row]");
    const maxItems = parseInt(bizForm.getAttribute("data-max-items") || "20", 10);

    addBtn.addEventListener("click", () => {
      if (rowsWrap.querySelectorAll("[data-biz-row]").length >= maxItems) {
        showToast("Mỗi bộ mẫu tối đa " + maxItems + " dòng thiết bị.");
        return;
      }
      rowsWrap.appendChild(tpl.content.cloneNode(true));
    });

    rowsWrap.addEventListener("click", (event) => {
      const rm = event.target.closest("[data-biz-remove-row]");
      if (!rm) return;
      const rows = rowsWrap.querySelectorAll("[data-biz-row]");
      if (rows.length <= 1) {
        showToast("Bộ cấu hình cần ít nhất 1 dòng thiết bị.");
        return;
      }
      rm.closest("[data-biz-row]").remove();
    });
  }
})();
