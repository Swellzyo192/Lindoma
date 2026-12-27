"""Static bilingual search vocabulary for controls in the five Settings categories."""
from __future__ import annotations

from dataclasses import dataclass
import unicodedata


MAX_QUERY = 80


@dataclass(frozen=True)
class SearchEntry:
    key: str
    category: str
    card: str
    title_ru: str
    title_en: str
    path_ru: str
    path_en: str
    target: str
    terms: tuple[str, ...]


_CATEGORIES = {
    "general": ("Общие", "General"),
    "chat": ("Чат", "Chat"),
    "voice": ("Голос и звук", "Voice and sound"),
    "performance": ("Производительность", "Performance"),
    "diagnostics": ("Диагностика", "Diagnostics"),
}
_CARDS = {
    "appearance": ("Оформление", "Appearance"),
    "privacy": ("Сеть и приватность", "Network and privacy"),
    "connections": ("Подключения", "Connections"),
    "filters": ("Ограничения", "Limits"),
    "words": ("Слова и ссылки", "Words and links"),
    "chorus": ("Повторы и фокус", "Repeated messages and focus"),
    "focus": ("Обращения ко мне", "Messages addressed to me"),
    "pronunciation": ("Ударения и словарь", "Stress and dictionary"),
    "mixed": ("Английские слова", "English words"),
    "mentions": ("Обращения и автор", "Mentions and author"),
    "authors": ("Автор сообщений", "Message author"),
    "audio": ("Вывод звука", "Audio output"),
    "effects": ("Голосовые эффекты", "Voice effects"),
    "compute": ("Вычисления", "Compute"),
    "queue": ("Очередь и задержка", "Queue and latency"),
    "silero": ("Управление Silero", "Silero management"),
    "limits-link": ("Возраст сообщений и пауза", "Message age and cooldown"),
    "checks": ("Проверки", "Checks"),
    "report": ("Отчёт", "Report"),
    "about": ("О сборке", "About build"),
}


def _entry(key: str, category: str, card: str, ru: str, en: str, target: str,
           *terms: str) -> SearchEntry:
    path_ru, path_en = (f"{category_title} › {card_title}" for category_title, card_title in
                       zip(_CATEGORIES[category], _CARDS[card], strict=True))
    return SearchEntry(key, category, card, ru, en, path_ru, path_en, target, terms)


# A plain target is an existing Qt objectName. Targets beginning with @ are
# explicit semantic IDs resolved by AppearanceDialog, never executable paths.
ENTRIES = (
    _entry("theme", "general", "appearance", "Тема", "Theme", "appearance-mode",
           "тёмная темная светлая ночная дневная оформление", "dark light appearance"),
    _entry("accent", "general", "appearance", "Цвет акцента", "Accent color", "appearance-accent",
           "палитра цвет мятный лазурный фиолетовый янтарный розовый", "colour palette mint azure violet amber rose"),
    _entry("language", "general", "appearance", "Язык интерфейса", "Interface language", "interface-language",
           "русский английский язык система локализация", "Russian English system locale"),
    _entry("reset-theme", "general", "appearance", "Сбросить тему и цвет", "Reset theme and color", "@reset",
           "сброс оформления стандартная палитра", "reset appearance default palette"),
    _entry("offline", "general", "privacy", "Автономный режим", "Offline mode", "offline",
           "без интернета сеть приватность офлайн ограничение соединений", "network privacy local no internet"),
    _entry("edge-refresh", "general", "privacy", "Обновлять каталог Edge", "Refresh Edge catalog", "refresh_edge_on_start",
           "голоса Microsoft загрузка при запуске список голосов", "online voices startup refresh"),
    _entry("twitch-login", "chat", "connections", "Войти через Twitch", "Sign in with Twitch", "configure_twitch",
           "авторизация вход аккаунт браузер OAuth сменить аккаунт", "login authentication browser switch account"),
    _entry("twitch-device", "chat", "connections", "Войти по коду Twitch", "Sign in with Twitch code", "twitch_device_login",
           "код устройства резервный способ авторизации", "device code authentication"),
    _entry("twitch-verify", "chat", "connections", "Проверить вход Twitch", "Verify Twitch sign-in", "twitch_verify",
           "аккаунт статус подключение проверка токена", "check account connection status"),
    _entry("twitch-logout", "chat", "connections", "Выйти из Twitch", "Sign out of Twitch", "twitch_forget",
           "забыть аккаунт удалить вход отключить профиль", "logout forget remove saved sign in"),
    _entry("twitch-client", "chat", "connections", "Свой Client ID Twitch", "Custom Twitch Client ID", "twitch_custom_client_id",
           "дополнительно идентификатор приложения авторизация", "advanced public client OAuth"),
    _entry("youtube-setup", "chat", "connections", "Настроить YouTube", "Set up YouTube", "manage-youtube",
           "подключить чат ютуб трансляция канал ссылка видео ID", "connect live chat channel stream video URL"),
    _entry("live-length", "chat", "filters", "Лимит символов трансляции", "Live chat character limit", "streamTextLimit",
           "длина сообщения ограничение текста размер символы эфир обрезка", "stream speech message length maximum truncation"),
    _entry("test-length", "chat", "filters", "Лимит символов тестового чата", "Test chat character limit", "testTextLimit",
           "длина сообщения ограничение текста размер символы тест", "test chat message length maximum truncation"),
    _entry("cooldown", "chat", "filters", "Пауза на зрителя", "Per-viewer cooldown", "filterCooldown",
           "задержка пользователя антиспам время между сообщениями интервал", "rate limit spam viewer delay interval"),
    _entry("age", "chat", "filters", "Возраст сообщения", "Message age limit", "filterMaxAge",
           "устаревшие сообщения время жизни очередь задержка срок годности TTL", "expiry stale message timeout queue age"),
    _entry("links", "chat", "words", "Ссылки и email", "Links and email", "filterLinks",
           "адрес электронной почты емейл почта URL ссылки заменить пропустить", "mail address web URL redact skip replace"),
    _entry("swears", "chat", "words", "Действие при запрещённых словах", "Action on blocked words", "filterSwears",
           "мат фильтр модерация пропуск замена запрещенные слова цензура", "profanity moderation banned word skip replace"),
    _entry("replacement", "chat", "words", "Фраза вместо совпадения", "Replacement phrase", "filterSwearReplacement",
           "замена мата запрещенное слово сигнал своя фраза", "custom phrase profanity censored word alert"),
    _entry("personal-words", "chat", "words", "Личный список слов", "Personal word list", "filterWords",
           "запрещенные запрещённые слова собственный словарь черный список", "custom banned words blacklist block list"),
    _entry("disguised", "chat", "words", "Замаскированные слова", "Match disguised words", "filterDisguisedWords",
           "обход фильтра маскировка похожие буквы латиница кириллица", "confusables homoglyph obfuscation filter evasion"),
    _entry("extended-disguise", "chat", "words", "Разделители, цифры и повтор букв", "Separators, digits and repeated letters", "filterExtendedDisguises",
           "обход фильтра замены букв пробелы точки повторение", "obfuscation leetspeak repeated letters punctuation"),
    _entry("whole-script", "chat", "words", "Другой алфавит целиком", "Entire word in the other script", "filterWholeScriptDisguises",
           "строгий фильтр латиница кириллица подмена букв", "strict cross script homoglyphs"),
    _entry("twitch-all", "chat", "words", "Наборы фильтров Twitch", "Twitch filter presets", "filterAll_twitch",
           "включить отключить все фильтры платформы модерация", "toggle all moderation presets"),
    _entry("youtube-all", "chat", "words", "Наборы фильтров YouTube", "YouTube filter presets", "filterAll_youtube",
           "включить отключить все фильтры платформы модерация", "toggle all moderation presets"),
    _entry("twitch-profanity", "chat", "words", "Мат Twitch", "Twitch profanity", "filterPreset_twitch_profanity",
           "мат русский английский запрещенные слова", "swear words RU EN moderation"),
    _entry("youtube-profanity", "chat", "words", "Мат YouTube", "YouTube profanity", "filterPreset_youtube_profanity",
           "мат русский английский запрещенные слова", "swear words RU EN moderation"),
    _entry("twitch-insults", "chat", "words", "Оскорбления Twitch", "Twitch abusive insults", "filterPreset_twitch_insults",
           "грубые слова оскорбления RU EN", "abusive speech moderation"),
    _entry("youtube-insults", "chat", "words", "Оскорбления YouTube", "YouTube abusive insults", "filterPreset_youtube_insults",
           "грубые слова оскорбления RU EN", "abusive speech moderation"),
    _entry("save-filters", "chat", "words", "Сохранить фильтры", "Save filters", "@filters.save",
           "применить ограничения лимиты слова ссылки", "apply moderation limits"),
    _entry("reload-filters", "chat", "words", "Перечитать фильтры", "Reload filters", "filterPolicyReload",
           "ошибка чтения восстановить настройки", "retry read policy invalid settings"),
    _entry("chorus", "chat", "chorus", "Объединять повторы", "Group duplicate messages", "chorus-enabled",
           "одинаковые сообщения повторения хор спам разные зрители", "chorus repeated identical chat group"),
    _entry("chorus-window", "chat", "chorus", "Окно объединения", "Duplicate grouping window", "chorus-window",
           "время интервал длительность повторов", "grouping seconds duplicate timing"),
    _entry("save-chorus", "chat", "chorus", "Сохранить объединение", "Save duplicate grouping", "@chorus.save",
           "применить повторы хор", "save chorus repeated messages"),
    _entry("focus", "chat", "focus", "Настроить фокус в трансляции", "Configure focus in Stream speech", "focus-settings-link",
           "обращения ко мне упоминания ник алиасы префиксы фильтр фокус режим", "mentions only streamer addresses aliases focus mode"),
    _entry("stress-engine", "voice", "pronunciation", "Движок ударений", "Stress engine", "@accents.profile",
           "Silero CIS Base Kokoro RU выбор профиля", "Russian stress profile"),
    _entry("stress-mode", "voice", "pronunciation", "Расстановка ударений", "Stress frontend", "@accents.mode",
           "ударение RUAccent омографы авто ручной", "pronunciation accents homographs manual automatic"),
    _entry("stress-check", "voice", "pronunciation", "Проверить RUAccent", "Check RUAccent", "@accents.check_component",
           "статус установки локальный компонент ударений", "check stress frontend readiness"),
    _entry("stress-install", "voice", "pronunciation", "Установить компонент ударений", "Install or repair stress component", "@accents.install",
           "RUAccent Silero CIS каталог восстановить скачать", "install stress frontend repair catalog"),
    _entry("stress-cancel", "voice", "pronunciation", "Отменить установку RUAccent", "Cancel RUAccent installation", "@accents.cancel_install",
           "отменить загрузку ударений", "stop stress download"),
    _entry("save-stress", "voice", "pronunciation", "Сохранить режим ударений", "Save stress mode", "@accents.apply",
           "сохранить режим применить ударения", "save mode apply stress"),
    _entry("dictionary", "voice", "pronunciation", "Словарь ударений", "Stress dictionary", "@accents.words",
           "произношение слова разметка собственный словарь", "custom word pronunciation lexicon"),
    _entry("save-dictionary", "voice", "pronunciation", "Сохранить словарь", "Save dictionary", "stress-dictionary-save",
           "применить произношение ударения", "apply pronunciation stress dictionary"),
    _entry("mixed", "voice", "mixed", "Открыть тестовый чат", "Open Test Chat", "mixed-test-chat-link",
           "английские слова английский русский смешанная речь RU EN транслитерация", "mixed language English words Silero phonetics"),
    _entry("mention-mode", "voice", "mentions", "Озвучка обращений", "Mention pronunciation", "mentionSpeechMode",
           "собака ник обращение к для имя упоминание @", "at mention name nickname address prefix"),
    _entry("mention-prefix", "voice", "mentions", "Своя фраза обращения", "Custom mention prefix", "mentionSpeechPrefix",
           "своя фраза для обращения префикс", "custom spoken address phrase"),
    _entry("save-mentions", "voice", "mentions", "Сохранить озвучку обращений", "Save mention pronunciation", "saveMentionSpeech",
           "сохранить обращения ник", "save mentions prefix"),
    _entry("author-mode", "voice", "authors", "Озвучивать имя автора", "Read the author's name", "@authors.mode",
           "автор сообщения зритель ник голос имя пользователя", "author announcement username viewer nickname"),
    _entry("save-author", "voice", "authors", "Сохранить озвучку авторов", "Save author announcements", "@authors.save",
           "сохранить имя автора применить", "save author name"),
    _entry("audio", "voice", "audio", "Настроить вывод звука", "Configure audio output", "configure-audio-output",
           "звук громкость динамики наушники устройство вывода воспроизведение", "sound speaker volume headphones playback device"),
    _entry("rvc-settings", "voice", "effects", "Параметры RVC", "RVC settings", "@plugins.details",
           "голосовые эффекты изменение голоса локальный сервер плагин", "voice conversion timbre effect plugin"),
    _entry("rvc-test", "voice", "effects", "RVC в тестовом чате", "RVC in test chat", "@plugins.enabled",
           "включить RVC локальная конвертация", "enable RVC voice conversion"),
    _entry("rvc-live", "voice", "effects", "RVC в трансляции", "RVC on live streams", "@plugins.live",
           "RVC эфир озвучка чата", "live streaming conversion"),
    _entry("rvc-fallback", "voice", "effects", "Исходный голос при ошибке", "Original voice on error", "@plugins.fallback",
           "RVC запасной голос при сбое", "RVC fallback recover original"),
    _entry("rvc-host", "voice", "effects", "Локальный адрес RVC", "RVC loopback address", "@plugins.host",
           "адрес сервера localhost локальный хост", "host loopback server"),
    _entry("rvc-port", "voice", "effects", "Порт RVC", "RVC port", "@plugins.port",
           "локальный сервер порт подключения", "RVC server connection port"),
    _entry("rvc-model", "voice", "effects", "ID модели RVC", "RVC model ID", "@plugins.model",
           "модель голосовой эффект идентификатор", "model identifier voice conversion"),
    _entry("save-rvc", "voice", "effects", "Сохранить настройки RVC", "Save RVC settings", "@plugins.apply",
           "применить голосовые эффекты", "apply voice conversion"),
    _entry("disable-rvc", "voice", "effects", "Выключить RVC", "Disable RVC", "@plugins.disable",
           "отключить голосовые эффекты", "disable conversion"),
    _entry("hardware", "performance", "compute", "Проверить оборудование", "Check hardware", "performance-probe",
           "железо компьютер видеокарта процессор характеристики GPU CPU", "scan benchmark adapter system specs"),
    _entry("cuda-install", "performance", "compute", "Установить CUDA", "Install CUDA", "silero-cuda-install",
           "NVIDIA видеокарта GPU ускорение Silero", "accelerator GPU CUDA runtime"),
    _entry("cuda-cancel", "performance", "compute", "Отменить установку CUDA", "Cancel CUDA installation", "@performance.accelerator_cancel",
           "отменить загрузку GPU", "stop CUDA download"),
    _entry("engine", "performance", "compute", "Движок", "Engine", "performance-engine",
           "синтезатор выбрать TTS Silero Kokoro Piper Edge RVC", "speech synthesis engine"),
    _entry("device", "performance", "compute", "Устройство вычислений", "Compute device", "performance-mode",
           "CPU GPU процессор видеокарта CUDA DirectML автоматический режим устройства вычислений ГПУ ЦПУ", "hardware accelerator auto selection"),
    _entry("cpu-threads", "performance", "compute", "Потоки CPU", "CPU threads", "performance-threads",
           "ядра нагрузка процессор количество потоков", "processor cores concurrency"),
    _entry("save-engine", "performance", "compute", "Сохранить для движка", "Save for this engine", "performance-save",
           "применить устройство потоки CPU", "apply compute device threads"),
    _entry("prefetch", "performance", "queue", "Фраз для подготовки заранее", "Phrases to prepare ahead", "@performance.depth",
           "буфер предварительный синтез подготовка сообщений задержка", "prefetch", "prefetch buffer latency ahead"),
    _entry("speech-gap", "performance", "queue", "Пауза между фразами", "Minimum gap between phrases", "@performance.gap",
           "задержка между сообщениями интервал миллисекунды", "speech gap pause milliseconds"),
    _entry("queue-capacity", "performance", "queue", "Размер очереди", "Queue capacity", "queue-size",
           "очередь", "лимит сообщений в очереди переполнение", "queue size maximum backlog"),
    _entry("prewarm", "performance", "queue", "Прогревать Silero при выборе", "Warm Silero on selection", "@performance.prewarm",
           "холодный запуск прогрев голоса задержка первого сообщения", "prewarm warmup first synthesis"),
    _entry("retain", "performance", "queue", "Оставлять Silero в памяти", "Keep Silero loaded", "@performance.retain",
           "сохранять модель после остановки ОЗУ память", "retain model after stop RAM"),
    _entry("recover", "performance", "queue", "Повторить запрос при сбое Silero", "Retry on Silero failure", "@performance.recover",
           "повторный синтез восстановление", "retry recover error restart worker"),
    _entry("save-queue", "performance", "queue", "Сохранить настройки озвучки", "Save speech settings", "@performance.save_stream",
           "сохранить очередь буфер производительность", "save queue apply prefetch"),
    _entry("restart-silero", "performance", "silero", "Перезапустить Silero", "Restart Silero", "@performance.restart",
           "перезапуск движка модели воркера", "restart engine model worker"),
    _entry("unload-silero", "performance", "silero", "Выгрузить Silero из памяти", "Unload Silero", "@performance.unload",
           "освободить ОЗУ память остановить модель", "free RAM memory model"),
    _entry("chat-limits", "performance", "limits-link", "Перейти к ограничениям чата", "Open Chat limits", "chat-limits-link",
           "возраст сообщений TTL пауза зрителя", "message age expiry cooldown"),
    _entry("silero-check", "diagnostics", "checks", "Проверить Silero", "Check Silero", "@diagnostics.check_button",
           "проверка синтеза тест движка диагностика", "selfcheck synthetic synthesis test"),
    _entry("cancel-check", "diagnostics", "checks", "Отменить проверку", "Cancel check", "@diagnostics.cancel_check",
           "отмена диагностики остановка проверки", "stop selfcheck diagnostics"),
    _entry("diagnostic-export", "diagnostics", "report", "Сохранить диагностический файл", "Save diagnostic file", "@diagnostics.export",
           "логи журналы отчет отчёт диагностика экспорт jsonl txt сохранить файл", "logs diagnostics report export support"),
    _entry("build-id", "diagnostics", "about", "Версия и ID сборки", "Version and build ID", "portable-build-id",
           "версия приложения идентификатор исходников", "version source commit build identity"),
    _entry("copy-build-id", "diagnostics", "about", "Копировать ID сборки", "Copy build ID", "copy-build-id",
           "копировать версию идентификатор буфер обмена", "clipboard source ID version"),
)


def _tokens(text: str) -> tuple[str, ...]:
    folded = unicodedata.normalize("NFC", unicodedata.normalize("NFC", text).casefold())
    # Treat punctuation as a token separator. It has no query-operator meaning.
    return tuple("".join(c if c.isalnum() or unicodedata.category(c).startswith("M") else " "
                         for c in folded).split())


def _match(query: tuple[str, ...], words: tuple[str, ...]) -> bool:
    return all(any(word.startswith(token) for word in words) for token in query)


# Precompute only immutable vocabulary tokens, not settings/profile data.
_INDEX = tuple((entry,
                (_tokens(entry.title_ru), _tokens(entry.title_en)),
                tuple(_tokens(term) for term in entry.terms),
                _tokens(entry.path_ru + " " + entry.path_en))
               for entry in ENTRIES)


def search(query: str) -> tuple[SearchEntry, ...]:
    """Match complete/partial literal tokens across both languages, ranked stably."""
    if len(query) > MAX_QUERY:
        return ()
    tokens = _tokens(query)
    if not tokens:
        return ()
    ranked: list[tuple[int, int, SearchEntry]] = []
    for index, (entry, titles, terms, path) in enumerate(_INDEX):
        title_words = tuple(word for title in titles for word in title)
        alias_words = tuple(word for term in terms for word in term)
        if tokens in titles:
            score = 0
        elif any(title[:len(tokens) - 1] == tokens[:-1] and len(title) >= len(tokens)
                 and title[len(tokens) - 1].startswith(tokens[-1]) for title in titles):
            score = 1
        elif _match(tokens, title_words):
            score = 2
        elif tokens in terms:
            score = 3
        elif _match(tokens, alias_words):
            score = 4
        elif _match(tokens, title_words + alias_words + path):
            score = 5
        else:
            continue
        ranked.append((score, index, entry))
    ranked.sort(key=lambda item: item[:2])
    return tuple(entry for _, _, entry in ranked)
