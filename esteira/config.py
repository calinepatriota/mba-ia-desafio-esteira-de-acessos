"""Configuração lida do ambiente (e do arquivo .env na raiz)."""

import os
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")

CAMINHO_POLITICA = RAIZ / "dados" / "politica.json"
PASTA_VAR = RAIZ / "var"

MODELO = os.getenv("ESTEIRA_MODELO") or "gemini-3.5-flash-lite"
URL_SISTEMAS = os.getenv("NIMBUS_SISTEMAS_URL") or "http://localhost:8100"
URL_DIRETORIO = os.getenv("NIMBUS_DIRETORIO_URL") or "http://localhost:8765/mcp"
