"use strict";
const MAX_BYTES = 15 * 1024 * 1024; // mirrors server.py MAX_UPLOAD_BYTES
const TYPES = ["image/png", "image/jpeg", "image/webp", "image/gif", "image/bmp"];
const $ = (id) => document.getElementById(id);

let file = null, fileName = "logo", svgText = "", origUrl = null, svgUrl = null, inflight = null, timer = null;

function setStatus(msg, kind = "") {
  $("status").textContent = msg;
  $("status").className = "mute small " + kind;
}

function show(img, empty, url) {
  img.src = url;
  img.hidden = false;
  empty.hidden = true;
}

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

function query() {
  const multi = $("colors").value !== "1";
  const p = new URLSearchParams({
    colors: $("colors").value,
    invert: multi ? "auto" : $("invert").value,
    speckle: $("speckle").value,
    scale: $("scale").value,
    crop: $("crop").checked,
    label: $("label").value,
  });
  if (!multi && !$("threshold-auto").checked) p.set("threshold", $("threshold").value);
  if (!multi && !$("color-auto").checked) p.set("color", $("color").value);
  return p;
}

async function run() {
  if (!file) return;
  inflight?.abort(); // only the latest settings matter
  const ctl = (inflight = new AbortController());
  setStatus("Tracing…", "busy");
  try {
    const res = await fetch("/api/trace?" + query(), {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body: file,
      signal: ctl.signal,
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.error || `Server error (${res.status})`);
    }
    svgText = await res.text();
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
  } catch (e) {
    if (e.name === "AbortError") return;
    setStatus(e.message === "Failed to fetch" ? "Can't reach the local server — is server.py running?" : e.message, "error");
  } finally {
    if (inflight === ctl) inflight = null;
  }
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
