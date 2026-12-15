/* Setup page: place search, choice, save, reset, optional media widgets. */
(function () {
  "use strict";

  var initial = JSON.parse(document.getElementById("initial-settings").textContent || "{}");
  var chosen = initial.location || null;
  var unitTouched = false, clockTouched = false;

  function $(id) { return document.getElementById(id); }
  function setStatus(id, text, cls) { var e = $(id); e.textContent = text || ""; e.className = "status" + (cls ? " " + cls : ""); }

  function fahrenheitCountries(cc) { return ["US", "BS", "BZ", "KY", "PW", "FM", "MH", "LR"].indexOf(cc) >= 0; }
  function twelveHourCountries(cc) { return ["US", "CA", "AU", "NZ", "PH", "IN", "PK", "EG", "SA", "MX", "CO"].indexOf(cc) >= 0; }

  function applyDefaults(place) {
    var cc = (place.country_code || "").toUpperCase();
    if (!unitTouched) {
      var unit = fahrenheitCountries(cc) ? "fahrenheit" : "celsius";
      document.querySelector('input[name=temperature_unit][value="' + unit + '"]').checked = true;
    }
    if (!clockTouched) {
      var clock = twelveHourCountries(cc) ? "12h" : "24h";
      document.querySelector('input[name=clock_format][value="' + clock + '"]').checked = true;
    }
    var region = $("netflix_region");
    if (region && !region.dataset.touched && cc) { region.value = cc; }
  }

  document.querySelectorAll('input[name=temperature_unit]').forEach(function (i) { i.addEventListener("change", function () { unitTouched = true; }); });
  document.querySelectorAll('input[name=clock_format]').forEach(function (i) { i.addEventListener("change", function () { clockTouched = true; }); });
  var regionInput = $("netflix_region");
  if (regionInput) {
    regionInput.addEventListener("input", function () { regionInput.dataset.touched = "1"; });
  }

  // Orientation preview: the page itself follows the chosen orientation while editing.
  document.querySelectorAll('input[name=orientation]').forEach(function (i) {
    i.addEventListener("change", function () {
      document.body.classList.remove("landscape", "portrait");
      document.body.classList.add(i.value);
    });
  });

  function search() {
    var q = $("place-query").value.trim();
    if (q.length < 2) { setStatus("search-status", "Type at least two characters.", "bad"); return; }
    setStatus("search-status", "Searching…");
    $("place-results").innerHTML = "";
    fetch("/api/geocode?q=" + encodeURIComponent(q))
      .then(function (r) { if (!r.ok) { throw new Error("HTTP " + r.status); } return r.json(); })
      .then(function (data) {
        var results = data.results || [];
        if (!results.length) { setStatus("search-status", "No matching places. Try the city name or a shorter postal code.", "bad"); return; }
        setStatus("search-status", results.length + " match" + (results.length === 1 ? "" : "es") + ". Pick one.");
        results.forEach(function (p) {
          var li = document.createElement("li");
          var b = document.createElement("button");
          b.type = "button";
          b.textContent = p.label + (p.postcodes && p.postcodes.length ? "  (" + p.postcodes.slice(0, 3).join(", ") + ")" : "");
          b.addEventListener("click", function () {
            chosen = { name: p.name, latitude: p.latitude, longitude: p.longitude, timezone: p.timezone,
                       country: p.country, country_code: p.country_code, admin1: p.admin1 };
            document.querySelectorAll("#place-results button").forEach(function (x) { x.classList.remove("selected"); });
            b.classList.add("selected");
            $("chosen-place").innerHTML = "";
            var strong = document.createElement("strong");
            strong.textContent = p.label;
            $("chosen-place").appendChild(document.createTextNode("Chosen: "));
            $("chosen-place").appendChild(strong);
            $("chosen-place").appendChild(document.createTextNode(" (" + p.latitude.toFixed(3) + ", " + p.longitude.toFixed(3) + ", " + p.timezone + ")"));
            applyDefaults(p);
          });
          li.appendChild(b);
          $("place-results").appendChild(li);
        });
      })
      .catch(function (e) { setStatus("search-status", "Place search failed: " + e.message + ". Check the mirror's network.", "bad"); });
  }

  $("search-btn").addEventListener("click", search);
  $("place-query").addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); search(); } });

  function detailMessage(body) {
    if (!body) { return "Request failed"; }
    if (typeof body.detail === "string") { return body.detail; }
    if (Array.isArray(body.detail)) { return body.detail.map(function (d) { return d.msg || JSON.stringify(d); }).join("; "); }
    return "Request failed";
  }

  $("setup-form").addEventListener("submit", function (e) {
    e.preventDefault();
    if (!chosen) { setStatus("save-status", "Search for a place and pick one from the list first.", "bad"); return; }
    var payload = {
      location: chosen,
      temperature_unit: document.querySelector('input[name=temperature_unit]:checked').value,
      clock_format: document.querySelector('input[name=clock_format]:checked').value,
      orientation: document.querySelector('input[name=orientation]:checked').value,
      rotation: parseInt($("rotation").value, 10),
      feeds: $("feeds").value,
      symbols: $("symbols").value,
      spotify_enabled: $("spotify_enabled").checked,
      spotify_client_id: $("spotify_client_id").value.trim(),
      spotify_hide_until_face: $("spotify_hide_until_face").checked,
      youtube_enabled: $("youtube_enabled").checked,
      youtube_channels: $("youtube_channels").value,
      netflix_enabled: $("netflix_enabled").checked,
      netflix_region: $("netflix_region").value.trim().toUpperCase() || "US"
    };
    var ytKey = $("youtube_api_key").value.trim();
    var tmdbKey = $("tmdb_api_key").value.trim();
    if (ytKey) { payload.youtube_api_key = ytKey; }
    if (tmdbKey) { payload.tmdb_api_key = tmdbKey; }
    $("save-btn").disabled = true;
    setStatus("save-status", "Saving…");
    fetch("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, body: j }; }); })
      .then(function (res) {
        if (!res.ok) { throw new Error(detailMessage(res.body)); }
        var rot = res.body.rotation;
        var note = rot && !rot.applied && payload.rotation !== initial.rotation ? " Rotation saved; it applies when the kiosk restarts." : "";
        setStatus("save-status", "Saved." + note, "ok");
        setTimeout(function () { window.location.href = "/"; }, note ? 1800 : 300);
      })
      .catch(function (err) { setStatus("save-status", String(err.message || err), "bad"); $("save-btn").disabled = false; });
  });

  var resetBtn = $("reset-btn");
  if (resetBtn) {
    resetBtn.addEventListener("click", function () {
      if (!window.confirm("Reset the mirror? Location, feeds, symbols, media keys, and display choices will be cleared.")) { return; }
      fetch("/api/reset", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ confirm: "RESET" }) })
        .then(function (r) { if (!r.ok) { throw new Error("Reset failed"); } window.location.href = "/setup"; })
        .catch(function (e) { setStatus("save-status", e.message, "bad"); });
    });
  }

  function wireDisconnect(btnId, url, label) {
    var btn = $(btnId);
    if (!btn) { return; }
    btn.addEventListener("click", function () {
      if (!window.confirm("Remove " + label + " from this mirror?")) { return; }
      fetch(url, { method: "POST" })
        .then(function (r) { if (!r.ok) { throw new Error("Disconnect failed"); } window.location.reload(); })
        .catch(function (e) { setStatus("save-status", e.message, "bad"); });
    });
  }
  wireDisconnect("spotify-disconnect", "/api/spotify/disconnect", "Spotify");
  wireDisconnect("youtube-disconnect", "/api/youtube/disconnect", "the YouTube API key");
  wireDisconnect("netflix-disconnect", "/api/netflix/disconnect", "the TMDB API key");

  // Surface Spotify OAuth result from the loopback callback redirect.
  try {
    var params = new URLSearchParams(window.location.search);
    var spotify = params.get("spotify");
    if (spotify === "connected") {
      setStatus("spotify-setup-status", "Spotify connected.", "ok");
      $("spotify-conn-status").textContent = "Connected";
      var disc = $("spotify-disconnect");
      if (disc) { disc.disabled = false; }
    } else if (spotify === "error") {
      setStatus("spotify-setup-status", "Spotify connect failed: " + (params.get("detail") || "unknown error"), "bad");
    }
  } catch (e) { /* ignore */ }
})();
