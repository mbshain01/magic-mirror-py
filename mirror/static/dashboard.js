/* Dashboard behaviour: clock in the chosen timezone, weather, scrolling news, scrolling quotes.
   Polls /api/state; the server decides when to refresh the outside sources. */
(function () {
  "use strict";

  var body = document.body;
  var clockFormat = body.dataset.clock === "12h" ? "12h" : "24h";
  var tz = body.dataset.timezone && body.dataset.timezone !== "auto" ? body.dataset.timezone : undefined;
  var POLL_MS = 30 * 1000;
  var lastSettingsKey = null;

  function $(id) { return document.getElementById(id); }

  // ---------------------------------------------------------------- clock

  function safeFormat(opts) {
    try { return new Intl.DateTimeFormat("en-US", Object.assign({ timeZone: tz }, opts)); }
    catch (e) { return new Intl.DateTimeFormat("en-US", opts); }
  }
  var timeFmt = safeFormat(clockFormat === "12h"
    ? { hour: "numeric", minute: "2-digit", hour12: true }
    : { hour: "2-digit", minute: "2-digit", hour12: false });
  var dateFmt = safeFormat({ weekday: "long", month: "long", day: "numeric" });

  function tickClock() {
    var now = new Date();
    var parts = timeFmt.formatToParts(now);
    var text = "", ampm = "";
    parts.forEach(function (p) {
      if (p.type === "dayPeriod") { ampm = p.value; } else { text += p.value; }
    });
    text = text.trim();
    if (clockFormat === "24h" && text.indexOf("24:") === 0) { text = "00:" + text.slice(3); }
    $("time").innerHTML = "";
    $("time").appendChild(document.createTextNode(text));
    if (ampm) {
      var s = document.createElement("span");
      s.className = "ampm";
      s.textContent = ampm;
      $("time").appendChild(s);
    }
    $("date").textContent = dateFmt.format(now);
  }

  // ---------------------------------------------------------------- helpers

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) { e.className = cls; }
    if (text !== undefined && text !== null) { e.textContent = String(text); }
    return e;
  }

  function round(v) { return (v === null || v === undefined) ? "--" : String(Math.round(v)); }

  function staleText(block, what) {
    if (!block) { return ""; }
    if (!block.ok) { return what + " unavailable" + (block.error ? " (" + shortError(block.error) + ")" : ""); }
    if (block.stale) {
      var mins = block.age_seconds !== null ? Math.round(block.age_seconds / 60) : null;
      return what + " may be out of date" + (mins !== null ? " (updated " + mins + " min ago)" : "");
    }
    return "";
  }

  function shortError(msg) {
    var i = msg.indexOf(":");
    return i > 0 ? msg.slice(0, i) : msg;
  }

  function dayName(iso) {
    var d = new Date(iso + "T12:00:00");
    return new Intl.DateTimeFormat("en-US", { weekday: "short" }).format(d);
  }

  // ---------------------------------------------------------------- weather

  function renderWeather(block) {
    var status = $("weather-status");
    status.textContent = staleText(block, "Weather");
    if (!block || !block.data) {
      $("temp").textContent = "--";
      $("summary").textContent = "Waiting for weather";
      return;
    }
    var w = block.data, c = w.current;
    $("temp").textContent = round(c.temperature) + w.temperature_symbol;
    $("summary").textContent = c.summary;
    $("feels").textContent = "Feels like " + round(c.apparent) + w.temperature_symbol +
      (c.humidity !== null && c.humidity !== undefined ? "  ·  " + round(c.humidity) + "% humidity" : "");
    $("wind").textContent = (c.wind !== null && c.wind !== undefined) ? "Wind " + round(c.wind) + " " + w.wind_symbol : "";
    var list = $("forecast");
    list.innerHTML = "";
    (w.daily || []).forEach(function (d, i) {
      var li = el("li");
      li.appendChild(el("div", "day", i === 0 ? "Today" : dayName(d.date)));
      li.appendChild(el("div", "fc-summary", d.summary));
      var hl = el("div", "hl");
      hl.appendChild(document.createTextNode(round(d.high) + "° "));
      hl.appendChild(el("span", "lo", round(d.low) + "°"));
      li.appendChild(hl);
      list.appendChild(li);
    });
  }

  // ---------------------------------------------------------------- news ticker

  var newsAnim = null;

  function renderNews(block, feedsConfigured) {
    var status = $("news-status");
    var list = $("headlines");
    status.textContent = staleText(block, "News");
    var headlines = (block && block.data && block.data.headlines) || [];
    var key = JSON.stringify(headlines.map(function (h) { return h.title; }));
    if (list.dataset.key === key) { return; }
    list.dataset.key = key;
    if (newsAnim) { cancelAnimationFrame(newsAnim); newsAnim = null; }
    list.style.transform = "translateY(0)";
    list.innerHTML = "";
    if (!feedsConfigured) {
      list.appendChild(el("li", "empty", "No news feeds configured. Open settings to add feed URLs."));
      return;
    }
    if (!headlines.length) {
      list.appendChild(el("li", "empty", block && !block.ok ? "Headlines unavailable right now." : "No headlines yet."));
      return;
    }
    headlines.forEach(function (h) {
      var li = el("li");
      li.appendChild(el("span", "src", h.source));
      li.appendChild(document.createTextNode(h.title));
      list.appendChild(li);
    });
    startVerticalScroll(list);
  }

  function startVerticalScroll(list) {
    var win = list.parentElement;
    // Duplicate the items so the loop is seamless when the list is taller than the window.
    var original = Array.prototype.slice.call(list.children);
    var speed = 0.35; // px per frame at 60 fps, scaled by font size below
    var offset = 0, last = null, paused = 0;

    function ensureCopies() {
      var winH = win.clientHeight;
      if (list.scrollHeight <= winH) { return false; }
      while (list.scrollHeight < winH * 2 + 40) {
        original.forEach(function (li) { list.appendChild(li.cloneNode(true)); });
      }
      return true;
    }

    function loopHeight() {
      // Height of one full copy of the original items.
      var h = 0;
      for (var i = 0; i < original.length; i++) { h += list.children[i].offsetHeight; }
      return h;
    }

    function frame(ts) {
      if (last === null) { last = ts; }
      var dt = Math.min(ts - last, 100);
      last = ts;
      if (paused > 0) { paused -= dt; }
      else {
        var px = speed * (dt / 16.7) * (parseFloat(getComputedStyle(body).fontSize) / 16);
        offset += px;
        var h = loopHeight();
        if (h > 0 && offset >= h) { offset -= h; }
        list.style.transform = "translateY(" + (-offset) + "px)";
      }
      newsAnim = requestAnimationFrame(frame);
    }

    // Wait a frame so layout is settled before measuring.
    requestAnimationFrame(function () {
      if (!ensureCopies()) { list.style.transform = "translateY(0)"; return; }
      paused = 4000; // hold the first screen briefly before scrolling
      newsAnim = requestAnimationFrame(frame);
    });
  }

  // ---------------------------------------------------------------- stocks ticker

  var stocksAnim = null;

  function renderStocks(block, symbolsConfigured) {
    var status = $("stocks-status");
    var strip = $("quotes");
    status.textContent = staleText(block, "Quotes");
    var quotes = (block && block.data && block.data.quotes) || [];
    var key = JSON.stringify(quotes);
    if (strip.dataset.key === key) { return; }
    strip.dataset.key = key;
    if (stocksAnim) { cancelAnimationFrame(stocksAnim); stocksAnim = null; }
    strip.style.transform = "translateX(0)";
    strip.innerHTML = "";
    if (!symbolsConfigured) {
      strip.appendChild(el("span", "empty", "No stock symbols configured."));
      return;
    }
    if (!quotes.length) {
      strip.appendChild(el("span", "empty", block && !block.ok ? "Quotes unavailable right now." : "No quotes yet."));
      return;
    }
    quotes.forEach(function (q) { strip.appendChild(quoteEl(q)); });
    startHorizontalScroll(strip);
  }

  function quoteEl(q) {
    var s = el("span", "quote");
    s.appendChild(el("span", "sym", q.symbol));
    s.appendChild(el("span", "price", q.price.toFixed(2) + (q.currency ? " " + q.currency : "")));
    if (q.change !== null && q.change !== undefined) {
      var cls = q.change > 0 ? "up" : (q.change < 0 ? "down" : "flat");
      var arrow = q.change > 0 ? "▲" : (q.change < 0 ? "▼" : "•");
      var txt = " " + arrow + " " + (q.change > 0 ? "+" : "") + q.change.toFixed(2) +
        (q.change_percent !== null && q.change_percent !== undefined ? " (" + (q.change_percent > 0 ? "+" : "") + q.change_percent.toFixed(2) + "%)" : "");
      s.appendChild(el("span", "chg " + cls, txt));
    }
    return s;
  }

  function startHorizontalScroll(strip) {
    var win = strip.parentElement;
    var original = Array.prototype.slice.call(strip.children);
    var speed = 0.6;
    var offset = 0, last = null;

    function frame(ts) {
      if (last === null) { last = ts; }
      var dt = Math.min(ts - last, 100);
      last = ts;
      var px = speed * (dt / 16.7) * (parseFloat(getComputedStyle(body).fontSize) / 16);
      offset += px;
      var oneCopy = 0;
      for (var i = 0; i < original.length; i++) { oneCopy += strip.children[i].offsetWidth + parseFloat(getComputedStyle(strip.children[i]).marginRight || 0); }
      if (oneCopy > 0 && offset >= oneCopy) { offset -= oneCopy; }
      strip.style.transform = "translateX(" + (-offset) + "px)";
      stocksAnim = requestAnimationFrame(frame);
    }

    requestAnimationFrame(function () {
      if (strip.scrollWidth <= win.clientWidth) { return; } // everything fits; no need to scroll
      while (strip.scrollWidth < win.clientWidth * 2 + 200) {
        original.forEach(function (q) { strip.appendChild(q.cloneNode(true)); });
      }
      stocksAnim = requestAnimationFrame(frame);
    });
  }

  // ---------------------------------------------------------------- polling

  function settingsKey(s) {
    return JSON.stringify([
      s.orientation, s.clock_format, s.temperature_unit, s.location, s.feeds, s.symbols,
      s.faces_enabled, s.camera_device, s.face_threshold
    ]);
  }

  // Presence hook for media widgets (PR #1 spotify_hide_until_face):
  // when that setting is true, hide private panels unless presence.recognized.
  // window.mirrorPresenceAllowsPrivate(presence) is the shared gate.
  window.mirrorPresenceAllowsPrivate = function (presence) {
    return !!(presence && presence.recognized);
  };

  function renderGreeting(presence, settings) {
    var block = $("greeting-block");
    var elg = $("greeting");
    if (!settings.faces_enabled) {
      block.hidden = true;
      elg.textContent = "";
      return;
    }
    if (presence && presence.status === "recognized" && presence.user_name) {
      block.hidden = false;
      elg.textContent = "Hello, " + presence.user_name;
      return;
    }
    if (presence && presence.status === "unknown") {
      block.hidden = false;
      elg.textContent = "Hello";
      return;
    }
    block.hidden = true;
    elg.textContent = "";
  }

  function renderEnrollment(enrollment) {
    var block = $("enroll-block");
    if (!enrollment || !enrollment.active) {
      block.hidden = true;
      return;
    }
    block.hidden = false;
    $("enroll-prompt").textContent = enrollment.prompt || enrollment.message || "Stand in view";
    var detail = "Step " + (enrollment.step_index + 1) + " of " + enrollment.total_steps;
    if (enrollment.frames_needed) {
      detail += " · " + enrollment.frames_captured + "/" + enrollment.frames_needed + " frames";
    }
    if (enrollment.message && enrollment.message !== enrollment.prompt) {
      detail += " · " + enrollment.message;
    }
    $("enroll-detail").textContent = detail;
  }

  function poll() {
    fetch("/api/state", { cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(function (state) {
        var s = state.settings;
        if (!s.configured) { window.location.href = "/setup"; return; }
        var key = settingsKey(s);
        if (lastSettingsKey !== null && key !== lastSettingsKey) { window.location.reload(); return; }
        lastSettingsKey = key;
        $("place").textContent = s.location ? s.location.label : "";
        renderWeather(state.weather);
        renderNews(state.news, s.feeds && s.feeds.length > 0);
        renderStocks(state.stocks, s.symbols && s.symbols.length > 0);
        renderGreeting(state.presence, s);
        renderEnrollment(state.enrollment);
        // Expose latest presence for optional media-widget gating after PR #1 merges.
        window.mirrorPresence = state.presence || null;
      })
      .catch(function () {
        $("weather-status").textContent = "Mirror service not responding; retrying";
      });
  }

  tickClock();
  setInterval(tickClock, 1000);
  poll();
  setInterval(poll, POLL_MS);
  window.addEventListener("resize", function () {
    $("headlines").dataset.key = "";
    $("quotes").dataset.key = "";
    poll();
  });
})();
