"""24-bit colour: mixing, gradients and the series palette.

Rich steps these down on terminals with fewer colours, so callers never check.
"""

import re
from dataclasses import dataclass, replace
from functools import lru_cache

from rich.color import Color
from rich.style import Style
from rich.text import Text

from dv.core.errors import DvError

RGB = tuple[int, int, int]


@dataclass
class Palette:
    night: RGB              # the screen, and what colours fade towards
    lit: RGB                # every other row of it, like the lines of a tube
    sky: tuple[RGB, RGB]    # behind the 3D graph, top to bottom
    ink: RGB                # text on fills that `paper` does not show up on
    paper: RGB              # text
    glow: RGB               # the one thing to look at
    grey: RGB               # text that matters less
    line: RGB               # frames and rules
    bar: RGB                # behind the selected row
    found: RGB              # behind text that was searched for
    series: list[RGB]       # neighbours stay apart for colour-blind readers too
    heat: list[RGB]         # low to high; lightness climbs, so it reads without hue
    cool: list[RGB]         # bars
    # The names used across the renderers. Green is good, yellow a warning, red bad.
    named: dict[str, RGB]

    @property
    def accent(self) -> RGB:
        """What is selected, and the keys to press."""
        return self.named["cyan"]


THEMES: dict[str, Palette] = {
    # Every colour is a brightness of the same glow, red to pale yellow.
    "amber": Palette(
        night=(8, 3, 2), lit=(17, 6, 4), sky=((30, 8, 4), (6, 2, 1)), ink=(12, 4, 2),
        paper=(255, 204, 140), glow=(255, 246, 214), grey=(186, 98, 52), line=(226, 62, 22),
        bar=(66, 18, 8), found=(140, 34, 12),
        series=[(255, 176, 32), (224, 42, 18), (255, 240, 160), (255, 106, 26),
                (156, 66, 24), (255, 188, 132), (184, 32, 58), (224, 176, 64)],
        heat=[(58, 12, 6), (136, 24, 10), (222, 52, 16), (255, 120, 24), (255, 190, 50),
              (255, 244, 170)],
        cool=[(224, 42, 18), (255, 106, 26), (255, 176, 32)],
        named={"cyan": (255, 176, 32), "magenta": (190, 88, 42), "green": (255, 240, 160),
               "yellow": (255, 106, 26), "blue": (226, 62, 22), "red": (255, 58, 30)}),
    "neon": Palette(
        night=(12, 6, 24), lit=(20, 11, 38), sky=((46, 12, 78), (8, 4, 18)), ink=(10, 4, 20),
        paper=(232, 230, 255), glow=(255, 214, 10), grey=(156, 140, 200), line=(138, 77, 255),
        bar=(52, 22, 92), found=(120, 20, 84),
        series=[(0, 216, 255), (255, 42, 138), (45, 245, 152), (255, 214, 10),
                (138, 77, 255), (255, 122, 40), (61, 123, 255), (255, 154, 230)],
        heat=[(40, 20, 96), (98, 24, 160), (196, 24, 160), (255, 62, 112), (255, 158, 48),
              (255, 246, 120)],
        cool=[(255, 42, 138), (138, 77, 255), (0, 216, 255)],
        named={"cyan": (0, 216, 255), "magenta": (255, 42, 138), "green": (45, 245, 152),
               "yellow": (255, 214, 10), "blue": (92, 140, 255), "red": (255, 76, 76)}),
    "green": Palette(
        night=(2, 8, 4), lit=(4, 15, 8), sky=((4, 34, 16), (1, 6, 3)), ink=(2, 12, 5),
        paper=(168, 244, 184), glow=(240, 255, 226), grey=(70, 150, 92), line=(24, 148, 66),
        bar=(8, 52, 24), found=(20, 96, 44),
        series=[(64, 240, 110), (22, 120, 62), (214, 255, 150), (40, 176, 128),
                (92, 124, 28), (150, 250, 206), (0, 140, 110), (172, 200, 60)],
        heat=[(6, 40, 20), (10, 78, 38), (20, 128, 58), (50, 190, 80), (130, 236, 110),
              (232, 255, 180)],
        cool=[(22, 120, 62), (40, 180, 88), (64, 240, 110)],
        named={"cyan": (64, 240, 110), "magenta": (40, 150, 116), "green": (214, 255, 150),
               "yellow": (226, 190, 50), "blue": (24, 148, 66), "red": (255, 92, 62)}),
    "blue": Palette(
        night=(13, 17, 28), lit=(18, 23, 37), sky=((22, 30, 58), (8, 10, 18)), ink=(12, 14, 20),
        paper=(240, 244, 252), glow=(251, 191, 36), grey=(138, 150, 180), line=(70, 100, 190),
        bar=(34, 46, 84), found=(84, 58, 130),
        series=[(76, 201, 240), (244, 114, 182), (74, 222, 128), (139, 124, 255),
                (251, 191, 36), (251, 113, 92), (45, 212, 191), (190, 220, 90)],
        heat=[(38, 34, 98), (92, 45, 145), (180, 54, 122), (240, 96, 80), (253, 170, 72),
              (252, 240, 150)],
        cool=[(52, 92, 220), (56, 170, 240), (80, 235, 200)],
        named={"cyan": (76, 201, 240), "magenta": (244, 114, 182), "green": (74, 222, 128),
               "yellow": (251, 191, 36), "blue": (110, 150, 255), "red": (250, 105, 110)}),
    # Ink on cream, for terminals with a light background.
    "light": Palette(
        night=(250, 245, 232), lit=(243, 236, 219), sky=((222, 230, 238), (250, 245, 232)),
        ink=(255, 253, 246), paper=(44, 36, 28), glow=(150, 0, 70), grey=(116, 100, 82),
        line=(176, 140, 96), bar=(230, 218, 190), found=(255, 218, 110),
        series=[(29, 95, 191), (194, 65, 12), (109, 63, 209), (21, 128, 61),
                (181, 23, 158), (161, 98, 7), (14, 132, 171), (190, 18, 60)],
        heat=[(240, 222, 186), (244, 190, 120), (232, 138, 60), (204, 84, 32), (150, 40, 34),
              (84, 16, 40)],
        cool=[(120, 170, 226), (58, 122, 206), (29, 95, 191)],
        named={"cyan": (29, 95, 191), "magenta": (181, 23, 158), "green": (21, 118, 56),
               "yellow": (154, 88, 0), "blue": (14, 112, 146), "red": (196, 20, 36)}),
}
DEFAULT = "amber"

# The palette in use. Changed in place, so read it when drawing: a colour copied
# at import time stays the one of the first theme.
hue = replace(THEMES[DEFAULT])


def use(look: Palette) -> None:
    vars(hue).update(vars(look))
    on.cache_clear()


def _rgb(value: object, where: str) -> RGB:
    if not isinstance(value, str) or not re.fullmatch(r"#?[0-9a-fA-F]{6}", value):
        raise DvError(f"{where} is not a colour: {value!r}",
                      hint='Write it in quotes, like "#ffb020"; without them YAML drops it.')
    return tuple(bytes.fromhex(value.removeprefix("#")))


def custom(given: dict) -> dict[str, Palette]:
    """Themes from their settings: a base theme, and the colours that differ from it."""
    made = {}
    for name, changes in given.items():
        name = str(name).lower()
        if name in THEMES:
            raise DvError(f"{name!r} is a built-in theme", hint="Give yours another name.")
        if not isinstance(changes, dict):
            raise DvError(f"Theme {name!r} must be a mapping of colours")
        changes = dict(changes)
        base = str(changes.pop("base", DEFAULT)).lower()
        if base not in THEMES:
            raise DvError(f"Theme {name!r} has no such base: {base!r}",
                          hint=f"Bases: {', '.join(THEMES)}")
        start, new = vars(THEMES[base]), {}
        for key, value in changes.items():
            where = f"{key} in theme {name!r}"
            if key not in start:
                raise DvError(f"Unknown setting {where}",
                              hint=f"Settings: base, {', '.join(start)}")
            if key == "named":
                if not isinstance(value, dict) or not value.keys() <= start[key].keys():
                    raise DvError(f"{where} must map any of {', '.join(start[key])} to colours")
                new[key] = start[key] | {n: _rgb(c, where) for n, c in value.items()}
            elif key in ("sky", "series", "heat", "cool"):
                most = 2 if key == "sky" else 99
                if not isinstance(value, list) or not 2 <= len(value) <= most:
                    raise DvError(f"{where} must be a list of 2 to {most} colours"
                                  if most > 2 else f"{where} must be a list of 2 colours")
                new[key] = [_rgb(c, where) for c in value]
            else:
                new[key] = _rgb(value, where)
        made[name] = replace(THEMES[base], **new)
    return made


def mix(a: RGB, b: RGB, share: float) -> RGB:
    """`a` at 0, `b` at 1."""
    return (int(a[0] + (b[0] - a[0]) * share), int(a[1] + (b[1] - a[1]) * share),
            int(a[2] + (b[2] - a[2]) * share))


def gradient(stops: list[RGB], share: float) -> RGB:
    at = max(0.0, min(1.0, share)) * (len(stops) - 1)
    i = min(int(at), len(stops) - 2)
    return mix(stops[i], stops[i + 1], at - i)


def contrast(a: RGB, b: RGB) -> float:
    """WCAG contrast, from 1 to 21."""
    low, high = sorted(sum(w * (c / 255) ** 2.2 for w, c in zip((0.2126, 0.7152, 0.0722), x,
                                                                strict=True)) for x in (a, b))
    return (high + 0.05) / (low + 0.05)


@lru_cache(maxsize=8192)
def on(back: RGB) -> RGB:
    """The text colour that contrasts more with this one."""
    return max(hue.ink, hue.paper, key=lambda text: contrast(text, back))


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
