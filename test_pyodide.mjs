// Runs test_svg_creator.py inside the exact Pyodide build the site ships
// (dist/vendor/pyodide, from build.py), so the browser runtime is tested,
// not just native CPython. Usage: python build.py && node test_pyodide.mjs
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = dirname(fileURLToPath(import.meta.url));
const vendor = join(root, "dist", "vendor", "pyodide") + "/";
const { loadPyodide } = await import(join(vendor, "pyodide.mjs"));

const py = await loadPyodide({ indexURL: vendor });
await py.loadPackage(["numpy", "pillow", join(vendor, "potracer-0.0.4-py2.py3-none-any.whl")],
  { messageCallback: () => {} });
for (const f of ["svg_creator.py", "test_svg_creator.py"]) {
  py.FS.writeFile(`/home/pyodide/${f}`, readFileSync(join(root, f), "utf8"));
}
const ok = py.runPython(`
import sys, unittest
sys.path.insert(0, "/home/pyodide")
print(sys.version.split()[0], "numpy", __import__("numpy").__version__, "Pillow", __import__("PIL").__version__)
suite = unittest.defaultTestLoader.loadTestsFromName("test_svg_creator")
unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful()
`);
process.exit(ok ? 0 : 1);
