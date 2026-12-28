"""The interactive screen."""

from dv.app import app
from dv.app import ds as _ds
from dv.core.errors import DvError
from dv.core.query import get_connection
from dv.render.json_out import json_mode
from dv.render.screen import keyboard
from dv.render.theme import console


@app.command()
def tui():
    """Browse, filter, sort and chart the file on one screen (q quits)."""
    if json_mode():
        raise DvError("tui has no --json form", hint="Use the command for the view you want.")
    if not console.file.isatty() or console.is_dumb_terminal:
        raise DvError("tui needs a terminal to draw on", hint="Try: dv <file> report")
    ds = _ds()
    get_connection(ds)          # so an unreadable file is reported before the screen opens
    from dv.tui.app import Tui

    with keyboard() as read:
        if read is None:
            raise DvError("tui needs a keyboard, and this system offers none it can read")
        Tui(ds, read).run()
