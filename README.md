# svg_creator

Turn a screenshot of a flat logo or icon (one colour or several) into a clean SVG.

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

## Web app (runs entirely in the browser)

The page runs `svg_creator.py` itself in [Pyodide](https://pyodide.org)
(CPython on WebAssembly) inside a Web Worker. Images never leave the device;
the deployed site loads nothing from third parties.

```sh
.venv/bin/python build.py                          # -> dist/ (~18 MB, vendors Pyodide)
python3 -m http.server 8000 -b 127.0.0.1 -d dist   # open http://127.0.0.1:8000
```

Choose an image, drag-and-drop it anywhere on the page, or paste a screenshot
(Ctrl+V). Settings re-trace live; download or copy the SVG. First visit downloads
~17 MB (cached afterwards).

`build.py` pins every vendored file (Pyodide 314.0.8, numpy, Pillow, potracer)
by sha256; a changed download fails the build. Upgrade notes are in its docstring.

### Deploy to GitHub Pages

`.github/workflows/pages.yml` runs the tests (native and inside Pyodide), builds
`dist/` and deploys it on every push to `main`. One-time setup: repo Settings ->
Pages -> Source: **GitHub Actions**. Paths are relative, so it works under
`https://<user>.github.io/<repo>/`.

Note: GitHub Pages can't send HTTP headers, so the CSP is a `<meta>` tag
(`frame-ancestors` can't be set that way; the page holds no secrets, so
framing is low-risk).

## Command line

```sh
.venv/bin/python svg_creator.py screenshot.png -o logo.svg --label "My logo"
```

Defaults are automatic: threshold (Otsu), logo-vs-background polarity (whatever
touches the image border is background), fill colour (sampled from the logo),
crop to the logo. Override with `-t/--threshold`, `--invert/--no-invert`,
`-c/--color #rrggbb`, `--no-crop`. `--speckle N` drops stray blobs under N px;
`--scale` (default 4) upscales first for smoother curves.

Multi-colour: `-n/--colors N` (or the Colours slider) keeps N logo colours, not
counting the background, and emits one stacked `<path>` per colour. The palette
comes from the most common solid colours, so anti-aliased edges and thin grid
lines don't become colours of their own. Threshold, polarity and fill colour
only apply when N is 1.

Limits: flat colours only (gradients and photos band into N steps); text becomes
outlines. Higher-resolution input gives better curves. Ask for more colours than
the logo has and an edge shade may become its own layer: lower N.

Tests: `.venv/bin/python -m unittest -v`, then `python build.py && node test_pyodide.mjs`.
