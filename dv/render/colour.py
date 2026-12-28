"""24-bit colour: mixing, gradients and the series palette.

Rich steps these down on terminals with fewer colours, so callers never check.
"""

from functools import lru_cache

from rich.color import Color
from rich.style import Style
from rich.text import Text

RGB = tuple[int, int, int]

NIGHT: RGB = (13, 17, 28)           # what colours fade towards
INK: RGB = (12, 14, 20)
PAPER: RGB = (240, 244, 252)
SERIES: list[RGB] = [
    (76, 201, 240), (244, 114, 182), (74, 222, 128), (251, 191, 36),
    (139, 124, 255), (251, 113, 92), (45, 212, 191), (190, 220, 90),
]
# Low to high. Lightness climbs all the way, so it still reads without hue.
HEAT: list[RGB] = [(38, 34, 98), (92, 45, 145), (180, 54, 122), (240, 96, 80),
                   (253, 170, 72), (252, 240, 150)]
COOL: list[RGB] = [(52, 92, 220), (56, 170, 240), (80, 235, 200)]

# The names used across the renderers, so one change here recolours every view.
NAMED: dict[str, RGB] = {
    "cyan": SERIES[0], "magenta": SERIES[1], "green": SERIES[2], "yellow": SERIES[3],
    "blue": (110, 150, 255), "red": (250, 105, 110),
}


def mix(a: RGB, b: RGB, share: float) -> RGB:
    """`a` at 0, `b` at 1."""
    return (int(a[0] + (b[0] - a[0]) * share), int(a[1] + (b[1] - a[1]) * share),
            int(a[2] + (b[2] - a[2]) * share))


def gradient(stops: list[RGB], share: float) -> RGB:
    at = max(0.0, min(1.0, share)) * (len(stops) - 1)
    i = min(int(at), len(stops) - 2)
    return mix(stops[i], stops[i + 1], at - i)


def on(back: RGB) -> RGB:
    """Black or white, whichever is readable on this colour."""
    return INK if back[0] * 0.299 + back[1] * 0.587 + back[2] * 0.114 > 140 else PAPER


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
