"""Read the active profile's network preference without making network requests."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from lindoma.core.language import tr
from lindoma.core.settings_store import load_settings, update_settings
from lindoma.user_paths import current

if TYPE_CHECKING:
    from pathlib import Path


def _checked_options(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    options = cast("dict[str, object]", value)
    if any(
        key in options and type(options[key]) is not bool
        for key in ("offline", "refresh_edge_on_start")
    ):
        return None
    return options


def policy_options(path: Path | str | None = None) -> tuple[dict[str, object], bool]:
    disabled: dict[str, object] = {"offline": True, "refresh_edge_on_start": False}
    try:
        value: object = load_settings(path if path is not None else current().settings_file).get(
            "privacy", {}
        )
    except (OSError, ValueError, RecursionError):
        return disabled, False
    options = _checked_options(value)
    return (disabled, False) if options is None else (options, True)


def offline_enabled(path: Path | str | None = None) -> bool:
    return policy_options(path)[0].get("offline") is True


def require_network(path: Path | str | None = None) -> None:
    options, valid = policy_options(path)
    if not valid:
        message = tr(
            "Сеть отключена: восстановите settings.json.",
            "Network disabled: repair or restore settings.json.",
        )
        raise PermissionError(message)
    if options.get("offline") is True:
        message = tr(
            "Автономный режим: сеть отключена в настройках.",
            "Offline mode: network disabled in settings.",
        )
        raise PermissionError(message)


def save_offline(*, enabled: bool) -> None:
    target = current().settings_file
    _, valid = policy_options(target)
    if not valid:
        message = tr("Восстановите settings.json.", "Repair or restore settings.json.")
        raise PermissionError(message)

    def update(settings: dict[str, object]) -> None:
        options = _checked_options(settings.get("privacy", {}))
        if options is None:
            message = tr("Восстановите settings.json.", "Repair or restore settings.json.")
            raise PermissionError(message)
        settings["privacy"] = {**options, "offline": enabled}

    update_settings(target, update)
