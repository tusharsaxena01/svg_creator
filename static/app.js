"use strict";
const MAX_BYTES = 15 * 1024 * 1024;
const TYPES = ["image/png", "image/jpeg", "image/webp", "image/gif", "image/bmp"];
const $ = (id) => document.getElementById(id);

let file = null, fileName = "logo", svgText = "", origUrl = null, svgUrl = null, timer = null;
let engineReady = false, engineFailed = false, busy = false, queued = false, jobId = 0;

function setStatus(msg, kind = "") {
  $("status").textContent = msg;
  $("status").className = "mute small " + kind;
}

function show(img, empty, url) {
  img.src = url;
  img.hidden = false;
  empty.hidden = true;
}

// Tracing runs in Pyodide inside a worker (see worker.js); the image never leaves this device.
const worker = new Worker("worker.js", { type: "module" });
setStatus("Loading tracing engine (first visit downloads ~17 MB)…", "busy");
worker.onmessage = ({ data }) => {
  if (data.ready) {
    engineReady = true;
    if (!busy) setStatus(file ? "" : "Ready — add an image.");
    return;
  }
  if (data.fatal) {
    engineFailed = true;
    console.error("engine failed to load:", data.fatal);
    return setStatus("The tracing engine failed to load. Check your connection and reload.", "error");
  }
  busy = false;
  if (queued) return run(); // settings changed meanwhile: only the latest result matters
  if (data.error) return setStatus(data.error, "error");
  render(data.svg);
};
worker.onerror = (e) => {
  console.error(e);
  engineFailed = true;
  busy = false;
  setStatus("The tracing engine crashed. Reload the page to try again.", "error");
};

function load(f) {
  if (!f) return;
  if (!TYPES.includes(f.type)) return setStatus("Use a PNG, JPEG, WebP, GIF or BMP image.", "error");
  if (f.size > MAX_BYTES) return setStatus("Image must be under 15 MB.", "error");
  file = f;
  fileName = (f.name || "screenshot").replace(/\.[^.]+$/, "") || "logo";
  if (origUrl) URL.revokeObjectURL(origUrl);
  origUrl = URL.createObjectURL(f);
  show($("orig"), $("orig-empty"), origUrl);
  run();
}

function options() {
  const multi = $("colors").value !== "1";
  const o = {
    colors: +$("colors").value,
    speckle: +$("speckle").value,
    scale: +$("scale").value,
    crop: $("crop").checked,
    label: $("label").value,
  };
  if (!multi) {
    if ($("invert").value !== "auto") o.invert = $("invert").value === "true";
    if (!$("threshold-auto").checked) o.threshold = +$("threshold").value;
    if (!$("color-auto").checked) o.color = $("color").value;
  }
  return o;
}

async function run() {
  if (!file) return;
  if (engineFailed) return setStatus("The tracing engine isn't available. Reload the page to try again.", "error");
  if (busy) { queued = true; return; } // Python is synchronous: queue, don't pile up jobs
  busy = true;
  queued = false;
  setStatus(engineReady ? "Tracing…" : "Loading tracing engine…", "busy");
  try {
    const bytes = await file.arrayBuffer();
    worker.postMessage({ id: ++jobId, bytes, opts: options() }, [bytes]);
  } catch (e) {
    busy = false;
    setStatus("Couldn't read that file.", "error");
  }
}

function render(svg) {
  svgText = svg;
  if (svgUrl) URL.revokeObjectURL(svgUrl);
  // Shown via <img>, so any script inside an SVG could never run.
  svgUrl = URL.createObjectURL(new Blob([svgText], { type: "image/svg+xml" }));
  show($("result"), $("result-empty"), svgUrl);
  const paths = (svgText.match(/M/g) || []).length;
  const fills = [...svgText.matchAll(/fill="(#[0-9a-f]{6})"/gi)].map((m) => m[1]);
  $("swatches").replaceChildren(...fills.map((c) => {
    const el = document.createElement("span");
    el.className = "swatch";
    el.style.background = c; // regex-validated hex; CSSOM writes are CSP-safe
    el.title = c;
    el.setAttribute("role", "img");
    el.setAttribute("aria-label", c);
    return el;
  }));
  setStatus(`${(svgText.length / 1024).toFixed(1)} KB · ${fills.length} colour${fills.length === 1 ? "" : "s"} · ${paths} shapes`);
  $("copy").disabled = $("download").disabled = false;
}

function rerun() {
  $("colors-out").value = $("colors").value;
  $("mono").disabled = $("colors").value !== "1"; // threshold/polarity/colour only apply to 1 colour
  $("threshold").disabled = $("threshold-auto").checked;
  $("color").disabled = $("color-auto").checked;
  $("threshold-out").value = $("threshold-auto").checked ? "auto" : $("threshold").value;
  $("speckle-out").value = $("speckle").value;
  $("scale-out").value = $("scale").value;
  clearTimeout(timer);
  timer = setTimeout(run, 300); // debounce slider drags
}

// Inputs: picker, drag-and-drop anywhere on the page, paste.
$("file").addEventListener("change", (e) => { load(e.target.files[0]); e.target.value = ""; });
const drop = $("drop");
let depth = 0;
window.addEventListener("dragenter", (e) => { e.preventDefault(); depth++; drop.classList.add("over"); });
window.addEventListener("dragleave", () => { if (--depth <= 0) { depth = 0; drop.classList.remove("over"); } });
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", (e) => {
  e.preventDefault();
  depth = 0;
  drop.classList.remove("over");
  load(e.dataTransfer.files[0]);
});
window.addEventListener("paste", (e) => {
  const item = [...e.clipboardData.items].find((i) => i.kind === "file" && i.type.startsWith("image/"));
  if (item) load(item.getAsFile());
});

$("opts").addEventListener("input", rerun);
$("opts").addEventListener("submit", (e) => e.preventDefault());

document.querySelectorAll(".seg button").forEach((b) =>
  b.addEventListener("click", () => {
    document.querySelectorAll(".seg button").forEach((o) => o.setAttribute("aria-pressed", o === b));
    $("result-stage").className = "stage bg-" + b.dataset.bg;
  }));

$("download").addEventListener("click", () => {
  const a = Object.assign(document.createElement("a"), { href: svgUrl, download: fileName + ".svg" });
  a.click();
});
$("copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(svgText);
    setStatus("SVG markup copied to clipboard.");
  } catch {
    setStatus("Copy failed — your browser blocked clipboard access.", "error");
  }
});
