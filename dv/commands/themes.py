"""The colours everything is drawn in."""

from typing import Annotated

import typer
from rich.text import Text

from dv.app import app, config
from dv.core.config import save_theme
from dv.render import theme
from dv.render.colour import gradient, style
from dv.render.common import section
from dv.render.json_out import emit
from dv.render.theme import charset, console, rich_colour, warn


@app.command()
def themes(
    name: Annotated[str | None, typer.Argument(help="Theme to use from now on")] = None,
):
    """List the colour themes, or switch to one: dv themes neon."""
    if name is not None:
        theme.set_theme(name)
        save_theme(theme.THEME)
        if config().theme:
            warn(f"{config().path} sets theme: {config().theme}, which is used here instead")
    looks = theme.available()
    wide = max(map(len, looks)) + 2
    emit("themes", [{"name": n, "current": n == theme.THEME} for n in looks])

    section("Themes")
    for n, look in looks.items():
        here = n == theme.THEME
        line = Text(f"  {charset().dot if here else ' '} {n:<{wide}}",
                    style="bold cyan" if here else "")
        if rich_colour():       # each on its own background, as it will look
            line.append("  ", style(back=look.night))
            for colour in look.series:
                line.append(charset().solid * 3, style(colour, look.night))
            line.append("  ", style(back=look.night))
            for i in range(20):
                line.append(charset().solid, style(gradient(look.heat, i / 19), look.night))
            line.append("  text ", style(look.paper, look.night))
            line.append("quiet ", style(look.grey, look.night))
            line.append("frame ", style(look.line, look.night))
        console.print(line, no_wrap=True, crop=True)
    console.print("\n  Switch with: dv themes <name>, or t in the tui", style="dim", markup=False,
                  highlight=False)
