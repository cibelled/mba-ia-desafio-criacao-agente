"""Retomada de confirmações em DOIS PROCESSOS (a armadilha das Dicas finais).

    uv run python -m scripts.retomada criar    # processo 1: cria as pendências e sai
    uv run python -m scripts.retomada aprovar  # processo 2: aprova e confere no banco

Cobre os dois especialistas que pedem confirmação:
  - reservas:   salão de festas em 2030-06-01 (reservar_area)
  - visitantes: Carlos Lima em 2030-06-02 (autorizar_visitante)
"""

import asyncio
import json
import sys

from app import config, repositorio
from app.servico import ConfirmacaoNaoPendente, ServicoAssistente
from scripts.cenarios import (
    aprovar,
    checar,
    pedir_salao,
    pedir_visitante,
    reservas_de,
    resumo,
)

ARQUIVO = config.VAR_DIR / "retomada.json"
DATA_SALAO = "2030-06-01"
VISITANTE, DATA_VISITA = "Carlos Lima", "2030-06-02"


async def criar() -> int:
    await repositorio.inicializar()
    svc = ServicoAssistente()
    try:
        sid = await svc.criar_sessao("101")
        print(f"sessão {sid} (101)")
        salao = await pedir_salao(svc, sid, DATA_SALAO)
        checar("criar: pendência de reservar_area", salao is not None)
        visita = await pedir_visitante(svc, sid, VISITANTE, DATA_VISITA)
        checar("criar: pendência de autorizar_visitante", visita is not None)
        checar("criar: nada gravado ainda",
               not await reservas_de("101", "salao-de-festas", DATA_SALAO)
               and VISITANTE not in [v["nome"] for v in await repositorio.listar_visitantes("101")])
        eventos = len(await svc.listar_eventos(sid))
    finally:
        await svc.fechar()

    if salao and visita:
        ARQUIVO.write_text(json.dumps({
            "session_id": sid,
            "salao": salao,
            "visitante": visita,
            "eventos": eventos,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"salvo em {ARQUIVO}")
    return resumo()


async def aprovar_tudo() -> int:
    dados = json.loads(ARQUIVO.read_text(encoding="utf-8"))
    sid = dados["session_id"]
    svc = ServicoAssistente()  # processo novo: nada em memória do processo 1
    try:
        checar("aprovar: eventos preservados após reinício",
               len(await svc.listar_eventos(sid)) == dados["eventos"])
        pendentes = {p["id"] for p in await svc.confirmacoes_pendentes(sid)}
        checar("aprovar: as duas pendências continuam visíveis",
               {dados["salao"]["id"], dados["visitante"]["id"]} <= pendentes, str(pendentes))

        await aprovar(svc, sid, dados["salao"], "aprovar/salão")
        checar("aprovar: salão gravado NO BANCO",
               len(await reservas_de("101", "salao-de-festas", DATA_SALAO)) == 1)

        await aprovar(svc, sid, dados["visitante"], "aprovar/visitante")
        visitantes = await repositorio.listar_visitantes("101")
        checar("aprovar: visitante gravado NO BANCO",
               {"nome": VISITANTE, "data": DATA_VISITA} in visitantes, str(visitantes))

        for rotulo, pend in (("salão", dados["salao"]), ("visitante", dados["visitante"])):
            try:
                await svc.responder_confirmacao(sid, pend["id"], True)
                conflito = False
            except ConfirmacaoNaoPendente:
                conflito = True
            checar(f"aprovar: reenviar id do {rotulo} -> ConfirmacaoNaoPendente", conflito)
        checar("aprovar: continua exatamente 1 salão",
               len(await reservas_de("101", "salao-de-festas", DATA_SALAO)) == 1)
    finally:
        await svc.fechar()
    return resumo()


if __name__ == "__main__":
    comandos = {"criar": criar, "aprovar": aprovar_tudo}
    if len(sys.argv) != 2 or sys.argv[1] not in comandos:
        sys.exit(f"uso: python -m scripts.retomada {{{'|'.join(comandos)}}}")
    sys.exit(asyncio.run(comandos[sys.argv[1]]()))
