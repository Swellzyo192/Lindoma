"""Profile-level network policy. Never probe the network to determine availability."""
import os
from pathlib import Path
from typing import cast

from lindoma.core.settings_store import SettingsData, read_settings, update_settings
from lindoma.user_paths import current


def policy_options(settings_path: Path | str | None = None) -> tuple[SettingsData, bool]:
    """Return effective options and whether the saved network policy is readable.

    A missing first-run profile uses the default network behavior; damaged or
    explicitly malformed settings cannot silently revoke offline protection.
    """
    disabled: SettingsData = {"offline": True, "refresh_edge_on_start": False}
    try:
        value = read_settings(settings_path if settings_path is not None else current().settings_file,
                              strict=True).get("privacy", {})
    except (OSError, ValueError, RecursionError):
        return disabled, False
    if not isinstance(value, dict) or any(
            key in value and type(value[key]) is not bool
            for key in ("offline", "refresh_edge_on_start")):
        return disabled, False
    return cast(SettingsData, value), True


def _options(settings_path: Path | str | None = None) -> SettingsData:
    return policy_options(settings_path)[0]


def offline_enabled(settings_path: Path | str | None = None) -> bool:
    return _options(settings_path).get("offline") is True


def edge_refresh_enabled() -> bool:
    options = _options()
    if options.get("offline") is True:
        return False
    override = os.environ.get("LINDOMA_EDGE_CATALOG_REFRESH")
    if override is not None and override != "":
        return override == "1"
    return options.get("refresh_edge_on_start") is True


def require_network() -> None:
    options, valid = policy_options()
    if not valid:
        raise PermissionError("Network disabled: repair or restore settings.json / Сеть отключена: исправьте или восстановите settings.json.")
    if options.get("offline") is True:
        raise PermissionError("Offline mode / Автономный режим: сеть отключена в настройках.")


def save_option(key: str, enabled: bool) -> None:
    if key not in {"offline", "refresh_edge_on_start"} or type(enabled) is not bool:
        raise ValueError("Invalid privacy option")
    def update(settings: SettingsData) -> None:
        previous = settings.get("privacy")
        settings["privacy"] = {**(previous if isinstance(previous, dict) else {}), key: enabled}
    update_settings(current().settings_file, update)
