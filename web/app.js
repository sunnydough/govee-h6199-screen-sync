const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];

const ui = {
  token: "",
  state: null,
  currentColor: "#FFD400",
  wheelHue: 0.1389,
  wheelSaturation: 1,
  bulbWheelHue: 0.1389,
  bulbWheelSaturation: 1,
  renameDevice: null,
  initialized: false,
  previewTimer: null,
  previewActive: false,
  previewLoading: false,
  liveMapVisible: false,
  pollTimer: null,
  pollInFlight: false,
  toastTimer: null,
  busyButtons: new Set(),
  activitySignature: "",
  deliverySignature: "",
  devicesSignature: "",
  bulbDevicesSignature: "",
  bulbBrightnessTimer: null,
  monitorsSignature: "",
  zoneLabelsSignature: "",
  zoneMapSignature: "",
  mappingDirty: false,
  selectedZone: null,
  tooltipTarget: null,
  tooltipShowTimer: null,
  tooltipHideTimer: null,
  colorDirty: false,
  advancedDirty: false,
  qualityPreset: "custom",
  calibrationZone: 0,
  zoneCalibration: [],
  activeTab: "solid",
  calibration: {
    active: false,
    stepIndex: 0,
    busy: false,
    resumeMode: "idle",
    resumePower: false,
    resumeColor: "#FFD400",
    resumeMapVisible: true,
  },
};

const STRIP_WHEEL_COLORS = Object.freeze([
  "#FF0000", "#FF8000", "#FFFF00", "#80FF00",
  "#00FF00", "#00FF80", "#00FFFF", "#0080FF",
  "#0000FF", "#8000FF", "#FF00FF", "#FF0080",
]);

const DEFAULT_ZONE_CALIBRATION = Object.freeze({
  offset: 0,
  width: 1,
  reach: 1,
  level: 1,
  red: 1,
  green: 1,
  blue: 1,
});

const QUALITY_PRESETS = Object.freeze({
  fidelity: {
    fps: 10,
    paletteSize: 15,
    smoothing: 0.12,
    zoneReach: 0.48,
    cornerReach: 0.60,
    zoneOverlap: 0.04,
    captureWidth: 640,
    sampleMode: "ambient",
    linearLight: true,
    trimFraction: 0.01,
    edgeWeight: 0.74,
    ignoreBlackBelow: 4,
    highlightBoost: 0.78,
    shadowWeight: 0.12,
    autoBlackBars: true,
    blackBarThreshold: 12,
    adaptiveSmoothing: true,
    adaptiveStrength: 0.82,
    sceneCutThreshold: 0.18,
    blackCutoff: 3,
    quantStep: 2,
    saturation: 1,
    outputBrightness: 0.95,
    gamma: 0.90,
    redGain: 1,
    greenGain: 1,
    blueGain: 1,
  },
  latency: {
    fps: 12,
    paletteSize: 12,
    smoothing: 0.06,
    zoneReach: 0.46,
    cornerReach: 0.58,
    zoneOverlap: 0.03,
    captureWidth: 480,
    sampleMode: "ambient",
    linearLight: true,
    trimFraction: 0.01,
    edgeWeight: 0.76,
    ignoreBlackBelow: 4,
    highlightBoost: 0.80,
    shadowWeight: 0.10,
    autoBlackBars: true,
    blackBarThreshold: 12,
    adaptiveSmoothing: true,
    adaptiveStrength: 0.90,
    sceneCutThreshold: 0.16,
    blackCutoff: 3,
    quantStep: 4,
    saturation: 1,
    outputBrightness: 0.95,
    gamma: 0.90,
    redGain: 1,
    greenGain: 1,
    blueGain: 1,
  },
  balanced: {
    fps: 9,
    paletteSize: 10,
    smoothing: 0.30,
    zoneReach: 0.52,
    cornerReach: 0.64,
    zoneOverlap: 0.06,
    captureWidth: 480,
    sampleMode: "ambient",
    linearLight: true,
    trimFraction: 0.04,
    edgeWeight: 0.70,
    ignoreBlackBelow: 3,
    highlightBoost: 0.68,
    shadowWeight: 0.18,
    autoBlackBars: true,
    blackBarThreshold: 12,
    adaptiveSmoothing: true,
    adaptiveStrength: 0.68,
    sceneCutThreshold: 0.20,
    blackCutoff: 4,
    quantStep: 6,
    saturation: 1.04,
    outputBrightness: 0.90,
    gamma: 0.96,
    redGain: 1,
    greenGain: 1,
    blueGain: 1,
  },
  stable: {
    fps: 7,
    paletteSize: 6,
    smoothing: 0.58,
    zoneReach: 0.55,
    cornerReach: 0.66,
    zoneOverlap: 0.08,
    captureWidth: 320,
    sampleMode: "mean",
    linearLight: false,
    trimFraction: 0,
    edgeWeight: 0.68,
    ignoreBlackBelow: 0,
    highlightBoost: 0.45,
    shadowWeight: 0.32,
    autoBlackBars: true,
    blackBarThreshold: 10,
    adaptiveSmoothing: true,
    adaptiveStrength: 0.45,
    sceneCutThreshold: 0.24,
    blackCutoff: 5,
    quantStep: 12,
    saturation: 1.10,
    outputBrightness: 0.85,
    gamma: 1,
    redGain: 1,
    greenGain: 1,
    blueGain: 1,
  },
});

function setText(selector, value) {
  const node = typeof selector === "string" ? $(selector) : selector;
  if (node && node.textContent !== String(value)) node.textContent = String(value);
}

async function api(path, body = null) {
  const options = { cache: "no-store", headers: {} };
  if (body !== null) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.headers["X-H6199-Token"] = ui.token;
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  let payload = {};
  try { payload = await response.json(); }
  catch (_error) { throw new Error(`Local service returned an invalid response (${response.status})`); }
  if (!response.ok || payload.ok === false) throw new Error(payload.error || `Request failed (${response.status})`);
  return payload;
}

async function post(path, body = {}) {
  const payload = await api(path, body);
  if (payload.state) updateState(payload.state);
  return payload;
}

function toast(message, error = false) {
  const node = $("#toast");
  $("#toastText").textContent = message;
  node.classList.toggle("error", error);
  node.classList.add("show");
  clearTimeout(ui.toastTimer);
  ui.toastTimer = setTimeout(() => node.classList.remove("show"), 3000);
}

function positionTooltip(target) {
  const tooltip = $("#featureTooltip");
  if (!tooltip || !target || !document.contains(target)) return;
  tooltip.classList.remove("below");
  const targetRect = target.getBoundingClientRect();
  const tooltipRect = tooltip.getBoundingClientRect();
  const margin = 12;
  let left = targetRect.left + targetRect.width / 2 - tooltipRect.width / 2;
  left = Math.max(margin,Math.min(window.innerWidth-tooltipRect.width-margin,left));
  let top = targetRect.top-tooltipRect.height-10;
  if (top < margin) {
    top=targetRect.bottom+10;
    tooltip.classList.add("below");
  }
  if (top+tooltipRect.height > window.innerHeight-margin) {
    top=Math.max(margin,targetRect.top-tooltipRect.height-10);
    tooltip.classList.remove("below");
  }
  const arrow = Math.max(14,Math.min(tooltipRect.width-14,targetRect.left+targetRect.width/2-left));
  tooltip.style.left=`${Math.round(left)}px`;
  tooltip.style.top=`${Math.round(top)}px`;
  tooltip.style.setProperty("--tooltip-arrow",`${Math.round(arrow)}px`);
}

function showTooltip(target, immediate=false) {
  const message=target?.dataset?.tooltip?.trim();
  if (!message) return;
  clearTimeout(ui.tooltipHideTimer);
  clearTimeout(ui.tooltipShowTimer);
  const reveal=()=>{
    const tooltip=$("#featureTooltip");
    ui.tooltipTarget=target;
    tooltip.textContent=message;
    tooltip.classList.add("visible");
    target.setAttribute("aria-describedby","featureTooltip");
    positionTooltip(target);
  };
  if (immediate) reveal();
  else ui.tooltipShowTimer=setTimeout(reveal,320);
}

function hideTooltip(target=null) {
  clearTimeout(ui.tooltipShowTimer);
  ui.tooltipHideTimer=setTimeout(()=>{
    const tooltip=$("#featureTooltip");
    const active=ui.tooltipTarget;
    if (target && active && target!==active) return;
    if (active) active.removeAttribute("aria-describedby");
    ui.tooltipTarget=null;
    tooltip.classList.remove("visible","below");
  },70);
}

function bindTooltips() {
  const owner=(node)=>node instanceof Element ? node.closest("[data-tooltip]") : null;
  document.addEventListener("pointerover",(event)=>{
    if (event.pointerType === "touch") return;
    const target=owner(event.target);
    if (!target || target.contains(event.relatedTarget)) return;
    showTooltip(target,false);
  });
  document.addEventListener("pointerout",(event)=>{
    const target=owner(event.target);
    if (!target || target.contains(event.relatedTarget)) return;
    hideTooltip(target);
  });
  document.addEventListener("focusin",(event)=>{
    const target=owner(event.target);
    if (target) showTooltip(target,true);
  });
  document.addEventListener("focusout",(event)=>{
    const target=owner(event.target);
    if (target) hideTooltip(target);
  });
  window.addEventListener("resize",()=>{
    updateWheelCursors();
    if (ui.tooltipTarget) positionTooltip(ui.tooltipTarget);
  });
  window.addEventListener("scroll",()=>{
    if (ui.tooltipTarget) positionTooltip(ui.tooltipTarget);
  },true);
}

function setButtonLabel(button, label) {
  const text = button?.querySelector(".button-label");
  if (text) setText(text,label);
  else if (button) setText(button,label);
}

function syncButtonAvailability() {
  const state = ui.state || {};
  $$('[data-requires-connection]').forEach((button) => {
    button.disabled = !state.connected || ui.busyButtons.has(button);
  });
  const calibration = ui.calibration;
  const guidedButton = $("#guidedMappingButton");
  if (guidedButton) guidedButton.disabled = !state.connected || calibration.active || ui.busyButtons.has(guidedButton);
  const guideBack = $("#guideBackButton");
  const guideSkip = $("#guideSkipButton");
  const guideCancel = $("#guideCancelButton");
  if (guideBack) guideBack.disabled = calibration.busy || calibration.stepIndex === 0;
  if (guideSkip) guideSkip.disabled = calibration.busy;
  if (guideCancel) guideCancel.disabled = calibration.busy;
  const select = $("#deviceSelect");
  select.disabled = Boolean(state.connected || state.connecting);
  $("#scanButton").disabled = Boolean(state.connecting || ui.busyButtons.has($("#scanButton")));
  $("#connectButton").disabled = Boolean(
    state.connecting || ui.busyButtons.has($("#connectButton")) || (!state.connected && !select.value)
  );
  const bulb = state.bulb || {};
  $$('[data-requires-bulb]').forEach((control) => {
    control.disabled = !bulb.connected || ui.busyButtons.has(control);
  });
  const bulbSelect = $("#bulbDeviceSelect");
  bulbSelect.disabled = Boolean(bulb.connected || bulb.connecting);
  $("#bulbConnectButton").disabled = Boolean(
    bulb.connecting
    || ui.busyButtons.has($("#bulbConnectButton"))
    || (!bulb.connected && !bulbSelect.value)
  );
}

async function runAction(button, action, successMessage = "") {
  if (!button || ui.busyButtons.has(button)) return;
  ui.busyButtons.add(button);
  button.classList.add("is-loading");
  button.setAttribute("aria-busy", "true");
  syncButtonAvailability();
  try {
    await action();
    if (successMessage) toast(typeof successMessage === "function" ? successMessage() : successMessage);
  } catch (error) {
    toast(error.message || "The command failed", true);
  } finally {
    ui.busyButtons.delete(button);
    button.classList.remove("is-loading");
    button.removeAttribute("aria-busy");
    syncButtonAvailability();
  }
}

function setRangeFill(input) {
  const min = Number(input.min || 0);
  const max = Number(input.max || 100);
  const value = Number(input.value);
  input.style.setProperty("--range-fill", `${((value - min) / (max - min)) * 100}%`);
}

function hsvToRgb(h, s, v = 1) {
  const i = Math.floor(h * 6);
  const f = h * 6 - i;
  const p = v * (1 - s);
  const q = v * (1 - f * s);
  const t = v * (1 - (1 - f) * s);
  const values = [[v,t,p],[q,v,p],[p,v,t],[p,q,v],[t,p,v],[v,p,q]][i % 6];
  return values.map((value) => Math.round(value * 255));
}

function rgbToHsv(r, g, b) {
  r /= 255; g /= 255; b /= 255;
  const max = Math.max(r,g,b), min = Math.min(r,g,b), d = max-min;
  let h = 0;
  if (d) {
    if (max === r) h = ((g-b)/d) % 6;
    else if (max === g) h = (b-r)/d + 2;
    else h = (r-g)/d + 4;
    h /= 6;
    if (h < 0) h += 1;
  }
  return [h, max ? d/max : 0, max];
}

function rgbToHex(rgb) {
  return `#${rgb.map((value) => value.toString(16).padStart(2,"0")).join("")}`.toUpperCase();
}

function hexToRgb(hex) {
  const clean = hex.replace("#", "");
  if (!/^[0-9a-f]{6}$/i.test(clean)) return null;
  return [0,2,4].map((index) => parseInt(clean.slice(index,index+2),16));
}

function drawSegmentedWheel(canvas) {
  const context = canvas.getContext("2d");
  const { width, height } = canvas;
  const cx = width / 2, cy = height / 2, radius = width / 2 - 4;
  const innerRadius = radius * .29;
  const step = Math.PI * 2 / STRIP_WHEEL_COLORS.length;
  context.clearRect(0,0,width,height);
  STRIP_WHEEL_COLORS.forEach((color,index)=>{
    const start = (index-.5)*step;
    const end = (index+.5)*step;
    context.beginPath();
    context.arc(cx,cy,radius,start,end);
    context.arc(cx,cy,innerRadius,end,start,true);
    context.closePath();
    context.fillStyle=color;
    context.fill();
    context.strokeStyle="rgba(0,0,0,.62)";
    context.lineWidth=2;
    context.stroke();
  });
  context.beginPath();
  context.arc(cx,cy,innerRadius-2,0,Math.PI*2);
  context.fillStyle="#FFFFFF";
  context.fill();
  context.strokeStyle="rgba(0,0,0,.72)";
  context.lineWidth=3;
  context.stroke();
  context.beginPath();
  context.arc(cx,cy,radius,0,Math.PI*2);
  context.strokeStyle="rgba(255,255,255,.28)";
  context.lineWidth=1;
  context.stroke();
  context.fillStyle="#333";
  context.font="700 10px Segoe UI, sans-serif";
  context.textAlign="center";
  context.textBaseline="middle";
  context.fillText("WHITE",cx,cy);
}

function drawColorWheels() {
  drawSegmentedWheel($("#colorWheel"));
  drawSegmentedWheel($("#bulbColorWheel"));
}

function wheelSelectionPosition(hue, saturation) {
  if (saturation < .08) return { hue:0, distance:0 };
  const segment = Math.round(hue*STRIP_WHEEL_COLORS.length)%STRIP_WHEEL_COLORS.length;
  return {
    hue:segment/STRIP_WHEEL_COLORS.length,
    distance:.68,
  };
}

function segmentedWheelColor(hue) {
  const segment = Math.round(hue*STRIP_WHEEL_COLORS.length)%STRIP_WHEEL_COLORS.length;
  return STRIP_WHEEL_COLORS[segment];
}

function updateDeviceWheelCursor(canvas, cursor, hue, saturation) {
  const size = canvas.clientWidth;
  if (!size) return;
  const radius = Math.max(0, size / 2 - 4);
  const position = wheelSelectionPosition(hue, saturation);
  const angle = position.hue * Math.PI * 2;
  const distance = position.distance * radius;
  cursor.style.left = `${size/2 + Math.cos(angle)*distance}px`;
  cursor.style.top = `${size/2 + Math.sin(angle)*distance}px`;
}

function updateWheelCursors() {
  updateDeviceWheelCursor($("#colorWheel"), $("#wheelCursor"), ui.wheelHue, ui.wheelSaturation);
  updateDeviceWheelCursor($("#bulbColorWheel"), $("#bulbWheelCursor"), ui.bulbWheelHue, ui.bulbWheelSaturation);
}

function updateWheelCursor() {
  updateDeviceWheelCursor($("#colorWheel"), $("#wheelCursor"), ui.wheelHue, ui.wheelSaturation);
}

function updateBulbWheelCursor() {
  updateDeviceWheelCursor($("#bulbColorWheel"), $("#bulbWheelCursor"), ui.bulbWheelHue, ui.bulbWheelSaturation);
}

function wheelColorFromPointer(event, canvas) {
  const rect = canvas.getBoundingClientRect();
  const cx = rect.width/2, cy = rect.height/2;
  const dx = event.clientX-rect.left-cx, dy = event.clientY-rect.top-cy;
  const radius = rect.width/2-4;
  const distance = Math.hypot(dx,dy);
  if (distance <= radius*.29) return "#FFFFFF";
  const hue = (Math.atan2(dy,dx)/(Math.PI*2)+1)%1;
  return segmentedWheelColor(hue);
}

function wheelPointer(event) {
  setColor(wheelColorFromPointer(event,$("#colorWheel")),true,true);
}

function bulbWheelPointer(event) {
  setBulbPickerColor(wheelColorFromPointer(event,$("#bulbColorWheel")));
}

function renderDelivery(status, message, color = ui.currentColor) {
  const signature = `${status}|${message}|${color}`;
  if (signature === ui.deliverySignature) return;
  ui.deliverySignature = signature;
  const card = $("#solidDeliveryCard");
  const normalized = ["idle", "sending", "delivered", "holding", "error"].includes(status) ? status : "idle";
  card.dataset.status = normalized;
  $("#solidDelivery").textContent = message;
  $("#deliveryState").textContent = {
    idle: "READY",
    sending: "SENDING",
    delivered: "DELIVERED",
    holding: "LOCKED",
    error: "FAILED",
  }[normalized];
  $("#deliverySwatch").style.backgroundColor = color;
  $$(".delivery-route .route-node").forEach((node, index) => {
    node.classList.toggle("active", ["delivered", "holding", "sending"].includes(normalized) || index === 0);
  });
}

function setColor(hex, syncWheel = true, markDirty = true) {
  const rgb = hexToRgb(hex);
  if (!rgb) return false;
  ui.currentColor = rgbToHex(rgb);
  $("#hexInput").value = ui.currentColor;
  $("#colorSwatch").style.backgroundColor = ui.currentColor;
  $$(".swatch").forEach((button) => button.classList.toggle("selected", button.dataset.color === ui.currentColor));
  setButtonLabel($("#applySolidButton"), `Apply ${ui.currentColor} to all 15 segments`);
  if (syncWheel) {
    [ui.wheelHue, ui.wheelSaturation] = rgbToHsv(...rgb);
    updateWheelCursor();
  }
  if (markDirty) {
    ui.colorDirty = true;
    renderDelivery("idle", `Ready to send ${ui.currentColor}`, ui.currentColor);
  }
  return true;
}

function setBulbPickerColor(hex) {
  const rgb = hexToRgb(hex);
  if (!rgb) return false;
  const normalized = rgbToHex(rgb);
  $("#bulbHexInput").value = normalized;
  $("#bulbColorInput").value = normalized.toLowerCase();
  $("#bulbColorSwatch").style.backgroundColor = normalized;
  setText("#bulbColorValue",normalized);
  [ui.bulbWheelHue, ui.bulbWheelSaturation] = rgbToHsv(...rgb);
  updateBulbWheelCursor();
  return true;
}

function renderDeviceNames(settings = {}) {
  const stripName = String(settings.stripName || "H6199 strip");
  const bulbName = String(settings.bulbName || "H6001 bulb");
  setText("#stripColumnName",stripName);
  setText("#stripDisplayName",stripName);
  setText("#bulbColumnName",bulbName);
  setText("#bulbDisplayName",bulbName);
  $("#stripRenameButton").setAttribute("aria-label",`Rename ${stripName}`);
  $("#bulbRenameButton").setAttribute("aria-label",`Rename ${bulbName}`);
}

function openDeviceNameDialog(device) {
  const isStrip = device === "strip";
  const fallback = isStrip ? "H6199 strip" : "H6001 bulb";
  const currentName = ui.state?.settings?.[isStrip ? "stripName" : "bulbName"] || fallback;
  ui.renameDevice = isStrip ? "strip" : "bulb";
  setText("#deviceNameModel",isStrip ? "STRIP · H6199" : "BULB · H6001");
  setText("#deviceNameDialogTitle",`Rename ${currentName}`);
  const input = $("#deviceNameInput");
  input.value = currentName;
  const dialog = $("#deviceNameDialog");
  if (!dialog.open) dialog.showModal();
  requestAnimationFrame(()=>{ input.focus(); input.select(); });
}

function setTab(tab) {
  const solid = tab === "solid";
  ui.activeTab = solid ? "solid" : "screen";
  $("#solidTab").classList.toggle("active",solid);
  $("#screenTab").classList.toggle("active",!solid);
  $("#solidTab").setAttribute("aria-selected",String(solid));
  $("#screenTab").setAttribute("aria-selected",String(!solid));
  $(".mode-tabs").classList.toggle("screen-active",!solid);
  $("#solidPanel").classList.toggle("active",solid);
  $("#screenPanel").classList.toggle("active",!solid);
  $("#solidPanel").hidden = !solid;
  $("#screenPanel").hidden = solid;
  if (solid) {
    const savedColor = ui.state?.settings?.solidColor;
    if (!ui.colorDirty && savedColor) setColor(savedColor, true, false);
    requestAnimationFrame(updateWheelCursor);
  }
}

function populateMonitors(state) {
  const signature = JSON.stringify(state.monitors.map(({index,label}) => [index,label]));
  const select = $("#monitorSelect");
  if (signature !== ui.monitorsSignature) {
    ui.monitorsSignature = signature;
    select.replaceChildren(...state.monitors.map((item)=>new Option(item.label,String(item.index))));
  }
  const selected = String(state.settings.monitor);
  if (select.value !== selected) select.value = selected;
}

function currentMapping() {
  const controls = $$("#mappingGrid select");
  if (controls.length === 15) return controls.map((select)=>Number(select.value));
  return [...(ui.state?.settings?.mapping || [])];
}

function highlightMappingZone(zone) {
  const assignments = [];
  $$("#mappingGrid .mapping-item").forEach((item, segment) => {
    const matches = zone !== null && Number(item.querySelector("select").value) === zone;
    item.classList.toggle("zone-highlight", matches);
    if (matches) assignments.push(`S${String(segment+1).padStart(2,"0")}`);
  });
  if (zone === null) {
    setText("#mappingHint", "S12-S15 are fallback source zones; their assigned colors are averaged for the non-addressable LED area.");
    return;
  }
  const zoneName = ui.state?.zoneLabels?.[zone] || `Z${String(zone+1).padStart(2,"0")}`;
  setText("#mappingHint", assignments.length
    ? `${zoneName} is assigned to ${assignments.join(", ")}.`
    : `${zoneName} has no physical segment assigned yet.`);
}

function calibrationSteps() {
  const direct = ui.state?.segmentControl?.direct || Array.from({length:11},(_,index)=>index);
  const fallback = ui.state?.segmentControl?.fallback || Array.from({length:4},(_,index)=>index+11);
  return [
    ...direct.map((segment)=>({segments:[segment], fallback:false})),
    ...(fallback.length ? [{segments:fallback, fallback:true}] : []),
  ];
}

function currentCalibrationStep() {
  return calibrationSteps()[ui.calibration.stepIndex] || null;
}

function segmentLabel(segment) {
  return `S${String(segment+1).padStart(2,"0")}`;
}

function updateCalibrationGuide() {
  const guide = $("#calibrationGuide");
  if (!guide) return;
  const calibration = ui.calibration;
  const steps = calibrationSteps();
  const step = currentCalibrationStep();
  guide.hidden = !calibration.active;
  $(".preview-card")?.classList.toggle("calibrating",calibration.active);
  if (!calibration.active || !step) return;

  const label = step.fallback ? "S12-S15 FALLBACK AREA" : segmentLabel(step.segments[0]);
  setText("#guideEyebrow",`GUIDED MAPPING · ${calibration.stepIndex+1} OF ${steps.length}`);
  setText("#guideTitle",calibration.busy ? `Lighting ${label}...` : `${label} is glowing orange-red`);
  setText("#guideText",step.fallback
    ? "Click the center of the remaining glow. Four source zones will spread around that point and be averaged into one whole-strip fallback color."
    : "Look behind the monitor, then click that physical location on the Live screen map above.");
  $("#guideProgress").style.width=`${((calibration.stepIndex+1)/steps.length)*100}%`;
  syncButtonAvailability();
}

async function runGuidedStep() {
  const step = currentCalibrationStep();
  if (!ui.calibration.active || !step) return;
  ui.calibration.busy=true;
  ui.selectedZone=null;
  ui.zoneMapSignature="";
  updateCalibrationGuide();
  if (ui.state) renderZoneMap(ui.state,true);
  try {
    await post("/api/test-segment",{segment:step.segments[0]});
  } finally {
    ui.calibration.busy=false;
    ui.zoneMapSignature="";
    updateCalibrationGuide();
    if (ui.state) renderZoneMap(ui.state,true);
  }
}

async function restorePreCalibrationMode() {
  if (!ui.state?.connected) return;
  if (ui.calibration.resumeMode === "screen") await post("/api/screen/start");
  else if (ui.calibration.resumeMode === "preview") await post("/api/preview/start");
  else if (ui.calibration.resumeMode === "solid") await post("/api/solid",{color:ui.calibration.resumeColor});
  else if (!ui.calibration.resumePower) await post("/api/power",{on:false});
}

async function finishGuidedMapping(completed) {
  ui.calibration.active=false;
  ui.calibration.busy=false;
  ui.selectedZone=null;
  ui.zoneMapSignature="";
  updateCalibrationGuide();
  if (ui.state) renderZoneMap(ui.state,true);
  await restorePreCalibrationMode();
  setLiveMapVisibility(ui.calibration.resumeMapVisible);
  toast(completed ? "Guided mapping saved — previous light mode restored" : "Calibration paused — completed assignments were saved");
}

async function beginGuidedMapping() {
  if (!ui.state?.connected) throw new Error("Connect the H6199 before starting guided mapping");
  ui.calibration.resumeMode=ui.state.mode;
  ui.calibration.resumePower=Boolean(ui.state.powerOn);
  ui.calibration.resumeColor=ui.state.settings?.solidColor || ui.currentColor;
  ui.calibration.resumeMapVisible=ui.liveMapVisible;
  setLiveMapVisibility(true);
  ui.calibration.active=true;
  ui.calibration.stepIndex=0;
  ui.calibration.busy=false;
  updateCalibrationGuide();
  $(".preview-card")?.scrollIntoView({behavior:"smooth",block:"center"});
  try {
    await runGuidedStep();
  } catch (error) {
    ui.calibration.active=false;
    ui.calibration.busy=false;
    ui.zoneMapSignature="";
    updateCalibrationGuide();
    if (ui.state) renderZoneMap(ui.state,true);
    setLiveMapVisibility(ui.calibration.resumeMapVisible);
    throw error;
  }
}

async function assignGuidedZone(zone) {
  const calibration = ui.calibration;
  const step = currentCalibrationStep();
  if (!calibration.active || calibration.busy || !step) return;
  calibration.busy=true;
  updateCalibrationGuide();
  try {
    step.segments.forEach((segment,index)=>{
      const select=$(`#mappingGrid select[data-segment="${segment}"]`);
      const fallbackOffsets=[-2,-1,1,2];
      const assignedZone=step.fallback ? (zone + fallbackOffsets[index] + 15) % 15 : zone;
      if (select) select.value=String(assignedZone);
    });
    ui.mappingDirty=true;
    ui.selectedZone=zone;
    ui.zoneMapSignature="";
    if (ui.state) renderZoneMap(ui.state,true);
    await saveSettings();
    const assignedLabel = step.fallback ? "S12-S15 fallback" : segmentLabel(step.segments[0]);
    const zoneLabel = ui.state?.zoneLabels?.[zone] || `Z${String(zone+1).padStart(2,"0")}`;
    toast(step.fallback ? `${assignedLabel} centered around ${zoneLabel}` : `${assignedLabel} assigned to ${zoneLabel}`);
    const steps=calibrationSteps();
    if (calibration.stepIndex >= steps.length-1) {
      calibration.busy=false;
      await finishGuidedMapping(true);
      return;
    }
    calibration.stepIndex+=1;
    calibration.busy=false;
    await runGuidedStep();
  } catch (error) {
    calibration.busy=false;
    updateCalibrationGuide();
    toast(error.message || "Could not save that zone assignment",true);
  }
}

async function skipGuidedStep() {
  if (!ui.calibration.active || ui.calibration.busy) return;
  const steps=calibrationSteps();
  if (ui.calibration.stepIndex >= steps.length-1) {
    await finishGuidedMapping(true);
    return;
  }
  ui.calibration.stepIndex+=1;
  await runGuidedStep();
}

async function previousGuidedStep() {
  if (!ui.calibration.active || ui.calibration.busy || ui.calibration.stepIndex===0) return;
  ui.calibration.stepIndex-=1;
  await runGuidedStep();
}

function zonePosition(index, monitor, count, calibration=null) {
  const width = Math.max(1, Number(monitor?.width || 16));
  const height = Math.max(1, Number(monitor?.height || 9));
  const perimeter = 2 * (width + height);
  const offset = Number(calibration?.[index]?.offset || 0);
  const distance = (((index + .5 + offset) * perimeter / count) % perimeter + perimeter) % perimeter;
  const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
  if (distance < width) return {x: clamp(distance / width * 100, 8, 92), y: 10};
  if (distance < width + height) return {x: 95, y: clamp((distance-width) / height * 100, 14, 86)};
  if (distance < 2*width + height) {
    const center = width - (distance-width-height);
    return {x: clamp(center / width * 100, 8, 92), y: 90};
  }
  const center = height - (distance-2*width-height);
  return {x: 5, y: clamp(center / height * 100, 14, 86)};
}

function renderZoneMap(state, force = false) {
  const map = $("#idleZoneMap");
  if (!map || !ui.liveMapVisible) return;
  const monitor = state.monitors[state.settings.monitor] || state.monitors[0] || {width:16,height:9};
  const mapping = currentMapping();
  const zoneCalibration=ui.zoneCalibration.length ? ui.zoneCalibration : state.settings.zoneCalibration;
  const liveScreenColors=state.liveColors?.screenZones || [];
  const signature = JSON.stringify([monitor.width,monitor.height,state.zoneLabels,zoneCalibration,mapping,liveScreenColors,ui.selectedZone,ui.calibration.active,ui.calibration.stepIndex,ui.calibration.busy]);
  if (!force && signature === ui.zoneMapSignature) return;
  ui.zoneMapSignature = signature;
  const center = map.querySelector(".zone-map-center");
  if (ui.calibration.active) {
    const step=currentCalibrationStep();
    setText(center.querySelector("span"),"CLICK THE PHYSICAL LOCATION");
    setText(center.querySelector("strong"),step?.fallback ? "Where is the fallback area glowing?" : `Where is ${segmentLabel(step?.segments?.[0] || 0)} glowing?`);
    setText(center.querySelector("small"),ui.calibration.busy ? "Waiting for the light controller..." : "Choose the closest zone marker");
  } else {
    setText(center.querySelector("span"),"DISPLAY PERIMETER");
    setText(center.querySelector("strong"),"15 sampling zones");
    setText(center.querySelector("small"),"Click a zone to trace its assigned LED segments");
  }
  map.replaceChildren(center);
  state.zoneLabels.forEach((label,index) => {
    const position = zonePosition(index,monitor,state.zoneLabels.length,zoneCalibration);
    const assigned = mapping.flatMap((zone,segment)=>zone===index ? [`S${String(segment+1).padStart(2,"0")}`] : []);
    const liveColor=liveScreenColors[index] || "#000000";
    const marker = document.createElement("button");
    const number = document.createElement("strong");
    const location = document.createElement("small");
    marker.type="button";
    marker.className="zone-marker";
    marker.classList.toggle("selected",ui.selectedZone===index);
    marker.style.left=`${position.x}%`;
    marker.style.top=`${position.y}%`;
    marker.style.setProperty("--zone-color",liveColor);
    marker.dataset.tooltip=ui.calibration.active
      ? `Assign the currently glowing physical segment to ${label}.`
      : `${label}. Live sample ${liveColor}. Currently assigned to ${assigned.join(", ") || "no physical segments"}. Click to highlight those assignments below.`;
    marker.setAttribute("aria-label",ui.calibration.active
      ? `Assign the glowing segment to ${label}`
      : `${label}. Assigned to ${assigned.join(", ") || "no segments"}`);
    number.textContent=`Z${String(index+1).padStart(2,"0")}`;
    location.textContent=label.replace(/^Z\d+\s*-\s*/,"");
    marker.append(number,location);
    marker.addEventListener("click",()=>{
      if (ui.calibration.active) {
        void assignGuidedZone(index);
        return;
      }
      ui.selectedZone = ui.selectedZone === index ? null : index;
      ui.calibrationZone=index;
      if ($("#zoneCalibrationSelect")) $("#zoneCalibrationSelect").value=String(index);
      syncZoneEditor();
      ui.zoneMapSignature="";
      renderZoneMap(ui.state,true);
      highlightMappingZone(ui.selectedZone);
    });
    map.append(marker);
  });
  highlightMappingZone(ui.selectedZone);
}

function populateMapping(state, force = false) {
  const grid = $("#mappingGrid");
  const fallbackSegments = new Set(state.segmentControl?.fallback || [11,12,13,14]);
  if (!grid.children.length) {
    for (let segment=0; segment<15; segment++) {
      const isFallback = fallbackSegments.has(segment);
      const segmentName = `S${String(segment+1).padStart(2,"0")}`;
      const item = document.createElement("div");
      item.className="mapping-item";
      item.classList.toggle("fallback-segment",isFallback);
      const test = document.createElement("button");
      test.type="button";
      test.className="segment-test";
      test.textContent=segmentName;
      test.dataset.tooltip=isFallback
        ? `${segmentName} contributes a screen color to the fallback-only LED area. Testing any fallback entry lights that same area.`
        : `Light physical segment ${segmentName} red so you can locate it behind the display.`;
      test.setAttribute("aria-label",isFallback ? `Light the S12 through S15 fallback area red` : `Light segment ${segmentName} red`);
      test.setAttribute("data-requires-connection","");
      test.addEventListener("click",()=>runAction(test,()=>post("/api/test-segment",{segment}),isFallback ? "S12-S15 fallback area is red" : `${segmentName} is red`));
      const select = document.createElement("select");
      select.dataset.segment=String(segment);
      select.dataset.tooltip=isFallback
        ? `Choose one screen zone contributing to the S12-S15 fallback color. The four source assignments are averaged.`
        : `Choose which screen zone physical segment ${segmentName} should mirror.`;
      select.setAttribute("aria-label",`Screen zone for physical segment ${segmentName}`);
      item.append(test,select);
      grid.append(item);
    }
  }
  const labelsSignature = JSON.stringify(state.zoneLabels);
  const labelsChanged = labelsSignature !== ui.zoneLabelsSignature;
  $$("#mappingGrid select").forEach((select,segment) => {
    const prior = select.value;
    if (labelsChanged) {
      select.replaceChildren(...state.zoneLabels.map((label,index)=>new Option(label,String(index))));
    }
    if (force || !ui.mappingDirty || !prior) select.value=String(state.settings.mapping[segment]);
    else if (labelsChanged) select.value=prior;
    const item=select.closest(".mapping-item");
    const liveColor=state.liveColors?.physicalActual?.[segment] || "#000000";
    if (item) item.style.setProperty("--physical-color",liveColor);
    select.dataset.tooltip=fallbackSegments.has(segment)
      ? `Choose a screen zone contributing to the fallback LED area. Live averaged output: ${state.liveColors?.fallbackActual || liveColor}.`
      : `Choose which screen zone contributes to physical ${segmentLabel(segment)}. Live hardware output: ${liveColor}.`;
  });
  ui.zoneLabelsSignature=labelsSignature;
}

function freshZoneCalibration() {
  return Array.from({length:15},()=>({...DEFAULT_ZONE_CALIBRATION}));
}

function normalizedZoneCalibration(raw) {
  const fallback=freshZoneCalibration();
  return fallback.map((defaults,index)=>{
    const source=raw?.[index] || {};
    return Object.fromEntries(Object.keys(defaults).map((key)=>[
      key,
      Number.isFinite(Number(source[key])) ? Number(source[key]) : defaults[key],
    ]));
  });
}

function setControlValue(id,value) {
  const input=$(`#${id}`);
  if (!input) return;
  if (input.type === "checkbox") input.checked=Boolean(value);
  else input.value=String(value);
  if (input.matches('.range')) setRangeFill(input);
}

function setPresetIndicator(name) {
  ui.qualityPreset=name || "custom";
  const labels={fidelity:"Fidelity",latency:"Low Latency",balanced:"Balanced",stable:"Stable BLE",custom:"Custom"};
  setText("#presetName",labels[ui.qualityPreset] || "Custom");
  $$(".preset-button").forEach((button)=>button.classList.toggle("active",button.dataset.preset===ui.qualityPreset));
}

function syncZoneCalibrationSelect(state) {
  const select=$("#zoneCalibrationSelect");
  if (!select) return;
  const signature=JSON.stringify(state.zoneLabels || []);
  if (select.dataset.signature !== signature) {
    select.dataset.signature=signature;
    select.replaceChildren(...state.zoneLabels.map((label,index)=>new Option(label,String(index))));
  }
  ui.calibrationZone=Math.max(0,Math.min(14,ui.calibrationZone));
  select.value=String(ui.calibrationZone);
}

function readZoneEditor() {
  const index=ui.calibrationZone;
  if (!ui.zoneCalibration[index]) ui.zoneCalibration[index]={...DEFAULT_ZONE_CALIBRATION};
  ui.zoneCalibration[index]={
    offset:Number($("#zoneOffsetRange").value)/100,
    width:Number($("#zoneWidthRange").value)/100,
    reach:Number($("#zoneDepthRange").value)/100,
    level:Number($("#zoneLevelRange").value)/100,
    red:Number($("#zoneRedRange").value)/100,
    green:Number($("#zoneGreenRange").value)/100,
    blue:Number($("#zoneBlueRange").value)/100,
  };
  if (ui.state?.settings) ui.state.settings.zoneCalibration=normalizedZoneCalibration(ui.zoneCalibration);
}

function syncZoneEditor() {
  const item=ui.zoneCalibration[ui.calibrationZone] || DEFAULT_ZONE_CALIBRATION;
  setControlValue("zoneOffsetRange",Math.round(item.offset*100));
  setControlValue("zoneWidthRange",Math.round(item.width*100));
  setControlValue("zoneDepthRange",Math.round(item.reach*100));
  setControlValue("zoneLevelRange",Math.round(item.level*100));
  setControlValue("zoneRedRange",Math.round(item.red*100));
  setControlValue("zoneGreenRange",Math.round(item.green*100));
  setControlValue("zoneBlueRange",Math.round(item.blue*100));
  updateRangeOutputs();
}

function syncAdvancedFromSettings(state, force=false) {
  const settings=state.settings;
  if (force || !ui.advancedDirty) {
    setControlValue("captureWidthSelect",settings.captureWidth);
    setControlValue("sampleModeSelect",settings.sampleMode);
    setControlValue("linearLightToggle",settings.linearLight);
    setControlValue("autoBlackBarsToggle",settings.autoBlackBars);
    setControlValue("edgeWeightRange",Math.round(settings.edgeWeight*100));
    setControlValue("trimRange",Math.round(settings.trimFraction*100));
    setControlValue("ignoreBlackRange",settings.ignoreBlackBelow);
    setControlValue("highlightBoostRange",Math.round(settings.highlightBoost*100));
    setControlValue("shadowWeightRange",Math.round(settings.shadowWeight*100));
    setControlValue("blackBarThresholdRange",settings.blackBarThreshold);
    setControlValue("adaptiveSmoothingToggle",settings.adaptiveSmoothing);
    setControlValue("adaptiveStrengthRange",Math.round(settings.adaptiveStrength*100));
    setControlValue("sceneCutRange",Math.round(settings.sceneCutThreshold*100));
    setControlValue("blackCutoffRange",settings.blackCutoff);
    setControlValue("quantRange",settings.quantStep);
    setControlValue("saturationRange",Math.round(settings.saturation*100));
    setControlValue("outputLevelRange",Math.round(settings.outputBrightness*100));
    setControlValue("gammaRange",Math.round(settings.gamma*100));
    setControlValue("redGainRange",Math.round(settings.redGain*100));
    setControlValue("greenGainRange",Math.round(settings.greenGain*100));
    setControlValue("blueGainRange",Math.round(settings.blueGain*100));
    ui.zoneCalibration=normalizedZoneCalibration(settings.zoneCalibration);
    setPresetIndicator(settings.qualityPreset || "custom");
  }
  syncZoneCalibrationSelect(state);
  syncZoneEditor();
}

function advancedSettingsPayload() {
  readZoneEditor();
  return {
    qualityPreset:ui.qualityPreset,
    captureWidth:Number($("#captureWidthSelect").value),
    sampleMode:$("#sampleModeSelect").value,
    linearLight:$("#linearLightToggle").checked,
    autoBlackBars:$("#autoBlackBarsToggle").checked,
    trimFraction:Number($("#trimRange").value)/100,
    edgeWeight:Number($("#edgeWeightRange").value)/100,
    ignoreBlackBelow:Number($("#ignoreBlackRange").value),
    highlightBoost:Number($("#highlightBoostRange").value)/100,
    shadowWeight:Number($("#shadowWeightRange").value)/100,
    blackBarThreshold:Number($("#blackBarThresholdRange").value),
    adaptiveSmoothing:$("#adaptiveSmoothingToggle").checked,
    adaptiveStrength:Number($("#adaptiveStrengthRange").value)/100,
    sceneCutThreshold:Number($("#sceneCutRange").value)/100,
    blackCutoff:Number($("#blackCutoffRange").value),
    quantStep:Number($("#quantRange").value),
    saturation:Number($("#saturationRange").value)/100,
    outputBrightness:Number($("#outputLevelRange").value)/100,
    gamma:Number($("#gammaRange").value)/100,
    redGain:Number($("#redGainRange").value)/100,
    greenGain:Number($("#greenGainRange").value)/100,
    blueGain:Number($("#blueGainRange").value)/100,
    zoneCalibration:normalizedZoneCalibration(ui.zoneCalibration),
  };
}

function setPresetControls(name) {
  const preset=QUALITY_PRESETS[name];
  if (!preset) return;
  setControlValue("fpsRange",preset.fps);
  setControlValue("paletteRange",preset.paletteSize);
  setControlValue("smoothingRange",Math.round(preset.smoothing*100));
  setControlValue("reachRange",Math.round(preset.zoneReach*100));
  setControlValue("cornerReachRange",Math.round(preset.cornerReach*100));
  setControlValue("overlapRange",Math.round(preset.zoneOverlap*100));
  setControlValue("captureWidthSelect",preset.captureWidth);
  setControlValue("sampleModeSelect",preset.sampleMode);
  setControlValue("linearLightToggle",preset.linearLight);
  setControlValue("autoBlackBarsToggle",preset.autoBlackBars);
  setControlValue("trimRange",Math.round(preset.trimFraction*100));
  setControlValue("edgeWeightRange",Math.round(preset.edgeWeight*100));
  setControlValue("ignoreBlackRange",preset.ignoreBlackBelow);
  setControlValue("highlightBoostRange",Math.round(preset.highlightBoost*100));
  setControlValue("shadowWeightRange",Math.round(preset.shadowWeight*100));
  setControlValue("blackBarThresholdRange",preset.blackBarThreshold);
  setControlValue("adaptiveSmoothingToggle",preset.adaptiveSmoothing);
  setControlValue("adaptiveStrengthRange",Math.round(preset.adaptiveStrength*100));
  setControlValue("sceneCutRange",Math.round(preset.sceneCutThreshold*100));
  setControlValue("blackCutoffRange",preset.blackCutoff);
  setControlValue("quantRange",preset.quantStep);
  setControlValue("saturationRange",Math.round(preset.saturation*100));
  setControlValue("outputLevelRange",Math.round(preset.outputBrightness*100));
  setControlValue("gammaRange",Math.round(preset.gamma*100));
  setControlValue("redGainRange",Math.round(preset.redGain*100));
  setControlValue("greenGainRange",Math.round(preset.greenGain*100));
  setControlValue("blueGainRange",Math.round(preset.blueGain*100));
  setPresetIndicator(name);
  ui.advancedDirty=true;
  updateRangeOutputs();
}

function initializeFromState(state) {
  populateMonitors(state);
  populateMapping(state,true);
  setColor(state.settings.solidColor,true,false);
  const values = {
    deviceBrightness: state.settings.deviceBrightness,
    bulbBrightness: state.settings.bulbBrightness ?? 100,
    fpsRange: state.settings.fps,
    paletteRange: state.settings.paletteSize,
    smoothingRange: Math.round(state.settings.smoothing*100),
    reachRange: Math.round(state.settings.zoneReach*100),
    cornerReachRange: Math.round(state.settings.cornerReach*100),
    overlapRange: Math.round(state.settings.zoneOverlap*100),
  };
  Object.entries(values).forEach(([id,value])=>{
    const input=$(`#${id}`);
    input.value=value;
    setRangeFill(input);
  });
  setBulbPickerColor(state.settings.bulbColor || "#FFD400");
  syncAdvancedFromSettings(state,true);
  updateRangeOutputs();
  setLiveMapVisibility(false);
  renderZoneMap(state,true);
  ui.initialized=true;
}

function renderActivity(items) {
  const signature = JSON.stringify(items || []);
  if (signature === ui.activitySignature) return;
  ui.activitySignature = signature;
  const list = $("#activityList");
  const visible = (items || []).slice(0, 6);
  if (!visible.length) {
    list.innerHTML = "<li><time>--:--:--</time><span>Waiting for controller...</span></li>";
    return;
  }
  list.replaceChildren(...visible.map((item) => {
    const row = document.createElement("li");
    const time = document.createElement("time");
    const message = document.createElement("span");
    time.textContent = item.time;
    message.textContent = item.message;
    row.append(time, message);
    return row;
  }));
}

function updateState(state) {
  ui.state=state;
  ui.token=state.token;
  const bulb=state.bulb || {
    devices: [], connected: false, connecting: false, connectedAddress: "", powerOn: false,
    brightness: 100, brightnessRaw: 0, brightnessKnown: false, status: "Unavailable",
  };
  if (!ui.initialized) initializeFromState(state);
  else {
    populateMonitors(state);
    populateMapping(state);
    syncAdvancedFromSettings(state);
    renderZoneMap(state);
  }

  setText("#statusText",state.status);
  const captureBackend=state.captureBackend || "CAPTURE";
  const captureRecovering=state.captureState === "recovering";
  const captureStarting=state.captureState === "starting";
  setText("#fpsText",captureRecovering
    ? `${captureBackend.toUpperCase()} · RETRYING`
    : captureStarting
      ? `${captureBackend.toUpperCase()} · STARTING`
      : state.captureFps
        ? `${captureBackend.toUpperCase()} · ${state.captureFps.toFixed(1)} FPS`
        : `${captureBackend.toUpperCase()} · —`);
  $("#fpsText").classList.toggle("recovering",captureRecovering);
  setText("#versionText",`v${state.version}`);
  renderDeviceNames(state.settings);

  const connecting = Boolean(state.connecting);
  const bulbConnecting = Boolean(bulb.connecting);
  const anyConnected = Boolean(state.connected || bulb.connected);
  const anyConnecting = Boolean(connecting || bulbConnecting);
  const badge=$("#connectionBadge");
  const connectionMode = anyConnected ? "online" : anyConnecting ? "connecting" : "offline";
  badge.className=`connection-badge ${connectionMode}`;
  const transportHealthy=Boolean(state.transport?.healthy);
  setText(badge.querySelector("b"),state.connected && bulb.connected
    ? "2 BLE links"
    : state.connected
      ? (transportHealthy ? "H6199 ACK" : "H6199")
      : bulb.connected
        ? "H6001"
        : anyConnecting ? "Connecting" : "Offline");

  setButtonLabel($("#connectButton"), state.connected ? "Disconnect" : connecting ? "Connecting" : "Connect");
  const connectionHint = $("#connectionHint");
  setText(connectionHint,state.connected
    ? `Connected to ${state.connectedAddress}`
    : connecting
      ? "Opening the Bluetooth link. This can take a few seconds."
      : state.devices.length
        ? "Device found. Connect to enable light controls."
        : "Auto-connect scans when the app opens.");

  const select=$("#deviceSelect");
  const devicesSignature=JSON.stringify(state.devices.map(({name,address})=>[name,address]));
  if (devicesSignature !== ui.devicesSignature) {
    ui.devicesSignature=devicesSignature;
    const selected=select.value;
    if (state.devices.length) {
      select.replaceChildren(...state.devices.map((device)=>new Option(`${device.name} · ${device.address}`,device.address)));
      if (state.devices.some((device)=>device.address===state.connectedAddress)) select.value=state.connectedAddress;
      else if (state.devices.some((device)=>device.address===selected)) select.value=selected;
      else select.selectedIndex=0;
    } else {
      select.replaceChildren(new Option("Searching for H6199...", ""));
    }
  } else if (state.connected && select.value !== state.connectedAddress) {
    select.value=state.connectedAddress;
  }

  const bulbSelect=$("#bulbDeviceSelect");
  const bulbDevices=bulb.devices || [];
  const bulbDevicesSignature=JSON.stringify(bulbDevices.map(({name,address})=>[name,address]));
  if (bulbDevicesSignature !== ui.bulbDevicesSignature) {
    ui.bulbDevicesSignature=bulbDevicesSignature;
    const selected=bulbSelect.value;
    if (bulbDevices.length) {
      bulbSelect.replaceChildren(...bulbDevices.map((device)=>new Option(`${device.name} · ${device.address}`,device.address)));
      if (bulbDevices.some((device)=>device.address===bulb.connectedAddress)) bulbSelect.value=bulb.connectedAddress;
      else if (bulbDevices.some((device)=>device.address===selected)) bulbSelect.value=selected;
      else bulbSelect.selectedIndex=0;
    } else {
      bulbSelect.replaceChildren(new Option("Searching for H6001...", ""));
    }
  } else if (bulb.connected && bulbSelect.value !== bulb.connectedAddress) {
    bulbSelect.value=bulb.connectedAddress;
  }

  setButtonLabel($("#bulbConnectButton"),bulb.connected ? "Disconnect" : bulbConnecting ? "Connecting" : "Connect");
  setText("#bulbConnectionHint",bulb.connected
    ? `Connected to ${bulb.connectedAddress}`
    : bulbConnecting
      ? "Opening a separate Bluetooth link to the bulb."
      : bulbDevices.length
        ? "H6001 found. Connect to enable its controls."
        : "The shared scan finds both Govee devices.");
  const bulbBadge=$("#bulbBadge");
  bulbBadge.className=`mini-status ${bulb.connected ? "online" : bulbConnecting ? "connecting" : "offline"}`;
  setText(bulbBadge.querySelector("span"),bulb.connected ? "Connected" : bulbConnecting ? "Linking" : "Offline");
  $(".bulb-card").classList.toggle("connected",Boolean(bulb.connected));
  $(".bulb-card").classList.toggle("powered",Boolean(bulb.connected && bulb.powerOn));
  const bulbPower=$("#bulbPowerButton");
  bulbPower.classList.toggle("on",Boolean(bulb.connected && bulb.powerOn));
  bulbPower.setAttribute("aria-checked",String(Boolean(bulb.connected && bulb.powerOn)));
  setText("#bulbPowerState",!bulb.connected ? (bulbConnecting ? "LINKING" : "OFFLINE") : bulb.powerOn ? "ON" : "STANDBY");
  setText("#bulbPowerHint",!bulb.connected ? "Connect to control the bulb" : bulb.powerOn ? "Click to turn the bulb off" : "Click to turn the bulb on");
  const bulbBrightness=$("#bulbBrightness");
  if (bulb.brightnessKnown && document.activeElement !== bulbBrightness) {
    bulbBrightness.value=bulb.brightness;
    setRangeFill(bulbBrightness);
    setText("#bulbBrightnessOutput",`${bulb.brightness}%`);
  }
  setText("#bulbBrightnessHint",!bulb.connected
    ? "Connect to read the bulb's reported level."
    : bulb.brightnessKnown
      ? `Bulb reports ${bulb.brightness}% · raw ${bulb.brightnessRaw}/100`
      : "Waiting for brightness readback...");

  const powerOn = Boolean(state.connected && state.powerOn);
  $(".connection-card").classList.toggle("connected", Boolean(state.connected));
  $(".connection-card").classList.toggle("powered", powerOn);
  const powerButton=$("#masterPowerButton");
  powerButton.classList.toggle("on",powerOn);
  powerButton.setAttribute("aria-checked",String(powerOn));
  setText("#powerState",!state.connected ? (connecting ? "LINKING" : "OFFLINE") : powerOn ? "ON" : "STANDBY");
  setText("#powerHint",!state.connected ? "Connect to control the strip" : powerOn ? "Click to turn every segment off" : "Click to wake every segment");
  const linkMetric = $("#linkMetric");
  setText(linkMetric,state.connected ? (transportHealthy ? "ACK verified" : "Connected") : connecting ? "Linking" : "Offline");
  linkMetric.classList.toggle("online", Boolean(state.connected));

  setText("#modeBadge",captureRecovering ? "RECOVERING" : state.mode.toUpperCase());
  $("#modeBadge").classList.toggle("active",state.mode!=="idle");
  const capturing=["preview","screen"].includes(state.mode);
  $(".preview-card").classList.toggle("capturing",capturing);
  $(".preview-card").classList.toggle("calibrating",ui.calibration.active);
  setButtonLabel($("#previewButton"), state.mode === "preview" ? "Refresh preview" : "Preview only");
  setButtonLabel($("#startSyncButton"), captureRecovering ? "Restart sync" : state.mode === "screen" ? "Sync running" : "Start sync");
  $("#stopCaptureButton").disabled = !capturing || ui.busyButtons.has($("#stopCaptureButton"));
  if (!ui.colorDirty && state.delivery) {
    renderDelivery(state.delivery.status, state.delivery.message, state.delivery.color);
  }
  renderActivity(state.activity);
  updateCalibrationGuide();
  syncButtonAvailability();

  if (ui.liveMapVisible && state.previewAvailable && ["preview","screen"].includes(state.mode)) startPreviewRefresh();
  else stopPreviewRefresh();
}

function updateRangeOutputs() {
  $("#brightnessOutput").textContent=`${$("#deviceBrightness").value}%`;
  $("#bulbBrightnessOutput").textContent=`${$("#bulbBrightness").value}%`;
  $("#fpsOutput").textContent=$("#fpsRange").value;
  $("#paletteOutput").textContent=Number($("#paletteRange").value)===15 ? "OFF" : $("#paletteRange").value;
  $("#smoothingOutput").textContent=`${$("#smoothingRange").value}%`;
  $("#reachOutput").textContent=`${$("#reachRange").value}%`;
  $("#cornerReachOutput").textContent=`${$("#cornerReachRange").value}%`;
  $("#overlapOutput").textContent=`${$("#overlapRange").value}%`;
  $("#edgeWeightOutput").textContent=`${$("#edgeWeightRange").value}%`;
  $("#trimOutput").textContent=`${$("#trimRange").value}%`;
  $("#ignoreBlackOutput").textContent=$("#ignoreBlackRange").value;
  $("#highlightBoostOutput").textContent=`${$("#highlightBoostRange").value}%`;
  $("#shadowWeightOutput").textContent=`${$("#shadowWeightRange").value}%`;
  $("#blackBarThresholdOutput").textContent=$("#blackBarThresholdRange").value;
  $("#adaptiveStrengthOutput").textContent=`${$("#adaptiveStrengthRange").value}%`;
  $("#sceneCutOutput").textContent=(Number($("#sceneCutRange").value)/100).toFixed(2);
  $("#blackCutoffOutput").textContent=$("#blackCutoffRange").value;
  $("#quantOutput").textContent=$("#quantRange").value;
  $("#saturationOutput").textContent=`${$("#saturationRange").value}%`;
  $("#outputLevelOutput").textContent=`${$("#outputLevelRange").value}%`;
  $("#gammaOutput").textContent=(Number($("#gammaRange").value)/100).toFixed(2);
  $("#redGainOutput").textContent=`${$("#redGainRange").value}%`;
  $("#greenGainOutput").textContent=`${$("#greenGainRange").value}%`;
  $("#blueGainOutput").textContent=`${$("#blueGainRange").value}%`;
  $("#zoneOffsetOutput").textContent=`${Number($("#zoneOffsetRange").value)>0?"+":""}${$("#zoneOffsetRange").value}%`;
  $("#zoneWidthOutput").textContent=`${$("#zoneWidthRange").value}%`;
  $("#zoneDepthOutput").textContent=`${$("#zoneDepthRange").value}%`;
  $("#zoneLevelOutput").textContent=`${$("#zoneLevelRange").value}%`;
  $("#zoneRedOutput").textContent=`${$("#zoneRedRange").value}%`;
  $("#zoneGreenOutput").textContent=`${$("#zoneGreenRange").value}%`;
  $("#zoneBlueOutput").textContent=`${$("#zoneBlueRange").value}%`;
}

function startPreviewRefresh() {
  if (ui.previewActive || !ui.liveMapVisible) return;
  ui.previewActive=true;
  schedulePreviewRefresh(0);
}

function schedulePreviewRefresh(delay=500) {
  if (!ui.previewActive || !ui.liveMapVisible) return;
  clearTimeout(ui.previewTimer);
  ui.previewTimer=setTimeout(loadPreviewFrame,delay);
}

function loadPreviewFrame() {
  if (!ui.previewActive || !ui.liveMapVisible) return;
  if (document.hidden) {
    schedulePreviewRefresh(2000);
    return;
  }
  if (ui.previewLoading) {
    schedulePreviewRefresh(250);
    return;
  }
  ui.previewLoading=true;
  const img=$("#previewImage");
  const finish=(loaded)=>{
    ui.previewLoading=false;
    img.onload=null;
    img.onerror=null;
    if (loaded && ui.previewActive) {
      img.hidden=false;
      $("#previewPlaceholder").hidden=true;
    }
    schedulePreviewRefresh(500);
  };
  img.onload=()=>finish(true);
  img.onerror=()=>finish(false);
  img.src=`/api/preview.jpg?t=${Date.now()}`;
}

function stopPreviewRefresh() {
  ui.previewActive=false;
  if (ui.previewTimer) clearTimeout(ui.previewTimer);
  ui.previewTimer=null;
  ui.previewLoading=false;
  const img=$("#previewImage");
  img.onload=null;
  img.onerror=null;
  img.hidden=true;
  $("#previewPlaceholder").hidden=false;
  if (ui.state && ui.liveMapVisible) renderZoneMap(ui.state);
}

function setLiveMapVisibility(visible,{syncDetails=true}={}) {
  ui.liveMapVisible=Boolean(visible);
  const card=$(".preview-card");
  const details=$("#screenMapDetails");
  card?.classList.toggle("map-hidden",!ui.liveMapVisible);
  if (syncDetails && details && details.open !== ui.liveMapVisible) details.open=ui.liveMapVisible;
  if (!ui.liveMapVisible) {
    stopPreviewRefresh();
    return;
  }
  ui.zoneMapSignature="";
  if (ui.state) renderZoneMap(ui.state,true);
  if (ui.state?.previewAvailable && ["preview","screen"].includes(ui.state.mode)) startPreviewRefresh();
}

async function saveSettings(extra={}) {
  const mapping=currentMapping();
  const payload=await post("/api/settings",{
    monitor:Number($("#monitorSelect").value||0),
    mapping,
    fps:Number($("#fpsRange").value),
    paletteSize:Number($("#paletteRange").value),
    smoothing:Number($("#smoothingRange").value)/100,
    zoneReach:Number($("#reachRange").value)/100,
    cornerReach:Math.max(Number($("#reachRange").value),Number($("#cornerReachRange").value))/100,
    zoneOverlap:Number($("#overlapRange").value)/100,
    deviceBrightness:Number($("#deviceBrightness").value),
    ...advancedSettingsPayload(),
    ...extra,
  });
  ui.mappingDirty=false;
  ui.advancedDirty=false;
  if (ui.state) {
    populateMapping(ui.state,true);
    ui.zoneMapSignature="";
    renderZoneMap(ui.state,true);
  }
  return payload;
}

function bindEvents() {
  $("#solidTab").addEventListener("click",()=>setTab("solid"));
  $("#screenTab").addEventListener("click",()=>setTab("screen"));

  const wheel=$("#colorWheel");
  let dragging=false;
  wheel.addEventListener("pointerdown",(event)=>{ dragging=true; wheel.setPointerCapture(event.pointerId); wheelPointer(event); });
  wheel.addEventListener("pointermove",(event)=>{ if(dragging) wheelPointer(event); });
  wheel.addEventListener("pointerup",()=>dragging=false);
  wheel.addEventListener("pointercancel",()=>dragging=false);

  const bulbWheel=$("#bulbColorWheel");
  let bulbDragging=false;
  bulbWheel.addEventListener("pointerdown",(event)=>{ bulbDragging=true; bulbWheel.setPointerCapture(event.pointerId); bulbWheelPointer(event); });
  bulbWheel.addEventListener("pointermove",(event)=>{ if(bulbDragging) bulbWheelPointer(event); });
  bulbWheel.addEventListener("pointerup",()=>bulbDragging=false);
  bulbWheel.addEventListener("pointercancel",()=>bulbDragging=false);

  $("#stripRenameButton").addEventListener("click",()=>openDeviceNameDialog("strip"));
  $("#bulbRenameButton").addEventListener("click",()=>openDeviceNameDialog("bulb"));
  $("#deviceNameCloseButton").addEventListener("click",()=>$("#deviceNameDialog").close());
  $("#deviceNameCancelButton").addEventListener("click",()=>$("#deviceNameDialog").close());
  $("#deviceNameDialog").addEventListener("click",(event)=>{
    if (event.target === event.currentTarget) event.currentTarget.close();
  });
  $("#deviceNameForm").addEventListener("submit",(event)=>{
    event.preventDefault();
    const device=ui.renameDevice;
    const name=$("#deviceNameInput").value.trim().replace(/\s+/g," ");
    if (!device || !name) {
      toast("Enter a device name",true);
      return;
    }
    runAction($("#deviceNameSaveButton"),async()=>{
      await post("/api/device/name",{device,name});
      $("#deviceNameDialog").close();
    },()=>`${device === "strip" ? "H6199 strip" : "H6001 bulb"} renamed to ${name}`);
  });

  $("#hexInput").addEventListener("change",(event)=>{
    if (!setColor(event.target.value)) {
      toast("Enter a valid six-digit hex color",true);
      event.target.value=ui.currentColor;
    }
  });
  $$(".swatch").forEach((button)=>{
    button.dataset.tooltip=`Use the ${button.getAttribute("aria-label") || "preset"} color preset.`;
    button.removeAttribute("title");
    button.addEventListener("click",()=>setColor(button.dataset.color));
  });

  $("#scanButton").addEventListener("click",()=>runAction($("#scanButton"),()=>post("/api/scan"),"Bluetooth scan started"));
  $("#connectButton").addEventListener("click",()=>runAction($("#connectButton"),async()=>{
    if (ui.state?.connected) await post("/api/disconnect");
    else {
      const address=$("#deviceSelect").value;
      if (!address) throw new Error("No H6199 is selected. Scan first.");
      await post("/api/connect",{address});
    }
  }));

  $("#bulbConnectButton").addEventListener("click",()=>runAction($("#bulbConnectButton"),async()=>{
    if (ui.state?.bulb?.connected) await post("/api/bulb/disconnect");
    else {
      const address=$("#bulbDeviceSelect").value;
      if (!address) throw new Error("No H6001 bulb is selected. Scan first.");
      await post("/api/bulb/connect",{address});
    }
  }));

  $("#bulbPowerButton").addEventListener("click",()=>runAction($("#bulbPowerButton"),async()=>{
    const next=!Boolean(ui.state?.bulb?.powerOn);
    await post("/api/bulb/power",{on:next});
    toast(next ? "Bulb powered on" : "Bulb powered off");
  }));

  $("#bulbColorInput").addEventListener("input",(event)=>setBulbPickerColor(event.target.value));
  $("#bulbHexInput").addEventListener("change",(event)=>{
    if (!setBulbPickerColor(event.target.value)) {
      toast("Enter a valid six-digit bulb color",true);
      setBulbPickerColor(ui.state?.settings?.bulbColor || "#FFD400");
    }
  });
  $("#bulbMatchButton").addEventListener("click",()=>{
    const targetColor=ui.currentColor;
    runAction($("#bulbMatchButton"),async()=>{
      setBulbPickerColor(targetColor);
      await post("/api/bulb/color",{color:targetColor});
    },`Bulb matched to ${targetColor}`);
  });
  $("#bulbApplyButton").addEventListener("click",()=>runAction($("#bulbApplyButton"),async()=>{
    const color=$("#bulbHexInput").value;
    if (!setBulbPickerColor(color)) throw new Error("Enter a valid six-digit bulb color");
    await post("/api/bulb/color",{color:$("#bulbHexInput").value});
  },()=>`Bulb set to ${$("#bulbHexInput").value}`));

  $("#masterPowerButton").addEventListener("click",()=>runAction($("#masterPowerButton"),async()=>{
    const next=!Boolean(ui.state?.powerOn);
    await post("/api/power",{on:next});
    toast(next ? "Lights powered on" : "Lights powered off");
  }));

  $("#applySolidButton").addEventListener("click",()=>{
    const targetColor=ui.currentColor;
    runAction($("#applySolidButton"),async()=>{
      ui.colorDirty=false;
      renderDelivery("sending", `Sending ${targetColor} to the controller`, targetColor);
      try {
        await post("/api/solid",{color:targetColor});
        if (ui.state?.delivery) renderDelivery(ui.state.delivery.status, ui.state.delivery.message, ui.state.delivery.color);
      } catch (error) {
        renderDelivery("error", error.message || "Color delivery failed", targetColor);
        throw error;
      }
    },()=>`Locked ${targetColor} across all 15 segments`);
  });

  $("#previewButton").addEventListener("click",()=>runAction($("#previewButton"),async()=>{
    await saveSettings();
    await post("/api/preview/start");
  },"Screen preview started"));
  $("#startSyncButton").addEventListener("click",()=>runAction($("#startSyncButton"),async()=>{
    await saveSettings();
    await post("/api/screen/start");
  },"Screen sync started"));
  $("#stopCaptureButton").addEventListener("click",()=>runAction($("#stopCaptureButton"),()=>post("/api/capture/stop"),"Screen capture stopped"));

  $("#screenMapDetails").addEventListener("toggle",(event)=>{
    if (ui.calibration.active && !event.currentTarget.open) {
      event.currentTarget.open=true;
      return;
    }
    setLiveMapVisibility(event.currentTarget.open,{syncDetails:false});
  });

  $("#saveMappingButton").addEventListener("click",()=>runAction($("#saveMappingButton"),()=>saveSettings(),"Segment mapping saved"));
  $("#guidedMappingButton").addEventListener("click",()=>runAction($("#guidedMappingButton"),()=>beginGuidedMapping()));
  $("#guideBackButton").addEventListener("click",()=>runAction($("#guideBackButton"),()=>previousGuidedStep()));
  $("#guideSkipButton").addEventListener("click",()=>runAction($("#guideSkipButton"),()=>skipGuidedStep()));
  $("#guideCancelButton").addEventListener("click",()=>runAction($("#guideCancelButton"),()=>finishGuidedMapping(false)));
  $("#mappingGrid").addEventListener("change",(event)=>{
    if (!event.target.matches("select")) return;
    ui.mappingDirty=true;
    ui.zoneMapSignature="";
    if (ui.state) renderZoneMap(ui.state,true);
  });

  $("#deviceBrightness").addEventListener("change",async(event)=>{
    try {
      const value=Number(event.target.value);
      if (ui.state?.connected) await post("/api/brightness",{value});
      else await saveSettings({deviceBrightness:value});
      toast(`Brightness set to ${value}%`);
    } catch (error) { toast(error.message,true); }
  });
  const sendBulbBrightness=async(value,notify=false)=>{
    try {
      await post("/api/bulb/brightness",{value});
      if (notify) toast(`Bulb brightness set to ${value}%`);
    } catch (error) { toast(error.message,true); }
  };
  $("#bulbBrightness").addEventListener("input",(event)=>{
    clearTimeout(ui.bulbBrightnessTimer);
    const value=Number(event.target.value);
    ui.bulbBrightnessTimer=setTimeout(()=>sendBulbBrightness(value),180);
  });
  $("#bulbBrightness").addEventListener("change",async(event)=>{
    clearTimeout(ui.bulbBrightnessTimer);
    await sendBulbBrightness(Number(event.target.value),true);
  });
  $("#monitorSelect").addEventListener("change",async()=>{
    try { await saveSettings(); } catch (error) { toast(error.message,true); }
  });
  $$(".range").forEach((input)=>input.addEventListener("input",()=>{ setRangeFill(input); updateRangeOutputs(); }));
  $("#reachRange").addEventListener("input",()=>{
    const corner=$("#cornerReachRange");
    if (Number(corner.value) < Number($("#reachRange").value)) {
      corner.value=$("#reachRange").value;
      setRangeFill(corner);
      updateRangeOutputs();
    }
  });
  ["#fpsRange","#paletteRange","#smoothingRange","#reachRange","#cornerReachRange","#overlapRange"].forEach((selector)=>{
    $(selector).addEventListener("change",async()=>{
      try {
        setPresetIndicator("custom");
        ui.advancedDirty=true;
        await saveSettings({qualityPreset:"custom"});
        toast("Screen sampling updated");
      } catch (error) { toast(error.message || "Could not update screen sampling",true); }
    });
  });

  const advancedControls=[
    "#captureWidthSelect","#sampleModeSelect","#linearLightToggle","#autoBlackBarsToggle",
    "#edgeWeightRange","#trimRange","#ignoreBlackRange","#highlightBoostRange","#shadowWeightRange","#blackBarThresholdRange",
    "#adaptiveSmoothingToggle","#adaptiveStrengthRange","#sceneCutRange","#blackCutoffRange","#quantRange",
    "#saturationRange","#outputLevelRange","#gammaRange","#redGainRange","#greenGainRange","#blueGainRange",
  ];
  advancedControls.forEach((selector)=>{
    $(selector).addEventListener("input",()=>{
      ui.advancedDirty=true;
      setPresetIndicator("custom");
    });
    $(selector).addEventListener("change",()=>{
      ui.advancedDirty=true;
      setPresetIndicator("custom");
    });
  });

  const zoneControls=[
    "#zoneOffsetRange","#zoneWidthRange","#zoneDepthRange","#zoneLevelRange",
    "#zoneRedRange","#zoneGreenRange","#zoneBlueRange",
  ];
  zoneControls.forEach((selector)=>{
    $(selector).addEventListener("input",()=>{
      readZoneEditor();
      ui.advancedDirty=true;
      setPresetIndicator("custom");
      ui.zoneMapSignature="";
      if (ui.state) renderZoneMap(ui.state,true);
    });
  });

  $("#zoneCalibrationSelect").addEventListener("change",(event)=>{
    readZoneEditor();
    ui.calibrationZone=Number(event.target.value || 0);
    ui.selectedZone=ui.calibrationZone;
    syncZoneEditor();
    ui.zoneMapSignature="";
    if (ui.state) renderZoneMap(ui.state,true);
  });

  $$(".preset-button").forEach((button)=>button.addEventListener("click",()=>{
    const name=button.dataset.preset;
    runAction(button,async()=>{
      setPresetControls(name);
      await saveSettings({qualityPreset:name});
    },`${name === "fidelity" ? "Fidelity" : name === "latency" ? "Low Latency" : name === "balanced" ? "Balanced" : "Stable BLE"} profile applied`);
  }));

  $("#resetZoneButton").addEventListener("click",()=>{
    ui.zoneCalibration[ui.calibrationZone]={...DEFAULT_ZONE_CALIBRATION};
    syncZoneEditor();
    ui.advancedDirty=true;
    setPresetIndicator("custom");
    ui.zoneMapSignature="";
    if (ui.state) renderZoneMap(ui.state,true);
    toast(`Z${String(ui.calibrationZone+1).padStart(2,"0")} reset — apply settings to save`);
  });
  $("#resetAllZonesButton").addEventListener("click",()=>{
    ui.zoneCalibration=freshZoneCalibration();
    syncZoneEditor();
    ui.advancedDirty=true;
    setPresetIndicator("custom");
    ui.zoneMapSignature="";
    if (ui.state) renderZoneMap(ui.state,true);
    toast("All zone corrections reset — apply settings to save");
  });
  $("#applyAdvancedButton").addEventListener("click",()=>runAction($("#applyAdvancedButton"),()=>saveSettings(),"Advanced fidelity settings applied"));

  document.addEventListener("visibilitychange",()=>{
    if (!document.hidden && ui.previewActive) schedulePreviewRefresh(0);
    schedulePoll(0);
  });
  document.addEventListener("keydown",(event)=>{
    if (event.key === "Escape" && ui.calibration.active && !ui.calibration.busy) {
      finishGuidedMapping(false).catch((error)=>toast(error.message || "Could not restore the previous light mode",true));
    }
  });

  $("#shutdownButton").addEventListener("click",async()=>{
    if (!confirm("Stop the H6199 local controller service?")) return;
    try {
      await post("/api/shutdown");
      document.body.innerHTML='<main class="shutdown-screen"><strong>H6199 Studio</strong><p>Local service stopped. You can close this tab.</p></main>';
    } catch (error) { toast(error.message,true); }
  });
}

function pollDelay() {
  if (document.hidden) return 8000;
  if (ui.state?.connecting || ui.state?.bulb?.connecting) return 750;
  if (["preview","screen"].includes(ui.state?.mode)) return 1500;
  if (ui.state?.connected || ui.state?.bulb?.connected) return 2500;
  return 3000;
}

function schedulePoll(delay=pollDelay()) {
  clearTimeout(ui.pollTimer);
  ui.pollTimer=setTimeout(poll,delay);
}

async function poll() {
  if (ui.pollInFlight) return;
  ui.pollInFlight=true;
  try {
    const state=await api("/api/state");
    updateState(state);
  } catch (_error) {
    setText("#statusText","Local service unavailable");
    const badge=$("#connectionBadge");
    badge.className="connection-badge offline";
    setText(badge.querySelector("b"),"Service lost");
  } finally {
    ui.pollInFlight=false;
    schedulePoll();
  }
}

drawColorWheels();
updateWheelCursors();
bindEvents();
bindTooltips();
$$(".range").forEach(setRangeFill);
poll();
