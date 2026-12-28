# Сборка портативной версии

На Windows x64 с обычным CPython **3.14.11**:

```powershell
python build_portable.py
```

Результат: `dist/Lindoma-Portable-v<версия>.zip`. Сборщик скачивает CPython с Python.org,
компилятор NSIS для `Lindoma.exe` и колёса из `requirements/portable-win.lock`, всё сверяет по
SHA-256. Если файла нет или хеш другой, сборка останавливается.

## Обновление lock-файла

1. Измените `requirements/portable-win.in` и разрешите зависимости на Windows x64 с той же
   версией CPython:
   `uv --no-config pip compile --generate-hashes --only-binary=:all: --default-index https://pypi.org/simple requirements/portable-win.in -o candidate.lock`.
2. Скачайте колёса в пустую папку:
   `python -m pip download --only-binary=:all: --require-hashes --index-url https://pypi.org/simple -r candidate.lock -d wheelhouse`.
3. Проверьте происхождение и лицензии новых пакетов.
4. Запишите в `requirements/portable-win.lock` точную версию и SHA-256 одного колеса для
   каждого пакета, включая транзитивные.
5. Соберите ZIP и проверьте его.

Версию CPython меняйте отдельно: в сборщике, в CI и её SHA-256, затем повторите шаги 1-5.

## Проверка готового ZIP

```powershell
python scripts/release_gate.py --only C --version <версия> --zip <архив.zip> --sha256 <хеш>
```

Проверка распаковывает архив в папку с пробелами и кириллицей, убирает системный Python из
`PATH` и запускает `Lindoma.exe` и оба BAT-файла. Вход в Twitch и звук она не проверяет, для
них есть [список ручной проверки](release-checklist.md).
