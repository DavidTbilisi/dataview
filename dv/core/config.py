"""Optional `.dv.yml` configuration.

Looked up next to the input file, then in the working directory, then in the
home directory. The first file found wins.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path

from dv.core.errors import DvError

CONFIG_NAME = ".dv.yml"


@dataclass
class ChartConfig:
    width: int | None = None


@dataclass
class Config:
    default_limit: int | None = None   # None = each command keeps its own default
    unicode: bool = True
    date_format: str = "%Y-%m-%d"
    theme: str | None = None           # None = the one picked with `dv themes`
    decimal: str | None = None         # None = the dot; "," for files that write 1,5
    charts: ChartConfig = field(default_factory=ChartConfig)
    aliases: dict = field(default_factory=dict)
    budget: dict = field(default_factory=dict)
    path: Path | None = None


def _read(path: Path) -> dict:
    # Imported here rather than at module scope: pyyaml costs ~17ms to import,
    # and most runs have no .dv.yml to parse at all.
    import yaml

    try:
        with open(path) as f:
            data = yaml.safe_load(f) or {}
    except yaml.YAMLError as e:
        raise DvError(f"Could not parse {path}", hint=str(e).splitlines()[0]) from e
    if not isinstance(data, dict):
        raise DvError(f"{path} must contain a mapping at the top level")
    return data


def _whole(data: dict, key: str, path: Path) -> int | None:
    """A setting that has to be a whole number, or None if it is not set."""
    value = data.get(key)
    if value is None or (isinstance(value, int) and not isinstance(value, bool)):
        return value
    raise DvError(f"{key} in {path} must be a whole number, not {value!r}")


def _mapping(data: dict, key: str, path: Path) -> dict:
    """A setting that has settings of its own under it."""
    value = data.get(key) or {}
    if not isinstance(value, dict):
        raise DvError(f"{key} in {path} must be a mapping, not {value!r}",
                      hint=f"Write its entries indented on the lines under `{key}:`")
    return value


def _parse(path: Path) -> Config:
    data = _read(path)
    cfg = Config(path=path)
    if "default_limit" in data:
        cfg.default_limit = _whole(data, "default_limit", path)
    if "unicode" in data:
        cfg.unicode = bool(data["unicode"])
    if "date_format" in data:
        cfg.date_format = str(data["date_format"])
    if data.get("theme"):
        cfg.theme = str(data["theme"])
    if data.get("decimal"):
        cfg.decimal = str(data["decimal"])
    cfg.charts = ChartConfig(width=_whole(_mapping(data, "charts", path), "width", path))
    cfg.aliases = _mapping(data, "aliases", path)
    cfg.budget = _mapping(data, "budget", path)
    return cfg


def _theme_file() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "dv" / "theme"


def saved_theme() -> str | None:
    """The theme picked with `dv themes`, if any."""
    try:
        return _theme_file().read_text().strip()
    except (OSError, ValueError):       # never picked, or not readable as text
        return None


def custom_themes() -> dict:
    """The user's own themes. Not in `.dv.yml`, as a project's would hide the ones at home."""
    path = _theme_file().with_name("themes.yml")
    return _read(path) if path.exists() else {}


def save_theme(name: str) -> None:
    path = _theme_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name + "\n")
    except OSError as e:
        raise DvError(f"Could not save the theme to {path}", hint=e.strerror) from e


def load_config(search_dir: Path | None = None) -> Config:
    """Load the nearest .dv.yml, or return defaults if there is none.

    Always returns a fresh Config: callers mutate it (the --unicode flag
    overrides the file), so a shared instance would leak between loads.
    """
    candidates = []
    if search_dir:
        candidates.append(search_dir / CONFIG_NAME)
    candidates.append(Path.cwd() / CONFIG_NAME)
    candidates.append(Path.home() / CONFIG_NAME)

    for path in candidates:
        if path.exists():
            return _parse(path)
    return Config()
