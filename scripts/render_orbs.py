"""Render every orb shader design to PNG contact sheets — the "never author shaders
blind" rule (CLAUDE.md). Parses the GLSL straight out of overlay/renderer/orb.js (no
duplication to drift), converts WebGL ES → desktop GLSL 330, renders each design under
the states that matter (listening / thinking / two user-pinned hues / offline-grey),
and composites over a dark desktop tone.

Usage:  python scripts/render_orbs.py [outdir]     (default: data/orb_renders)
Then LOOK at the sheets before shipping any shader change.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import moderngl
import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ORB_JS = ROOT / "overlay" / "renderer" / "orb.js"
TILE = 220          # px per orb tile
T_SAMPLE = 3.7      # animation time to freeze (mid-motion, arbitrary but not t=0)
BG = (20, 22, 26)   # dark desktop tone to composite over

# (label, hue, intensity, saturation) — the states worth auditing
STATES = [
    ("listening-cyan-188", 188.0, 1.0, 1.0),
    ("thinking-violet-255", 255.0, 0.7, 1.0),
    ("userhue-yellowgreen-60", 60.0, 0.9, 1.0),
    ("userhue-pink-330", 330.0, 0.9, 1.0),
    ("offline-grey", 0.0, 0.08, 0.0),
]

VERT = "#version 330\nin vec2 p;\nvoid main(){ gl_Position = vec4(p, 0.0, 1.0); }\n"


def parse_orb_js() -> tuple[str, dict[str, str]]:
    src = ORB_JS.read_text(encoding="utf-8")
    head_m = re.search(r"const HEAD = `\n(.*?)`;", src, re.S)
    if not head_m:
        raise SystemExit("could not find HEAD in orb.js")
    head = head_m.group(1)
    designs = dict(re.findall(r"(\w+): HEAD \+ `\n(.*?)`,?\n", src, re.S))
    if not designs:
        raise SystemExit("could not find any SHADERS designs in orb.js")
    return head, designs


def to_glsl330(webgl_frag: str) -> str:
    body = webgl_frag.replace("precision highp float;", "")
    return ("#version 330\nout vec4 _fragColor;\n#define gl_FragColor _fragColor\n" + body)


def render(ctx, prog_cache, head, name, frag, hue, inten, sat) -> np.ndarray:
    if name not in prog_cache:
        prog_cache[name] = ctx.program(vertex_shader=VERT,
                                       fragment_shader=to_glsl330(head + frag))
    prog = prog_cache[name]
    vbo = ctx.buffer(np.array([-1, -1, 3, -1, -1, 3], dtype="f4").tobytes())
    vao = ctx.simple_vertex_array(prog, vbo, "p")
    fbo = ctx.simple_framebuffer((TILE, TILE), components=4)
    fbo.use()
    fbo.clear(0.0, 0.0, 0.0, 0.0)
    for uni, val in (("iResolution", (float(TILE), float(TILE))), ("iTime", T_SAMPLE),
                     ("uHue", hue), ("uIntensity", inten), ("uSat", sat)):
        if uni in prog:
            prog[uni].value = val
    vao.render(moderngl.TRIANGLES)
    raw = np.frombuffer(fbo.read(components=4, dtype="f1"), dtype=np.uint8)
    img = raw.reshape(TILE, TILE, 4)[::-1].astype(np.float32) / 255.0   # GL is bottom-up
    rgb, a = img[..., :3], img[..., 3:4]
    bg = np.array(BG, dtype=np.float32) / 255.0
    out = rgb * a + bg * (1.0 - a)          # SRC_ALPHA / ONE_MINUS_SRC_ALPHA over the desktop
    vao.release(); vbo.release(); fbo.release()
    return (out * 255).astype(np.uint8)


def main() -> int:
    outdir = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "orb_renders"
    outdir.mkdir(parents=True, exist_ok=True)
    head, designs = parse_orb_js()
    ctx = moderngl.create_context(standalone=True)
    prog_cache: dict = {}
    names = list(designs)
    print(f"{len(names)} designs: {', '.join(names)}")
    cols, rows = 5, (len(names) + 4) // 5
    for label, hue, inten, sat in STATES:
        sheet = Image.new("RGB", (cols * TILE, rows * (TILE + 18)), BG)
        d = ImageDraw.Draw(sheet)
        for i, name in enumerate(names):
            x, y = (i % cols) * TILE, (i // cols) * (TILE + 18)
            try:
                tile = render(ctx, prog_cache, head, name, designs[name], hue, inten, sat)
                sheet.paste(Image.fromarray(tile), (x, y))
                d.text((x + 6, y + TILE + 3), name, fill=(200, 205, 215))
            except Exception as e:
                d.text((x + 6, y + TILE // 2), f"{name}: FAIL", fill=(255, 80, 80))
                print(f"  {name} @ {label}: RENDER FAILED — {e}")
        p = outdir / f"orbs-{label}.png"
        sheet.save(p)
        print(f"  wrote {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
