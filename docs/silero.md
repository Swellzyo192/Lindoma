# Silero v5.6 RU — дополнительный локальный движок

Новая интеграция не заменяет Piper, Kokoro или Edge и не меняет голос по
умолчанию. PyTorch не входит в базовые зависимости Lindoma. Модель и
исполнитель CPU устанавливаются отдельно один раз для текущего пользователя;
при последующих обновлениях в другую папку Portable пакет v5.6 RU
переиспользуется. Модель в общем `~/.cache/lindoma/silero` (включая Windows),
частная среда в AppData/Local/Lindoma-Silero на Windows, а не в ZIP;
CIS сохраняет отдельный путь профиля. Установка в первый раз или при
изменении/повреждении среды всё ещё может потребовать сети.
Синтез после установки локальный.

## Установка

В каталоге голосов выберите Silero и нажмите «Установить Silero RU», затем подтвердите
условия лицензии. Установка общего пакета открывает все пять голосов;
загружать модель пять раз не требуется. Из предыдущей распакованной версии
можно выбрать официальный файл `cache/silero/v5_6_ru.pt` в карточке пакета;
новая версия перепроверяет SHA-256, а старую частную CPU-среду не переносит
без новой установки. Не сканируются чужие каталоги.

Из исходников или установленного wheel (после базовой установки Lindoma):

```powershell
python -m lindoma.tts.silero_assets --accept-license
```

Из каталога Windows Portable при закрытом приложении:

```powershell
.\python\python.exe -X utf8 -m lindoma.tts.silero_assets --accept-license --portable .
```

В Windows используется отдельно установленный в кеш изолированный
интерпретатор CPython 3.12.16 x64 из проверяемого по SHA-256 релиза
Astral python-build-standalone для Silero; основной CPython 3.14 и его
зависимости не меняются. Нужна сеть для первой установки и свободное место
для отдельного CPU-исполнителя, модели и временных файлов установки.
Системный Python не требуется для базового запуска Portable.

## Голоса и параметры

| ID | Голос |
|---|---|
| `silero_ru_aidar` | Айдар |
| `silero_ru_baya` | Байя |
| `silero_ru_kseniya` | Ксения |
| `silero_ru_xenia` | Xenia |
| `silero_ru_eugene` | Евгений |

24 кГц, моно, PCM16 WAV. Скорость 0.5–2.0 отображается на пять именованных
режимов Silero SSML (x-slow, slow, medium, fast, x-fast); это не точная
линейная шкала. Текст сообщений экранируется, произвольная разметка чата не
передается исполнителю. Громкость регулируется общим микшером Lindoma.

Пакет Silero должен быть доступен до запуска синтеза; в API запрос явного
голоса Silero при отсутствии пакета возвращает ошибку, а не переключается
на Edge/Piper. Базовый API остается экспериментальным и только loopback.
HTTP-бюджет 15 секунд сохраняется; рабочая задача удерживает слот до
фактического завершения и освобождает процесс после запроса. Поэтому на
машинах, где холодная загрузка Silero занимает более 15 секунд, API может
вернуть 504 на каждой попытке. Это ограничение экспериментального API;
настольный режим повторно использует прогретый процесс.

## Лицензия

Модель: [Silero Team, v5.6 RU](https://github.com/snakers4/silero-models),
[условия лицензии](https://github.com/snakers4/silero-models/blob/master/LICENSE):
CC BY-NC-SA 4.0. Это отдельная лицензия от MIT исходного кода Lindoma.
Некоммерческий характер самого проекта не делает автоматически разрешённым
применение модели для монетизированной трансляции или другой коммерческой
деятельности. При таком применении отдельно проверьте наличие прав.
Не путать с другой линейкой Silero CIS Base (MIT). Уведомления и атрибуцию
Silero Team сохранять.

Точные источники, lock и очистка старых поколений среды описаны в
[отдельном документе](silero-supply.md).

## Архитектура и ограничения

- Изолированный CPU-процесс с ограниченным обменом через собственные stdin/stdout;
  без нового сетевого сервиса. В основном GUI нет импорта Torch.
- Модель `.pt` содержит исполняемую логику. Проверяем размер и SHA-256 доверенной
  версии перед загрузкой; неизвестные модели не подгружаются. Это не
  песочница уровня ОС и не защита от другого процесса того же пользователя.
  Публичный код [Agent Voice](https://github.com/EgorKorotaev/agent-voice/blob/main/src/agent_voice/install.py)
  содержит закреплённый SHA-256 модели
  `04cc9b1d08ce38bcaa9d02c488d80d3e6806d17f7eaa7c95982f36a3cbf50b2e`.
  Это независимый потребитель модели, не опубликованный Silero официальный
  хеш. Lindoma получает сам файл только у Silero Team, и отклоняет несовпадение;
  соответствие официального файла этому хешу ещё нужно подтвердить реальной
  загрузкой (на облачном стенде она не удалась).
- В штатном потоке очередь и воспроизведение остаются прежними. Stop завершает
  принадлежащий приложению процесс Silero, последующий запрос запускает новый.
- Синтез ограничен длиной входа, размером WAV и сроком ожидания.
- Удаление кеша отдельного движка не должно удалять другие модели.

## Приёмка на Windows

1. Установить опциональный пакет в том же профиле, из которого запускается
   Lindoma. Проверить все пять голосов: установка, предпрослушивание, выбор,
   перезапуск, офлайн-синтез.
2. Выполнить `python scripts/benchmark_silero.py --portable . --out silero-benchmark --piper`
   (из Portable вместо `python` использовать `.\python\python.exe`;
   без `--piper`, если Irina не установлена) на целевом компьютере: синтез в WAV
   без воспроизведения, скорость после прогрева и RTF. Цели: p95 коротких
   фраз ≤1 с, RTF ≤0.5, не заявлять их до фактического измерения.
3. Сравнить русскую дикцию с Piper на одинаковых фразах: омографы, числа,
   ники, смешанный русский/английский текст, пунктуация и ударения.
4. На используемом Windows-хосте проверить Pause/Clear, 10 остановок ≤1 с,
   30 минут очереди, повторный запуск с тёплым кешем. Аппаратную громкость
   поставить 0,01% на время теста; цифровой mute 0% отдельно измерять по PCM.
5. Пересобрать базовый Portable и повторить штатный гейт C именно для нового
   ZIP. Чистый образ Windows не обязателен по решению владельца проекта.

Не считать mock-синтез или тесты Linux доказательством звучания на реальном
устройстве или работы нативной Windows-сборки.

### Transfer a verified CPU package to an offline computer

With Lindoma's Python on an online computer, choose a **new** folder under
an existing directory. This prepares data for the destination platform; it does
not install or run the model. Use the same Lindoma version on both machines.

```sh
python -m lindoma.tts.silero_assets --package ru --system windows --save-to ./silero-ru-windows --accept-license
```

Use `--package cis` for the CIS Base package or `--system linux` for Linux
x86_64. Linux activation requires CPython 3.12 with venv/ensurepip on the
destination. Windows x64 uses the pinned private Python in the package.
The v5.6 RU **model weights** use CC BY-NC-SA 4.0; CIS Base uses MIT.
Keep the included notices with the files.

Copy the whole folder. In **Voice catalog → Silero v5.6 RU** (or **Silero CIS
Base · RU**) select **Install offline from folder…**, accept that package's
licence, and select the directory containing the model. CLI equivalent:

```sh
python -m lindoma.tts.silero_assets --package ru --from-folder ./silero-ru-windows --accept-license
```

Choose the kit directory itself, not a ZIP or its parent. The installer
checks the model and every target-platform runtime file against Lindoma's own
pins before starting a runtime. Missing, incorrect or linked files stop
installation without fetching replacements. Only required files are read.
Previously prepared flat folders work when their component pins match;
there is no mixing of layouts. The full Windows v5.6 Portable still detects
its bundled kit automatically. This procedure neither installs CUDA nor
changes device preferences.
