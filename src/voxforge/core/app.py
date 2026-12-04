"""VoxForge core application — main entry point."""

from __future__ import annotations

import sys
import asyncio
import os
from pathlib import Path

from PyQt6.QtWidgets import QApplication

from voxforge.voices.registry import VoiceRegistry
from voxforge.hardware.scanner import HardwareScanner
from voxforge.ui.main_window import MainWindow
from voxforge.core.server import APIServer


def main():
    """Main entry point for VoxForge."""
    app = QApplication(sys.argv)
    app.setApplicationName("VoxForge")
    app.setOrganizationName("VoxForge")
    app.setStyle("Fusion")

    # Scan hardware
    scanner = HardwareScanner()
    system_info = scanner.scan()
    profile = scanner.recommend(system_info)
    
    print(f"🔍 Hardware profile: {profile.value}")
    print(f"CPU: {system_info.cpu_name} ({system_info.cpu_cores} cores)")
    print(f"RAM: {system_info.ram_total_gb}GB")
    print(f"GPU: {system_info.gpu_name} ({system_info.gpu_vram_gb}GB)")
    print(f"Recommended engine profile: {profile.value}")

    # Voice registry
    cache_dir = Path.home() / ".config" / "voxforge" / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    registry = VoiceRegistry(cache_dir)

    # Log available voices
    total_voices = len(registry.get_all_voices())
    print(f"📚 Available voices: {total_voices} total")

    # Main window
    window = MainWindow(registry)
    window.show()

    # Start HTTP API server (if VOXFORGE_API=1 env set)
    api_enabled = os.environ.get("VOXFORGE_API", "0").lower() == "1"
    if api_enabled:
        api_server = APIServer(registry)
        api_thread = api_server.run_sync(host="127.0.0.1", port=8080)
        print(f"🌐 HTTP API started on http://127.0.0.1:8080")
        print(f"   Endpoints: /api/voices, /api/speak, /api/queue, /api/settings, /api/stats")

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
