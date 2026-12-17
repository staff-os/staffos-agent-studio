"""Compose the horizontal login lockup: existing square mark + 「智能体平台」 wordmark.

The text is converted to outlines rather than left as <text>. An SVG loaded through <img>
-- which is how upstream's branding branch renders it -- cannot load a webfont, so <text>
would fall back to whatever the viewer happens to have installed and its width would no
longer match the viewBox, clipping the wordmark or leaving a gap beside it.

Font: Noto Sans SC (SIL Open Font License), instanced at wght=600. OFL explicitly permits
redistributing derived outlines, which a system UI font's EULA generally does not.
"""

import re
import sys
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

MARK = sys.argv[1]
OUT = sys.argv[2]
FONT = r"C:\Windows\Fonts\NotoSansSC-VF.ttf"
TEXT = "智能体平台"
WEIGHT = 600

# 使用 StaffOS 门户图形，保持与 Studio 配色一致。
MARK_FILL = '#2b7a5c'
MARK_FILL_DARK = '#8cceb0'

# The wordmark, which is drawn here rather than in the mark. Light value is the brand green;
# the dark-mode value is the palette's brand tint, light enough to read on a dark ground.
WORDMARK_FILL = "#0F4D3A"
WORDMARK_FILL_DARK = "#D7E8DE"

HEIGHT = 28.0        # matches the login page's h-7; 1 unit == 1 px at that size
FONT_SIZE = 18.0
GAP = 11.0           # mark -> wordmark
TRACKING = 0.5       # between CJK glyphs

font = instancer.instantiateVariableFont(TTFont(FONT, fontNumber=0), {"wght": WEIGHT})
upem = font["head"].unitsPerEm
cmap = font.getBestCmap()
glyphs = font.getGlyphSet()

# --- lay out the wordmark in font units -------------------------------------------------
pen_paths, advances = [], []
for ch in TEXT:
    name = cmap[ord(ch)]
    pen = SVGPathPen(glyphs, ntos=lambda v: f"{v:.1f}")
    glyphs[name].draw(pen)
    pen_paths.append(pen.getCommands())
    advances.append(glyphs[name].width)

scale = FONT_SIZE / upem
tracking_units = TRACKING / scale

placed, x = [], 0.0
for path, adv in zip(pen_paths, advances):
    placed.append((x, path))
    x += adv + tracking_units
text_width_units = x - tracking_units

# Real ink bounds, so the wordmark is centred on what you actually see rather than on the
# em box -- CJK em boxes carry asymmetric room for descenders that these five glyphs never use.
ymin, ymax = None, None
for ch in TEXT:
    bp = BoundsPen(glyphs)
    glyphs[cmap[ord(ch)]].draw(bp)
    if bp.bounds:
        _, y0, _, y1 = bp.bounds
        ymin = y0 if ymin is None else min(ymin, y0)
        ymax = y1 if ymax is None else max(ymax, y1)

text_w = text_width_units * scale
ink_h = (ymax - ymin) * scale

# --- mark geometry ----------------------------------------------------------------------
mark_src = open(MARK, encoding="utf-8").read()
vb = [float(v) for v in re.search(r'viewBox="([^"]+)"', mark_src).group(1).split()]
mark_scale = HEIGHT / vb[3]
mark_w = vb[2] * mark_scale

total_w = mark_w + GAP + text_w

# Baseline placement: centre the ink block vertically against the mark.
baseline_y = (HEIGHT + ink_h) / 2 - (-ymin) * scale
text_x = mark_w + GAP

# --- assemble ---------------------------------------------------------------------------
mark_body = re.search(r"<svg\b[^>]*>(.*?)</svg>", mark_src, re.S).group(1).strip()

groups = "\n".join(
    f'    <g transform="translate({text_x + x * scale:.4f} {baseline_y:.4f}) '
    f'scale({scale:.6f} {-scale:.6f})"><path d="{p}"/></g>'
    for x, p in placed
)

svg = f'''<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 {total_w:.3f} {HEIGHT:.3f}" role="img" aria-label="StaffOS 智能体平台">
  <title>StaffOS 智能体平台</title>
  <style>
    .staffos-mark {{ fill: {MARK_FILL}; }}
    .staffos-wordmark {{ fill: {WORDMARK_FILL}; }}
    @media (prefers-color-scheme: dark) {{
      .staffos-mark {{ fill: {MARK_FILL_DARK}; }}
      .staffos-wordmark {{ fill: {WORDMARK_FILL_DARK}; }}
    }}
  </style>
  <g class="staffos-mark" transform="scale({mark_scale:.6f})">
{mark_body}
  </g>
  <g class="staffos-wordmark">
{groups}
  </g>
</svg>
'''
# newline is pinned: these SVGs are committed, and letting the platform decide the line ending
# rewrites every line of the file on a Windows run.
open(OUT, "w", encoding="utf-8", newline="\n").write(svg)

# 浏览器图标与登录页共用门户徽标。
mark_only = f'''<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="{vb[0]:.4f} {vb[1]:.4f} {vb[2]:.4f} {vb[3]:.4f}" fill="{MARK_FILL}" role="img" aria-label="StaffOS 智能体平台">
  <title>StaffOS 智能体平台</title>
{mark_body}
</svg>
'''
mark_out = re.sub(r"[^/\\]+$", "logo-mark.svg", OUT)
open(mark_out, "w", encoding="utf-8", newline="\n").write(mark_only)
print(f"wrote {mark_out}")

print(f"total {total_w:.2f} x {HEIGHT} (aspect {total_w/HEIGHT:.3f})")
print(f"mark {mark_w:.2f} wide, wordmark {text_w:.2f} wide, ink height {ink_h:.2f}")
print(f"ink/mark height ratio {ink_h/HEIGHT:.3f}")
