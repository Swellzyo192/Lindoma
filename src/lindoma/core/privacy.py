"""Profile-level network policy. Never probe the network to determine availability."""
import os

from lindoma.core.settings_store import read_settings, update_settings
from lindoma.user_paths import current


def policy_options(settings_path=None):
    """Return effective options and whether the saved network policy is readable.

    A missing first-run profile uses the default network behavior; damaged or
    explicitly malformed settings cannot silently revoke offline protection.
    """
    disabled = {"offline": True, "refresh_edge_on_start": False}
    try:
        value = read_settings(settings_path if settings_path is not None else current().settings_file,
                              strict=True).get("privacy", {})
    except (OSError, ValueError, RecursionError):
        return disabled, False
    if not isinstance(value, dict) or any(
            key in value and type(value[key]) is not bool
            for key in ("offline", "refresh_edge_on_start")):
        return disabled, False
    return value, True


def _options(settings_path=None):
    return policy_options(settings_path)[0]


def offline_enabled(settings_path=None):
    return _options(settings_path).get("offline") is True


def edge_refresh_enabled():
    options = _options()
    if options.get("offline") is True:
        return False
    override = os.environ.get("LINDOMA_EDGE_CATALOG_REFRESH")
    if override is not None and override != "":
        return override == "1"
    return options.get("refresh_edge_on_start") is True


def require_network():
    options, valid = policy_options()
    if not valid:
        raise PermissionError("Network disabled: repair or restore settings.json / Сеть отключена: исправьте или восстановите settings.json.")
    if options.get("offline") is True:
        raise PermissionError("Offline mode / Автономный режим: сеть отключена в настройках.")


def save_option(key, enabled):
    if key not in {"offline", "refresh_edge_on_start"} or type(enabled) is not bool:
        raise ValueError("Invalid privacy option")
    def update(settings):
        previous = settings.get("privacy")
        settings["privacy"] = {**(previous if isinstance(previous, dict) else {}), key: enabled}
    update_settings(current().settings_file, update)
