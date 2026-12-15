/* Setup page: place search, choice, save, reset. */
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
  }

  document.querySelectorAll('input[name=temperature_unit]').forEach(function (i) { i.addEventListener("change", function () { unitTouched = true; }); });
  document.querySelectorAll('input[name=clock_format]').forEach(function (i) { i.addEventListener("change", function () { clockTouched = true; }); });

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
      faces_enabled: $("faces_enabled").checked,
      camera_device: $("camera_device").value,
      camera_mirror: $("camera_mirror").checked,
      camera_position: $("camera_position").value,
      face_threshold: parseFloat($("face_threshold").value),
      presence_timeout_seconds: parseFloat($("presence_timeout_seconds").value),
      face_process_fps: parseFloat($("face_process_fps").value)
    };
    $("save-btn").disabled = true;
    setStatus("save-status", "Saving…");
    fetch("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) })
      .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, body: j }; }); })
      .then(function (res) {
        if (!res.ok) { throw new Error(res.body.detail || "Save failed"); }
        var rot = res.body.rotation;
        var note = rot && !rot.applied && payload.rotation !== initial.rotation ? " Rotation saved; it applies when the kiosk restarts." : "";
        setStatus("save-status", "Saved." + note, "ok");
        setTimeout(function () { window.location.href = "/"; }, note ? 1800 : 300);
      })
      .catch(function (err) { setStatus("save-status", String(err.message || err), "bad"); $("save-btn").disabled = false; });
  });

  function renderFaceUsers(users) {
    var list = $("face-users");
    if (!list) { return; }
    list.innerHTML = "";
    if (!users || !users.length) {
      var empty = document.createElement("li");
      empty.className = "empty";
      empty.textContent = "No one enrolled yet.";
      list.appendChild(empty);
      return;
    }
    users.forEach(function (u) {
      var li = document.createElement("li");
      li.dataset.id = u.id;
      var name = document.createElement("span");
      name.className = "face-name";
      name.textContent = u.name;
      var meta = document.createElement("span");
      meta.className = "muted";
      meta.textContent = "(" + u.embedding_count + " embeddings)";
      var rename = document.createElement("button");
      rename.type = "button";
      rename.className = "face-rename";
      rename.dataset.id = u.id;
      rename.textContent = "Rename";
      var del = document.createElement("button");
      del.type = "button";
      del.className = "face-delete";
      del.dataset.id = u.id;
      del.textContent = "Delete";
      li.appendChild(name);
      li.appendChild(meta);
      li.appendChild(rename);
      li.appendChild(del);
      list.appendChild(li);
    });
  }

  function refreshFaces() {
    return fetch("/api/faces", { cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        renderFaceUsers(data.users || []);
        var en = data.enrollment || {};
        if (en.active) {
          setStatus("enroll-status", en.message || en.prompt || "Enrollment in progress…");
          $("enroll-cancel").disabled = false;
          $("enroll-start").disabled = true;
        } else if (en.status === "complete") {
          setStatus("enroll-status", en.message || "Enrollment complete.", "ok");
          $("enroll-cancel").disabled = true;
          $("enroll-start").disabled = false;
        } else {
          $("enroll-cancel").disabled = true;
          $("enroll-start").disabled = false;
        }
        return data;
      });
  }

  var enrollPoll = null;
  function startEnrollPoll() {
    if (enrollPoll) { return; }
    enrollPoll = setInterval(function () {
      refreshFaces().then(function (data) {
        if (!data.enrollment || !data.enrollment.active) {
          clearInterval(enrollPoll);
          enrollPoll = null;
        }
      }).catch(function () {});
    }, 800);
  }

  if ($("enroll-start")) {
    $("enroll-start").addEventListener("click", function () {
      var name = $("enroll-name").value.trim();
      if (!name) { setStatus("enroll-status", "Enter a name first.", "bad"); return; }
      fetch("/api/faces/enroll/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: name })
      })
        .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, body: j }; }); })
        .then(function (res) {
          if (!res.ok) { throw new Error(res.body.detail || "Could not start enrollment"); }
          setStatus("enroll-status", "Follow the prompts on the mirror screen.");
          $("enroll-cancel").disabled = false;
          $("enroll-start").disabled = true;
          startEnrollPoll();
          // Open the dashboard so the guided prompts are visible on the mirror.
          window.open("/", "_blank");
        })
        .catch(function (err) { setStatus("enroll-status", String(err.message || err), "bad"); });
    });
    $("enroll-cancel").addEventListener("click", function () {
      fetch("/api/faces/enroll/cancel", { method: "POST" })
        .then(function () { setStatus("enroll-status", "Enrollment cancelled."); refreshFaces(); })
        .catch(function (e) { setStatus("enroll-status", e.message, "bad"); });
    });
  }

  var faceUsers = $("face-users");
  if (faceUsers) {
    faceUsers.addEventListener("click", function (e) {
      var t = e.target;
      if (!t || !t.dataset) { return; }
      if (t.classList.contains("face-delete")) {
        if (!window.confirm("Delete this person and their face embeddings?")) { return; }
        fetch("/api/faces/users/" + encodeURIComponent(t.dataset.id), { method: "DELETE" })
          .then(function (r) { if (!r.ok) { throw new Error("Delete failed"); } return r.json(); })
          .then(function (data) { renderFaceUsers(data.users || []); setStatus("enroll-status", "Deleted.", "ok"); })
          .catch(function (err) { setStatus("enroll-status", err.message, "bad"); });
      }
      if (t.classList.contains("face-rename")) {
        var next = window.prompt("New name");
        if (!next) { return; }
        fetch("/api/faces/users/" + encodeURIComponent(t.dataset.id), {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name: next })
        })
          .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, body: j }; }); })
          .then(function (res) {
            if (!res.ok) { throw new Error(res.body.detail || "Rename failed"); }
            refreshFaces();
            setStatus("enroll-status", "Renamed.", "ok");
          })
          .catch(function (err) { setStatus("enroll-status", err.message, "bad"); });
      }
    });
  }

  var facesReset = $("faces-reset-btn");
  if (facesReset) {
    facesReset.addEventListener("click", function () {
      if (!window.confirm("Delete every enrolled face? Weather and other settings stay.")) { return; }
      fetch("/api/faces/reset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirm: "FACES" })
      })
        .then(function (r) { if (!r.ok) { throw new Error("Reset faces failed"); } return r.json(); })
        .then(function () { renderFaceUsers([]); setStatus("enroll-status", "All faces cleared.", "ok"); })
        .catch(function (err) { setStatus("enroll-status", err.message, "bad"); });
    });
  }

  var resetBtn = $("reset-btn");
  if (resetBtn) {
    resetBtn.addEventListener("click", function () {
      if (!window.confirm("Reset the mirror? Location, feeds, symbols, faces, and display choices will be cleared.")) { return; }
      fetch("/api/reset", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ confirm: "RESET" }) })
        .then(function (r) { if (!r.ok) { throw new Error("Reset failed"); } window.location.href = "/setup"; })
        .catch(function (e) { setStatus("save-status", e.message, "bad"); });
    });
  }
})();
