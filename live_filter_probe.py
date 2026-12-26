"""Live filter probe (step A2): real controller + real filter, curated messages.

Runs the real ``SimpleModeController`` against the real Twitch channel and
injects a curated set of chat messages that trigger every message-hygiene
filter. Prints the ``filtered (reason)`` lines against the ``voiced``
lines so it is visible exactly what is cut and why.

Credentials are read from .env by the listener layer; nothing is hardcoded.
Exit codes: 0 - every filter reason observed AND at least one message voiced;
1 - otherwise.
"""

from __future__ import annotations

import asyncio
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0] / "src"))

from lindoma.chat.listeners import (  # noqa: E402
    BaseChatListener,
    ChatEventListener,
    ChatMessage,
)
from lindoma.core.message_filters import FilterSettings  # noqa: E402
from lindoma.core.runtime import DEFAULT_VOICE, SimpleModeController  # noqa: E402

CHANNEL = "stalflamma"

# (user, text) — curated so each filter fires at least once.
CURATED: list[tuple[str, str]] = [
    ("mush", "("),                              # no letters/digits
    ("emoji", "😂😂"),                          # no letters/digits (emoji only)
    ("linker", "смотри https://example.com ок"),  # link (skipped by default)
    ("anna", "привет всем на стриме"),          # passes all filters -> voiced
    ("anna", "ещё разок"),                      # same user within cooldown -> cooldown
    ("swearer", "это крол тут"),                # swear word (list defined below) -> skip
    ("bob", "отличное сообщение, продолжай"),   # passes all filters -> voiced
]


class InjectListener(BaseChatListener):
    """Injects the curated messages on connect, then idles until disconnected."""

    def __init__(self) -> None:
        self._event: ChatEventListener | None = None
        self._stopped = asyncio.Event()
        self.injected = False

    def set_event_listener(self, listener: ChatEventListener) -> None:
        self._event = listener

    async def connect(self, channel: str) -> None:
        if self._event is not None and self._event.on_message is not None and not self.injected:
            self.injected = True
            for user, text in CURATED:
                msg = ChatMessage(
                    user=user,
                    message=text,
                    timestamp=datetime.now(),
                    platform="twitch",
                    channel=channel,
                )
                # Fire synchronously; the controller handler marshals onto its loop.
                self._event.on_message(msg)

    async def disconnect(self) -> None:
        self._stopped.set()

    async def send_message(self, message: str) -> None:  # pragma: no cover
        pass

    async def wait_disconnected(self) -> None:
        await self._stopped.wait()


def main() -> int:
    print("=" * 70)
    print("LIVE SLICE — ШАГ A2 message-hygiene filters")
    print("=" * 70)

    # Swear list is configured here ONLY so the swear filter is demonstrable;
    # the production default is an empty list (blocks nothing).
    filter_settings = FilterSettings(
        swear_words=["крол"],
        swear_mode="skip",
        cooldown_seconds=5.0,
    )

    statuses: list[tuple[str, str]] = []

    def on_status(text: str, kind: str) -> None:
        statuses.append((text, kind))
        print(f"[status:{kind}] {text}", flush=True)

    controller = SimpleModeController(
        engines=None,  # real default engines (piper local)
        listener_factory=lambda: InjectListener(),
        on_status=on_status,
        filter_settings=filter_settings,
        max_messages=2,  # stop once the 2 passing messages are voiced
        reconnect_delay=0.2,
        join_timeout=30.0,
    )

    print(f"\n[start] channel=#{CHANNEL} voice={DEFAULT_VOICE}")
    print(
        f"[config] swear_words={filter_settings.swear_words} "
        f"swear_mode={filter_settings.swear_mode} "
        f"cooldown={filter_settings.cooldown_seconds}s link_mode={filter_settings.link_mode}"
    )
    controller.start(CHANNEL, DEFAULT_VOICE)

    # Wait for the worker to voice the 2 passing messages (max_messages=2 stops it).
    deadline = time.time() + 90.0
    while time.time() < deadline:
        if controller.played >= 2:
            break
        if not controller.running and controller.played >= 1:
            break
        if controller.error is not None:
            break
        time.sleep(0.1)

    controller.stop()

    print("\n" + "=" * 70)
    print("RESULT — отфильтровано (причина)  vs  озвучено")
    print("=" * 70)
    filtered = [t for t, _ in statuses if t.startswith("отфильтровано")]
    voiced = [t for t, k in statuses if k == "playing"]
    done = [t for t, _ in statuses if "озвучено" in t]
    print(f"\nОТФИЛЬТРОВАНО ({len(filtered)}):")
    for t in filtered:
        print(f"  ✂ {t}")
    print(f"\nОЗВУЧЕНО ({len(voiced)}):")
    for t in voiced:
        print(f"  ▶ {t}")
    for t in done:
        print(f"  • {t}")
    print(f"\ncontroller.played = {controller.played}")
    print(f"controller.error  = {controller.error!r}")
    print("=" * 70)

    reasons = {
        "нет букв/цифр" if "нет букв" in t else
        "ссылка" if "ссылка" in t else
        "кулдаун" if "кулдаун" in t else
        "мат" if "мат" in t else "?"
        for t in filtered
    }
    ok = controller.played >= 2 and len(filtered) >= 5 and len({"нет букв/цифр", "ссылка", "кулдаун", "мат"} & reasons) == 4
    print(f"all four filter reasons observed: {sorted(reasons)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())