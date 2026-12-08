#!/usr/bin/env python3
"""Build the static site (GitHub Pages) into dist/.

Usage: python build.py            then serve: python -m http.server -d dist

Copies static/ and svg_creator.py, and vendors the Pyodide runtime plus the
wheels svg_creator needs, so the deployed page loads nothing from third
parties. Every vendored file is pinned by sha256: a changed or tampered
download fails the build. Downloads are cached in .cache/.

To upgrade Pyodide: bump PYODIDE, update file names/hashes below (the numpy
and pillow hashes are listed in that release's pyodide-lock.json), rebuild,
and run `node test_pyodide.mjs`.
"""
import hashlib
import shutil
import sys
import urllib.request
from pathlib import Path

PYODIDE = "314.0.8"
CDN = f"https://cdn.jsdelivr.net/pyodide/v{PYODIDE}/full/"
PYPI = "https://files.pythonhosted.org/packages/"

# name -> (url, sha256)
VENDOR = {
    "pyodide.mjs": (CDN + "pyodide.mjs",
                    "1bb8cc14f9405aaa7cd4e00c12edd0a8539de9cc026618d6ee5a9663f367dc70"),
    "pyodide.asm.mjs": (CDN + "pyodide.asm.mjs",
                        "22514b8be6980e28a02c8b1d6387ce8dfe666fc4edf8d547cff5dce29ff4d972"),
    "pyodide.asm.wasm": (CDN + "pyodide.asm.wasm",
                         "e14d49ceca9b4a0e274ea918f3a898de2d3880b6e5573a6cfe1a2267ecc70329"),
    "python_stdlib.zip": (CDN + "python_stdlib.zip",
                          "2bd3394a145bfbbe5bbc9d9d6ab9136abbb986c6fef6c142b3a2962227aa5c28"),
    "pyodide-lock.json": (CDN + "pyodide-lock.json",
                          "5dc2fc119108bc148c7457dc86e7675b5c87e1cafd420b9c34c1eaef7b36c010"),
    "numpy-2.4.6-cp314-cp314-pyemscripten_2026_0_wasm32.whl": (
        CDN + "numpy-2.4.6-cp314-cp314-pyemscripten_2026_0_wasm32.whl",
        "a292c1f5d7d8a2208cd5e94fc467604c131cabcd2fc14fed6eefde121e7fabdf"),
    "pillow-12.2.0-cp314-cp314-pyemscripten_2026_0_wasm32.whl": (
        CDN + "pillow-12.2.0-cp314-cp314-pyemscripten_2026_0_wasm32.whl",
        "e29838b7a756e4ee0f27a9cfa9a387ee0dfa2e9dd44be2dd595130b9f9d93ac3"),
    "potracer-0.0.4-py2.py3-none-any.whl": (
        PYPI + "44/1b/98a371d1b72cf004555698362266889a87c9bb0bed14a814652b32972034/"
               "potracer-0.0.4-py2.py3-none-any.whl",
        "350bb2c7c8532059165264974617d460999e0215cf2f459c0616fa8805c27ce6"),
}

ROOT = Path(__file__).resolve().parent
CACHE, DIST = ROOT / ".cache" / f"pyodide-{PYODIDE}", ROOT / "dist"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def fetch(name: str, url: str, digest: str) -> Path:
    path = CACHE / name
    if path.exists() and sha256(path) == digest:
        return path
    print(f"downloading {name}")
    tmp = path.with_suffix(path.suffix + ".part")
    with urllib.request.urlopen(url, timeout=120) as r, tmp.open("wb") as f:
        shutil.copyfileobj(r, f)
    got = sha256(tmp)
    if got != digest:
        tmp.unlink()
        raise SystemExit(f"sha256 mismatch for {name}: expected {digest}, got {got}")
    tmp.replace(path)
    return path


def main() -> int:
    CACHE.mkdir(parents=True, exist_ok=True)
    files = {name: fetch(name, url, digest) for name, (url, digest) in VENDOR.items()}
    if DIST.exists():
        shutil.rmtree(DIST)
    shutil.copytree(ROOT / "static", DIST)
    shutil.copy2(ROOT / "svg_creator.py", DIST / "svg_creator.py")
    vendor = DIST / "vendor" / "pyodide"
    vendor.mkdir(parents=True)
    for name, path in files.items():
        shutil.copy2(path, vendor / name)
    (DIST / ".nojekyll").touch()  # serve files as-is on GitHub Pages
    size = sum(p.stat().st_size for p in DIST.rglob("*") if p.is_file())
    print(f"built {DIST} ({size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
