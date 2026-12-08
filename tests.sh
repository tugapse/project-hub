#!/usr/bin/env bash
set -e

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_PY="$ROOT/.venv/bin/python"

if [ -x "$VENV_PY" ]; then
  PYTHON_BIN="$VENV_PY"
elif command -v python3 &> /dev/null; then
  PYTHON_BIN="python3"
else
  PYTHON_BIN="python"
fi

echo "🧪 Executando os testes do backend..."
"$PYTHON_BIN" -m unittest discover -s "$ROOT/tests"

echo "✅ Todos os testes passaram com sucesso!"