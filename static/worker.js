// Runs svg_creator.py in Pyodide (CPython on WebAssembly), off the main thread.
// Everything loads same-origin from vendor/ (see build.py); images never leave the device.
// Protocol: in  {id, bytes: ArrayBuffer, opts}  ->  out {id, svg} | {id, error}
//           out {ready: true} | {fatal: message} once at start-up.

import { loadPyodide } from "./vendor/pyodide/pyodide.mjs"; // module worker: Pyodide 314+ needs one

const PY_TRACE = `
import io, json
from PIL import Image
import svg_creator

ALLOWED_FORMATS = {"PNG", "JPEG", "WEBP", "GIF", "BMP"}
Image.MAX_IMAGE_PIXELS = 30_000_000  # Pillow raises at ~2x: decompression-bomb guard
svg_creator.MAX_WORK_PIXELS = 24_000_000  # wasm memory/time budget (native: 40M)

def run(data, opts_json):
    opts = json.loads(opts_json)
    try:
        with Image.open(io.BytesIO(bytes(data))) as img:
            if img.format not in ALLOWED_FORMATS:
                return {"error": "Use a PNG, JPEG, WebP, GIF or BMP image."}
            return {"svg": svg_creator.trace(img, **opts)}
    except ValueError as e:  # includes the "no foreground found" hint
        return {"error": str(e)}
    except (OSError, Image.DecompressionBombError):
        return {"error": "Unsupported, corrupt or too large image."}
`;

const ready = (async () => {
  const py = await loadPyodide({ indexURL: "vendor/pyodide/" });
  await py.loadPackage(["numpy", "pillow", "vendor/pyodide/potracer-0.0.4-py2.py3-none-any.whl"],
    { messageCallback: () => {} });
  const src = await fetch("svg_creator.py");
  if (!src.ok) throw new Error(`svg_creator.py: HTTP ${src.status}`);
  py.FS.writeFile("/home/pyodide/svg_creator.py", await src.text());
  py.runPython(PY_TRACE);
  return py.globals.get("run");
})();

ready.then(() => postMessage({ ready: true }), (e) => postMessage({ fatal: String(e && e.message || e) }));

// Option keys/types the Python side accepts; anything else is dropped.
function cleanOpts(o) {
  const int = (v, lo, hi) => (Number.isInteger(v) && v >= lo && v <= hi ? v : undefined);
  const out = {
    colors: int(o.colors, 1, 8) ?? 1,
    scale: int(o.scale, 1, 8) ?? 4,
    speckle: int(o.speckle, 0, 1000) ?? 20,
    crop: o.crop !== false,
    label: typeof o.label === "string" && o.label ? o.label.slice(0, 100) : "Logo",
  };
  const t = int(o.threshold, 0, 255);
  if (t !== undefined) out.threshold = t;
  if (o.invert === true || o.invert === false) out.invert = o.invert;
  if (typeof o.color === "string" && /^#[0-9a-fA-F]{6}$/.test(o.color)) out.color = o.color;
  return out;
}

onmessage = async ({ data: { id, bytes, opts } }) => {
  let run;
  try {
    run = await ready;
  } catch (e) {
    return postMessage({ id, error: "The tracing engine failed to load." });
  }
  let result;
  try {
    result = run(new Uint8Array(bytes), JSON.stringify(cleanOpts(opts)));
    postMessage({ id, ...result.toJs({ dict_converter: Object.fromEntries }) });
  } catch (e) {
    console.error(e);
    postMessage({ id, error: "Tracing failed unexpectedly." });
  } finally {
    result?.destroy?.();
  }
};
