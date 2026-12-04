# VoxForge — Portable Distribution

Портативная версия VoxForge: работает из любой папки, **без установки Python**, **без pip install**, **без скачивания моделей вручную**.

## 📦 Структура

```
VoxForge-Portable/
├── VoxForge.exe          ← PyInstaller exe (если собран)
├── voxforge.bat          ← Лаунчер (работает без PyInstaller)
├── vendor/               ← Все pip-пакеты (wheels)
├── bin/                  ← piper.exe, kokoro.exe (CLI бинарники)
├── models/               ← TTS модели (kokoro-v1.0.onnx, voices-v1.0.bin)
├── config/
│   └── settings.json     ← Настройки приложения
├── cache/                ← Runtime: очередь, временные аудиофайлы
├── logs/                 ← Логи
└── README.md
```

## 🚀 Быстрый старт

### Вариант 1: voxforge.bat (без PyInstaller)
1. Распакуйте `VoxForge-Portable/` в любую папку
2. Запустите `voxforge.bat`
3. Приложение запустится на `http://127.0.0.1:8080`

### Вариант 2: VoxForge.exe (PyInstaller)
1. Распакуйте `VoxForge-Portable/` в любую папку
2. Запустите `VoxForge.exe`
3. Откроется GUI или сервер (в зависимости от настроек)

## 📋 Что включено

### Core (всегда):
| Компонент | Размер | Описание |
|-----------|--------|----------|
| Python 3.14 | ~20 MB | Embedded Python |
| edge-tts | ~5 MB | Облачный TTS (нужен интернет) |
| PyQt6 | ~80 MB | GUI фреймворк |
| fastapi + uvicorn | ~5 MB | HTTP сервер |
| sounddevice + soundfile | ~3 MB | Аудио playback |
| остальные пакеты | ~10 MB | pydantic, httpx, psutil... |
| **Итого core** | **~123 MB** | Работает с edge-tts сразу |

### Local TTS (дополнительно):
| Компонент | Размер | Описание |
|-----------|--------|----------|
| piper-tts | ~5 MB | CLI + runtime |
| piper voices | 15-45 MB | Каждый голос отдельно |
| kokoro-onnx | ~380 MB | Основная модель |
| voices-v1.0.bin | ~15 MB | Голоса Kokoro |
| **Итого local** | **~425 MB** | + core = ~548 MB |

## 🎭 Модали (скачиваются по требованию)

Модели можно скачать из интерфейса при первом запуске:

1. Откройте настройки (⚙️)
2. Перейдите на вкладку "Локальные модели"
3. Нажмите "Скачать" рядом с нужным голосом

### Доступные модели:
- **Kokoro-82M** (380 MB) — 54 голоса, нейросетевой
- **Piper: Irina** (20 MB) — русский female
- **Piper: Lessac** (28 MB) — английский male
- И другие — полный список в `models/manifest.json`

## 🔧 Команды

```bash
# Проверить зависимости
python -m voxforge.cli --check-deps

# Запустить в портативном режиме
python -m voxforge.cli --portable

# Запустить GUI
python -m voxforge.cli --portable --gui

# Запустить только сервер
python -m voxforge.cli --portable --host 0.0.0.0 --port 9000

# Версия
python -m voxforge.cli --version
```

## 🛠 Сборка портативной версии

```bash
# Полная сборка (с PyInstaller)
python build_portable.py

# Только папка (без PyInstaller, ~150MB)
python build_portable.py --no-exe

# Core + Kokoro модели (~550MB)
python build_portable.py --with-models

# Только core, без моделей
python build_portable.py --core-only

# Пересборка
python build_portable.py --clean
```

## 📝 Настройки

`config/settings.json` — редактируйте вручную или через GUI:

```json
{
  "edge_tts_enabled": true,
  "piper_enabled": true,
  "kokoro_enabled": true,
  "obs_enabled": false,
  "obs_host": "127.0.0.1",
  "obs_port": 4455,
  "max_queue_size": 50,
  "auto_play": true,
  "default_speed": 1.0
}
```

## 📌 Особенности портативной версии

- **Никаких записей в реестр**
- **Никаких файлов в AppData/ roaming** (если не включено в настройках)
- **Работает с флешки** — просто скопируйте папку
- **Настройки в config/settings.json** — легко бэкапить
- **Модели в models/** — легко переносить между установками
- **Совместима с Windows 10/11** (x64)

## 🔗 Связь с OBS

OBS Browser Source URL:
```
http://127.0.0.1:8080/obs/status
```

или при кастомном порте:
```
http://127.0.0.1:9000/obs/status
```

## 📄 Лицензия

См. `LICENSE` в корне проекта.

Каждый пакет имеет свою лицензию:
- edge-tts: MIT
- PyQt6: GPL v3
- Kokoro: Apache 2.0
- Piper: Mozilla Public License 2.0
