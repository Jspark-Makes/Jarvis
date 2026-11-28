/* JARVIS Flight Tracker - browser UI */
const $ = (id) => document.getElementById(id);
let viewer;
let aircraftEntities = new Map();
let aircraftList = [];
let selectedAircraft = null;
let followSelected = false;
let recognition = null;
let listening = false;

function safeNumber(value, digits = 0) {
  return value === null || value === undefined || !Number.isFinite(Number(value)) ? "—" : Number(value).toFixed(digits);
}
function metersToFeet(m) { return m == null ? null : m * 3.28084; }
function msToKnots(ms) { return ms == null ? null : ms * 1.943844; }

function initGlobe() {
  viewer = new Cesium.Viewer("cesiumContainer", {
    animation: false, timeline: false, geocoder: false, homeButton: false,
    sceneModePicker: false, navigationHelpButton: false, baseLayerPicker: false,
    fullscreenButton: false, infoBox: false, selectionIndicator: false,
    shouldAnimate: true,
    // Cesium 1.104+ defaults to a Cesium ion asset that returns 401 without a
    // token, which blanked the globe. Use OpenStreetMap tiles instead: no key.
    imageryProvider: new Cesium.OpenStreetMapImageryProvider({
      url: "https://tile.openstreetmap.org/",
    }),
    terrainProvider: new Cesium.EllipsoidTerrainProvider(),
  });
  viewer.scene.globe.enableLighting = false;
  viewer.scene.globe.baseColor = Cesium.Color.fromCssColorString("#061421");
  viewer.scene.backgroundColor = Cesium.Color.fromCssColorString("#02070c");
  viewer.scene.fog.enabled = true;
  viewer.scene.globe.showGroundAtmosphere = true;
  viewer.camera.setView({ destination: Cesium.Cartesian3.fromDegrees(15, 20, 23000000) });
  viewer.screenSpaceEventHandler.setInputAction((movement) => {
    const picked = viewer.scene.pick(movement.position);
    if (Cesium.defined(picked) && picked.id && picked.id.properties && picked.id.properties.icao24) {
      const id = picked.id.properties.icao24.getValue();
      const ac = aircraftList.find(a => a.icao24 === id);
      if (ac) selectAircraft(ac);
    }
  }, Cesium.ScreenSpaceEventType.LEFT_CLICK);
}

function aircraftPosition(a) {
  const altitude = a.altitude_m == null ? 10000 : Math.max(0, a.altitude_m);
  return Cesium.Cartesian3.fromDegrees(a.longitude, a.latitude, altitude);
}
function updateAircraftOnGlobe(list) {
  const alive = new Set();
  for (const a of list) {
    alive.add(a.icao24);
    let entity = aircraftEntities.get(a.icao24);
    const pos = aircraftPosition(a);
    const labelText = a.callsign || a.icao24;
    const color = a.on_ground ? Cesium.Color.ORANGE : Cesium.Color.fromCssColorString("#35eaff");
    if (!entity) {
      entity = viewer.entities.add({
        position: pos,
        point: { pixelSize: 5, color, outlineColor: Cesium.Color.WHITE.withAlpha(.75), outlineWidth: 1 },
        label: {
          text: labelText, font: "10px Orbitron, sans-serif",
          fillColor: Cesium.Color.fromCssColorString("#bdfaff"),
          outlineColor: Cesium.Color.BLACK, outlineWidth: 2,
          style: Cesium.LabelStyle.FILL_AND_OUTLINE,
          pixelOffset: new Cesium.Cartesian2(7, -7),
          distanceDisplayCondition: new Cesium.DistanceDisplayCondition(0, 4500000),
          scaleByDistance: new Cesium.NearFarScalar(100000, 1, 4500000, .35)
        },
        properties: { icao24: a.icao24 }
      });
      aircraftEntities.set(a.icao24, entity);
    } else {
      entity.position = pos;
      entity.point.color = color;
      entity.label.text = labelText;
    }
  }
  for (const [id, entity] of aircraftEntities.entries()) {
    if (!alive.has(id)) { viewer.entities.remove(entity); aircraftEntities.delete(id); }
  }
}

function selectAircraft(a) {
  selectedAircraft = a;
  $("targetCallsign").textContent = a.callsign || "UNKNOWN CALLSIGN";
  $("targetIcao").textContent = `ICAO24 · ${(a.icao24 || "—").toUpperCase()}`;
  $("targetCountry").textContent = a.country || "—";
  $("targetAltitude").textContent = a.altitude_m == null ? "—" : `${Math.round(metersToFeet(a.altitude_m)).toLocaleString()} FT`;
  $("targetSpeed").textContent = a.velocity_ms == null ? "—" : `${Math.round(msToKnots(a.velocity_ms))} KT`;
  $("targetHeading").textContent = a.heading == null ? "—" : `${Math.round(a.heading)}°`;
  $("targetVertical").textContent = a.vertical_rate_ms == null ? "—" : `${(a.vertical_rate_ms * 196.8504).toFixed(0)} FT/MIN`;
  $("targetPosition").textContent = `${a.latitude.toFixed(3)}, ${a.longitude.toFixed(3)}`;
  $("targetSquawk").textContent = a.squawk || "—";
  $("notice").textContent = `Selected ${a.callsign || a.icao24}. Telemetry is from the latest received state vector.`;
  for (const [id, e] of aircraftEntities.entries()) {
    e.point.pixelSize = id === a.icao24 ? 10 : 5;
    e.point.outlineWidth = id === a.icao24 ? 2 : 1;
  }
}
function renderSearchResults(query = "") {
  const q = query.trim().toLowerCase();
  const matches = aircraftList.filter(a => !q || [a.callsign, a.icao24, a.country].some(v => (v || "").toLowerCase().includes(q))).slice(0, 35);
  const host = $("searchResults");
  host.innerHTML = "";
  if (!matches.length) { host.innerHTML = '<span class="muted">No matching aircraft in the latest feed.</span>'; return; }
  for (const a of matches) {
    const item = document.createElement("div");
    item.className = "search-item";
    const alt = a.altitude_m == null ? "ALT —" : `ALT ${Math.round(metersToFeet(a.altitude_m)).toLocaleString()} FT`;
    item.textContent = `${a.callsign || a.icao24} · ${alt}`;
    item.title = `${a.country} / ${a.icao24}`;
    item.addEventListener("click", () => {
      selectAircraft(a);
      viewer.camera.flyTo({ destination: Cesium.Cartesian3.fromDegrees(a.longitude, a.latitude, Math.max(250000, (a.altitude_m || 10000) * 12)), duration: 1.5 });
    });
    host.appendChild(item);
  }
}
function updateUI(data) {
  aircraftList = data.aircraft || [];
  updateAircraftOnGlobe(aircraftList);
  $("aircraftCount").textContent = aircraftList.length.toLocaleString();
  $("airborneCount").textContent = aircraftList.filter(a => !a.on_ground).length.toLocaleString();
  $("groundCount").textContent = aircraftList.filter(a => a.on_ground).length.toLocaleString();
  $("telemetry").textContent = `${aircraftList.length.toLocaleString()} CONTACTS`;
  $("connection").textContent = data.error ? "FEED DEGRADED" : "LIVE FEED CONNECTED";
  $("connection").style.color = data.error ? "#ffb76b" : "#b5faff";
  $("notice").textContent = data.error ? `Data feed issue: ${data.error}` : `Feed received ${aircraftList.length} aircraft with valid coordinates.`;
  if (data.updated_at) $("lastUpdate").textContent = `LAST UPDATE: ${new Date(data.updated_at * 1000).toLocaleTimeString()}`;
  renderSearchResults($("searchBox").value);
  if (selectedAircraft) {
    const refreshed = aircraftList.find(a => a.icao24 === selectedAircraft.icao24);
    if (refreshed) selectAircraft(refreshed);
  }
}
async function refreshAircraft() {
  $("refreshButton").textContent = "LOADING…";
  try {
    const response = await fetch("/api/aircraft", { cache: "no-store" });
    const data = await response.json();
    updateUI(data);
  } catch (err) {
    $("connection").textContent = "BACKEND OFFLINE";
    $("notice").textContent = `Cannot reach Python server: ${err.message}`;
  } finally {
    $("refreshButton").textContent = "REFRESH";
  }
}
function resetGlobe() {
  followSelected = false;
  viewer.camera.flyTo({ destination: Cesium.Cartesian3.fromDegrees(15, 20, 23000000), duration: 1.8 });
}
function followAircraft() {
  if (!selectedAircraft) { $("notice").textContent = "Select an aircraft first."; return; }
  const a = selectedAircraft;
  followSelected = true;
  viewer.camera.flyTo({ destination: Cesium.Cartesian3.fromDegrees(a.longitude, a.latitude, Math.max(180000, (a.altitude_m || 10000) * 9)), duration: 1.5 });
}
function speak(text) {
  if (!("speechSynthesis" in window)) return;
  window.speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(text);
  utterance.rate = 1.0; utterance.pitch = .85;
  window.speechSynthesis.speak(utterance);
}
function handleVoiceCommand(raw) {
  const command = raw.toLowerCase().trim();
  $("voiceHint").textContent = `Heard: “${raw}”`;
  if (command.includes("reset") || command.includes("home globe") || command.includes("global view")) {
    resetGlobe(); speak("Global view restored."); return;
  }
  if (command.includes("zoom in")) { viewer.camera.zoomIn(1000000); speak("Zooming in."); return; }
  if (command.includes("zoom out")) { viewer.camera.zoomOut(1000000); speak("Zooming out."); return; }
  if (command.includes("follow") || command.includes("track selected")) { followAircraft(); speak(selectedAircraft ? `Following ${selectedAircraft.callsign}.` : "Select an aircraft first."); return; }
  let query = command.replace(/^(hey jarvis|jarvis|search for|search|find|track)\s*/g, "").trim();
  if (query) {
    $("searchBox").value = query;
    renderSearchResults(query);
    const found = aircraftList.find(a => [a.callsign, a.icao24, a.country].some(v => (v || "").toLowerCase().includes(query)));
    if (found) {
      selectAircraft(found);
      viewer.camera.flyTo({ destination: Cesium.Cartesian3.fromDegrees(found.longitude, found.latitude, Math.max(250000, (found.altitude_m || 10000) * 12)), duration: 1.5 });
      speak(`Aircraft found. ${found.callsign || found.icao24}.`);
    } else speak(`No aircraft matching ${query} found in the current feed.`);
  } else {
    speak("Command not recognized. Try search Emirates, zoom in, or reset globe.");
  }
}
function setupVoice() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) {
    $("voiceStatus").textContent = "VOICE NOT SUPPORTED";
    $("voiceHint").textContent = "Use Chrome or Edge on desktop for speech recognition.";
    $("voiceButton").disabled = true;
    return;
  }
  recognition = new SR();
  recognition.lang = "en-US";
  recognition.continuous = true;
  recognition.interimResults = false;
  recognition.onresult = event => {
    const result = event.results[event.results.length - 1];
    if (result && result[0]) handleVoiceCommand(result[0].transcript);
  };
  recognition.onerror = event => {
    $("voiceHint").textContent = `Microphone status: ${event.error}. Check browser permissions.`;
  };
  recognition.onend = () => {
    if (listening) { try { recognition.start(); } catch (_) { } }
    else {
      $("voiceStatus").textContent = "VOICE STANDBY";
      $("voiceIndicator").style.color = "var(--cyan)";
      $("voiceButton").textContent = "START LISTENING";
    }
  };
  $("voiceButton").addEventListener("click", () => {
    if (!listening) {
      listening = true;
      $("voiceStatus").textContent = "LISTENING";
      $("voiceIndicator").style.color = "#4cff9a";
      $("voiceButton").textContent = "STOP LISTENING";
      $("voiceHint").textContent = "Listening for a flight command…";
      try { recognition.start(); } catch (_) { }
    } else {
      listening = false;
      recognition.stop();
      $("voiceStatus").textContent = "VOICE STANDBY";
      $("voiceIndicator").style.color = "var(--cyan)";
      $("voiceButton").textContent = "START LISTENING";
    }
  });
}
function tickClock() {
  $("clock").textContent = new Date().toISOString().slice(11, 19) + " UTC";
}

window.addEventListener("DOMContentLoaded", () => {
  // The globe is optional: if Cesium fails to initialize, the dashboard, the
  // aircraft counts and the search must still work. Previously a globe error
  // aborted this handler and the data feed never started.
  try {
    initGlobe();
  } catch (err) {
    console.error("Globe failed to initialize:", err);
    $("telemetry").textContent = "GLOBE OFFLINE";
    $("notice").textContent = `3D globe unavailable (${err.message}). Live aircraft data still loads.`;
  }
  setupVoice();
  $("searchBox").addEventListener("input", e => renderSearchResults(e.target.value));
  $("refreshButton").addEventListener("click", refreshAircraft);
  $("resetButton").addEventListener("click", resetGlobe);
  $("followButton").addEventListener("click", followAircraft);
  tickClock(); setInterval(tickClock, 1000);
  refreshAircraft(); setInterval(refreshAircraft, 20000);
});
