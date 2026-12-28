"""24-bit colour: mixing, gradients and the series palette.

Rich steps these down on terminals with fewer colours, so callers never check.
"""

from functools import lru_cache

from rich.color import Color
from rich.style import Style
from rich.text import Text

RGB = tuple[int, int, int]

# An amber monitor: every colour is a brightness of the same glow, red to pale yellow.
NIGHT: RGB = (8, 3, 2)              # what colours fade towards
INK: RGB = (12, 4, 2)
PAPER: RGB = (255, 204, 140)
GLOW: RGB = (255, 246, 214)         # the one thing to look at
LINE: RGB = (226, 62, 22)           # frames and rules
# In an order where neighbours differ in lightness, as they cannot in hue.
SERIES: list[RGB] = [
    (255, 176, 32), (224, 42, 18), (255, 240, 160), (255, 106, 26),
    (156, 66, 24), (255, 188, 132), (184, 32, 58), (224, 176, 64),
]
# Low to high. Lightness climbs all the way, so it still reads without hue.
HEAT: list[RGB] = [(58, 12, 6), (136, 24, 10), (222, 52, 16), (255, 120, 24),
                   (255, 190, 50), (255, 244, 170)]
COOL: list[RGB] = [SERIES[1], SERIES[3], SERIES[0]]         # bars

# The names used across the renderers, so one change here recolours every view.
# Good is bright, a warning orange, bad red.
NAMED: dict[str, RGB] = {
    "cyan": SERIES[0], "magenta": (190, 88, 42), "green": SERIES[2], "yellow": SERIES[3],
    "blue": LINE, "red": (255, 58, 30),
}


def mix(a: RGB, b: RGB, share: float) -> RGB:
    """`a` at 0, `b` at 1."""
    return (int(a[0] + (b[0] - a[0]) * share), int(a[1] + (b[1] - a[1]) * share),
            int(a[2] + (b[2] - a[2]) * share))


def gradient(stops: list[RGB], share: float) -> RGB:
    at = max(0.0, min(1.0, share)) * (len(stops) - 1)
    i = min(int(at), len(stops) - 2)
    return mix(stops[i], stops[i + 1], at - i)


@lru_cache(maxsize=8192)
def on(back: RGB) -> RGB:
    """Black or white, whichever contrasts more with this colour (WCAG luminance)."""
    r, g, b = ((c / 255) ** 2.2 for c in back)
    return INK if r * 0.2126 + g * 0.7152 + b * 0.0722 > 0.14 else PAPER


@lru_cache(maxsize=8192)
def style(fore: RGB | None = None, back: RGB | None = None, bold: bool = False) -> Style:
    return Style(color=Color.from_rgb(*fore) if fore else None,
                 bgcolor=Color.from_rgb(*back) if back else None, bold=bold or None)


def shaded(drawn: str, stops: list[RGB], width: int) -> Text:
    """Text coloured along a gradient that spans `width`, however short the text is."""
    out = Text()
    for i, ch in enumerate(drawn):
        out.append(ch, style(gradient(stops, i / max(1, width - 1))))
    return out
