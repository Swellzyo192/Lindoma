"""VoxForge core application — main entry point."""

from __future__ import annotations

import sys
import asyncio
from pathlib import Path

from PyQt6.QtWidgets import QApplication

from voxforge.voices.registry import VoiceRegistry
from voxforge.hardware.scanner import HardwareScanner
from voxforge.ui.main_window import MainWindow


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
    edge_voices = len(registry.get_voices_by_source(registry.available_sources[0] if registry.available_sources else None))
    piper_voices = len(registry.get_voices_by_source(registry.available_sources[1] if len(registry.available_sources) > 1 else None))
    
    print(f"📚 Available voices: {total_voices} total")
    print(f"   edge-tts: {len(registry.get_voices_by_source(registry.available_sources[0] if registry.available_sources else None))}")
    print(f"   Piper: {len(registry.get_voices_by_source(registry.available_sources[1] if len(registry.available_sources) > 1 else None))}")

    # Main window
    window = MainWindow(registry)
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
