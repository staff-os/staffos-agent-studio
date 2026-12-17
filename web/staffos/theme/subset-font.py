"""[staffos] Cut Noto Sans SC down to the characters this console actually renders.

The full font covers all 30 890 glyphs and is 7.8 MB -- 86% of everything a first
page load transfers. The console is served over plain HTTP/1.1, where a browser
opens at most six connections per origin, so that one file held one of them for
seconds while the stylesheet and the lazy JS chunks behind it queued. That is
what produced the flash of unstyled HTML and the "an unexpected error occurred
while rendering this component" box: the stylesheet arrived after the body was
painted, and a lazy chunk timed out into a ChunkLoadError. Both cleared on
reload, because the font was in the browser cache by then.

Subsetting to GB2312 -- its two levels are 6 763 hanzi and cover essentially all
modern written Chinese -- takes it to about 1.9 MB. Characters outside that set
(traditional forms, rare given names, CJK extensions) fall back to the next
family in --font-sans: PingFang SC on macOS, Microsoft YaHei on Windows. They
still render; they just render in a different face, which shows up as a visible
change of shape mid-sentence. That is the trade this makes, deliberately.

The character set is decoded from the codec's own zone/cell grid, so there is no
table of hanzi here to maintain or drift.

    pip install fonttools brotli
    python web/staffos/theme/subset-font.py

Reads fonts/source/noto-sans-sc-variable-full.woff2 -- kept in the repo because
an offline install has nowhere to fetch it from -- and writes
fonts/noto-sans-sc.woff2, which tokens.css points at. Nothing imports the source
file, so the bundler never emits it and it stays out of the image.
"""

from fontTools.subset import Options, Subsetter
from fontTools.ttLib import TTFont
from pathlib import Path

FONTS = Path(__file__).resolve().parent / "fonts"
SOURCE = FONTS / "source" / "noto-sans-sc-variable-full.woff2"
OUTPUT = FONTS / "noto-sans-sc.woff2"

# Latin, punctuation, arrows, enclosed numerals, bullets and full-width forms.
EXTRA_RANGES = ((0x00, 0xFF), (0x2000, 0x206F), (0x2190, 0x21FF),
                (0x2460, 0x24FF), (0x25A0, 0x25FF), (0x3000, 0x303F), (0xFF00, 0xFFEF))


def gb2312() -> set[int]:
    """GB2312 levels 1 and 2 -- zones 16-87 of the encoding grid."""
    codepoints = set()
    for zone in range(16, 88):
        for cell in range(1, 95):
            try:
                codepoints.add(ord(bytes([0xA0 + zone, 0xA0 + cell]).decode("gb2312")))
            except UnicodeDecodeError:
                continue
    return codepoints


keep = gb2312() | {cp for lo, hi in EXTRA_RANGES for cp in range(lo, hi + 1)}

# recalcTimestamp=False keeps head.modified at the source font's value; left on,
# fontTools stamps the current time in and a rerun that changed nothing still
# rewrites the file.
font = TTFont(SOURCE, recalcTimestamp=False)
options = Options()
options.layout_features = ["*"]
options.name_IDs = ["*"]
options.name_legacy = True
options.notdef_outline = True
options.drop_tables = []
subsetter = Subsetter(options=options)
subsetter.populate(unicodes=keep)
subsetter.subset(font)
font.flavor = "woff2"
font.save(OUTPUT)

kept = len(set(font.getBestCmap()))
print(f"{kept} codepoints -> {OUTPUT.name}  "
      f"{OUTPUT.stat().st_size / 1024 / 1024:.2f} MB "
      f"(source {SOURCE.stat().st_size / 1024 / 1024:.2f} MB)")
