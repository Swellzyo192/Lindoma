"""Lindoma core application — main entry point."""

from __future__ import annotations

import sys
from typing import NoReturn

from PyQt6.QtWidgets import QApplication

from lindoma.voices.registry import VoiceRegistry
from lindoma.hardware.scanner import HardwareScanner
from lindoma.ui.main_window import MainWindow
from lindoma.user_paths import UserDataPaths


def main() -> NoReturn:
    """Main entry point for Lindoma."""
    app = QApplication(sys.argv)
    app.setApplicationName("Lindoma")
    app.setOrganizationName("Lindoma")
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

    # Voice registry — paths resolve through the user-data paths object so a
    # portable launch can relocate them (G2).
    user_paths = UserDataPaths()
    registry = VoiceRegistry(user_paths=user_paths)

    # Log available voices
    total_voices = len(registry.get_all_voices())
    print(f"📚 Available voices: {total_voices} total")

    # Main window
    window = MainWindow(registry)
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
