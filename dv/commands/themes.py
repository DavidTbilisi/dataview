"""The colours everything is drawn in."""

from typing import Annotated

import typer
from rich.text import Text

from dv.app import app
from dv.core.config import save_theme
from dv.core.errors import DvError
from dv.render import theme
from dv.render.colour import THEMES, gradient, style
from dv.render.common import section
from dv.render.json_out import emit
from dv.render.theme import charset, console, rich_colour


@app.command()
def themes(
    name: Annotated[str | None, typer.Argument(help="Theme to use from now on")] = None,
):
    """List the colour themes, or switch to one: dv themes neon."""
    if name is not None:
        name = name.lower()
        if name not in THEMES:
            raise DvError(f"No theme called {name!r}", hint=f"Themes: {', '.join(THEMES)}")
        save_theme(name)
        theme.set_theme(name)
    emit("themes", [{"name": n, "current": n == theme.THEME} for n in THEMES])

    section("Themes")
    for n, look in THEMES.items():
        here = n == theme.THEME
        line = Text(f"  {charset().dot if here else ' '} {n:<8}", style="bold cyan" if here else "")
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
