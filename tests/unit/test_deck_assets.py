"""Defensive checks for explicitly configured Stream Deck image assets."""

import asyncio
import base64
from unittest.mock import AsyncMock

import pytest

from lindoma.streamdeck import DeckLayout, StreamDeckManager


def png(path, width=48, height=48):
    from PyQt6.QtGui import QImage

    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(0xFF325599)
    image.setText("Description", "Test file metadata is not part of the rendered key.")
    assert image.save(str(path), "PNG")


def connected(root=None):
    deck = StreamDeckManager(image_asset_root=root)
    deck.apply_layout(DeckLayout.MIXED)
    deck._connected = True
    deck._context = "test-deck"
    deck._send = AsyncMock()
    return deck


@pytest.mark.asyncio
async def test_named_png_from_trusted_root_sends_only_reencoded_pixels(tmp_path):
    from PyQt6.QtGui import QImage

    asset = tmp_path / "start.png"
    png(asset)
    deck = connected(tmp_path)
    assert deck.set_key_image(0, asset.name)
    await asyncio.sleep(0)
    args = deck._send.call_args.args[0]
    assert args["target"] == {"uuid": "test-deck", "index": 0}
    assert args["payload"]["width"] == args["payload"]["height"] == 48
    payload = base64.b64decode(args["payload"]["image"], validate=True)
    pixels = QImage.fromData(payload, "PNG")
    assert not pixels.isNull()
    assert not pixels.textKeys()
    assert deck.key_states[0].image_path == "start.png"


@pytest.mark.asyncio
async def test_assets_disabled_by_default_even_with_connected_deck(tmp_path):
    asset = tmp_path / "start.png"
    png(asset)
    deck = connected()
    assert not deck.set_key_image(0, asset.name)
    deck._send.assert_not_called()


@pytest.mark.asyncio
async def test_only_simple_names_valid_png_and_bounded_dimensions(tmp_path):
    legal = tmp_path / "start.png"
    png(legal)
    png(tmp_path / "too-wide.png", width=281)
    (tmp_path / "caption.txt").write_text("ordinary text", encoding="utf-8")
    (tmp_path / "not-a-png.png").write_text("ordinary text", encoding="utf-8")
    deck = connected(tmp_path)
    for name in (str(legal), "too-wide.png", "caption.txt", "not-a-png.png"):
        assert not deck.set_key_image(0, name)
    deck._send.assert_not_called()
    assert deck.key_states[0].image_path is None
