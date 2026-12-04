/* Small page behaviours. Event delegation + htmx:load so everything survives boosted swaps. */
(function () {
  "use strict";

  // Active state for navigation that lives outside #page.
  function markNav() {
    var path = location.pathname;
    document.querySelectorAll("[data-nav] a[data-match], .nav--secondary a[data-match]").forEach(function (a) {
      var m = a.getAttribute("data-match");
      var hit = a.hasAttribute("data-exact") ? path === m : path.indexOf(m) === 0;
      if (hit) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    });
  }

  // Under-18 fields only show when "I'm under 18" is ticked.
  function syncMinor(scope) {
    (scope || document).querySelectorAll("[data-minor-form]").forEach(function (form) {
      var box = form.querySelector('input[name="is_minor"]');
      var fields = form.querySelector("[data-minor-fields]");
      if (box && fields) fields.hidden = !box.checked;
    });
  }

  // Video form: show the YouTube link or the file input depending on the source.
  function syncVideo(scope) {
    (scope || document).querySelectorAll("[data-video-form]").forEach(function (form) {
      var checked = form.querySelector('input[name="source"]:checked');
      var source = checked ? checked.value : "youtube";
      var yt = form.querySelector('[name="youtube_url"]');
      var file = form.querySelector('[name="video_file"]');
      if (yt) yt.closest(".field").hidden = source !== "youtube";
      if (file) file.closest(".field").hidden = source !== "upload";
    });
  }

  // Live vote total (the server recomputes it; this is only for the buyer's eyes).
  function syncVote(scope) {
    (scope || document).querySelectorAll("[data-vote-form]").forEach(function (form) {
      var price = parseFloat(form.getAttribute("data-price")) || 0;
      var input = form.querySelector("[data-vote-count]");
      var out = form.querySelector("[data-vote-total]");
      if (!input || !out) return;
      var n = Math.max(0, parseInt(input.value, 10) || 0);
      out.textContent = "GHS " + (n * price).toFixed(2);
    });
  }

  // Page header tint from the hero image (Spotify/Deezer style colour wash).
  function tintPage() {
    var page = document.getElementById("page");
    var img = page && page.querySelector("img[data-tint-src]");
    if (img && window.stunninTint) window.stunninTint(img, function (c) { page.style.setProperty("--tint", c); });
  }

  // Topbar turns solid once the page scrolls under it.
  function onScroll() {
    var bar = document.querySelector(".topbar");
    if (bar) bar.classList.toggle("is-stuck", window.scrollY > 24);
  }
  window.addEventListener("scroll", onScroll, { passive: true });

  function onLoad(scope) {
    markNav();
    tintPage();
    onScroll();
    syncMinor(scope);
    syncVideo(scope);
    syncVote(scope);
  }

  document.addEventListener("change", function (e) {
    if (e.target.name === "is_minor") syncMinor();
    if (e.target.name === "source") syncVideo();
  });
  document.addEventListener("input", function (e) {
    if (e.target.hasAttribute && e.target.hasAttribute("data-vote-count")) syncVote();
  });

  document.addEventListener("click", function (e) {
    var hist = e.target.closest("[data-history]");
    if (hist) { if (hist.getAttribute("data-history") === "back") history.back(); else history.forward(); return; }
    // Support presets fill the amount field.
    var preset = e.target.closest("[data-preset]");
    if (preset) {
      var input = preset.form && preset.form.querySelector('[name="amount"]');
      if (input) { input.value = preset.getAttribute("data-preset"); input.focus(); }
      return;
    }
    // YouTube facade: load the (heavy) iframe only when asked.
    var yt = e.target.closest(".yt__btn");
    if (yt) {
      var wrap = yt.closest("[data-yt]");
      var id = wrap.getAttribute("data-yt");
      var iframe = document.createElement("iframe");
      iframe.src = "https://www.youtube-nocookie.com/embed/" + encodeURIComponent(id) + "?autoplay=1&rel=0";
      iframe.title = "YouTube video";
      iframe.allow = "autoplay; encrypted-media; picture-in-picture; fullscreen";
      iframe.allowFullscreen = true;
      wrap.replaceChildren(iframe);
      document.dispatchEvent(new CustomEvent("stunnin:video-start"));
    }
  });

  document.addEventListener("submit", function (e) {
    var form = e.target;
    var msg = form.getAttribute && form.getAttribute("data-confirm");
    if (msg && !window.confirm(msg)) { e.preventDefault(); return; }
    if (form.hasAttribute("data-upload-form")) {
      var note = form.querySelector("[data-upload-note]");
      if (note) note.hidden = false;
      var btn = form.querySelector('button[type="submit"]');
      if (btn) { btn.disabled = true; }
    }
  });

  document.addEventListener("htmx:load", function (e) { onLoad(e.target); });
  document.addEventListener("htmx:afterSettle", markNav);
  window.addEventListener("popstate", function () { setTimeout(markNav, 0); });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", function () { onLoad(); });
  else onLoad();
})();
