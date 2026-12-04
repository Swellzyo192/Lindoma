"""HTTP API server for OBS/Stream Deck integration."""

from __future__ import annotations

import asyncio
import io
import json
import uuid
from dataclasses import asdict
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field


# ============================================
# API Models
# ============================================

class SpeakRequest(BaseModel):
    """Request to speak a text."""
    text: str = Field(..., min_length=1, max_length=5000)
    voice: str = Field(..., min_length=1)
    volume: float = Field(default=1.0, ge=0.0, le=1.0)
    priority: str = Field(default="normal", pattern="^(low|normal|high)$")


class SpeakResponse(BaseModel):
    request_id: str
    status: str
    message: str


class QueueItem(BaseModel):
    request_id: str
    voice: str
    text: str
    volume: float
    status: str
    priority: str


class VoiceResponse(BaseModel):
    id: str
    name: str
    language: str
    source: str
    quality: str
    is_favorite: bool


class SettingsRequest(BaseModel):
    default_volume: float = Field(default=1.0, ge=0.0, le=1.0)
    language: Optional[str] = None
    source: Optional[str] = None


# ============================================
# Server state
# ============================================

class APIServer:
    """HTTP API server for OBS/Stream Deck."""

    def __init__(self, registry):
        self.registry = registry
        self.app = FastAPI(
            title="VoxForge API",
            version="0.1.0",
            description="HTTP API for TTS chat reader — OBS/Stream Deck ready.",
        )
        self._setup_routes()
        self._queue: list[QueueItem] = []
        self._current: Optional[QueueItem] = None
        self._settings = {
            "default_volume": 1.0,
            "default_language": None,
            "default_source": None,
        }

    def _setup_routes(self):
        @self.app.get("/api/health")
        async def health():
            return {"status": "ok", "version": "0.1.0", "queue_size": len(self._queue)}

        @self.app.get("/api/voices", response_model=list[VoiceResponse])
        async def list_voices():
            try:
                voices = self.registry.filter_voices(type("F", (), {
                    "language": None, "source": None, "query": None, "sort": "popularity"
                })())
                return [VoiceResponse(
                    id=v.id, name=v.name, language=v.language,
                    source=v.source.value, quality=v.quality.value,
                    is_favorite=v.id in self.registry.favorites(),
                ) for v in voices]
            except Exception as e:
                raise HTTPException(status_code=500, detail=str(e))

        @self.app.get("/api/voices/{language}", response_model=list[VoiceResponse])
        async def list_voices_by_language(language: str):
            try:
                voices = self.registry.filter_voices(type("F", (), {
                    "language": language, "source": None, "query": None, "sort": "popularity"
                })())
                return [VoiceResponse(
                    id=v.id, name=v.name, language=v.language,
                    source=v.source.value, quality=v.quality.value,
                    is_favorite=v.id in self.registry.favorites(),
                ) for v in voices]
            except Exception as e:
                raise HTTPException(status_code=500, detail=str(e))

        @self.app.post("/api/speak", response_model=SpeakResponse)
        async def speak(req: SpeakRequest):
            request_id = str(uuid.uuid4())[:8]
            item = QueueItem(
                request_id=request_id,
                voice=req.voice,
                text=req.text,
                volume=req.volume,
                status="queued",
                priority=req.priority,
            )
            self._queue.append(item)
            return SpeakResponse(
                request_id=request_id,
                status="queued",
                message=f"Message queued (id={request_id}). Queue size: {len(self._queue)}",
            )

        @self.app.get("/api/queue", response_model=list[QueueItem])
        async def get_queue():
            return self._queue

        @self.app.get("/api/queue/current", response_model=Optional[QueueItem])
        async def get_current():
            return self._current

        @self.app.post("/api/queue/pause")
        async def pause_queue():
            return {"status": "paused", "message": "Queue paused"}

        @self.app.post("/api/queue/resume")
        async def resume_queue():
            return {"status": "resumed", "message": "Queue resumed"}

        @self.app.post("/api/queue/clear")
        async def clear_queue():
            self._queue.clear()
            return {"status": "cleared", "message": "Queue cleared"}

        @self.app.post("/api/queue/skip")
        async def skip_queue():
            if self._current:
                return {"status": "skipped", "message": "Current speaking skipped"}
            if self._queue:
                self._queue.pop(0)
                return {"status": "skipped", "message": "Next item removed"}
            return {"status": "idle", "message": "Nothing to skip"}

        @self.app.get("/api/settings")
        async def get_settings():
            return self._settings

        @self.app.post("/api/settings", response_model=dict)
        async def update_settings(req: SettingsRequest):
            if req.default_volume is not None:
                self._settings["default_volume"] = req.default_volume
            if req.language is not None:
                self._settings["default_language"] = req.language
            if req.source is not None:
                self._settings["default_source"] = req.source
            return self._settings

        @self.app.post("/api/preview")
        async def preview_voice(req: SpeakRequest):
            """Preview a voice without queuing."""
            return {
                "voice_id": req.voice,
                "status": "preview",
                "text": req.text,
            }

        @self.app.get("/api/stats")
        async def get_stats():
            return {
                "queue_size": len(self._queue),
                "current": self._current.request_id if self._current else None,
                "settings": self._settings,
                "registered_voices": len(self.registry.filter_voices(type("F", (), {
                    "language": None, "source": None, "query": None, "sort": "popularity"
                })())),
            }

    async def run(self, host: str = "127.0.0.1", port: int = 8080):
        """Run the API server (blocking)."""
        import uvicorn
        config = uvicorn.Config(
            self.app, host=host, port=port,
            log_level="warning",
        )
        server = uvicorn.Server(config)
        await server.serve()

    def run_sync(self, host: str = "127.0.0.1", port: int = 8080):
        """Run the API server (non-blocking via thread)."""
        import threading
        loop = asyncio.new_event_loop()

        async def _run():
            await self.run(host, port)

        thread = threading.Thread(target=lambda: asyncio.run(_run()), daemon=True)
        thread.start()
        return thread
