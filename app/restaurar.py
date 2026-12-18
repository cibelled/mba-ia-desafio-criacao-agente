"""Restaura o condomínio ao estado de dados/*.json.

Uso:
    uv run python -m app.restaurar             # só os dados do condomínio
    uv run python -m app.restaurar --sessoes   # também apaga o banco de sessões
"""

import argparse
import asyncio

from app import config, repositorio


def _apagar_banco_sessoes() -> bool:
    apagou = False
    for sufixo in ("", "-wal", "-shm"):
        arquivo = config.SESSOES_DB.with_name(config.SESSOES_DB.name + sufixo)
        if arquivo.exists():
            arquivo.unlink()
            apagou = True
    return apagou


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--sessoes",
        action="store_true",
        help="apaga também o banco de sessões do ADK (conversas e eventos)",
    )
    args = parser.parse_args()

    asyncio.run(repositorio.restaurar())
    print(f"Dados do condomínio restaurados em {config.CONDOMINIO_DB}")

    if args.sessoes:
        if _apagar_banco_sessoes():
            print(f"Banco de sessões apagado: {config.SESSOES_DB}")
        else:
            print("Banco de sessões não existia; nada a apagar.")


if __name__ == "__main__":
    main()
