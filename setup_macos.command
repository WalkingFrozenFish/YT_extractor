#!/bin/bash

cd "$(dirname "$0")" || exit 1

if ! command -v python3 >/dev/null 2>&1; then
  echo "ОШИБКА: для мастера нужен Python 3.11 или новее."
  echo "Установи Python: https://www.python.org/downloads/macos/"
  read -r -p "Нажми Enter, чтобы закрыть это окно."
  exit 1
fi

if ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
  echo "ОШИБКА: установленная версия Python слишком старая; нужен Python 3.11 или новее."
  echo "Установи Python: https://www.python.org/downloads/macos/"
  read -r -p "Нажми Enter, чтобы закрыть это окно."
  exit 1
fi

python3 setup_wizard.py "$@"
result=$?
if [ "$result" -ne 0 ]; then
  read -r -p "Мастер завершился с ошибкой. Нажми Enter, чтобы закрыть это окно."
fi
exit "$result"
