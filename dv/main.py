"""CLI entry point.

Importing the command modules registers their commands on the shared app.
"""

import os
import sys

import duckdb

from dv.app import app
from dv.commands import (  # noqa: F401  (imported for command registration)
    aggregate,
    charts,
    exports,
    inspect,
    money,
    themes,
    timeseries,
    tui,
)
from dv.core.errors import DvError
from dv.core.stdin import STDIN_ARG
from dv.render.json_out import flush as flush_json
from dv.render.theme import err_console

# The headings `dv --help` lists the commands under, in this order: the README's.
# By module, so that a new command is listed with its neighbours.
_PANELS = {
    "inspect":    "Inspect and query",
    "aggregate":  "Aggregation",
    "charts":     "Charts and visuals",
    "timeseries": "Time analysis",
    "money":      "Money analysis",
    "exports":    "Compare and export",
    "tui":        "Interactive screen and themes",
    "themes":     "Interactive screen and themes",
}


def _group_help() -> None:
    def module(command) -> str:
        return command.callback.__module__.rpartition(".")[2]

    # Typer lists panels in the order their first command was registered.
    app.registered_commands.sort(key=lambda c: list(_PANELS).index(module(c)))
    for command in app.registered_commands:
        command.rich_help_panel = _PANELS[module(command)]


_group_help()


def cli() -> None:
    """Console-script entry point.

    Turns expected failures into a single readable line. Set DV_TRACEBACK=1 to
    see the underlying exception instead.
    """
    if os.environ.get("DV_TRACEBACK"):
        _run()
        return
    try:
        _run()
    except DvError as e:
        err_console.print(f"[red]Error:[/red] {e.message}")
        if e.hint:
            err_console.print(f"[dim]{e.hint}[/dim]")
        raise SystemExit(1) from None
    except duckdb.Error as e:
        err_console.print(f"[red]Query error:[/red] {str(e).strip().splitlines()[0]}")
        raise SystemExit(1) from None
    except BrokenPipeError:
        raise SystemExit(0) from None
    except KeyboardInterrupt:
        raise SystemExit(130) from None


# Options the Typer callback owns. They must precede the input file, and none
# of them is also a per-command option, so seeing one later is always the
# position mistake rather than a real flag. `--where` is deliberately absent:
# `table` and `streak` take one of their own, and the two compose.
_GLOBAL_ONLY = {"--json", "--unicode", "--ascii", "--table", "--format", "--theme",
                "--decimal"}

# Global options whose value is the next argument, needed to tell an option's
# value apart from the input file when scanning argv.
_GLOBAL_VALUE_OPTS = {"--table", "--where", "-w", "--format", "-f", "--also", "--theme",
                      "--decimal"}


def _command_names() -> set[str]:
    return {c.name or c.callback.__name__ for c in app.registered_commands}


def _input_positions() -> list[int]:
    """Indices in argv of the input-file arguments: the positionals before the command.

    Everything from the command name onwards belongs to the command, so the
    scan stops there. Global options and their values are skipped, which is
    what tells `--where x` apart from a filename.
    """
    names = _command_names()
    found: list[int] = []
    i = 1
    while i < len(sys.argv):
        arg = sys.argv[i]
        if arg in _GLOBAL_VALUE_OPTS:
            i += 2                      # option and its separate value
        elif arg.startswith("-") and arg != STDIN_ARG:
            i += 1                      # a flag, or --opt=value
        elif arg in names:
            return found
        else:
            found.append(i)
            i += 1
    return found


def _collect_extra_files() -> None:
    """`dv logs/*.csv summary`, once the shell has expanded it into many files.

    The grammar has room for one input, so the rest move to the `--also` option
    the callback carries. Only when they really are files: otherwise
    `dv f.csv nosuchcommand` would report a missing file instead of a missing
    command.
    """
    positions = _input_positions()
    if len(positions) < 2:
        return
    extra = [sys.argv[i] for i in positions[1:]]
    if not any(os.path.exists(p) for p in extra):
        return
    for i in reversed(positions[1:]):
        del sys.argv[i]
    for path in reversed(extra):
        sys.argv[1:1] = ["--also", path]


def _default_to_stdin() -> None:
    """`cat f.csv | dv summary` means the same as `cat f.csv | dv - summary`.

    Only when no input file was given at all, so a real file called `summary`
    would still win - and only when stdin is a pipe, so a plain `dv summary` at
    a prompt keeps its "no input file" advice.
    """
    if _input_positions():
        return
    names = _command_names()
    at = next((i for i, a in enumerate(sys.argv) if i and a in names), None)
    # `themes` reads no input, so it never needs one, and `-` is never read.
    if at is not None and (sys.argv[at] == "themes" or not sys.stdin.isatty()):
        sys.argv.insert(at, STDIN_ARG)


def _check_global_flag_position() -> None:
    """Turn `dv f.csv summary --json` into advice instead of "No such option"."""
    names = _command_names()
    command_at = next((i for i, a in enumerate(sys.argv[1:], 1) if a in names), None)
    if command_at is None:
        return
    for arg in sys.argv[command_at:]:
        if arg in _GLOBAL_ONLY:
            raise DvError(
                f"{arg} has to come before the input file",
                hint=f"Try: dv {arg} <file> {sys.argv[command_at]}",
            )


def _run() -> None:
    """Run the CLI, then write any JSON document the command produced.

    Typer exits by raising SystemExit even on success, so the document is
    written from the handler rather than after the call.
    """
    _collect_extra_files()
    _default_to_stdin()
    _check_global_flag_position()
    try:
        app()
    except SystemExit as e:
        if e.code in (0, None):
            flush_json(_command_name())
        raise


def _command_name() -> str | None:
    """The subcommand the user typed, for the "no --json here" message."""
    known = _command_names()
    return next((a for a in sys.argv[1:] if a in known), None)


if __name__ == "__main__":
    cli()
