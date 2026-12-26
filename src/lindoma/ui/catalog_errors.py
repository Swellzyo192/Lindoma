"""Translate fixed catalog diagnostics without translating filenames or URLs."""

from lindoma.ui.i18n import tr

_MESSAGES = {
    "Нужна автономная ONNX-модель без внешних тензоров и пользовательских операций.": "A standalone ONNX model without external tensors or custom operations is required.",
    "Для импорта требуется согласие с лицензией Silero CC BY-NC-SA 4.0": "Accept the Silero CC BY-NC-SA 4.0 license to import this official model.",
    "Файл не совпадает с проверенной моделью Silero v5.6 RU": "File does not match the verified Silero v5.6 RU model.",
    "Укажите 1–16 совместимых ID дикторов модели Silero": "Enter 1–16 compatible speaker IDs for this Silero model.",
    "Сначала установите локальную среду Silero": "Install the local Silero runtime first.",
    "Отдельно подтвердите доверие исполняемому Python-коду издателя": "Explicitly confirm trust in the publisher’s executable Python code.",
    "Требуется локальный обычный файл Silero .pt": "A regular local Silero .pt file is required.",
    "Установленный пакет Silero повреждён": "The installed Silero package is damaged.",
    "Повреждён файл пользовательских каталогов.": "The custom catalog file is damaged.",
    "Неверный список голосов в сохранённом каталоге.": "The saved catalog has an invalid voice list.",
    "Слишком много сохранённых записей.": "Too many saved entries.",
    "Неверная запись каталога.": "Invalid catalog entry.",
    "Неверная запись установленного голоса.": "Invalid installed voice entry.",
    "Файл каталога слишком велик.": "The catalog file is too large.",
    "Слишком большой каталог.": "The catalog exceeds the size limit.",
    "Недопустимый текст в каталоге.": "Invalid catalog text.",
    "В записи нет файла модели/конфигурации.": "Model or configuration file missing from entry.",
    "Файлы должны находиться на сайте каталога и иметь ожидаемое расширение.": "Files must be hosted on the catalog website and have the expected extension.",
    "Некорректный размер файла.": "Invalid file size.",
    "Для каждого файла нужен SHA-256.": "A SHA-256 digest is required for every file.",
    "Некорректная запись каталога.": "Malformed catalog entry.",
    "Hugging Face не вернул метаданные ревизии.": "Hugging Face did not return revision metadata.",
    "Слишком много голосов в каталоге.": "Too many voices in the catalog.",
    "Сайт не объявляет каталог: нужна ссылка JSON или репозиторий Piper на Hugging Face.": "The site does not advertise a catalog. Use a JSON link or a Piper repository on Hugging Face.",
    "Манифест должен находиться на том же сайте.": "The manifest must be hosted on the same website.",
    "Неподдерживаемый каталог. Нужен формат ": "Unsupported catalog. Expected format: ",
    "Слишком много голосов.": "Too many voices.",
    "Не найдено автономных пар Piper .onnx + .onnx.json.": "No standalone Piper .onnx + .onnx.json pairs found.",
    "Лимит: 16 источников и 2 000 голосов.": "Limit: 16 sources and 2,000 voices.",
    "Ожидается обычный файл допустимого размера.": "Expected a regular file within the size limit.",
    "Файл изменился во время импорта.": "The file changed during import.",
    "Файл слишком велик.": "The file is too large.",
    "Не конфигурация Piper.": "Not a Piper configuration.",
    "В конфигурации Piper нет sample_rate или phoneme_id_map.": "The Piper configuration lacks sample_rate or phoneme_id_map.",
    "Поддерживаются только автономные Piper espeak/text без внешних словарей.": "Only standalone Piper espeak/text models without external dictionaries are supported.",
    "Некорректная конфигурация Piper.": "Invalid Piper configuration.",
    "Некорректная карта фонем.": "Invalid phoneme map.",
    "Лимит локальных голосов исчерпан.": "Local voice limit reached.",
    "Другая или неполная пара уже существует; файлы не изменены.": "A different or incomplete pair already exists; no files were changed.",
    "Выберите от 1 до 32 ONNX-файлов.": "Select 1 to 32 ONNX files.",
    "Нужен файл .onnx.": "An .onnx file is required.",
    "Рядом нет ": "Missing companion file: ",
    "Остановлено пользователем. Уже добавленные пары сохранены.": "Stopped by user. Previously added pairs were kept.",
    "Источник голоса больше не подключён.": "The voice source is no longer connected.",
    "Манифест изменился. Обновите каталог.": "The manifest changed. Refresh the catalog.",
    "Контрольная сумма файла не совпала.": "File checksum mismatch.",
    "Нужна публичная HTTPS-ссылка без учётных данных.": "A public HTTPS URL without credentials is required.",
    "Нужна публичная HTTPS-ссылка без пароля, токена или параметров.": "A public HTTPS URL without passwords, tokens or parameters is required.",
    "Локальные и служебные сетевые адреса запрещены.": "Local and reserved network addresses are not allowed.",
    "Не удалось подключиться к публичному серверу.": "Could not connect to the public server.",
    "Переход на другой хост не разрешён.": "Redirect to a different host is not allowed.",
    "Некорректное перенаправление.": "Invalid redirect.",
    "Сервер каталога ответил HTTP ": "Catalog server returned HTTP ",
    "Сжатый сетевой ответ не поддерживается.": "Compressed network responses are not supported.",
    "Размер файла не совпадает с заявленным.": "File size does not match the declared size.",
    "Превышено время загрузки.": "Download timed out.",
    "Файл превышает лимит.": "File exceeds the size limit.",
    "Получен неполный файл.": "Received an incomplete file.",
    "Слишком много перенаправлений.": "Too many redirects.",
}


def catalog_error(text: str) -> str:
    # Batch errors have a filename prefix; diagnostic data can include a suffix.
    for key, english in _MESSAGES.items():
        index = text.find(key)
        if index == 0 or (index > 1 and text[index - 2 : index] == ": "):
            return text[:index] + tr(key, english) + text[index + len(key) :]
    return text


def install_failure_text(code, stage=None, host=None):
    """Fixed UI strings, independent of OS, transport and model metadata."""
    from lindoma.core.install_failure import CODES, HOSTS, STAGES

    labels = {
        "verify": ("Проверка файлов", "Verifying files"),
        "model": ("Файл модели", "Model file"),
        "probe": ("Проверка запуска модели", "Checking model startup"),
        "publish": ("Сохранение пакета", "Saving package"),
        "runtime": ("Среда Python", "Python runtime"),
        "unpack": ("Распаковка", "Unpacking"),
        "install": ("Установка среды", "Installing runtime"),
        "wheel": ("Зависимости среды", "Runtime dependencies"),
    }
    prefix = tr(*labels[stage]) + ": " if stage in STAGES else ""
    if code not in CODES:
        code = "unexpected"
    tips = {
        "dns": (
            "Не удалось определить адрес сервера (DNS). Проверьте DNS и доступ в интернет.",
            "The server name could not be resolved (DNS). Check DNS and internet access.",
        ),
        "tls_certificate": (
            "Сертификат HTTPS не прошёл проверку. Проверьте дату и доверенные сертификаты системы; не отключайте проверку.",
            "HTTPS certificate verification failed. Check the system clock and trusted certificates; do not disable verification.",
        ),
        "tls": (
            "Не удалось установить защищённое соединение. Проверьте настройки сети и прокси.",
            "Secure connection failed. Check the network and proxy settings.",
        ),
        "proxy_auth": (
            "Прокси требует входа. Проверьте настройку прокси в системе.",
            "Proxy authentication is required. Check the system proxy configuration.",
        ),
        "connection_refused": (
            "Соединение отклонено. Проверьте доступ к серверу в этой сети.",
            "Connection refused. Check whether this network can reach the server.",
        ),
        "connection_reset": (
            "Соединение прервано. Проверьте стабильность сети и повторите.",
            "Connection interrupted. Check network stability and retry.",
        ),
        "network": (
            "Не удалось подключиться. Проверьте интернет и системный прокси; повторите позже.",
            "Connection failed. Check internet access and the system proxy; retry later.",
        ),
        "timeout": (
            "Сервер не ответил вовремя. Проверьте соединение и повторите.",
            "The server did not respond in time. Check the connection and retry.",
        ),
        "deadline": (
            "Истекло время загрузки. Повторите при стабильном соединении.",
            "Download timed out. Retry on a stable connection.",
        ),
        "origin": (
            "Адрес отклонён политикой безопасности. Не используйте непроверенные зеркала.",
            "Origin blocked by security policy. Do not use unverified mirrors.",
        ),
        "size": (
            "Размер файла не совпал с ожидаемым. Файл отклонён.",
            "File size did not match expectations. The file was rejected.",
        ),
        "truncated": (
            "Файл получен не полностью. Проверьте сеть и повторите.",
            "Incomplete download. Check the connection and retry.",
        ),
        "integrity": (
            "Контрольная сумма не совпала. Непроверенный файл не принят.",
            "Checksum mismatch. The unverified file was rejected.",
        ),
        "offline_kit_invalid": (
            "Файлы комплекта отсутствуют или не прошли проверку. Распакуйте полный исходный ZIP заново в отдельную папку. Сетевая загрузка не запускалась.",
            "Bundled files are missing or failed verification. Extract the complete original ZIP into a separate folder. No network download was started.",
        ),
        "offline_kit_platform": (
            "Этот комплект предназначен для Windows x64. Активация остановлена, сеть не использовалась.",
            "This kit is for Windows x64. Activation was stopped without using the network.",
        ),
        "offline": (
            "Сетевые загрузки отключены. Проверьте автономный режим в настройках.",
            "Network downloads are disabled. Check offline mode in Settings.",
        ),
        "permission": (
            "Доступ к файлу запрещён. Проверьте права на папку данных.",
            "File access denied. Check data folder permissions.",
        ),
        "disk_full": ("На диске недостаточно места.", "Insufficient disk space."),
        "cancelled": ("Установка отменена.", "Installation cancelled."),
        "invalid_local": (
            "Этот файл не соответствует официальной модели выбранного пакета.",
            "This file does not match the official model for the selected pack.",
        ),
        "unexpected": (
            "Установка не завершена. Отчёт доступен в Настройки → Диагностика.",
            "Installation did not finish. A report is available under Settings → Diagnostics.",
        ),
    }
    message = (
        tr("Сервер ответил HTTP ", "The server returned HTTP ") + code[5:] + "."
        if code.startswith("http_")
        else tr(*tips[code])
    )
    return prefix + message + (" (" + host + ")" if host in HOSTS else "")
