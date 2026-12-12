"""Persistence: merge defaults < hardware recommendation < your overrides.

Only *your deviations* are written to ``config.toml``. That is deliberate: if
you leave a value at the recommended setting it is not pinned, so when you move
to a new laptop (or add RAM) the recommendation adapts by itself. Change a value
and it gets pinned until you hit "reset".
"""
from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any, Iterable, Mapping

import tomli_w

from . import hardware, registry


def config_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    path = base / "heusc"
    path.mkdir(parents=True, exist_ok=True)
    return path


_override = os.environ.get("HEUSC_CONFIG_PATH")
CONFIG_FILE = Path(_override) if _override else config_dir() / "config.toml"


# --------------------------------------------------------------------------- #
# flattening helpers — settings are dotted keys, stored as nested TOML tables
# --------------------------------------------------------------------------- #
def _flatten(data: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, value in data.items():
        dotted = f"{prefix}{key}"
        if isinstance(value, dict):
            flat.update(_flatten(value, dotted + "."))
        else:
            flat[dotted] = value
    return flat


def _unflatten(flat: Mapping[str, Any]) -> dict[str, Any]:
    root: dict[str, Any] = {}
    for key, value in flat.items():
        cursor = root
        parts = key.split(".")
        for part in parts[:-1]:
            cursor = cursor.setdefault(part, {})
        cursor[parts[-1]] = value
    return root


# --------------------------------------------------------------------------- #
# typing
# --------------------------------------------------------------------------- #
def coerce(setting: registry.Setting, value: Any) -> Any:
    try:
        if setting.type == "bool":
            return bool(value)
        if setting.type == "int":
            return int(value)
        if setting.type == "float":
            return float(value)
        return str(value)
    except (TypeError, ValueError):
        return setting.default


def value_from_form(setting: registry.Setting, form: Mapping[str, Any]) -> Any:
    if setting.type == "bool":
        return setting.key in form
    raw = form.get(setting.key, "")
    if setting.type == "int":
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = int(setting.default)
        if setting.minimum is not None:
            value = max(int(setting.minimum), value)
        if setting.maximum is not None:
            value = min(int(setting.maximum), value)
        return value
    if setting.type == "float":
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = float(setting.default)
        if setting.minimum is not None:
            value = max(float(setting.minimum), value)
        if setting.maximum is not None:
            value = min(float(setting.maximum), value)
        return value
    return "" if raw is None else str(raw)


# --------------------------------------------------------------------------- #
# load / save
# --------------------------------------------------------------------------- #
def load_overrides() -> dict[str, Any]:
    if not CONFIG_FILE.exists():
        return {}
    try:
        with CONFIG_FILE.open("rb") as fh:
            return _flatten(tomllib.load(fh))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def save_overrides(flat: Mapping[str, Any]) -> None:
    clean = {k: v for k, v in flat.items() if k in registry.BY_KEY}
    with CONFIG_FILE.open("wb") as fh:
        tomli_w.dump(_unflatten(clean), fh)


def save_from_form(form: Mapping[str, Any]) -> None:
    """Persist only values that differ from this machine's recommendation."""
    rec = hardware.recommend(hardware.detect())
    overrides = load_overrides()
    for setting in registry.SETTINGS:
        value = value_from_form(setting, form)
        recommended = rec.get(setting.key, setting.default)
        if value == recommended:
            overrides.pop(setting.key, None)
        else:
            overrides[setting.key] = value
    save_overrides(overrides)


def save_values(values: Mapping[str, Any]) -> None:
    """Persist explicit answers (setup wizard, API), still only as deviations.

    Unlike :func:`save_from_form`, this takes a small mapping of keys to values
    instead of the full settings form. Unknown keys are ignored, and a value
    that matches the hardware recommendation is dropped rather than pinned.
    """
    rec = hardware.recommend(hardware.detect())
    overrides = load_overrides()
    for key, raw in values.items():
        setting = registry.BY_KEY.get(key)
        if setting is None:
            continue
        value = coerce(setting, raw)
        recommended = rec.get(key, setting.default)
        if value == recommended:
            overrides.pop(key, None)
        else:
            overrides[key] = value
    save_overrides(overrides)


def reset_key(key: str) -> None:
    overrides = load_overrides()
    overrides.pop(key, None)
    save_overrides(overrides)


def reset_all() -> None:
    save_overrides({})


def resolve() -> tuple[dict[str, Any], dict[str, Any], dict[str, str]]:
    """Return (values, recommended, sources) for the current machine."""
    hw = hardware.detect()
    rec = hardware.recommend(hw)
    overrides = load_overrides()
    values: dict[str, Any] = {}
    sources: dict[str, str] = {}
    for setting in registry.SETTINGS:
        if setting.key in overrides:
            values[setting.key] = coerce(setting, overrides[setting.key])
            sources[setting.key] = "custom"
        elif setting.key in rec:
            values[setting.key] = rec[setting.key]
            sources[setting.key] = "auto"
        else:
            values[setting.key] = setting.default
            sources[setting.key] = "default"
    return values, rec, sources
