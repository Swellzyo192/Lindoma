"""Private, data-only list of named references to externally managed RVC models."""
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
import unicodedata

from lindoma.core.settings_store import read_settings, update_settings
from lindoma.plugins.audio import AudioPluginSettings, PluginError, _KEY, _validate
from lindoma.user_paths import current

_LIBRARY = "rvc_voice_library"
_LIMIT = 100


@dataclass(frozen=True)
class RvcVoiceProfile:
    name: str
    model_id: str
    host: str = "127.0.0.1"
    port: int = 8000


def _profile(p: object) -> RvcVoiceProfile:
    if type(p) is not RvcVoiceProfile or type(p.name) is not str:
        raise PluginError("rvc_invalid_profile")
    if len(p.name) > 256 or any(unicodedata.category(c).startswith("C") or c in "<>\u2028\u2029" for c in p.name):
        raise PluginError("rvc_invalid_name")
    name = " ".join(unicodedata.normalize("NFC", p.name).split())
    if not 1 <= len(name) <= 64:
        raise PluginError("rvc_invalid_name")
    _validate(AudioPluginSettings(enabled=True, host=p.host, port=p.port, model_id=p.model_id))
    return replace(p, name=name)


def _key(p: RvcVoiceProfile) -> tuple[str, int, str]:
    return p.host, p.port, p.model_id


def _read(data: Mapping[str, object]) -> dict[tuple[str, int, str], RvcVoiceProfile]:
    raw = data.get(_LIBRARY, [])
    if type(raw) is not list or len(raw) > _LIMIT:
        raise PluginError("rvc_invalid_library")
    result = {}
    for entry in raw:
        if type(entry) is not dict:
            raise PluginError("rvc_invalid_library")
        try:
            p = _profile(RvcVoiceProfile(**entry))
        except TypeError:
            raise PluginError("rvc_invalid_library") from None
        if _key(p) in result:
            raise PluginError("rvc_invalid_library")
        result[_key(p)] = p
    return result


def list_profiles() -> list[RvcVoiceProfile]:
    return list(_read(read_settings(current().settings_file)).values())


def save_profile(profile: RvcVoiceProfile) -> None:
    p = _profile(profile)

    def update(data: dict[str, object]) -> None:
        records = _read(data)
        if _key(p) not in records and len(records) >= _LIMIT:
            raise PluginError("rvc_library_full")
        records[_key(p)] = p
        data[_LIBRARY] = [asdict(item) for item in records.values()]

    update_settings(current().settings_file, update)


def delete_profile(profile: RvcVoiceProfile) -> None:
    p = _profile(profile)

    def update(data: dict[str, object]) -> None:
        records = _read(data)
        if records.get(_key(p)) != p:
            raise PluginError("rvc_profile_not_found")
        del records[_key(p)]
        data[_LIBRARY] = [asdict(item) for item in records.values()]

    update_settings(current().settings_file, update)


def select_profile(profile: RvcVoiceProfile) -> None:
    p = _profile(profile)

    def update(data: dict[str, object]) -> None:
        if _read(data).get(_key(p)) != p:
            raise PluginError("rvc_profile_not_found")
        raw = data.get(_KEY, {})
        if not isinstance(raw, dict):
            raise PluginError("rvc_invalid_settings")
        try:
            active = _validate(AudioPluginSettings(**raw))
        except TypeError:
            raise PluginError("rvc_invalid_settings") from None
        if not active.enabled:
            raise PluginError("rvc_disabled")
        if (active.host, active.port) != (p.host, p.port):
            raise PluginError("rvc_endpoint_mismatch")
        data[_KEY] = {**raw, "model_id": p.model_id}

    update_settings(current().settings_file, update)
