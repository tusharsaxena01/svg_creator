# svg_creator

Turn a screenshot of a flat logo or icon (one colour or several) into a clean SVG.

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

## Web UI

```sh
.venv/bin/python server.py            # then open http://127.0.0.1:8000
```

Choose an image, drag-and-drop it anywhere on the page, or paste a screenshot
(Ctrl+V). Settings re-trace live; download or copy the SVG. The server listens
on 127.0.0.1 only and never stores uploads (max 15 MB, PNG/JPEG/WebP/GIF/BMP).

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

Tests: `.venv/bin/python -m unittest -v`
