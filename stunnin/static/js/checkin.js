/* Door check-in: camera QR scanning with html5-qrcode, results via HTMX. */
(function () {
  "use strict";
  if (window.__stunninCheckin) return; // already wired up by an earlier boosted visit
  window.__stunninCheckin = true;
  var scanner = null;
  var lastCode = "", lastAt = 0;

  function root() { return document.querySelector("[data-checkin]"); }

  function submit(code) {
    var el = root();
    if (!el || !window.htmx) return;
    var now = Date.now();
    if (code === lastCode && now - lastAt < 3000) return; // same ticket still in front of the camera
    lastCode = code; lastAt = now;
    htmx.ajax("POST", el.getAttribute("data-scan-url"), {
      target: "#checkin-result", select: "#checkin-result", swap: "outerHTML", values: { code: code }
    });
    if (navigator.vibrate) navigator.vibrate(80);
  }

  function start() {
    if (!window.Html5Qrcode) { alert("The scanner didn't load. Type the code instead."); return; }
    scanner = new Html5Qrcode("qr-reader");
    scanner.start({ facingMode: "environment" }, { fps: 10, qrbox: { width: 240, height: 240 } }, submit, function () {})
      .then(function () {
        document.querySelector("[data-scan-start]").hidden = true;
        document.querySelector("[data-scan-stop]").hidden = false;
      })
      .catch(function () {
        alert("We couldn't open the camera. Allow camera access in your browser settings, or type the code.");
      });
  }

  function stop() {
    if (!scanner) return;
    scanner.stop().finally(function () {
      scanner.clear();
      scanner = null;
      var s = document.querySelector("[data-scan-start]"), t = document.querySelector("[data-scan-stop]");
      if (s) s.hidden = false;
      if (t) t.hidden = true;
    });
  }

  document.addEventListener("click", function (e) {
    if (e.target.closest("[data-scan-start]")) start();
    if (e.target.closest("[data-scan-stop]")) stop();
  });
  // Leaving the page through a boosted link: release the camera.
  document.addEventListener("htmx:beforeSwap", function (e) {
    if (scanner && e.detail.target && e.detail.target.id === "page") stop();
  });
})();
