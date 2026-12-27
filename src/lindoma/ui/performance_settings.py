"""Per-engine hardware choices. Detection is local, off the UI thread, and never installs software."""

from __future__ import annotations

from typing import TypeVar, cast
from dataclasses import replace
from pathlib import Path
from PyQt6.QtGui import QShowEvent

from threading import Event, Thread
import platform
import sys
from time import monotonic

from PyQt6.QtCore import QSignalBlocker, pyqtSignal
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QFrame, QLabel, QMessageBox, QPushButton, QScrollArea,
                             QSpinBox, QVBoxLayout, QWidget)

from lindoma.hardware import performance
from lindoma.ui.i18n import tr
from lindoma.ui.number_stepper import add_number_row
from lindoma.ui.safe_text import plain
from lindoma.ui.settings_prompt import settings_confirmation


_NAMES = (("silero", "Silero v5.6 RU"), ("silero_cis", "Silero CIS Base"),
          ("kokoro", "Kokoro / Kokoro RU"), ("piper", "Piper"),
          ("edge", "Edge TTS"), ("rvc", "RVC"))
_ONNX = {"piper", "kokoro"}


def _local_check() -> tuple[performance.Hardware | None, dict[str, tuple[str, ...]]]:
    hardware = None
    try:
        hardware = performance.detect_hardware()
    except Exception:
        pass
    try:
        from lindoma.hardware.onnx_backend import available_devices
        devices = tuple(x for x in available_devices() if x in ("cpu", "cuda", "directml"))
    except Exception:
        devices = ()
    runtimes = {"onnx": devices, "silero": ("cpu",), "silero_cis": ("cpu",)}
    try:
        from lindoma.tts.silero_engine import CIS_VOICE_IDS, SileroEngine
        engine = SileroEngine()
        for key, voice in (("silero", None), ("silero_cis", CIS_VOICE_IDS[0])):
            runtimes[key] = tuple(d for d in engine.supported_devices(voice) if d in ("cpu", "cuda"))
    except Exception:
        pass
    return hardware, runtimes


_W = TypeVar("_W", bound=QWidget)


class PerformanceSettingsPanel(QWidget):
    checked = pyqtSignal(object, object)
    install_progress = pyqtSignal(int, str)
    install_done = pyqtSignal(str)

    def __init__(self, parent: QWidget | None=None, *, embedded: bool=False) -> None:
        super().__init__(parent)
        self._embedded = embedded
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        def card(key: str) -> QVBoxLayout:
            frame = QFrame()
            frame.setProperty("role", "card")
            frame.setObjectName("settings-card-" + key)
            content = QVBoxLayout(frame)
            content.setContentsMargins(12, 10, 12, 12)
            content.setSpacing(8)
            outer.addWidget(frame)
            return content

        if embedded:
            layout = card("compute")
        else:
            self.scroll = QScrollArea()
            self.scroll.setWidgetResizable(True)
            body = QWidget()
            self.scroll.setWidget(body)
            outer.addWidget(self.scroll)
            layout = QVBoxLayout(body)

        def label(text: str="") -> QLabel:
            result = plain(QLabel(text))
            result.setWordWrap(True)
            layout.addWidget(result)
            return result
        label(tr("Вычисления", "Compute") if embedded else
              tr("Устройство и потоки для синтеза", "Speech synthesis device and threads")).setProperty("role", "heading")
        self.hardware = label(tr("Оборудование не проверено.", "Hardware has not been checked."))
        self.probe = QPushButton(tr("Проверить оборудование", "Check hardware"))
        self.probe.setObjectName("performance-probe")
        layout.addWidget(self.probe)
        self.runtime = label()
        self.accelerator_install = QPushButton()
        self.accelerator_install.setObjectName("silero-cuda-install")
        self.accelerator_install.clicked.connect(self._install_cuda)
        layout.addWidget(self.accelerator_install)
        self.accelerator_cancel = QPushButton(tr("Отменить установку CUDA", "Cancel CUDA installation"))
        self.accelerator_cancel.clicked.connect(self._cancel_cuda)
        layout.addWidget(self.accelerator_cancel)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        layout.addLayout(form)

        def field(name: str, text: str, widget: _W) -> _W:
            widget.setObjectName(name)
            widget.setAccessibleName(text)
            caption = QLabel(text)
            caption.setWordWrap(True)
            caption.setBuddy(widget)
            form.addRow(caption, widget)
            return widget

        self.engine = field("performance-engine", tr("Движок", "Engine"), QComboBox())
        for key, name in _NAMES:
            self.engine.addItem(name, key)
        self.mode = field("performance-mode", tr("Устройство", "Device"), QComboBox())
        self.threads = QSpinBox()
        self.threads.setObjectName("performance-threads")
        self.threads.setRange(0, 16)
        self.threads.setSpecialValueText(tr("Автоматически", "Automatic"))
        self.threads_row = add_number_row(form, tr("Потоки CPU", "CPU threads"), self.threads)
        self.recommendation = label()
        self.note = label(tr("Обнаружение адаптера не доказывает поддержку GPU моделью. Настройка не переключает уже работающую сессию. После сохранения начните новую сессию; для уже загруженного движка перезапустите Lindoma.",
                             "A detected adapter does not prove a model supports GPU execution. Saving does not change an active session. Start a new session; restart Lindoma for an already loaded engine."))
        self.save = QPushButton(tr("Сохранить для движка", "Save for this engine"))
        self.save.setObjectName("performance-save")
        layout.addWidget(self.save)
        self.status = label()
        from lindoma.core.stream_buffer import StreamOptions
        options = StreamOptions.load()
        if embedded:
            layout = card("queue")
        label(tr("Очередь и задержка", "Queue and latency") if embedded else
              tr("Озвучка трансляции", "Live speech")).setProperty("role", "heading")
        advanced = QFormLayout()
        advanced.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        layout.addLayout(advanced)
        self.depth, self.gap = QSpinBox(), QSpinBox()
        self.depth.setRange(0, 3)
        self.depth.setValue(options.depth)
        self.depth.setSpecialValueText(tr("Выкл.", "Off"))
        self.gap.setRange(0, 10000)
        self.gap.setSingleStep(50)
        self.gap.setValue(options.gap_ms)
        add_number_row(advanced, tr("Фраз для подготовки заранее", "Phrases to prepare ahead"), self.depth)
        add_number_row(advanced, tr("Пауза между фразами, мс", "Minimum gap, ms"), self.gap)
        self.queue_size = QSpinBox()
        self.queue_size.setRange(1, 500)
        self.queue_size.setValue(getattr(options, "size", 100))
        self.queue_size.setObjectName("queue-size")
        add_number_row(advanced, tr("Размер очереди (со следующего запуска)", "Queue capacity (next session)"), self.queue_size)
        self.flags = {}
        group_flag = ("group_duplicates", tr("Объединять одинаковые сообщения разных зрителей", "Group identical messages from different viewers"))
        if not embedded:
            self.group_window = QSpinBox()
            self.group_window.setRange(2, 5)
            self.group_window.setValue(options.group_window_s)
            self.group_window.setObjectName("chorus-window")
            add_number_row(advanced, tr("Окно объединения повторов, с", "Duplicate grouping window, s"), self.group_window)
        flags = (
            ("prewarm", tr("Прогревать Silero при выборе", "Warm Silero on selection")),
            ("retain", tr("Оставлять Silero в памяти", "Keep Silero loaded") if embedded else tr("Оставлять Silero в памяти после остановки", "Keep Silero loaded after stop")),
            ("recover", tr("Повторить запрос при сбое Silero", "Retry on Silero failure") if embedded else tr("Повторять запрос один раз при сбое Silero", "Retry once on Silero failure")),
        )
        for key, title in flags if embedded else (group_flag, *flags):
            box = QCheckBox(title)
            box.setChecked(getattr(options, key))
            layout.addWidget(box)
            self.flags[key] = box
            if key == "group_duplicates":
                box.setObjectName("chorus-enabled")
                box.setToolTip(tr("Объединение не действует при включённой озвучке авторов; настройка сохраняется.",
                                   "Grouping is inactive while author announcements are enabled; the preference is retained."))
                self.group_window.setEnabled(box.isChecked())
                box.toggled.connect(self.group_window.setEnabled)
        self.save_stream = QPushButton(tr("Сохранить настройки озвучки", "Save speech settings"))
        self.save_stream.clicked.connect(self._save_stream)
        layout.addWidget(self.save_stream)
        if embedded:
            self.stream_status = label(tr("Буфер работает с локальными голосами.", "Only local voices use the buffer."))
            layout = card("silero")
            label(tr("Управление Silero", "Silero management")).setProperty("role", "heading")
        self.restart = QPushButton(tr("Перезапустить Silero", "Restart Silero"))
        self.unload = QPushButton(tr("Выгрузить Silero из памяти", "Unload Silero"))
        self.restart.clicked.connect(lambda: self._maintain(False))
        self.unload.clicked.connect(lambda: self._maintain(True))
        layout.addWidget(self.restart)
        layout.addWidget(self.unload)
        if embedded:
            self.maintenance_status = label(tr("После выгрузки следующий запрос загрузит модель заново.",
                                               "After unload the next request will reload the model."))
        else:
            self.stream_status = self.maintenance_status = label(tr(
                "Буфер работает с локальными голосами. После выгрузки следующий запрос загрузит модель заново.",
                "Only local voices use the buffer. After unload the next request will reload the model."))
            layout.addStretch()
        self._hardware = None
        self._devices = ()
        self._silero = {}
        self._install_event = None
        self._cuda_confirmation: QMessageBox | None = None
        self.install_progress.connect(self._progress)
        self.install_done.connect(self._finish_cuda)
        self._busy = False
        self._complete = False
        self._drafts = {}
        self.probe.clicked.connect(self.check)
        self.checked.connect(self._receive)
        self.engine.currentIndexChanged.connect(self._engine_changed)
        self.mode.currentIndexChanged.connect(self._edited)
        self.threads.valueChanged.connect(self._edited)
        self.save.clicked.connect(self._save)
        self._engine_changed()

    def showEvent(self, event: QShowEvent | None) -> None:
        super().showEvent(event)
        if not self._embedded and not self._busy and not self._complete:
            self.check()

    def check(self) -> None:
        if self._busy or self._install_event is not None:
            return
        self._busy = True
        self.probe.setEnabled(False)
        self.hardware.setText(tr("Проверяем оборудование на этом компьютере…", "Checking this computer’s hardware…"))
        def run() -> None:
            hw, modes = _local_check()
            try:
                self.checked.emit(hw, modes)
            except RuntimeError:
                pass  # The settings window was destroyed.
        Thread(target=run, daemon=True).start()

    def _receive(self, hw: performance.Hardware | None, devices: dict[str, tuple[str, ...]]) -> None:
        self._busy, self._complete = False, True
        self._hardware = hw
        self._devices = tuple(devices["onnx"])
        self._silero = {k: tuple(devices[k]) for k in ("silero", "silero_cis")}
        self.probe.setEnabled(True)
        if hw is None:
            self.hardware.setText(tr("Не удалось определить оборудование.", "Hardware information unavailable."))
        else:
            unknown = tr("не определено", "unknown")
            def gib(value: float | None) -> str:
                return unknown if value is None else f"{value:.1f} GiB"
            self.hardware.setText(
                f"CPU: {getattr(hw, 'cpu_label', None) or unknown} · " +
                tr("ядер: {0}, логических потоков: {1}", "cores: {0}, logical threads: {1}").format(hw.physical or unknown, hw.logical) +
                f"\nRAM: {gib(hw.ram_gib)}\nGPU: {hw.gpu_label or unknown} · VRAM: {gib(hw.vram_gib)}")
            adapters = tuple(getattr(hw, "display_adapters", ()) or ())
            driver = getattr(hw, "driver_version", None)
            if adapters:
                self.hardware.setText(self.hardware.text() + "\n" + tr("Видеоадаптеры Windows: ", "Windows display adapters: ") + ", ".join(adapters))
            if driver:
                self.hardware.setText(self.hardware.text() + "\n" + tr("Драйвер NVIDIA: ", "NVIDIA driver: ") + str(driver))
        self._engine_changed()

    def _engine_changed(self, *_: object) -> None:
        engine = self.engine.currentData()
        external = engine in ("edge", "rvc")
        with QSignalBlocker(self.mode), QSignalBlocker(self.threads):
            self.mode.clear()
            if external:
                self.mode.addItem(tr("Облако Microsoft", "Microsoft cloud") if engine == "edge" else tr("Внешний сервер", "External server"), engine)
                self.threads.setValue(0)
            else:
                pref = performance.get_preference(engine)
                saved_mode, threads = self._drafts.get(engine, (pref.mode, pref.threads))
                choices = (("auto", tr("Автоматически", "Automatic")), ("cpu", "CPU"), ("cuda", "CUDA"), ("directml", "DirectML"))
                for key, name in choices:
                    enabled = self._available(engine, key)
                    text = name if enabled else name + tr(" · недоступно", " · unavailable")
                    self.mode.addItem(text, key)
                    item = self.mode.model().item(self.mode.count() - 1)
                    if item is not None:
                        item.setEnabled(enabled)
                index = self.mode.findData(saved_mode)
                self.mode.setCurrentIndex(index)
                self.threads.setValue(threads)
        self.threads.setSpecialValueText(tr("Не применяется", "Not applicable") if external else tr("Автоматически", "Automatic"))
        self.mode.setEnabled(not external)
        self._update()

    def _available(self, engine: str, mode: str) -> bool:
        if mode in ("auto", "cpu"):
            return True
        available = self._devices if engine in _ONNX else self._silero.get(engine, ("cpu",))
        return mode in performance.modes_for(engine) and mode in available

    def _edited(self, *_: object) -> None:
        engine = self.engine.currentData()
        if engine not in ("edge", "rvc"):
            self._drafts[engine] = self.mode.currentData(), self.threads.value()
        self._update()

    def _update(self) -> None:
        engine, mode = self.engine.currentData(), self.mode.currentData()
        external = engine in ("edge", "rvc")
        is_silero = engine in ("silero", "silero_cis")
        installing = self._install_event is not None
        self.accelerator_install.setVisible(is_silero and not installing)
        self.accelerator_cancel.setVisible(installing)
        self.accelerator_install.setText(tr("Установить CUDA для {0}…", "Install CUDA for {0}…").format(self.engine.currentText()))
        target = sys.platform == "win32" and platform.machine().lower() in ("amd64", "x86_64")
        self.accelerator_install.setEnabled(is_silero and target and self._complete and not self._busy and
                                           "cuda" not in self._silero.get(engine, ()))
        self.accelerator_install.setToolTip(tr("Необязательная среда NVIDIA для Windows x64, отдельная от комплектного CPU.", "Optional NVIDIA runtime for Windows x64; separate from the bundled CPU runtime."))
        self.mode.setEnabled(not installing and not external)
        self.threads.setEnabled(not installing and not external and mode in ("auto", "cpu"))
        self.threads_row.sync()  # Per-engine values may be restored with QSignalBlocker.
        self.save.setEnabled(not installing and not external and self._available(engine, mode))
        if external:
            self.runtime.setText(tr("Edge синтезирует речь в облаке Microsoft; локальный GPU и потоки CPU не выбираются.",
                                    "Edge synthesizes speech in the Microsoft cloud; it has no local GPU or CPU thread setting.")
                                 if engine == "edge" else tr("Устройство RVC выбирается на внешнем сервере, не в Lindoma.",
                                                             "Configure the RVC device on the external server, not in Lindoma."))
            self.recommendation.clear()
            return
        allowed = self._devices if engine in _ONNX else self._silero.get(engine, ("cpu",))
        if engine in _ONNX:
            runtime = (" / ".join({"cpu":"CPU", "cuda":"CUDA", "directml":"DirectML"}[v] for v in allowed)
                       or tr("не подтверждено", "not verified"))
            self.runtime.setText(tr("ONNX Runtime: локальная проба — {0}. Конкретная модель может не поддерживать выбранное устройство.",
                                    "ONNX Runtime local probe: {0}. A particular model may still not support that device.").format(runtime))
        else:
            self.runtime.setText(tr("Комплектная среда: CPU. Отдельная среда CUDA для этого пакета прошла локальную проверку.",
                                    "Bundled runtime: CPU. The separate CUDA runtime passed the local check for this pack.") if "cuda" in allowed else
                                 tr("Комплектная среда: CPU. CUDA для этого пакета не подтверждена. Нужна отдельная установка на совместимой Windows x64.",
                                    "Bundled runtime: CPU. CUDA is not verified for this pack. A separate install on compatible Windows x64 is required."))
        if mode not in ("auto", "cpu") and not self._available(engine, mode):
            self.runtime.setText(self.runtime.text() + tr(" Сохранённое устройство не подтверждено и не заменено автоматически. Выберите CPU или «Автоматически», если хотите изменить настройку.",
                                                         " The saved device is unverified and has not been silently replaced. Choose CPU or Automatic to change it."))
        if self._hardware is None:
            self.recommendation.setText(tr("Рекомендация появится после проверки оборудования.", "Check hardware to see the recommendation."))
        else:
            try:
                # A blank settings snapshot asks for the automatic policy, not the saved manual preference.
                plan = performance.resolve(engine, available=allowed, hardware=self._hardware, settings={})
                text = tr("Рекомендация в режиме «Авто»: {0}", "Automatic recommendation: {0}").format(plan.device.upper())
                if plan.device == "cpu":
                    text += tr(", потоков: {0}", ", threads: {0}").format(plan.threads)
                self.recommendation.setText(text)
            except (ValueError, RuntimeError):
                self.recommendation.setText(tr("Рекомендация недоступна.", "Recommendation unavailable."))

    def _install_cuda(self) -> None:
        engine = self.engine.currentData()
        if self._cuda_confirmation is not None:
            self._cuda_confirmation.raise_()
            self._cuda_confirmation.activateWindow()
            return
        if self._install_event is not None or not self.accelerator_install.isEnabled() or engine not in ("silero", "silero_cis"):
            return
        from lindoma.core.privacy import offline_enabled
        if offline_enabled():
            self.status.setText(tr("Автономный режим: загрузка CUDA отключена.", "Offline mode: CUDA downloads are disabled."))
            return
        terms = "CC BY-NC-SA 4.0" if engine == "silero" else "MIT"
        consent = tr("Для {0} будет установлена отдельная CUDA-среда. Один файл PyTorch занимает 2,11 ГБ; если CPU-среда или модель отсутствует, потребуются дополнительные загрузки. Оставьте минимум 10 ГиБ свободного места. Нужны Windows x64, совместимая NVIDIA и драйвер R580 или новее. Возможность выбора CUDA появится только после проверки файлов и пробного синтеза. Лицензия модели: {1}.",
                     "Install a separate CUDA runtime for {0}? The PyTorch file alone is 2.11 GB; missing CPU runtime or model files require additional downloads. Allow at least 10 GiB of free space. Requires Windows x64, a compatible NVIDIA GPU and R580 or newer driver. CUDA is selectable only after verification and a synthesis probe. Model license: {1}.").format(self.engine.currentText(), terms)
        if engine == "silero":
            consent += tr(" Только некоммерческое использование; монетизация может потребовать отдельного разрешения.", " Noncommercial use only; monetization may require separate permission.")
        consent += tr(" Принять условия и установить?", " Accept and install?")
        box = settings_confirmation(self, tr("Установка CUDA", "CUDA installation"), consent)
        self._cuda_confirmation = box
        box.finished.connect(lambda result: self._confirm_cuda(result, engine))
        box.show()

    def _confirm_cuda(self, result: int, engine: str) -> None:
        self._cuda_confirmation = None
        if (result != QMessageBox.StandardButton.Yes.value or self._install_event is not None
                or engine != self.engine.currentData() or not self.accelerator_install.isEnabled()
                or engine not in ("silero", "silero_cis")):
            return
        from lindoma.core.privacy import offline_enabled
        if offline_enabled():
            self.status.setText(tr("Автономный режим: загрузка CUDA отключена.", "Offline mode: CUDA downloads are disabled."))
            return
        stop = self._install_event = Event()
        self.destroyed.connect(lambda _, event=stop: event.set())
        self.engine.setEnabled(False)
        self.probe.setEnabled(False)
        self.accelerator_cancel.setEnabled(True)
        self.status.setText(tr("Подготовка CUDA…", "Preparing CUDA…"))
        self._update()

        def run() -> None:
            last = 0.0
            phase = ""
            def check_cancelled() -> None:
                if stop.is_set():
                    raise InterruptedError()
            def progress(percent: float, *_: object) -> None:
                nonlocal last
                check_cancelled()
                now = monotonic()
                if now - last >= .25:
                    self.install_progress.emit(max(0, min(100, int(percent))), phase)
                    last = now
            def stage(code: str, *_: object) -> None:
                nonlocal phase
                phase = code if code in ("verify", "model", "runtime", "unpack", "install", "wheel", "probe", "publish") else ""
            result = "error"
            try:
                from lindoma.tts.silero_engine import CIS_VOICE_IDS
                from lindoma.tts.silero_assets import install_cuda
                from lindoma.user_paths import silero_cache_for
                voice = CIS_VOICE_IDS[0] if engine == "silero_cis" else None
                install_cuda(silero_cache_for(voice), voice_id=voice, accept_license=True,
                             on_progress=progress, check_cancelled=check_cancelled, on_stage=stage)
                result = "ok"
            except InterruptedError:
                result = "cancelled"
            except Exception:
                result = "cancelled" if stop.is_set() else "error"
            try:
                self.install_done.emit(result)
            except RuntimeError:
                pass
        Thread(target=run, daemon=True).start()

    def _progress(self, percent: int, stage: str) -> None:
        if self._install_event is None or self._install_event.is_set():
            return
        stages = {"verify": ("проверка", "verifying"), "model": ("модель", "model"),
                  "runtime": ("среда", "runtime"), "unpack": ("распаковка", "unpacking"),
                  "wheel": ("зависимости", "dependencies"), "probe": ("пробный синтез", "synthesis probe"),
                  "publish": ("сохранение", "saving"), "install": ("установка", "installing")}
        self.status.setText(f"CUDA: {percent}%" + (" · " + tr(*stages[stage]) if stage in stages else ""))

    def _cancel_cuda(self) -> None:
        if self._install_event is not None:
            self._install_event.set()
            self.accelerator_cancel.setEnabled(False)
            self.status.setText(tr("Отменяем установку CUDA…", "Cancelling CUDA installation…"))

    def _finish_cuda(self, result: str) -> None:
        self._install_event = None
        self.engine.setEnabled(True)
        self.probe.setEnabled(True)
        self.status.setText(tr("Установка завершена; проверяем доступность CUDA.", "Installation finished; checking CUDA availability.") if result == "ok" else
                            tr("Установка CUDA отменена.", "CUDA installation cancelled.") if result == "cancelled" else
                            tr("CUDA не активирована. Проверьте драйвер, свободное место и доступ к сети. CPU остаётся доступен.", "CUDA not activated. Check the driver, free space and connectivity. CPU remains available."))
        self._update()
        self.check()

    def _save_stream(self) -> None:
        from lindoma.core.stream_buffer import StreamOptions
        from lindoma.ui.preview_controller import preview_controller
        edits = {"depth": self.depth.value(), "gap_ms": self.gap.value(), "size": self.queue_size.value(),
                 **{k: box.isChecked() for k, box in self.flags.items()}}
        try:
            if self._embedded:
                _save_stream_fields(edits)
                options = StreamOptions.load()
            else:
                options = StreamOptions(self.depth.value(), self.gap.value(),
                                        **{k: box.isChecked() for k, box in self.flags.items()},
                                        size=self.queue_size.value(), group_window_s=self.group_window.value())
                options.save()
        except (OSError, ValueError):
            self.stream_status.setText(tr("Не удалось сохранить настройки.", "Could not save settings."))
            return
        window = preview_controller().workspace()
        if window:
            window.controller.options = options
            window.controller._model_revision += 1
            invalidate = getattr(window.controller, "invalidate_chorus", None)
            if callable(invalidate):
                invalidate()
        self.stream_status.setText(tr("Настройки озвучки сохранены.", "Speech settings saved."))

    def _maintain(self, unload: bool) -> None:
        from lindoma.ui.preview_controller import preview_controller
        preview = preview_controller()
        window = preview.workspace()
        if not window:
            self.maintenance_status.setText(tr("Сначала откройте озвучку трансляции и выберите голос Silero.",
                                          "Open Live speech and select a Silero voice first."))
            return
        if preview.busy:
            self.maintenance_status.setText(tr("Дождитесь окончания предпрослушивания.", "Wait for preview to finish."))
            return
        c = window.controller
        voice = c._voice_id if c.running else window._selected_voice_id()
        accepted = c.warm_voice(voice, restart=not unload, unload=unload)
        self.maintenance_status.setText(tr("Команда принята. Подключение чата сохранится.", "Command accepted. Chat stays connected.")
            if accepted else tr("Выберите голос Silero и дождитесь окончания прогрева.", "Select Silero and wait for warm-up to finish."))

    def _save(self) -> None:
        engine, mode = self.engine.currentData(), self.mode.currentData()
        if self._install_event is not None or engine in ("edge", "rvc") or not self._available(engine, mode):
            return
        try:
            performance.save_preference(engine, mode, threads=self.threads.value())
        except (ValueError, OSError):
            self.status.setText(tr("Не удалось сохранить выбор.", "Could not save your selection."))
        else:
            self._drafts.pop(engine, None)
            self.status.setText(tr("Настройки сохранены для {0}.", "Settings saved for {0}.").format(self.engine.currentText()))


def _save_stream_fields(fields: dict[str, int | bool], path: Path | None=None) -> None:
    from lindoma.core.settings_store import SettingsData, update_settings
    from lindoma.user_paths import current
    def merge(data: SettingsData) -> None:
        previous = data.get("stream_audio")
        data["stream_audio"] = {**(cast(dict[str, object], previous) if isinstance(previous, dict) else {}), **fields}
    update_settings(path or current().settings_file, merge)


class ChorusSettingsPanel(QWidget):
    """Duplicate grouping owns only these two settings, independent of performance."""

    def __init__(self, parent: QWidget | None=None, *, settings_path: Path | None=None) -> None:
        super().__init__(parent)
        from lindoma.core.settings_store import read_settings
        from lindoma.user_paths import current
        self._settings_path = settings_path
        raw = read_settings(settings_path or current().settings_file).get("stream_audio")
        options = cast(dict[str, object], raw if isinstance(raw, dict) else {})
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.enabled = QCheckBox(tr("Объединять повторы", "Group duplicate messages"))
        self.enabled.setObjectName("chorus-enabled")
        self.enabled.setChecked(options.get("group_duplicates") is True)
        outer.addWidget(self.enabled)
        explanation = QLabel(tr(
            "Одинаковые сообщения разных зрителей объединяются в пределах окна. При включённой озвучке авторов настройка сохраняется, но не действует.",
            "Identical messages from different viewers are grouped within the window. With author announcements on, the preference is retained but inactive."))
        explanation.setWordWrap(True)
        outer.addWidget(explanation)
        self.group_window = QSpinBox()
        self.group_window.setRange(2, 5)
        self.group_window.setObjectName("chorus-window")
        duration = options.get("group_window_s")
        self.group_window.setValue(duration if type(duration) is int and 2 <= duration <= 5 else 3)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        add_number_row(form, tr("Окно, с", "Window, s"), self.group_window)
        outer.addLayout(form)
        self.group_window.setEnabled(self.enabled.isChecked())
        self.enabled.toggled.connect(self.group_window.setEnabled)
        self.save = QPushButton(tr("Сохранить объединение", "Save duplicate grouping"))
        self.save.clicked.connect(self._save)
        outer.addWidget(self.save)
        self.status = QLabel()
        self.status.setWordWrap(True)
        outer.addWidget(self.status)

    def _save(self) -> None:
        from lindoma.ui.preview_controller import preview_controller
        from lindoma.user_paths import current
        enabled = self.enabled.isChecked()
        seconds = self.group_window.value()
        try:
            _save_stream_fields({"group_duplicates": enabled, "group_window_s": seconds}, self._settings_path)
        except (OSError, ValueError):
            self.status.setText(tr("Не удалось сохранить настройки.", "Could not save settings."))
            return
        workspace = preview_controller().workspace()
        if workspace and (self._settings_path is None or self._settings_path == current().settings_file):
            controller = workspace.controller
            controller.options = replace(controller.options, group_duplicates=enabled, group_window_s=seconds)
            invalidate = getattr(controller, "invalidate_chorus", None)
            if callable(invalidate):
                invalidate()
        self.status.setText(tr("Настройки объединения сохранены.", "Duplicate grouping settings saved."))
