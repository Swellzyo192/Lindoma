"""Favourite voices in the /api/voices responses."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol
from unittest.mock import patch

import pytest

if TYPE_CHECKING:
    from lindoma.core.server import APIServer


class VoicesResponse(Protocol):
    status_code: int

    def json(self) -> list[dict[str, object]]: ...


class VoicesClient(Protocol):
    def get(self, url: str) -> VoicesResponse: ...


@pytest.mark.parametrize("by_language", [False, True])
def test_favorite_is_reported_without_rebuilding_the_catalog(
    client: VoicesClient, api_server: APIServer, *, by_language: bool
) -> None:
    """A favourite is flagged, and the catalog is not rebuilt for every voice."""
    registry = api_server.registry
    # One voice would hide a rebuild per voice, so pick a language with several.
    favorite = next(
        voice
        for voice in registry.get_all_voices()
        if len(registry.get_voices_by_language(voice.language)) > 2
    )
    registry.favorite_voice(favorite.id)
    url = f"/api/voices/{favorite.language}" if by_language else "/api/voices"

    with patch.object(registry, "get_all_voices", wraps=registry.get_all_voices) as build:
        response = client.get(url)

    assert response.status_code == 200
    flagged = [voice["id"] for voice in response.json() if voice["is_favorite"]]
    assert flagged == [favorite.id]
    assert build.call_count == 1
