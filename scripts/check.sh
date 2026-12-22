#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

echo "==> Host-Tests: CH9329-Codec"
mkdir -p firmware/test/build
gcc -std=c11 -Wall -Wextra -Werror -pedantic \
    -Ifirmware/main \
    firmware/test/test_ch9329.c firmware/main/ch9329.c \
    -o firmware/test/build/test_ch9329
./firmware/test/build/test_ch9329

echo "==> Syntaxprüfung: Testwerkzeug"
if [ -x "$repo_root/.venv/bin/python" ]; then
    py="$repo_root/.venv/bin/python"
else
    py="${PYTHON:-python3}"
fi
"$py" -m py_compile firmware/tools/ch9329_send.py

if "$py" -m ruff --version >/dev/null 2>&1 && "$py" -m mypy --version >/dev/null 2>&1; then
    echo "==> Statische Prüfung: ruff, mypy"
    "$py" -m ruff check vermittler firmware/tools
    (cd vermittler && "$py" -m mypy --ignore-missing-imports crashcart_mediator)
else
    echo "==> ruff/mypy nicht installiert (vermittler/requirements-dev.txt); statische Prüfung übersprungen" >&2
fi

echo "==> Python-Tests: Vermittler"
"$py" -m compileall -q vermittler/crashcart_mediator vermittler/tests
PYTHONPATH=vermittler "$py" -m unittest discover -s vermittler/tests -t vermittler

idf_path="${IDF_PATH:-$HOME/esp/esp-idf}"
if [ -f "$idf_path/export.sh" ]; then
    echo "==> ESP-IDF-Build: Firmware"
    # shellcheck disable=SC1090
    source "$idf_path/export.sh" >/dev/null
    (cd firmware && idf.py build)
else
    echo "==> ESP-IDF nicht gefunden ($idf_path); Firmware-Build übersprungen" >&2
fi
