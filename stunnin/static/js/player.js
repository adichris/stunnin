/* Stunnin persistent player. Lives outside #page, so HTMX page swaps never stop the music.
   Markup contract: [data-play] holds JSON {id,title,artist,artistUrl,url,cover,srcLow,srcHigh,duration,lyrics}.
   A [data-queue] ancestor means "play this list from here". [data-play-all] plays its queue from the top,
   [data-play-shuffle] plays it shuffled. */
(function () {
  "use strict";

  var COUNT_AFTER = 30;
  var root, np, audio, els = {};
  var state = {
    queue: [], order: [], pos: -1, lite: true, listened: 0, lastTime: 0, beaconSent: false, seeking: false,
    shuffle: false, repeat: "off", lyricsFor: null, panel: "art"
  };

  function all(sel) { return Array.prototype.slice.call(document.querySelectorAll(sel)); }
  function fmt(sec) {
    sec = Math.max(0, Math.floor(sec || 0));
    var m = Math.floor(sec / 60), s = sec % 60;
    return m + ":" + (s < 10 ? "0" : "") + s;
  }
  function parse(el) {
    try { return JSON.parse(el.getAttribute("data-play")); } catch (e) { return null; }
  }
  function store(key, value) {
    try { if (value === undefined) return localStorage.getItem(key); localStorage.setItem(key, value); } catch (e) { return null; }
  }
  function csrf() { return document.body.getAttribute("data-csrf") || ""; }
  function current() { return state.pos < 0 ? null : state.queue[state.order[state.pos]] || null; }
  function setText(sel, text) { all(sel).forEach(function (el) { el.textContent = text; }); }
  function setHref(sel, href) { all(sel).forEach(function (el) { el.href = href || "#"; }); }

  /* Average colour of an image, darkened, for page/sheet tints. Same-origin images only. */
  function tintOf(img, cb) {
    function run() {
      try {
        var c = document.createElement("canvas"); c.width = c.height = 16;
        var ctx = c.getContext("2d", { willReadFrequently: true });
        ctx.drawImage(img, 0, 0, 16, 16);
        var d = ctx.getImageData(0, 0, 16, 16).data, r = 0, g = 0, b = 0, n = 0;
        for (var i = 0; i < d.length; i += 4) {
          var max = Math.max(d[i], d[i + 1], d[i + 2]), min = Math.min(d[i], d[i + 1], d[i + 2]);
          var w = 1 + (max - min) / 32; // favour colourful pixels over greys
          r += d[i] * w; g += d[i + 1] * w; b += d[i + 2] * w; n += w;
        }
        r /= n; g /= n; b /= n;
        var k = Math.min(1, 150 / Math.max(r, g, b, 1)); // keep it dark enough for white text
        cb("rgb(" + Math.round(r * k) + "," + Math.round(g * k) + "," + Math.round(b * k) + ")");
      } catch (e) { /* cross-origin or not decoded */ }
    }
    if (!img) return;
    if (img.complete && img.naturalWidth) run(); else img.addEventListener("load", run, { once: true });
  }
  window.stunninTint = tintOf;

  function init() {
    root = document.getElementById("player");
    np = document.getElementById("now-playing");
    if (!root) return;
    audio = new Audio();
    audio.preload = "none";
    els.seek = all("[data-player-seek], [data-np-seek]");
    els.lite = root.querySelector("[data-player-lite]");
    els.volume = root.querySelector("[data-player-volume]");
    els.volumeFill = root.querySelector("[data-player-volume-fill]");
    els.live = document.getElementById("player-live");

    var saved = store("stunnin-lite");
    state.lite = saved === null ? document.body.getAttribute("data-lite") !== "0" : saved === "1";
    els.lite.checked = state.lite;
    state.shuffle = store("stunnin-shuffle") === "1";
    state.repeat = store("stunnin-repeat") || "off";
    paintModes();

    var vol = parseFloat(store("stunnin-volume"));
    if (!isNaN(vol)) { audio.volume = vol; els.volume.value = Math.round(vol * 100); }
    paintVolume();

    document.addEventListener("click", onDocumentClick);
    els.seek.forEach(function (input) {
      input.addEventListener("input", function () {
        state.seeking = true;
        if (audio.duration) {
          var t = input.value / 1000 * audio.duration;
          setText("[data-player-current], [data-np-current]", fmt(t));
          paintProgress(input.value / 10);
        }
      });
      input.addEventListener("change", function () {
        if (audio.duration) audio.currentTime = input.value / 1000 * audio.duration;
        state.seeking = false;
      });
    });
    els.volume.addEventListener("input", function () {
      audio.volume = els.volume.value / 100;
      store("stunnin-volume", String(audio.volume));
      paintVolume();
    });
    els.lite.addEventListener("change", onLiteChange);

    audio.addEventListener("play", onPlaying);
    audio.addEventListener("playing", onPlaying);
    audio.addEventListener("pause", onPaused);
    audio.addEventListener("waiting", function () { root.classList.remove("is-playing"); });
    audio.addEventListener("ended", onEnded);
    audio.addEventListener("timeupdate", onTime);
    audio.addEventListener("loadedmetadata", function () { setText("[data-player-total], [data-np-total]", fmt(audio.duration)); });
    audio.addEventListener("error", function () {
      if (!audio.src) return;
      announce("This song can't play right now. Reload the page and try again.");
      onPaused();
    });

    // Pause the music when a video starts, and pause videos when music starts.
    document.addEventListener("play", function (e) {
      if (e.target && e.target.tagName === "VIDEO") audio.pause();
    }, true);
    document.addEventListener("stunnin:video-start", function () { audio.pause(); });

    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && np && !np.hidden) { closeSheet(); return; }
      if (e.code !== "Space" && e.key !== " ") return;
      var t = e.target;
      var tag = t && t.tagName;
      if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT|BUTTON|A|VIDEO|SUMMARY)$/.test(tag))) return;
      if (!current()) return;
      e.preventDefault();
      toggle();
    });

    document.addEventListener("htmx:afterSettle", highlight);
    document.addEventListener("htmx:beforeRequest", function () { if (np && !np.hidden) closeSheet(); });
    setupMediaSession();
  }

  function onDocumentClick(e) {
    var t = e.target;
    if (t.closest("[data-player-toggle]")) { toggle(); return; }
    if (t.closest("[data-player-prev]")) { prev(); return; }
    if (t.closest("[data-player-next]")) { next(); return; }
    if (t.closest("[data-player-shuffle]")) { setShuffle(!state.shuffle); return; }
    if (t.closest("[data-player-repeat]")) { cycleRepeat(); return; }
    if (t.closest("[data-player-open]")) { openSheet("art"); return; }
    if (t.closest("[data-player-close]")) { closeSheet(); return; }
    var panelBtn = t.closest("[data-player-panel]");
    if (panelBtn) { openSheet(panelBtn.getAttribute("data-player-panel")); return; }
    var tab = t.closest("[data-np-tab]");
    if (tab) { showPane(tab.getAttribute("data-np-tab")); return; }
    var qItem = t.closest("[data-queue-pos]");
    if (qItem) { load(parseInt(qItem.getAttribute("data-queue-pos"), 10), true); return; }

    var allBtn = t.closest("[data-play-all], [data-play-shuffle]");
    if (allBtn) {
      var queueEl = allBtn.closest("[data-queue]");
      var first = queueEl && queueEl.querySelector("[data-play]");
      if (!first) return;
      e.preventDefault();
      var cur = current();
      // Big play button on a list that's already playing: pause/resume instead of restarting.
      if (allBtn.hasAttribute("data-play-all") && cur && queueEl.querySelector('[data-track="' + cur.id + '"]') && !allBtn.hasAttribute("data-play-shuffle")) {
        toggle(); return;
      }
      if (allBtn.hasAttribute("data-play-shuffle")) setShuffle(true);
      playFrom(first, allBtn.hasAttribute("data-play-shuffle"));
      return;
    }
    var btn = t.closest("[data-play]");
    if (!btn) return;
    e.preventDefault();
    var item = parse(btn);
    if (!item) return;
    var playing = current();
    if (btn.hasAttribute("data-open-lyrics")) {
      if (!playing || playing.id !== item.id) playFrom(btn, false);
      openSheet("lyrics");
      return;
    }
    if (playing && playing.id === item.id) { toggle(); return; }
    playFrom(btn, false);
  }

  function buildOrder(startIndex, randomStart) {
    var order = state.queue.map(function (_, i) { return i; });
    if (state.shuffle) {
      for (var i = order.length - 1; i > 0; i--) {
        var j = Math.floor(Math.random() * (i + 1)); var tmp = order[i]; order[i] = order[j]; order[j] = tmp;
      }
      if (!randomStart) { // keep the clicked song first
        order.splice(order.indexOf(startIndex), 1);
        order.unshift(startIndex);
      }
    }
    state.order = order;
    return state.shuffle ? 0 : startIndex;
  }

  function playFrom(btn, randomStart) {
    var item = parse(btn);
    var queueEl = btn.closest("[data-queue]");
    var items = [item];
    if (queueEl) {
      var seen = {};
      items = [];
      queueEl.querySelectorAll("[data-play]").forEach(function (el) {
        var it = parse(el);
        if (it && !seen[it.id]) { seen[it.id] = true; items.push(it); }
      });
    }
    var idx = 0;
    for (var i = 0; i < items.length; i++) { if (items[i].id === item.id) { idx = i; break; } }
    state.queue = items;
    load(buildOrder(idx, randomStart), true);
  }

  function load(pos, autoplay) {
    if (pos < 0 || pos >= state.order.length) return;
    state.pos = pos;
    state.listened = 0;
    state.lastTime = 0;
    state.beaconSent = false;
    var item = current();
    audio.src = state.lite ? item.srcLow : item.srcHigh;
    setText("[data-player-title], [data-np-title]", item.title);
    setHref("[data-player-title], [data-np-title]", item.url);
    setText("[data-player-artist], [data-np-artist]", item.artist);
    setHref("[data-player-artist], [data-np-artist]", item.artistUrl);
    all("[data-player-cover], [data-np-cover]").forEach(function (img) {
      if (item.cover) { img.src = item.cover; } else { img.removeAttribute("src"); }
    });
    if (item.cover) {
      tintOf(root.querySelector("[data-player-cover]"), function (c) {
        root.style.setProperty("--np-tint", c);
        if (np) np.style.setProperty("--np-tint", c);
      });
    }
    setText("[data-player-current], [data-np-current]", "0:00");
    setText("[data-player-total], [data-np-total]", fmt(item.duration));
    els.seek.forEach(function (s) { s.value = 0; });
    paintProgress(0);
    root.hidden = false;
    document.body.classList.add("has-player");
    updateButtons();
    announce("Now playing: " + item.title + " by " + item.artist);
    updateMediaSession(item);
    highlight();
    renderQueue();
    if (np && !np.hidden && state.panel === "lyrics") loadLyrics();
    if (autoplay) {
      var p = audio.play();
      if (p && p.catch) p.catch(function () { onPaused(); });
    }
  }

  function toggle() {
    if (!current()) return;
    if (audio.paused) { audio.play().catch(function () {}); } else { audio.pause(); }
  }
  function next(auto) {
    if (state.pos < state.order.length - 1) { load(state.pos + 1, true); return true; }
    if (state.repeat === "all" && state.order.length) {
      if (state.shuffle) buildOrder(0, true);
      load(0, true); return true;
    }
    if (!auto) announce("End of the list");
    return false;
  }
  function prev() {
    if (audio.currentTime > 4 || state.pos === 0) { audio.currentTime = 0; return; }
    load(state.pos - 1, true);
  }

  function setShuffle(on) {
    var cur = current();
    state.shuffle = on;
    store("stunnin-shuffle", on ? "1" : "0");
    if (cur) {
      var idx = state.queue.indexOf(cur);
      state.pos = buildOrder(idx, false);
      if (!on) state.pos = idx;
      renderQueue();
      updateButtons();
    }
    paintModes();
    announce(on ? "Shuffle on" : "Shuffle off");
  }
  function cycleRepeat() {
    state.repeat = state.repeat === "off" ? "all" : state.repeat === "all" ? "one" : "off";
    store("stunnin-repeat", state.repeat);
    paintModes();
    announce(state.repeat === "off" ? "Repeat off" : state.repeat === "all" ? "Repeat all" : "Repeat this song");
  }
  function paintModes() {
    all("[data-player-shuffle]").forEach(function (b) { b.setAttribute("aria-pressed", state.shuffle ? "true" : "false"); });
    all("[data-player-repeat]").forEach(function (b) {
      b.setAttribute("aria-pressed", state.repeat !== "off" ? "true" : "false");
      b.classList.toggle("is-one", state.repeat === "one");
      b.setAttribute("aria-label", state.repeat === "one" ? "Repeat this song" : state.repeat === "all" ? "Repeat all" : "Repeat");
    });
  }

  function onPlaying() {
    root.classList.add("is-playing");
    if (np) np.classList.add("is-playing");
    setToggle(true);
    document.querySelectorAll("video").forEach(function (v) { if (!v.paused) v.pause(); });
    if ("mediaSession" in navigator) navigator.mediaSession.playbackState = "playing";
    highlight();
  }
  function onPaused() {
    root.classList.remove("is-playing");
    if (np) np.classList.remove("is-playing");
    setToggle(false);
    if ("mediaSession" in navigator) navigator.mediaSession.playbackState = "paused";
    highlight();
  }
  function onEnded() {
    sendBeacon(true);
    if (state.repeat === "one") { state.listened = 0; state.beaconSent = false; audio.currentTime = 0; audio.play().catch(function () {}); return; }
    if (!next(true)) onPaused();
  }
  function onTime() {
    var t = audio.currentTime;
    var delta = t - state.lastTime;
    if (delta > 0 && delta < 2.5) state.listened += delta; // only real listening counts, not seeks
    state.lastTime = t;
    if (!state.beaconSent && state.listened >= COUNT_AFTER) sendBeacon(false);
    if (!state.seeking && audio.duration) {
      var v = Math.round(t / audio.duration * 1000);
      els.seek.forEach(function (s) { s.value = v; });
      setText("[data-player-current], [data-np-current]", fmt(t));
      paintProgress(t / audio.duration * 100);
    }
  }
  function paintProgress(pct) {
    all("[data-player-progress], [data-np-progress]").forEach(function (el) { el.style.width = pct + "%"; });
  }
  function paintVolume() { if (els.volumeFill) els.volumeFill.style.width = els.volume.value + "%"; }

  function setToggle(playing) {
    all("[data-player-toggle]").forEach(function (b) {
      b.setAttribute("aria-label", playing ? "Pause" : "Play");
      b.querySelector("use").setAttribute("href", playing ? "#i-pause" : "#i-play");
    });
  }
  function updateButtons() {
    var atEnd = state.pos >= state.order.length - 1 && state.repeat !== "all";
    all("[data-player-next]").forEach(function (b) { b.disabled = atEnd; });
  }
  function announce(text) { if (els.live) els.live.textContent = text; }

  /* ---------- Now Playing sheet */
  function openSheet(panel) {
    if (!np || !current()) return;
    np.hidden = false;
    document.documentElement.classList.add("np-open");
    requestAnimationFrame(function () { np.classList.add("is-open"); });
    showPane(panel || "art");
    var close = np.querySelector("[data-player-close]");
    if (close) close.focus();
  }
  function closeSheet() {
    if (!np) return;
    np.classList.remove("is-open");
    document.documentElement.classList.remove("np-open");
    setTimeout(function () { if (!np.classList.contains("is-open")) np.hidden = true; }, 250);
  }
  function showPane(name) {
    state.panel = name;
    np.querySelectorAll("[data-np-tab]").forEach(function (t) { t.setAttribute("aria-selected", t.getAttribute("data-np-tab") === name ? "true" : "false"); });
    np.querySelectorAll("[data-np-pane]").forEach(function (p) {
      // On wide screens the cover stays visible beside lyrics/queue.
      var keep = p.getAttribute("data-np-pane") === "art" && name !== "art";
      p.hidden = p.getAttribute("data-np-pane") !== name && !keep;
      p.classList.toggle("is-side", keep);
    });
    np.setAttribute("data-pane", name);
    if (name === "lyrics") loadLyrics();
    if (name === "queue") renderQueue();
  }

  function loadLyrics() {
    var item = current();
    var box = np && np.querySelector("[data-np-lyrics]");
    if (!item || !box || state.lyricsFor === item.id) return;
    state.lyricsFor = item.id;
    if (!item.lyrics) { box.innerHTML = '<p class="lyrics-view__empty">No lyrics for this song yet.</p>'; return; }
    box.innerHTML = '<p class="lyrics-view__empty">Loading lyrics…</p>';
    fetch(item.lyrics, { credentials: "same-origin" })
      .then(function (r) { if (!r.ok) throw new Error(); return r.json(); })
      .then(function (data) {
        if (!current() || current().id !== data.id) return;
        box.replaceChildren();
        data.lines.forEach(function (line) {
          var p = document.createElement("p");
          p.className = line ? "lyrics-view__line" : "lyrics-view__gap";
          p.textContent = line;
          box.appendChild(p);
        });
      })
      .catch(function () { state.lyricsFor = null; box.innerHTML = '<p class="lyrics-view__empty">We couldn\'t load the lyrics.</p>'; });
  }

  function renderQueue() {
    var list = np && np.querySelector("[data-np-queue]");
    if (!list) return;
    list.replaceChildren();
    state.order.forEach(function (qi, pos) {
      var it = state.queue[qi];
      var li = document.createElement("li");
      li.className = "queue__item" + (pos === state.pos ? " is-current" : "") + (pos < state.pos ? " is-past" : "");
      var b = document.createElement("button");
      b.type = "button";
      b.setAttribute("data-queue-pos", pos);
      var img = document.createElement(it.cover ? "img" : "span");
      if (it.cover) { img.src = it.cover; img.alt = ""; img.width = 44; img.height = 44; img.loading = "lazy"; }
      img.className = "queue__cover";
      var text = document.createElement("span"); text.className = "queue__text";
      var t1 = document.createElement("span"); t1.className = "queue__title"; t1.textContent = it.title;
      var t2 = document.createElement("span"); t2.className = "queue__artist"; t2.textContent = it.artist;
      text.append(t1, t2);
      var d = document.createElement("span"); d.className = "queue__time num"; d.textContent = it.duration ? fmt(it.duration) : "";
      b.append(img, text, d);
      li.appendChild(b);
      list.appendChild(li);
    });
  }

  function sendBeacon(ended) {
    var item = current();
    if (!item || state.beaconSent) return;
    state.beaconSent = true;
    var data = new FormData();
    data.append("track", item.id);
    data.append("seconds", Math.round(state.listened));
    data.append("quality", state.lite ? "low" : "high");
    data.append("ended", ended ? "1" : "0");
    data.append("csrfmiddlewaretoken", csrf());
    var url = document.body.getAttribute("data-plays-url");
    if (navigator.sendBeacon) { navigator.sendBeacon(url, data); }
    else { fetch(url, { method: "POST", body: data, credentials: "same-origin", keepalive: true }); }
  }

  function onLiteChange() {
    state.lite = els.lite.checked;
    store("stunnin-lite", state.lite ? "1" : "0");
    if (document.body.getAttribute("data-auth") === "1") {
      var data = new FormData();
      data.append("enabled", state.lite ? "1" : "0");
      fetch(document.body.getAttribute("data-lite-url"), {
        method: "POST", body: data, credentials: "same-origin", headers: { "X-CSRFToken": csrf() }
      }).catch(function () {});
    }
    var item = current();
    if (item) {
      var at = audio.currentTime, playing = !audio.paused;
      audio.src = state.lite ? item.srcLow : item.srcHigh;
      state.lastTime = at;
      audio.addEventListener("loadedmetadata", function once() {
        audio.removeEventListener("loadedmetadata", once);
        audio.currentTime = at;
        if (playing) audio.play().catch(function () {});
      });
      audio.load();
    }
    announce(state.lite ? "Lite mode on" : "Lite mode off, playing in HD");
  }

  function highlight() {
    var item = current();
    var playingId = item ? String(item.id) : null;
    var isPlaying = !audio.paused;
    document.querySelectorAll("[data-track]").forEach(function (el) {
      var match = playingId !== null && el.getAttribute("data-track") === playingId;
      el.classList.toggle("is-current", match);
      el.classList.toggle("is-playing", match && isPlaying);
      if (el.hasAttribute("data-play")) el.setAttribute("aria-pressed", match && isPlaying ? "true" : "false");
    });
    // Big "play all" buttons show pause while their list is playing.
    document.querySelectorAll("[data-play-all]").forEach(function (b) {
      var q = b.closest("[data-queue]");
      var mine = playingId !== null && q && q.querySelector('[data-track="' + playingId + '"]');
      var use = b.querySelector("use");
      b.classList.toggle("is-playing", !!(mine && isPlaying));
      if (use) use.setAttribute("href", mine && isPlaying ? "#i-pause" : "#i-play");
    });
    if (np) renderQueueMarks();
  }
  function renderQueueMarks() {
    np.querySelectorAll("[data-queue-pos]").forEach(function (b) {
      var pos = parseInt(b.getAttribute("data-queue-pos"), 10);
      b.parentNode.classList.toggle("is-current", pos === state.pos);
      b.parentNode.classList.toggle("is-past", pos < state.pos);
    });
  }

  function setupMediaSession() {
    if (!("mediaSession" in navigator)) return;
    var ms = navigator.mediaSession;
    try {
      ms.setActionHandler("play", function () { audio.play(); });
      ms.setActionHandler("pause", function () { audio.pause(); });
      ms.setActionHandler("previoustrack", prev);
      ms.setActionHandler("nexttrack", function () { next(); });
      ms.setActionHandler("seekto", function (d) { if (d.seekTime != null) audio.currentTime = d.seekTime; });
    } catch (e) { /* some actions unsupported */ }
  }
  function updateMediaSession(item) {
    if (!("mediaSession" in navigator) || !window.MediaMetadata) return;
    var art = item.cover ? [{ src: new URL(item.cover, location.href).href, sizes: "300x300", type: "image/jpeg" }] : [];
    navigator.mediaSession.metadata = new MediaMetadata({ title: item.title, artist: item.artist, album: "Stunnin", artwork: art });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();
