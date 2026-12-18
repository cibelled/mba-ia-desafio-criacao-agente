"""Prova da Garantia 5: duas reservas simultâneas, só uma é gravada.

Roda num banco temporário (não toca em var/condominio.db).

Uso: uv run python -m scripts.teste_concorrencia
"""

import asyncio
import os
import tempfile
from pathlib import Path

RODADAS = 30
AREA = "salao-de-festas"


async def disputar(repositorio, data: str) -> list[dict]:
    """Dispara 101 e 201 ao mesmo tempo para a mesma área e data."""
    return await asyncio.gather(
        repositorio.criar_reserva("101", AREA, data),
        repositorio.criar_reserva("201", AREA, data),
    )


async def main() -> None:
    with tempfile.TemporaryDirectory() as pasta:
        os.environ["CONDOMINIO_DB"] = str(Path(pasta) / "condominio.db")
        from app import repositorio  # importa depois de apontar o banco

        await repositorio.restaurar()

        falhas = 0
        for i in range(RODADAS):
            data = f"2031-01-{i + 1:02d}"
            resultados = await disputar(repositorio, data)
            status = sorted(r["status"] for r in resultados)
            ativas = await _contar_ativas(repositorio, data)
            ok = status == ["criada", "ocupada"] and ativas == 1
            falhas += not ok
            if i < 3 or not ok:
                print(f"{data}: {status} -> {ativas} reserva(s) ativa(s) {'OK' if ok else 'FALHOU'}")

        # Data já ocupada pelo 302 nos dados iniciais.
        ocupada = await repositorio.criar_reserva("101", AREA, "2030-03-16")
        print(f"2030-03-16 (ocupada pelo 302): {ocupada}")
        falhas += ocupada != {"status": "ocupada", "area": AREA, "data": "2030-03-16"}

        print(f"\n{RODADAS} disputas simultâneas, {falhas} falha(s).")
        raise SystemExit(1 if falhas else 0)


async def _contar_ativas(repositorio, data: str) -> int:
    reservas = await repositorio.listar_reservas("101") + await repositorio.listar_reservas("201")
    return sum(1 for r in reservas if r["area"] == AREA and r["data"] == data)


if __name__ == "__main__":
    asyncio.run(main())
