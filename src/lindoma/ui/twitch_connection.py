"""Static, localized recovery actions for the Twitch helper's public error codes."""

import queue
import threading

_ERRORS = {
    "callback_unavailable": (
        "Не удалось открыть локальный адрес возврата. Закройте другой вход или выберите вход по коду.",
        "Could not open the local callback. Close other sign-in sessions or sign in with a code.",
    ),
    "browser_unavailable": (
        "Не удалось открыть браузер. Повторите вход или выберите вход по коду.",
        "Could not open the browser. Retry or use sign-in with a code.",
    ),
    "offline": (
        "Автономный режим. Разрешите сетевые подключения в настройках.",
        "Offline mode. Enable network connections in Settings.",
    ),
    "client_missing": (
        "Не задан Client ID публичного приложения Twitch.",
        "The public Twitch application client ID is missing.",
    ),
    "client_invalid": (
        "Twitch не принял Client ID. Проверьте ID и тип приложения Public.",
        "Twitch rejected the client ID. Check the ID and Public app type.",
    ),
    "legacy_profile": (
        "Данные из прежнего профиля. Управляйте исходным файлом отдельно.",
        "Credentials are from a legacy profile. Manage its original file separately.",
    ),
    "network": (
        "Не удалось связаться с Twitch. Проверьте подключение и повторите.",
        "Could not reach Twitch. Check the connection and retry.",
    ),
    "denied": (
        "Вход не разрешён. Начните заново, если хотите подключить аккаунт.",
        "Access was denied. Start again if you want to connect this account.",
    ),
    "expired": (
        "Timeout: код больше не действует. Начните вход заново.",
        "Timed out: the code expired. Start sign-in again.",
    ),
    "validation": (
        "Twitch не подтвердил данные входа или разрешения. Войдите заново.",
        "Twitch did not validate the credentials or permissions. Sign in again.",
    ),
    "vault": (
        "Не удалось открыть хранилище учётных данных этого профиля.",
        "Could not open this profile’s credential store.",
    ),
    "save": (
        "Не удалось сохранить изменение в хранилище профиля. Проверьте доступ и повторите.",
        "Could not save this change in the profile’s credential store. Check access and retry.",
    ),
    "environment_override": (
        "Вход задан переменными окружения. Уберите их и перезапустите Lindoma для смены аккаунта.",
        "Sign-in comes from environment variables. Remove them and restart Lindoma to switch accounts.",
    ),
    "not_configured": (
        "Данные входа не найдены. Нажмите «Войти в Twitch».",
        "No saved sign-in. Select Sign in to Twitch.",
    ),
    "invalid_response": (
        "Ответ Twitch не удалось проверить. Повторите позже.",
        "The Twitch response could not be verified. Try again later.",
    ),
    "cancelled": ("Действие отменено.", "The operation was cancelled."),
    "unexpected": (
        "Операция Twitch не завершена. Закройте окно и повторите.",
        "The Twitch operation did not finish. Close this window and retry.",
    ),
}


def safe_error(code):
    from lindoma.ui.i18n import tr

    return tr(*_ERRORS.get(code if isinstance(code, str) else "", _ERRORS["unexpected"]))


# Only fixed metadata passes this boundary. A busy antivirus, locked or full disk
# must not stall device-flow events. A bounded queue drops excess diagnostics.
_events = queue.Queue(maxsize=32)
_lock = threading.Lock()
_worker = None


def event_fields(action, outcome, error_code=None):
    if not isinstance(action, str) or action not in {"authorize", "verify", "logout"}:
        return None
    if not isinstance(outcome, str) or outcome not in {"started", "ok", "error", "cancelled"}:
        return None
    fields = {"action": action, "outcome": outcome}
    if outcome == "error":
        fields["error_code"] = (
            error_code if isinstance(error_code, str) and error_code in _ERRORS else "unexpected"
        )
    return fields


def _drain():
    from lindoma.core.logger import get_logger

    while True:
        paths, fields = _events.get()
        try:
            get_logger("twitch.account", paths=paths).log("twitch_account_action", **fields)
        except Exception:
            pass
        finally:
            _events.task_done()


def log_account_action(action, outcome, error_code=None):
    global _worker
    from lindoma.user_paths import current

    fields = event_fields(action, outcome, error_code)
    if fields is None:
        return
    try:
        with _lock:
            if _worker is None or not _worker.is_alive():
                _worker = threading.Thread(
                    target=_drain, daemon=True, name="twitch-account-diagnostics"
                )
                _worker.start()
        _events.put_nowait((current(), fields))
    except (RuntimeError, queue.Full):
        pass
