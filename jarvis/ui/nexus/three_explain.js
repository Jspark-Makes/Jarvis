const $ = (selector) => document.querySelector(selector);
const api = (method, data) => window.jarvisApi(method, data);
let THREE = null;
const state = {
  scene: null, camera: null, renderer: null, root: null, raf: 0,
  rendererPromise: null, active: false, lastFrame: 0, elapsed: 0, raycaster: null,
  mixer: null,
  pointer: null, parts: new Map(), selected: null,
  step: 0, explode: 0, xray: false, isolated: false, playing: true,
  section: false, sectionPlane: null,
  target: null, cameraGoal: null, focusGoal: null,
  drag: null, speech: false, labelEls: new Map(), quality: "medium",
};

function setError(message) {
  $("#ex3dAnswer").textContent = message;
  $("#ex3dProvider").textContent = "SCENE ERROR";
}

function setBusy(busy, label) {
  $("#ex3dGenerate").disabled = busy;
  $("#ex3dGenerate").textContent = busy ? "BUILDING…" : "BUILD SCENE";
  if (label) $("#ex3dProvider").textContent = label;
}

async function initRenderer() {
  const host = $("#ex3dCanvas");
  if (!host || state.renderer) return !!state.renderer;
  if (state.rendererPromise) return state.rendererPromise;
  state.rendererPromise = (async () => {
  try {
    THREE = await import("./vendor/three.module.min.js");
    state.raycaster = new THREE.Raycaster();
    state.pointer = new THREE.Vector2();
    state.target = new THREE.Vector3();
    state.scene = new THREE.Scene();
    state.camera = new THREE.PerspectiveCamera(42, 1, 0.1, 100);
    state.camera.position.set(0, 0, 10);
    state.scene.add(new THREE.HemisphereLight(0xbdeeff, 0x111927, 2.0));
    const key = new THREE.DirectionalLight(0xffffff, 3.2);
    key.position.set(-4, 6, 8);
    state.scene.add(key);
    const fill = new THREE.PointLight(0x24c8ff, 8, 24);
    fill.position.set(4, -2, 5);
    state.scene.add(fill);
    state.renderer = new THREE.WebGLRenderer({ alpha: true, antialias: true, powerPreference: "low-power" });
    state.renderer.outputColorSpace = THREE.SRGBColorSpace;
    state.renderer.setClearColor(0x000000, 0);
    state.renderer.localClippingEnabled = true;
    state.sectionPlane = new THREE.Plane(new THREE.Vector3(1, 0, 0), 0);
    host.appendChild(state.renderer.domElement);
    resize();
    new ResizeObserver(resize).observe($("#ex3dViewport"));
    bindControls();
    return true;
  } catch (error) {
    setError(`3D rendering is unavailable: ${error.message || error}`);
    return false;
  }
  })();
  const ready = await state.rendererPromise;
  state.rendererPromise = null;
  return ready;
}

function resize() {
  if (!state.renderer || !state.camera) return;
  const viewport = $("#ex3dViewport");
  if (!viewport) return;
  const bounds = viewport.getBoundingClientRect();
  if (bounds.width < 2 || bounds.height < 2) return;
  const ratio = state.quality === "low" ? 1 : state.quality === "high" ? 1.6 : 1.25;
  state.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, ratio));
  state.renderer.setSize(bounds.width, bounds.height, false);
  state.camera.aspect = bounds.width / bounds.height;
  state.camera.updateProjectionMatrix();
  state.renderer.render(state.scene, state.camera);
}

function makeGear(teeth) {
  const shape = new THREE.Shape();
  const count = teeth * 4;
  for (let i = 0; i < count; i++) {
    const phase = i % 4;
    const radius = phase === 1 || phase === 2 ? 1 : 0.82;
    const angle = (i / count) * Math.PI * 2;
    const x = Math.cos(angle) * radius;
    const y = Math.sin(angle) * radius;
    if (i === 0) shape.moveTo(x, y);
    else shape.lineTo(x, y);
  }
  shape.closePath();
  const geometry = new THREE.ExtrudeGeometry(shape, {
    depth: 0.2, bevelEnabled: false, curveSegments: 3, steps: 1,
  });
  geometry.translate(0, 0, -0.1);
  return geometry;
}

function makeGeometry(part) {
  const detail = state.quality === "low" ? 16 : state.quality === "high" ? 40 : 24;
  switch (part.geometry) {
    case "sphere": return new THREE.SphereGeometry(1, detail, Math.max(8, detail >> 1));
    case "box": return new THREE.BoxGeometry(1, 1, 1);
    case "cylinder": return new THREE.CylinderGeometry(1, 1, 1, detail);
    case "torus": return new THREE.TorusGeometry(1, 0.13, 8, detail);
    case "gear": return makeGear(part.teeth);
    default: throw new Error(`Unsupported geometry: ${part.geometry}`);
  }
}

function removeModel() {
  if (state.root) state.scene.remove(state.root);
  state.mixer?.stopAllAction();
  state.mixer = null;
  const geometries = new Set();
  const materials = new Set();
  const textures = new Set();
  if (state.root) {
    state.root.traverse((node) => {
      if (node.geometry) geometries.add(node.geometry);
      if (node.material) {
        for (const material of Array.isArray(node.material) ? node.material : [node.material]) {
          materials.add(material);
          for (const value of Object.values(material)) {
            if (value?.isTexture) textures.add(value);
          }
        }
      }
    });
  }
  geometries.forEach((geometry) => geometry.dispose());
  materials.forEach((material) => material.dispose());
  textures.forEach((texture) => texture.dispose());
  state.root = null;
  state.parts.clear();
  state.labelEls.clear();
  $("#ex3dLabels").replaceChildren();
  $("#ex3dLeaders").replaceChildren();
  $("#ex3dParts").replaceChildren();
}

function materialsOf(object) {
  const result = [];
  object.traverse((node) => {
    if (node.isMesh && node.material) {
      result.push(...(Array.isArray(node.material) ? node.material : [node.material]));
    }
  });
  return result;
}

function validateEmbeddedResources(documentData) {
  for (const resource of [...(documentData.buffers || []), ...(documentData.images || [])]) {
    if (resource.uri && !resource.uri.startsWith("data:")) {
      throw new Error("External model resources are blocked. Choose a self-contained glTF or GLB file.");
    }
  }
}

async function buildModel(scene) {
  if (!await initRenderer()) return;
  removeModel();
  state.root = new THREE.Group();
  state.scene.add(state.root);
  for (const part of scene.objects) {
    const group = new THREE.Group();
    group.position.fromArray(part.position);
    group.scale.fromArray(part.scale);
    group.userData.basePosition = group.position.clone();
    group.userData.part = part;
    group.userData.rotationSpeed = part.rotation_speed || 0;
    group.userData.baseOpacity = part.opacity == null ? 1 : part.opacity;
    group.userData.baseColor = part.color;
    group.userData.pulseSpeed = part.pulse_speed || 0;
    group.userData.pulsePhase = part.pulse_phase || 0;
    const material = new THREE.MeshStandardMaterial({
      color: part.color, metalness: part.geometry === "gear" ? 0.38 : 0.12,
      roughness: part.geometry === "gear" ? 0.34 : 0.48,
      transparent: group.userData.baseOpacity < 1,
      opacity: group.userData.baseOpacity,
      depthWrite: group.userData.baseOpacity >= 1,
      clippingPlanes: state.section ? [state.sectionPlane] : [],
    });
    material.userData.ex3dBaseOpacity = group.userData.baseOpacity;
    const mesh = new THREE.Mesh(makeGeometry(part), material);
    if (part.geometry === "cylinder") mesh.rotation.x = Math.PI / 2;
    mesh.userData.partId = part.id;
    mesh.castShadow = false;
    mesh.receiveShadow = false;
    group.add(mesh);
    state.root.add(group);
    state.parts.set(part.id, group);
    const label = document.createElement("span");
    label.className = "ex3d-label";
    label.textContent = part.name;
    $("#ex3dLabels").appendChild(label);
    state.labelEls.set(part.id, label);
  }
  $("#ex3dTopic").textContent = scene.topic;
  $("#ex3dSource").textContent = scene.notes;
  $("#ex3dEmpty").hidden = true;
  $("#ex3dPartCount").textContent = String(scene.objects.length);
  $("#ex3dParts").replaceChildren();
  for (const part of scene.objects) addPartRow(part);
  state.sceneData = scene;
  state.step = 0;
  state.explode = 0;
  state.xray = false;
  state.section = false;
  state.isolated = false;
  state.selected = null;
  state.playing = true;
  $("#ex3dPlay").textContent = "PAUSE";
  $("#ex3dXray").classList.remove("active");
  $("#ex3dSection").classList.remove("active");
  $("#ex3dExplode").classList.remove("active");
  $("#ex3dIsolate").classList.remove("active");
  cameraTo(new THREE.Vector3(0, 0, Math.max(7, scene.objects.length > 10 ? 11 : 9)), new THREE.Vector3());
  showStep(0, false);
  setSelected(scene.objects[0].id);
  startLoop();
}

function addPartRow(part) {
  const row = document.createElement("div");
  row.className = "ex3d-part-row";
  const select = document.createElement("button");
  select.className = "ex3d-part-select";
  select.textContent = part.name;
  select.addEventListener("click", () => selectPart(part.id));
  const hide = document.createElement("button");
  hide.className = "ex3d-part-hide";
  hide.type = "button";
  hide.textContent = "HIDE";
  hide.title = `Toggle visibility of ${part.name}`;
  hide.setAttribute("aria-label", hide.title);
  hide.addEventListener("click", () => {
    const obj = state.parts.get(part.id);
    if (!obj) return;
    obj.visible = !obj.visible;
    hide.textContent = obj.visible ? "HIDE" : "SHOW";
    hide.classList.toggle("hidden", !obj.visible);
    requestFrame();
  });
  row.append(select, hide);
  row.dataset.partId = part.id;
  $("#ex3dParts").appendChild(row);
}

function setSelected(id) {
  const group = state.parts.get(id);
  if (!group) return;
  state.selected = id;
  const part = group.userData.part;
  $("#ex3dPartName").textContent = part.name;
  $("#ex3dPartDescription").textContent = part.description;
  $("#ex3dAnswer").textContent = "";
  document.querySelectorAll(".ex3d-part-row").forEach((row) => row.classList.toggle("selected", row.dataset.partId === id));
  state.labelEls.forEach((label, partId) => label.classList.toggle("selected", partId === id));
  if (state.isolated) isolateSelected();
  requestFrame();
}

function selectPart(id) {
  setSelected(id);
  const part = state.parts.get(id).userData.part;
  cameraTo(new THREE.Vector3(part.position[0], part.position[1], Math.max(6, state.camera.position.distanceTo(state.target))), new THREE.Vector3(...part.position));
}

function cameraTo(position, target) {
  state.cameraGoal = position;
  state.focusGoal = target;
  requestFrame();
}

function isolateSelected() {
  if (!state.selected) return;
  for (const [id, group] of state.parts) group.visible = id === state.selected;
  document.querySelectorAll(".ex3d-part-row").forEach((row) => {
    const hidden = row.dataset.partId !== state.selected;
    row.querySelector(".ex3d-part-hide").textContent = hidden ? "SHOW" : "HIDE";
    row.querySelector(".ex3d-part-hide").classList.toggle("hidden", hidden);
  });
}

function restore() {
  state.explode = 0;
  state.xray = false;
  state.section = false;
  state.isolated = false;
  for (const group of state.parts.values()) {
    group.visible = true;
    for (const material of materialsOf(group)) {
      const base = material.userData.ex3dBaseOpacity ?? group.userData.baseOpacity ?? 1;
      material.opacity = base;
      material.transparent = base < 1;
      material.depthWrite = base >= 1;
      material.clippingPlanes = [];
    }
  }
  document.querySelectorAll(".ex3d-part-hide").forEach((button) => {
    button.textContent = "HIDE";
    button.classList.remove("hidden");
  });
  $("#ex3dExplode").classList.remove("active");
  $("#ex3dXray").classList.remove("active");
  $("#ex3dSection").classList.remove("active");
  $("#ex3dIsolate").classList.remove("active");
  if (state.sceneData) {
    cameraTo(new THREE.Vector3(0, 0, state.sceneData.objects.length > 10 ? 11 : 9), new THREE.Vector3());
  }
}

function showStep(index, moveCamera = true) {
  const steps = state.sceneData?.steps || [];
  if (!steps.length) return;
  state.step = (index + steps.length) % steps.length;
  const step = steps[state.step];
  $("#ex3dStepTitle").textContent = `${String(state.step + 1).padStart(2, "0")} / ${String(steps.length).padStart(2, "0")} · ${step.title}`;
  $("#ex3dStepText").textContent = step.text;
  $("#ex3dStepDots").replaceChildren();
  steps.forEach((item, i) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `ex3d-step-dot${i === state.step ? " on" : ""}`;
    button.title = `${i + 1}. ${item.title}`;
    button.setAttribute("aria-label", button.title);
    button.addEventListener("click", () => showStep(i));
    $("#ex3dStepDots").appendChild(button);
  });
  if (step.focus && state.parts.has(step.focus)) setSelected(step.focus);
  if (moveCamera) cameraTo(new THREE.Vector3(...step.camera), new THREE.Vector3(...(state.parts.get(step.focus)?.userData.part.position || [0, 0, 0])));
}

function setXray(enabled) {
  state.xray = enabled;
  for (const group of state.parts.values()) {
    for (const material of materialsOf(group)) {
      const base = material.userData.ex3dBaseOpacity ?? group.userData.baseOpacity ?? 1;
      material.opacity = enabled ? Math.min(base, 0.23) : base;
      material.transparent = enabled || base < 1;
      material.depthWrite = !material.transparent;
    }
  }
  $("#ex3dXray").classList.toggle("active", enabled);
  requestFrame();
}

function setSection(enabled) {
  state.section = enabled;
  for (const group of state.parts.values()) {
    for (const material of materialsOf(group)) {
      material.clippingPlanes = enabled ? [state.sectionPlane] : [];
    }
  }
  $("#ex3dSection").classList.toggle("active", enabled);
  requestFrame();
}

function toggleExplode() {
  state.explode = state.explode > 0.5 ? 0 : 1;
  $("#ex3dExplode").classList.toggle("active", state.explode > 0);
  requestFrame();
}

function updateLabels() {
  const bounds = $("#ex3dViewport").getBoundingClientRect();
  const svg = $("#ex3dLeaders");
  svg.setAttribute("viewBox", `0 0 ${bounds.width} ${bounds.height}`);
  svg.replaceChildren();
  const entries = [];
  for (const [id, group] of state.parts) {
    const label = state.labelEls.get(id);
    if (!label || !group.visible) {
      if (label) label.hidden = true;
      continue;
    }
    const point = group.getWorldPosition(new THREE.Vector3()).project(state.camera);
    if (point.z < -1 || point.z > 1 || Math.abs(point.x) > 1.15 || Math.abs(point.y) > 1.15) {
      label.hidden = true;
      continue;
    }
    label.hidden = false;
    entries.push({
      id, label,
      x: (point.x * 0.5 + 0.5) * bounds.width,
      y: (-point.y * 0.5 + 0.5) * bounds.height,
      width: Math.min(132, Math.max(52, label.textContent.length * 4.7 + 12)),
      height: 18,
    });
  }
  const placed = [];
  entries.sort((a, b) => a.y - b.y || a.x - b.x);
  for (const entry of entries) {
    let x = entry.x + (entry.x < bounds.width / 2 ? 28 : -28);
    x = THREE.MathUtils.clamp(x, entry.width / 2 + 5, bounds.width - entry.width / 2 - 5);
    let y = entry.y - 22;
    for (let attempt = 0; attempt < 18; attempt++) {
      const overlap = placed.find((other) =>
        Math.abs(other.x - x) < (other.width + entry.width) / 2 + 4
        && Math.abs(other.y - y) < (other.height + entry.height) / 2 + 3);
      if (!overlap) break;
      y = y - entry.height - 4 > 14 ? y - entry.height - 4 : y + entry.height + 4;
    }
    y = THREE.MathUtils.clamp(y, entry.height / 2 + 4, bounds.height - entry.height / 2 - 18);
    entry.label.style.left = `${x}px`;
    entry.label.style.top = `${y}px`;
    placed.push({ x, y, width: entry.width, height: entry.height });
    const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
    line.setAttribute("x1", String(entry.x));
    line.setAttribute("y1", String(entry.y));
    line.setAttribute("x2", String(x));
    line.setAttribute("y2", String(y));
    line.setAttribute("class", `ex3d-leader${entry.id === state.selected ? " selected" : ""}`);
    svg.appendChild(line);
  }
}
if (state.playing && state.mixer) {
  state.mixer.update(dt);
  moving = true;
}

function frame(now) {
  state.raf = 0;
  if (!state.active || document.hidden || !$("#page-explain3d").classList.contains("on")) return;
  const dt = Math.min(0.05, Math.max(0, (now - (state.lastFrame || now)) / 1000));
  state.lastFrame = now;
  state.elapsed += dt;
  let moving = false;
  const blend = 1 - Math.exp(-7 * dt);
  if (state.cameraGoal) {
    state.camera.position.lerp(state.cameraGoal, blend);
    if (state.camera.position.distanceTo(state.cameraGoal) < 0.03) {
      state.camera.position.copy(state.cameraGoal);
      state.cameraGoal = null;
    } else moving = true;
  }
  if (state.focusGoal) {
    state.target.lerp(state.focusGoal, blend);
    if (state.target.distanceTo(state.focusGoal) < 0.03) {
      state.target.copy(state.focusGoal);
      state.focusGoal = null;
    } else moving = true;
  }
  for (const [id, group] of state.parts) {
    const base = group.userData.basePosition;
    const outward = base.clone();
    if (outward.lengthSq() < 0.001) outward.set(0, 1, 0);
    outward.normalize();
    const positionGoal = base.clone().addScaledVector(
      outward, state.explode * 0.9 * (group.userData.explodeScale || 1));
    group.position.lerp(positionGoal, blend);
    if (group.position.distanceTo(positionGoal) > 0.01) moving = true;
    if (state.playing && group.userData.rotationSpeed) {
      group.rotation.z += group.userData.rotationSpeed * dt;
      moving = true;
    }
    const materials = materialsOf(group);
    for (const material of materials) {
      if (!material.emissive) continue;
      material.emissive.set(id === state.selected ? 0x063142 : 0x000000);
    }
    if (state.playing && group.userData.pulseSpeed) {
      const phase = (state.elapsed * group.userData.pulseSpeed + group.userData.pulsePhase) % 1;
      const distance = Math.min(phase, 1 - phase);
      for (const material of materials) {
        if (!material.emissive) continue;
        material.emissive.set(id === state.selected ? 0x063142 : 0x0b7890);
        material.emissiveIntensity = id === state.selected ? 0.65 : Math.max(0, 1 - distance / 0.12) * 1.8;
      }
      moving = true;
    } else {
      for (const material of materials) {
        if (material.emissive) material.emissiveIntensity = id === state.selected ? 0.65 : 0;
      }
    }
  }
  const direction = state.camera.position.clone().sub(state.target);
  state.camera.position.copy(state.target).add(direction);
  state.camera.lookAt(state.target);
  state.renderer.render(state.scene, state.camera);
  updateLabels();
  if (moving) state.raf = requestAnimationFrame(frame);
  else state.lastFrame = 0;
}

function requestFrame() {
  if (state.active && !state.raf && !document.hidden
      && $("#page-explain3d").classList.contains("on")) {
    state.raf = requestAnimationFrame(frame);
  }
}

async function startLoop() {
  if (!await initRenderer()) return;
  if (!state.renderer || state.raf || !$("#page-explain3d").classList.contains("on")) return;
  state.active = true;
  state.lastFrame = 0;
  requestFrame();
}

function stopLoop() {
  state.active = false;
  if (state.raf) cancelAnimationFrame(state.raf);
  state.raf = 0;
}

function bindControls() {
  const viewport = $("#ex3dViewport");
  viewport.addEventListener("pointerdown", (event) => {
    if (event.target.closest(".ex3d-actions") || !state.root) return;
    viewport.setPointerCapture(event.pointerId);
    state.drag = { x: event.clientX, y: event.clientY, moved: false, button: event.button, shift: event.shiftKey };
  });
  viewport.addEventListener("pointermove", (event) => {
    if (!state.drag) return;
    const dx = event.clientX - state.drag.x;
    const dy = event.clientY - state.drag.y;
    if (Math.abs(dx) + Math.abs(dy) > 3) state.drag.moved = true;
    const offset = state.camera.position.clone().sub(state.target);
    if (state.drag.shift || state.drag.button === 2) {
      const shift = new THREE.Vector3(-dx, dy, 0).multiplyScalar(offset.length() / viewport.clientHeight);
      shift.applyQuaternion(state.camera.quaternion);
      state.target.add(shift);
      state.camera.position.add(shift);
    } else {
      const spherical = new THREE.Spherical().setFromVector3(offset);
      spherical.theta -= dx * 0.006;
      spherical.phi = THREE.MathUtils.clamp(spherical.phi - dy * 0.006, 0.12, Math.PI - 0.12);
      state.camera.position.copy(new THREE.Vector3().setFromSpherical(spherical).add(state.target));
    }
    state.camera.lookAt(state.target);
    state.drag.x = event.clientX;
    state.drag.y = event.clientY;
    state.cameraGoal = null;
    state.focusGoal = null;
  });
  viewport.addEventListener("pointerup", (event) => {
    if (!state.drag) return;
    if (!state.drag.moved && state.root) {
      const rect = viewport.getBoundingClientRect();
      state.pointer.set(((event.clientX - rect.left) / rect.width) * 2 - 1, -((event.clientY - rect.top) / rect.height) * 2 + 1);
      state.raycaster.setFromCamera(state.pointer, state.camera);
      const hits = state.raycaster.intersectObjects([...state.parts.values()], true);
      if (hits.length) selectPart(hits[0].object.userData.partId);
    }
    state.drag = null;
  });
  viewport.addEventListener("pointercancel", () => { state.drag = null; });
  viewport.addEventListener("contextmenu", (event) => event.preventDefault());
  viewport.addEventListener("wheel", (event) => {
    if (!state.root) return;
    event.preventDefault();
    const offset = state.camera.position.clone().sub(state.target);
    offset.multiplyScalar(event.deltaY > 0 ? 1.09 : 0.91);
    offset.setLength(THREE.MathUtils.clamp(offset.length(), 3, 22));
    state.camera.position.copy(state.target).add(offset);
    state.cameraGoal = null;
  }, { passive: false });
  document.addEventListener("visibilitychange", () => document.hidden ? stopLoop() : startLoop());
  new MutationObserver(() => $("#page-explain3d").classList.contains("on") ? startLoop() : stopLoop())
    .observe($("#page-explain3d"), { attributes: true, attributeFilter: ["class"] });
}

async function loadDemo(name) {
  const result = await api("3d.demo", { name });
  if (!result?.ok) return setError(result?.error || "Could not load this demonstration.");
  await buildModel(result.scene);
  $("#ex3dProvider").textContent = "REVIEWED LOCAL DEMO";
}

async function importModel(file) {
  if (!file) return;
  const suffix = file.name.toLowerCase().split(".").pop();
  if (!["glb", "gltf"].includes(suffix)) return setError("Choose a .glb or .gltf file.");
  if (file.size > 20 * 1024 * 1024) return setError("Model import is limited to 20 MB on this PC.");
  setBusy(true, "VALIDATING LOCAL MODEL…");
  try {
    let data;
    if (suffix === "gltf") {
      const source = await file.text();
      validateEmbeddedResources(JSON.parse(source));
      data = source;
    } else {
      data = await file.arrayBuffer();
      const view = new DataView(data);
      if (view.byteLength < 20 || view.getUint32(0, true) !== 0x46546c67
          || view.getUint32(4, true) !== 2 || view.getUint32(16, true) !== 0x4e4f534a) {
        throw new Error("The selected file is not a valid glTF 2.0 binary model.");
      }
      const jsonLength = view.getUint32(12, true);
      if (20 + jsonLength > view.byteLength) throw new Error("The binary model header is invalid.");
      const jsonText = new TextDecoder().decode(new Uint8Array(data, 20, jsonLength)).trim();
      validateEmbeddedResources(JSON.parse(jsonText));
    }

    const { GLTFLoader } = await import("./vendor/loaders/GLTFLoader.js");
    const loader = new GLTFLoader();
    const gltf = await new Promise((resolve, reject) => loader.parse(data, "", resolve, reject));
    const meshes = [];
    let triangles = 0;
    gltf.scene.traverse((node) => {
      if (!node.isMesh || !node.geometry) return;
      meshes.push(node);
      const geometry = node.geometry;
      triangles += geometry.index
        ? geometry.index.count / 3
        : (geometry.attributes.position?.count || 0) / 3;
    });
    if (!meshes.length || meshes.length > 200 || triangles > 600000) {
      throw new Error("Model must contain 1–200 meshes and no more than 600,000 triangles.");
    }
    const seenTextures = new Set();
    let texturePixels = 0;
    for (const mesh of meshes) {
      for (const material of Array.isArray(mesh.material) ? mesh.material : [mesh.material]) {
        if (!material) continue;
        for (const value of Object.values(material)) {
          if (!value?.isTexture || seenTextures.has(value)) continue;
          seenTextures.add(value);
          const image = value.image || {};
          const width = image.naturalWidth || image.videoWidth || image.width || 0;
          const height = image.naturalHeight || image.videoHeight || image.height || 0;
          texturePixels += width * height;
          if (width > 4096 || height > 4096 || texturePixels > 32000000) {
            throw new Error("Model textures exceed the safe 32-megapixel import limit.");
          }
        }
      }
    }

    const box = new THREE.Box3().setFromObject(gltf.scene);
    if (box.isEmpty()) throw new Error("The selected model contains no visible geometry.");
    const center = box.getCenter(new THREE.Vector3());
    const size = box.getSize(new THREE.Vector3());
    const maxDimension = Math.max(size.x, size.y, size.z);
    if (!Number.isFinite(maxDimension) || maxDimension <= 0) throw new Error("Model dimensions are invalid.");
    const scale = 5 / maxDimension;
    const container = new THREE.Group();
    container.scale.setScalar(scale);
    container.position.copy(center).multiplyScalar(-scale);
    container.add(gltf.scene);

    removeModel();
    state.root = new THREE.Group();
    state.root.add(container);
    state.scene.add(state.root);
    state.section = false;
    const parts = [];
    meshes.forEach((mesh, index) => {
      mesh.material = Array.isArray(mesh.material)
        ? mesh.material.map((material) => material.clone())
        : mesh.material?.clone();
      if (!mesh.material) mesh.material = new THREE.MeshStandardMaterial({ color: "#5bdcf0" });
      const id = `model-part-${index + 1}`;
      const name = mesh.name.trim() || `${file.name} · Part ${index + 1}`;
      const worldPosition = mesh.getWorldPosition(new THREE.Vector3()).toArray();
      const part = {
        id, name, geometry: "box", position: worldPosition, scale: [1, 1, 1],
        color: "#5bdcf0",
        description: `Imported component from ${file.name}. This description comes from the model structure, not an engineering accuracy review.`,
      };
      mesh.userData.partId = id;
      mesh.userData.part = part;
      mesh.userData.basePosition = mesh.position.clone();
      mesh.userData.rotationSpeed = 0;
      mesh.userData.pulseSpeed = 0;
      mesh.userData.pulsePhase = 0;
      mesh.userData.baseOpacity = 1;
      mesh.userData.explodeScale = 1 / scale;
      for (const material of materialsOf(mesh)) {
        material.userData.ex3dBaseOpacity = material.opacity ?? 1;
        material.clippingPlanes = [];
      }
      state.parts.set(id, mesh);
      parts.push(part);
      const label = document.createElement("span");
      label.className = "ex3d-label";
      label.textContent = name;
      $("#ex3dLabels").appendChild(label);
      state.labelEls.set(id, label);
      addPartRow(part);
    });
    state.mixer = gltf.animations.length ? new THREE.AnimationMixer(container) : null;
    if (state.mixer) state.mixer.clipAction(gltf.animations[0]).play();
    state.sceneData = {
      topic: file.name,
      objective: "Inspect the named mesh components of this locally imported model.",
      notes: "Imported local model; JARVIS has not independently verified its scale, geometry or engineering accuracy.",
      narration: `This is the imported model ${file.name}.`,
      objects: parts,
      steps: [{
        title: "Imported model",
        text: `${meshes.length} mesh component${meshes.length === 1 ? "" : "s"} loaded. Select a named component to inspect it.`,
        focus: parts[0].id,
        camera: [0, 0, 9],
      }],
    };
    $("#ex3dTopic").textContent = file.name;
    $("#ex3dSource").textContent = `${meshes.length} MESHES · ${Math.round(triangles).toLocaleString()} TRIANGLES · LOCAL FILE`;
    $("#ex3dPartCount").textContent = String(meshes.length);
    $("#ex3dEmpty").hidden = true;
    state.step = 0;
    state.elapsed = 0;
    state.explode = 0;
    state.xray = false;
    state.section = false;
    state.isolated = false;
    state.playing = true;
    $("#ex3dPlay").textContent = "PAUSE";
    $("#ex3dExplode").classList.remove("active");
    $("#ex3dXray").classList.remove("active");
    $("#ex3dSection").classList.remove("active");
    $("#ex3dIsolate").classList.remove("active");
    showStep(0, false);
    setSelected(parts[0].id);
    cameraTo(new THREE.Vector3(0, 0, 9), new THREE.Vector3());
    startLoop();
    $("#ex3dProvider").textContent = "IMPORTED LOCAL MODEL";
  } catch (error) {
    setError(`Model import failed: ${error.message || error}`);
  } finally {
    setBusy(false);
    $("#ex3dModelFile").value = "";
  }
}

async function generate() {
  const topic = $("#ex3dPrompt").value.trim();
  if (!topic) return setError("Enter a question or topic to build a scene.");
  setBusy(true, "ASKING MODEL ROUTER…");
  $("#ex3dAnswer").textContent = "";
  try {
    const result = await api("3d.generate", { topic });
    if (!result?.ok) return setError(result?.error || "The model router could not build a scene.");
    await buildModel(result.scene);
    $("#ex3dProvider").textContent = `${result.provider.toUpperCase()} · ${result.model}`;
  } catch (error) {
    setError(`Scene generation failed: ${error.message || error}`);
  } finally {
    setBusy(false);
  }
}

async function ask(question) {
  const group = state.parts.get(state.selected);
  if (!group) return setError("Select a component before asking a question.");
  const text = question || $("#ex3dQuestion").value.trim();
  if (!text) return;
  const part = group.userData.part;
  $("#ex3dAnswer").textContent = "JARVIS is thinking…";
  const result = await api("3d.ask", {
    topic: state.sceneData.topic, component: part.name,
    description: part.description, question: text,
  });
  if (!result?.ok) return setError(result?.error || "Could not answer this question.");
  $("#ex3dAnswer").textContent = result.answer;
  $("#ex3dProvider").textContent = `${result.provider.toUpperCase()} · ${result.model}`;
}

async function narrate() {
  const step = state.sceneData?.steps?.[state.step];
  if (!step) return;
  if (state.speech) {
    await api("ui.interrupt", {});
    window.speechSynthesis?.cancel();
    state.speech = false;
    $("#ex3dNarrate").textContent = "NARRATE";
    return;
  }
  state.speech = true;
  $("#ex3dNarrate").textContent = "STOP";
  const result = await api("ui.speak", { text: `${step.title}. ${step.text}` });
  if (!result?.ok) {
    if (window.speechSynthesis) {
      const utterance = new SpeechSynthesisUtterance(`${step.title}. ${step.text}`);
      utterance.onend = utterance.onerror = () => {
        state.speech = false;
        $("#ex3dNarrate").textContent = "NARRATE";
      };
      window.speechSynthesis.cancel();
      window.speechSynthesis.speak(utterance);
    } else {
      state.speech = false;
      $("#ex3dNarrate").textContent = "NARRATE";
      setError("Speech is unavailable in this JARVIS session.");
    }
  }
}

$("#ex3dGenerate").addEventListener("click", generate);
$("#ex3dPrompt").addEventListener("keydown", (event) => { if (event.key === "Enter") generate(); });
$("#ex3dModelFile").addEventListener("change", (event) => importModel(event.target.files?.[0]));
document.querySelectorAll("[data-demo]").forEach((button) => button.addEventListener("click", () => loadDemo(button.dataset.demo)));
$("#ex3dQuality").addEventListener("change", (event) => {
  state.quality = event.target.value;
  if (state.sceneData) buildModel(state.sceneData);
  else resize();
});
$("#ex3dExplode").addEventListener("click", toggleExplode);
$("#ex3dXray").addEventListener("click", () => setXray(!state.xray));
$("#ex3dSection").addEventListener("click", () => setSection(!state.section));
$("#ex3dIsolate").addEventListener("click", () => {
  if (!state.selected) return;
  state.isolated = !state.isolated;
  state.isolated ? isolateSelected() : state.parts.forEach((group) => { group.visible = true; });
  $("#ex3dIsolate").classList.toggle("active", state.isolated);
});
$("#ex3dRestore").addEventListener("click", restore);
$("#ex3dPlay").addEventListener("click", () => {
  state.playing = !state.playing;
  $("#ex3dPlay").textContent = state.playing ? "PAUSE" : "PLAY";
  requestFrame();
});
$("#ex3dFullscreen").addEventListener("click", () => {
  const viewport = $("#ex3dViewport");
  if (!document.fullscreenElement) viewport.requestFullscreen?.();
  else document.exitFullscreen?.();
});
$("#ex3dPrev").addEventListener("click", () => showStep(state.step - 1));
$("#ex3dNext").addEventListener("click", () => showStep(state.step + 1));
$("#ex3dNarrate").addEventListener("click", narrate);
$("#ex3dAsk").addEventListener("click", () => ask());
$("#ex3dQuestion").addEventListener("keydown", (event) => { if (event.key === "Enter") ask(); });
$("#ex3dSimpler").addEventListener("click", () => ask("Please explain this component in simpler language."));
window.Jarvis3D = { onOpen: startLoop };
if ($("#page-explain3d").classList.contains("on")) startLoop();
