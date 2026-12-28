"""The whole terminal as a canvas: keys and mouse in, changed rows out.

Shared by `graph --3d` and `tui`.
"""

import os
import re
import select
from contextlib import contextmanager

from dv.render.theme import console

Event = str | tuple[str, int, int]          # a key, or a mouse action and where

_CHAR = (rb"[\x00-\x7f]|[\xc2-\xdf][\x80-\xbf]|[\xe0-\xef][\x80-\xbf]{2}"
         rb"|[\xf0-\xf4][\x80-\xbf]{3}")
_INPUT = re.compile(rb"\x1b\[<(\d+);(\d+);(\d+)([Mm])|\x1b(?:\[|O)(\d*)(?:;(\d+))?([A-Z~])|("
                    + _CHAR + rb")|.", re.DOTALL)
# A key or character whose last bytes have not been read yet.
_UNFINISHED = re.compile(rb"(?:\x1b(?:\[(?:<?[\d;]*)?|O)?|[\xc2-\xdf]|[\xe0-\xef][\x80-\xbf]?"
                         rb"|[\xf0-\xf4][\x80-\xbf]{0,2})$")
_NAMES = {b"A": "up", b"B": "down", b"C": "right", b"D": "left", b"Z": "back",
          b"H": "home", b"F": "end"}
_NUMBERED = {b"1": "home", b"3": "delete", b"4": "end", b"5": "pageup", b"6": "pagedown",
             b"7": "home", b"8": "end"}


@contextmanager
def keyboard():
    """Yield a function giving the input that arrives within a time, or None without a terminal.

    Reads the terminal itself rather than stdin, which may be carrying the data.
    """
    try:
        import termios
        import tty
        fd = os.open("/dev/tty", os.O_RDONLY)
    except (ImportError, OSError):
        yield None
        return
    try:
        before = termios.tcgetattr(fd)
        tty.setcbreak(fd)
        try:
            yield lambda wait: os.read(fd, 4096) if select.select([fd], [], [], wait)[0] else b""
        finally:
            termios.tcsetattr(fd, termios.TCSAFLUSH, before)
    finally:
        os.close(fd)


def events(data: bytes) -> tuple[list[Event], bytes]:
    """Split raw input into keys and mouse actions, and what is left of an unfinished one."""
    cut = _UNFINISHED.search(data)
    rest = data[cut.start():] if cut else b""
    out: list[Event] = []
    for m in _INPUT.finditer(data[:len(data) - len(rest)]):
        button, x, y, ending, number, held, final, key = m.groups()
        if button:
            b, at = int(button), (int(x) - 1, int(y) - 1)
            if b & 64:
                out.append(("in" if b & 1 == 0 else "out", *at))
            elif b & 3 == 0:                        # left button only
                out.append(("drag" if b & 32 else "press" if ending == b"M" else "release", *at))
        elif final:
            name = _NUMBERED.get(number) if final == b"~" else _NAMES.get(final)
            if name:
                out.append(f"shift-{name}" if held == b"2" else name)
        elif key:
            out.append("\r" if key == b"\n" else key.decode())      # enter sends either
    return out, rest


class Screen:
    """The alternate screen, with the mouse reported, until closed."""

    def __init__(self):
        self.shown: list[str] = []
        self.size = None
        self.open()

    def open(self) -> None:
        self.shown = []
        # Alternate screen, no cursor, no wrapping, mouse reports.
        console.file.write("\x1b[?1049h\x1b[?25l\x1b[?7l\x1b[?1002h\x1b[?1006h\x1b[2J")

    def close(self) -> None:
        console.file.write("\x1b[?1006l\x1b[?1002l\x1b[?7h\x1b[0m\x1b[?25h\x1b[?1049l")
        console.file.flush()

    def measure(self) -> tuple[int, int]:
        """Width and height now. After a resize everything is drawn again."""
        if console.size != self.size:
            self.size, self.shown = console.size, []
        return self.size

    def show(self, rows: list[str]) -> None:
        """Write the rows that differ from what is there."""
        # Cleared first: after a full row the cursor is still on its last cell.
        changed = [f"\x1b[{i + 1}H\x1b[K{row}\x1b[0m" for i, row in enumerate(rows)
                   if i >= len(self.shown) or self.shown[i] != row]
        self.shown = rows
        if changed:
            # Shown all at once by terminals that can, so nothing tears.
            console.file.write("\x1b[?2026h" + "".join(changed) + "\x1b[?2026l")
            console.file.flush()
