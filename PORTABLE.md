# Lindoma — Portable Distribution

Портативная версия Lindoma: работает из любой папки, **без pip install**,
**без скачивания моделей вручную**, **без записей в реестр**.

## 🚀 Честные требования к запуску

Portable-сборка **бандлит собственный интерпретатор** (официальный embeddable
Python 3.14 x64 в `python/`), поэтому **системный Python не нужен**. Чтобы
запустить:

- **Windows 10/11 x64.** Vendored-колёса в `vendor/site-packages/` — это сборки
  `cp314-win_amd64`, поэтому скомпилированные зависимости (PyQt6, onnxruntime,
  numpy, regex, rpds-py и др.) импортируются только на этом точном ABI —
  забандленный интерпретатор и есть именно этот ABI.
- **Без шага `pip install`.** Все зависимости уже vendored; `python314._pth`
  забандленного интерпретатора кладёт `src/` и `vendor/site-packages/` в
  `sys.path` и включает `site`.
- **Без OBS / Stream Deck** для базового приложения — это опциональные
  интеграции.

`lindoma.bat` предпочитает забандленный `python\python.exe`; на системный
`python` из `PATH` он падает только если бандла нет. Visual C++ runtime DLL,
которые нужны PyQt6 / onnxruntime / numpy, копируются в `python/`, поэтому
отдельная установка VC redist не требуется.

## 📦 Что реально собирает build

`python build_portable.py` создаёт `dist/Lindoma-Portable/`:

```
Lindoma-Portable/
├── lindoma.bat            # лаунчер (ставит PYTHONPATH, запускает python -m lindoma.cli)
├── python/                # забандленный embeddable Python 3.14 x64:
│                          #   python.exe, python314.zip (stdlib), python314._pth,
│                          #   C-extension .pyd файлы, VC runtime DLL
├── src/
│   └── lindoma/           # полный исходник приложения (копия пакета)
├── vendor/
│   └── site-packages/     # все pip-зависимости, установлены --no-deps --target
├── config/
│   └── settings.json      # портативные настройки (пути внутрь этой папки)
├── models/
│   └── manifest.json      # реестр моделей (голоса piper, kokoro)
├── bin/                   # пусто — см. «CLI-бинарники» ниже
├── cache/                 # сюда в рантайме падают скачанные модели/голоса
└── logs/
```

Сборка тянет **core**-набор зависимостей плюс **optional**-набор
(piper-tts, kokoro-onnx, twitchio, pytchat и их зависимости). Лишние
скачанные колёса вычищаются перед упаковкой в zip, поэтому `vendor/` несёт
только установленный `site-packages/`.

### CLI-бинарники

`build_portable.py` также пытается скачать отдельные CLI-бинарники `piper.exe`
и `kokoro.exe` в `bin/`. На текущий момент оба URL отдают **404**, поэтому
`bin/` остаётся пустым. Это не блокирует локальный TTS: **Python-пакеты**
`piper-tts` и `kokoro-onnx` vendored, и движки Piper / Kokoro работают через
них. Отдельные CLI-бинарники не нужны.

### PyInstaller exe

`build_portable.py` пишет PyInstaller-spec (`Lindoma.spec`), но никогда не
запускает сам PyInstaller, поэтому **`Lindoma.exe` не собирается**.
Поддерживаемый артефакт — это папка плюс `lindoma.bat`. Собрать exe можно
отдельно, прогнав PyInstaller по этому spec.

## 🎭 Модели (скачиваются по требованию)

Модели можно скачать из интерфейса при первом запуске:

1. Откройте настройки (⚙️)
2. Перейдите на вкладку «Локальные модели»
3. Нажмите «Скачать» рядом с нужным голосом

### Доступные модели
- **Piper: Irina** (20 MB) — русский female
- **Piper: Lessac** (28 MB) — английский male
- И другие — полный список в `models/manifest.json`

Kokoro-82M помечен как **экспериментальный** движок (нет in-process инференса,
делегирование внешнему `kokoro` CLI) и в каталог голосов не входит.

## 🔧 Команды

```bash
# Проверить зависимости
python -m lindoma.cli --check-deps

# Запустить в портативном режиме
python -m lindoma.cli --portable

# Запустить GUI
python -m lindoma.cli --portable --gui

# Запустить только сервер
python -m lindoma.cli --portable --host 0.0.0.0 --port 9000

# Версия
python -m lindoma.cli --version
```

## 🛠 Сборка портативной версии

```bash
# Полная сборка (core + optional пакеты)
python build_portable.py

# Только папка (не писать PyInstaller spec)
python build_portable.py --no-exe

# Core + скачивание моделей
python build_portable.py --with-models

# Только core, без optional-пакетов
python build_portable.py --core-only

# Пропустить скачивание piper/kokoro CLI
python build_portable.py --no-binaries

# Пересборка с нуля
python build_portable.py --clean
```

Сборка также вычищает `__pycache__`, `*.pyc`, `tests/` и лишние `vendor/*.whl`,
затем сама пишет `dist/Lindoma-Portable-v<version>.zip` — это и есть релизный
артефакт.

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

**Twitch**: основной способ настройки — кнопка «Настроить Twitch» в Simple
Mode: она запускает `scripts/setup_twitch.py --gui` в фоне, показывает
device-code и URL в диалоге и после авторизации сама перечитывает токен из
`.env`. CLI-скрипт (`scripts/setup_twitch.py`) остаётся для продвинутых
пользователей и CI.

## 📌 Особенности портативной версии

- **Никаких записей в реестр**
- **Никаких файлов в AppData/roaming** (если не включено в настройках)
- **Работает с флешки** — просто скопируйте папку
- **Настройки в config/settings.json** — легко бэкапить
- **Модели в models/** — легко переносить между установками
- **Совместима с Windows 10/11** (x64); несёт собственный Python 3.14, системный
  Python не нужен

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