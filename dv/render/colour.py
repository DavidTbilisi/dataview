"""24-bit colour: mixing, gradients and the series palette.

Rich steps these down on terminals with fewer colours, so callers never check.
"""

from functools import lru_cache

from rich.color import Color
from rich.style import Style
from rich.text import Text

RGB = tuple[int, int, int]

NIGHT: RGB = (12, 6, 24)            # what colours fade towards
INK: RGB = (10, 4, 20)
PAPER: RGB = (232, 230, 255)
# Neon, in an order where neighbours stay apart for colour-blind readers too.
SERIES: list[RGB] = [
    (0, 216, 255), (255, 42, 138), (45, 245, 152), (255, 214, 10),
    (138, 77, 255), (255, 122, 40), (61, 123, 255), (255, 154, 230),
]
# Low to high. Lightness climbs all the way, so it still reads without hue.
HEAT: list[RGB] = [(40, 20, 96), (98, 24, 160), (196, 24, 160), (255, 62, 112),
                   (255, 158, 48), (255, 246, 120)]
COOL: list[RGB] = [SERIES[1], SERIES[4], SERIES[0]]         # bars, rules and frames

# The names used across the renderers, so one change here recolours every view.
NAMED: dict[str, RGB] = {
    "cyan": SERIES[0], "magenta": SERIES[1], "green": SERIES[2], "yellow": SERIES[3],
    "blue": (92, 140, 255), "red": (255, 76, 76),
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
    return INK if r * 0.2126 + g * 0.7152 + b * 0.0722 > 0.18 else PAPER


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
