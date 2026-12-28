# Откуда берётся дополнительный пакет Silero

Lindoma не содержит веса модели или PyTorch. Установка выполняется только по явной
команде после согласия с лицензией и пишет только в выделенный каталог Silero.
Существующие Piper/Kokoro/Edge не используют этот Python или его зависимости.

**Модель.** [Каталог авторов](https://github.com/snakers4/silero-models/blob/master/models.yml)
указывает [v5_6_ru.pt](https://models.silero.ai/models/tts/ru/v5_6_ru.pt).
Код разрешает только HTTPS на models.silero.ai (включая перенаправления).
SHA-256: `04cc9b1d08ce38bcaa9d02c488d80d3e6806d17f7eaa7c95982f36a3cbf50b2e`.
Это независимо опубликованный отпечаток [Agent Voice](https://github.com/EgorKorotaev/agent-voice/blob/main/src/agent_voice/install.py),
а не опубликованная Silero подпись; официальный файл ему соответствует. При установке
проверяются точный размер (147 664 410 байт) и отпечаток; при несовпадении обновление
останавливается.
`.pt` содержит исполняемую логику. Установка произвольных файлов и загрузка
кода через torch.hub не поддерживаются. Изоляция процесса не является песочницей.

**Пакет языков СНГ.** Модель
[v5_cis_base_nostress.pt](https://models.silero.ai/models/tts/ru/v5_cis_base_nostress.pt)
(91 685 438 байт) и wheel [silero-stress 1.5](https://pypi.org/project/silero-stress/1.5/)
(38 701 152 байта), оба MIT. Размеры и SHA-256 закреплены в `src/lindoma/core/voice_pins.py`.
Wheel не устанавливается через pip: он лежит рядом с моделью, изолированный процесс сверяет
его отпечаток и читает из него только модели ударений.

**Среда.** Windows x64 не требует системного Python, pip, прав администратора или
изменения PATH. Загружается отдельный CPython 3.12.16 из релиза
[Astral python-build-standalone 20261211](https://github.com/astral-sh/python-build-standalone/releases/tag/20261211).
Хеш Windows install-only stripped tar.gz: `7e10570ab4d0c7b21560f86ddf8b2214f4192a9ec4428c57b8250adab68755cd`.
На Linux x86_64 требуется стандартный CPython 3.12 с venv/ensurepip и glibc,
совместимой с manylinux_2_28. Основной Python Windows Portable не заменяется.

Файл `src/lindoma/tts/assets/silero-runtime.json` фиксирует имена, URL и хеши
всех CPU-wheel (PyTorch 2.15.0+cpu, NumPy и транзитивные зависимости).
Исходные метаданные: [индекс PyTorch CPU](https://download.pytorch.org/whl/cpu/torch/),
[PyPI](https://pypi.org/), зафиксированная версия набора из
[uv.lock Agent Voice](https://github.com/EgorKorotaev/agent-voice/blob/main/uv.lock).
При установке загружаются только конкретные колёса для нужной платформы,
каждое проверяется дважды (ограниченная загрузка и офлайн pip --require-hashes).
Разрешения на установку из исходников, онлайн-разрешение зависимостей и GPU-wheel
не используются. Пакеты несут собственные лицензии в dist-info.

**Папка без сети.** `--save-to` скачивает те же файлы с тех же адресов, `--from-folder` и
кнопка «Из папки…» берут их оттуда вместо сети. Хеши берутся из приложения, а не из папки.

**Публикация.** Новая среда сначала произносит пробную фразу, и только потом её имя атомарно
записывается в `active.txt`. При ошибке, отмене или неверном хеше остаётся прежняя.
