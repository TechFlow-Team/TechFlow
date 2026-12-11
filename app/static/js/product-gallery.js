"use strict";

document.querySelectorAll("[data-product-gallery]").forEach((gallery) => {
  const main = gallery.querySelector("[data-gallery-main]");
  const photos = Array.from(gallery.querySelectorAll("[data-gallery-photo]"));
  photos.forEach((photo) => {
    photo.addEventListener("click", () => {
      main.src = photo.dataset.galleryPhoto;
      photos.forEach((item) => {
        const active = item === photo;
        item.classList.toggle("is-active", active);
        item.setAttribute("aria-pressed", String(active));
      });
    });
  });
});
