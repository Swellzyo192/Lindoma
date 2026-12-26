# Приоритет локальной озвучки Lindoma

Направление проекта: Silero — основной качественный русский TTS, Kokoro
и Kokoro-RU — второй качественный локальный вариант, Piper — локальный
резерв, Edge — облачный резерв, только по явно выбранному пользователем
голосу и при разрешённой сети. Нельзя автоматически отправлять чат в Edge
при отказе локального движка.

## Что уже доступно

[Silero v5.6 RU](https://github.com/snakers4/silero-models#v5):
aidar, baya, kseniya, xenia, eugene. Автоматические ударения, омографы,
интонация вопросов и восклицаний, 8/24/48 кГц. В Lindoma используется только
закреплённая SHA-256 официальная модель. Код и веса имеют разные условия:
для этих весов действует [CC BY-NC-SA 4.0](https://github.com/snakers4/silero-models/blob/master/LICENSE);
не полагаться на факт что проект некоммерческий при оценке конкретного использования.

## Расширение до 29 русскоязычных идентификаторов

[Silero V5 CIS Base](https://github.com/snakers4/silero-models#v5-cis-base-models),
официальные `v5_cis_base` и `v5_cis_base_nostress` —
[MIT](https://github.com/snakers4/silero-models/blob/master/LICENSE_CIS).
Для русского в обоих вариантах требуется внешняя расстановка ударений:
основную v5.6 RU для произвольных сообщений чата они не заменяют.

Список 29 ID наблюдается в двух производных продуктах:
[каталог NVDA](https://nvda-addons.ru/page.php?id=SileroTTS_model_v5_cis_base)
и [AIPark](https://huggingface.co/aiparkmsg/silero-tts-v5_cis-base).
Это список доступности в этих пакетах, не проверенный через desktop-модель
Lindoma; точный список нужно проверить на конкретной закреплённой версии.
Примеры ID: ru_aigul, ru_alexandr, ru_dmitriy, ru_ekaterina, ru_igor,
ru_oksana, ru_zara, ru_zinaida. Другие языки и идентификаторы перечислены
в первоисточнике.

AIPark использует отдельные mobile TorchScript Lite/ExecuTorch части,
а NVDA — дополнение для своего драйвера. Не импортировать эти архивы как
обычную локальную модель. Telegram-бот Silero и его новости
(https://t.me/silero_news) не являются открытым каталогом файлов весов.

## План безопасной поддержки CIS

1. Получить исходные веса из [официального списка URL](https://github.com/snakers4/silero-models/blob/master/models.yml),
   подтвердить происхождение, лицензию, размер, независимый SHA-256 и закрепить
   точный пакет. Не допускать сторонние исполняемые .pt даже временно.
2. Отдельная модель/worker-протокол с явным белым списком дикторов; не смешивать
   с v5.6, не изменять существующие ID и настройки.
3. Подготовка ударений без обращения в сеть из процесса озвучки, веса
   фонемайзера, если нужны, отдельно закрепить и скачивать только по явной
   команде. Никаких загружаемых Python-скриптов.
4. Проверить реальную модель на 30 коротких сообщениях чата, омографах,
   именах, цифрах, англицизмах, вопросах; измерить холодный/тёплый старт,
   RTF, RAM и отсутствие сетевой активности.
5. Публиковать только проверенные дикторы, модели скачивать по запросу;
   добавить образцы и маркировку лицензий. Не увеличивать базовый portable
   на все веса.

Обновление CIS-Accents: адаптер и опциональный pinned installer реализованы. Реальные веса CIS в текущем окружении не загружались и не выполнялись; список 29 проверяется на конкретной модели перед публикацией. См. [CIS-ACCENTS.md](CIS-ACCENTS.md).

**Рекомендуемый модуль ударений:** официальный [silero-stress](https://github.com/snakers4/silero-stress)
(MIT). Разработчик сообщает около 50 МБ, PyTorch и стандартную библиотеку,
обработку омографов и восстановление ё. Это сильный вариант для общего
локального русского frontend (CIS и, после адаптации фонемизации, Kokoro-RU).
Не использовать `torch.hub.load` с неприкреплённым удалённым репозиторием:
проверить wheel/веса, закрепить версии и отключить runtime-загрузки.

### Кандидаты хешей для будущей интеграции

| Артефакт | Размер, байт | SHA-256 |
| --- | ---: | --- |
| v5_cis_base.pt | 91680514 | ba41b18f6a707ad93605a162998865e7c087153d2e010a26dd02229dab0e672a |
| v5_cis_base_nostress.pt | 91685438 | 0405777e332906f0644e08a680f7cfdc2137ea864090079c1fdd30a43c1b8761 |
| silero-stress 1.5 wheel | см. PyPI | 408e333e67ebb407be656f32e8d5c46ad811c2598ebdbaed0e627ee980579e4a |

Два первых хеша сопоставлены с независимыми опубликованными pins:
[каталог silero-fastapi](https://raw.githubusercontent.com/lukaszliniewicz/silero-fastapi/main/src/silero_fastapi/catalog.py),
[bootstrap HAOS](https://raw.githubusercontent.com/ganiushin/parakeet-stt-silero-tts-addons-haos/main/wyoming_silero_tts/silero/scripts/bootstrap.py),
[HF LFS nostress](https://huggingface.co/adeshkin/silero-models-v5-cis-base-nostress/commit/5f1a14e56283816b18b77477fed9643884f29afb).
Проверить оригинальные файлы с models.silero.ai до установки; это не
официальная цифровая подпись. [Silero Stress 1.5](https://pypi.org/project/silero-stress/1.5/#files)
содержит вложенный `accentor.pt` и использует PackageImporter.load_pickle,
поэтому при внедрении допустим только проверенный официальный wheel в
изолированном Silero worker, не произвольный пользовательский .pt.
