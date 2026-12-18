"""Caminhos e configurações do projeto, lidos do ambiente (.env)."""

import os
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")

# Estado inicial do condomínio (somente leitura, nunca alterado pelo código).
DADOS_DIR = RAIZ / "dados"

# Bancos gerados em tempo de execução (fora do Git).
VAR_DIR = Path(os.getenv("AURORA_VAR_DIR", RAIZ / "var"))
CONDOMINIO_DB = Path(os.getenv("CONDOMINIO_DB", VAR_DIR / "condominio.db"))
SESSOES_DB = Path(os.getenv("SESSOES_DB", VAR_DIR / "sessoes.db"))

# Espera máxima (ms) por um lock de escrita no SQLite antes de desistir.
SQLITE_BUSY_TIMEOUT_MS = 10_000
