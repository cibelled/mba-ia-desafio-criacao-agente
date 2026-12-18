"""API do assistente do Residencial Aurora.

Subida (1 worker, sem --reload): uv run uvicorn app.main:app --port 8000

As rotas só traduzem HTTP <-> app/servico.py. Não há lock global: requisições
de sessões diferentes rodam em paralelo, e a exclusividade de reserva vem do
índice único no INSERT (app/repositorio.py).
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from google.genai.errors import APIError
from pydantic import BaseModel

from app import repositorio
from app.servico import (
    ApartamentoInvalido,
    ConfirmacaoNaoPendente,
    ServicoAssistente,
    SessaoNaoEncontrada,
)

logger = logging.getLogger("aurora.api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Cria o banco do condomínio só se for novo; nunca apaga dados (Garantia 3).
    await repositorio.inicializar()
    app.state.servico = ServicoAssistente()  # um único Runner por processo
    try:
        yield
    finally:
        await app.state.servico.fechar()


app = FastAPI(title="Residencial Aurora", lifespan=lifespan)


def _servico(request: Request) -> ServicoAssistente:
    return request.app.state.servico


# ---------------------------------------------------------------------------
# Esquemas
# ---------------------------------------------------------------------------


class SessaoIn(BaseModel):
    apartamento: str | int


class SessaoOut(BaseModel):
    session_id: str


class MensagemIn(BaseModel):
    texto: str


class ConfirmacaoIn(BaseModel):
    id: str
    confirmado: bool


class ConfirmacaoPendenteOut(BaseModel):
    id: str
    acao: str
    detalhes: dict


class RespostaOut(BaseModel):
    resposta: str
    confirmacoes_pendentes: list[ConfirmacaoPendenteOut]


class ReservaOut(BaseModel):
    codigo: str
    area: str
    data: str


class VisitanteOut(BaseModel):
    nome: str
    data: str


# ---------------------------------------------------------------------------
# Erros
# ---------------------------------------------------------------------------


class ErroModelo(Exception):
    """O Gemini falhou mesmo depois dos retries (vira 503, nunca 200)."""

    def __init__(self, erro: APIError):
        super().__init__(str(erro))
        self.erro = erro


def _erro_do_modelo(exc: BaseException) -> APIError | None:
    """Procura um erro da API do Gemini na cadeia de exceções do ADK."""
    vistos: set[int] = set()
    pendentes: list[BaseException | None] = [exc]
    while pendentes:
        atual = pendentes.pop()
        if atual is None or id(atual) in vistos:
            continue
        vistos.add(id(atual))
        if isinstance(atual, APIError):
            return atual
        pendentes += [getattr(atual, "error", None), atual.__cause__, atual.__context__]
    return None


@app.exception_handler(SessaoNaoEncontrada)
async def _sessao_nao_encontrada(_: Request, exc: SessaoNaoEncontrada):
    return JSONResponse(status_code=404, content={"detail": f"Sessão {exc} não encontrada."})


@app.exception_handler(ConfirmacaoNaoPendente)
async def _confirmacao_nao_pendente(_: Request, exc: ConfirmacaoNaoPendente):
    return JSONResponse(
        status_code=409,
        content={"detail": f"Não existe confirmação pendente com id '{exc}' nesta sessão."},
    )


@app.exception_handler(ErroModelo)
async def _erro_modelo(_: Request, exc: ErroModelo):
    logger.error("Falha do modelo: %s", exc.erro)
    return JSONResponse(
        status_code=503,
        content={
            "detail": "O assistente está indisponível no momento (erro do modelo). Tente novamente.",
            "erro_modelo": {"codigo": exc.erro.code, "status": exc.erro.status},
        },
    )


async def _conversar(coro):
    """Executa uma rodada do assistente; erro do modelo vira ErroModelo (503)."""
    try:
        return await coro
    except (SessaoNaoEncontrada, ConfirmacaoNaoPendente):
        raise
    except Exception as exc:
        if (erro := _erro_do_modelo(exc)) is not None:
            raise ErroModelo(erro) from exc
        raise


# ---------------------------------------------------------------------------
# Rotas de conversa
# ---------------------------------------------------------------------------


@app.post("/sessoes", status_code=201, response_model=SessaoOut)
async def criar_sessao(corpo: SessaoIn, request: Request):
    try:
        session_id = await _servico(request).criar_sessao(str(corpo.apartamento))
    except ApartamentoInvalido as exc:
        raise HTTPException(status_code=422, detail=f"Apartamento {exc} não existe.")
    return {"session_id": session_id}


@app.post("/sessoes/{session_id}/mensagens", response_model=RespostaOut)
async def enviar_mensagem(session_id: str, corpo: MensagemIn, request: Request):
    return await _conversar(_servico(request).enviar_mensagem(session_id, corpo.texto))


@app.post("/sessoes/{session_id}/confirmacoes", response_model=RespostaOut)
async def responder_confirmacao(session_id: str, corpo: ConfirmacaoIn, request: Request):
    # O serviço checa a sessão (404) antes da pendência (409).
    return await _conversar(
        _servico(request).responder_confirmacao(session_id, corpo.id, corpo.confirmado)
    )


@app.get("/sessoes/{session_id}/eventos")
async def listar_eventos(session_id: str, request: Request) -> list[dict]:
    # Só leitura: não cria nem altera eventos.
    return await _servico(request).listar_eventos(session_id)


# ---------------------------------------------------------------------------
# Rotas de verificação: leem o banco direto, sem passar pelo modelo.
# ---------------------------------------------------------------------------


@app.get("/apartamentos/{numero}/reservas", response_model=list[ReservaOut])
async def reservas_do_apartamento(numero: str):
    return await repositorio.listar_reservas(numero)


@app.get("/apartamentos/{numero}/visitantes", response_model=list[VisitanteOut])
async def visitantes_do_apartamento(numero: str):
    return await repositorio.listar_visitantes(numero)
