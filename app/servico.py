"""Núcleo de execução: Runner + sessão persistida + confirmações.

É o que a API chama. Não guarda nada em memória entre chamadas: sessões,
eventos e confirmações pendentes vêm sempre do banco de sessões do ADK
(var/sessoes.db), então tudo sobrevive a um reinício (Garantia 3).

Garantia 1 (confirmação vinda do sistema): uma confirmação só pode ser
respondida se houver, NOS EVENTOS DESTA SESSÃO, uma chamada
`adk_request_confirmation` com aquele id e ainda sem resposta. Qualquer outro
id (inexistente, de outra sessão ou já respondido) levanta
`ConfirmacaoNaoPendente` antes de chegar ao Runner.
"""

from typing import Any

from google.adk.events import Event
from google.adk.runners import Runner
from google.adk.sessions import DatabaseSessionService, Session
from google.genai import types
from sqlalchemy import event as sa_event

from app import config, repositorio
from aurora.agent import app as aurora_app

USER_ID = "morador"
CHAVE_APARTAMENTO = "apartamento"
NOME_CONFIRMACAO = "adk_request_confirmation"


class SessaoNaoEncontrada(Exception):
    """A sessão não existe (vira 404 na API)."""


class ConfirmacaoNaoPendente(Exception):
    """Não há confirmação pendente com esse id nesta sessão (vira 409 na API)."""


class ApartamentoInvalido(ValueError):
    """O apartamento informado na criação da sessão não existe."""


def _configurar_sqlite(dbapi_connection: Any, _: Any) -> None:
    # Aprovações simultâneas em sessões diferentes gravam eventos ao mesmo
    # tempo: WAL + busy_timeout evitam "database is locked".
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute(f"PRAGMA busy_timeout={config.SQLITE_BUSY_TIMEOUT_MS}")
    cursor.close()


def _criar_session_service() -> DatabaseSessionService:
    config.SESSOES_DB.parent.mkdir(parents=True, exist_ok=True)
    servico = DatabaseSessionService(
        db_url=f"sqlite+aiosqlite:///{config.SESSOES_DB.as_posix()}",
        connect_args={"timeout": config.SQLITE_BUSY_TIMEOUT_MS / 1000},
    )
    sa_event.listen(servico.db_engine.sync_engine, "connect", _configurar_sqlite)
    return servico


def _confirmacoes_pendentes(session: Session) -> list[dict]:
    """Pedidos de confirmação sem resposta, calculados a partir dos eventos."""
    respondidas = {
        resposta.id
        for ev in session.events
        for resposta in ev.get_function_responses()
        if resposta.id
    }
    pendentes = []
    for ev in session.events:
        for chamada in ev.get_function_calls():
            if chamada.name != NOME_CONFIRMACAO or chamada.id in respondidas:
                continue
            original = (chamada.args or {}).get("originalFunctionCall") or {}
            pendentes.append(
                {
                    "id": chamada.id,
                    "acao": original.get("name", ""),
                    "detalhes": dict(original.get("args") or {}),
                }
            )
    return pendentes


async def _enriquecer(pendentes: list[dict]) -> list[dict]:
    """Acrescenta a taxa às reservas pendentes, para o morador saber o valor."""
    for pendente in pendentes:
        area_id = pendente["detalhes"].get("area")
        if pendente["acao"] == "reservar_area" and area_id:
            area = await repositorio.obter_area(area_id)
            if area is not None:
                pendente["detalhes"]["taxa"] = area["taxa"]
    return pendentes


def _texto_do_evento(ev: Event) -> str:
    if ev.author == "user" or ev.partial or not ev.content or not ev.content.parts:
        return ""
    return "".join(p.text for p in ev.content.parts if p.text and not p.thought)


class ServicoAssistente:
    """Fachada usada pela API. Pode ser descartada e recriada a qualquer momento."""

    def __init__(self) -> None:
        self.session_service = _criar_session_service()
        self.runner = Runner(app=aurora_app, session_service=self.session_service)

    async def fechar(self) -> None:
        await self.runner.close()
        await self.session_service.db_engine.dispose()

    async def _obter_sessao(self, session_id: str) -> Session:
        session = await self.session_service.get_session(
            app_name=aurora_app.name, user_id=USER_ID, session_id=session_id
        )
        if session is None:
            raise SessaoNaoEncontrada(session_id)
        return session

    async def criar_sessao(self, apartamento: str) -> str:
        apartamento = str(apartamento).strip()
        if not await repositorio.apartamento_existe(apartamento):
            raise ApartamentoInvalido(apartamento)
        session = await self.session_service.create_session(
            app_name=aurora_app.name,
            user_id=USER_ID,
            state={CHAVE_APARTAMENTO: apartamento},
        )
        return session.id

    async def _executar(self, session_id: str, mensagem: types.Content) -> dict:
        textos = []
        async for ev in self.runner.run_async(
            user_id=USER_ID, session_id=session_id, new_message=mensagem
        ):
            if texto := _texto_do_evento(ev):
                textos.append(texto)
        session = await self._obter_sessao(session_id)
        pendentes = await _enriquecer(_confirmacoes_pendentes(session))
        return {"resposta": "\n".join(textos).strip(), "confirmacoes_pendentes": pendentes}

    async def enviar_mensagem(self, session_id: str, texto: str) -> dict:
        await self._obter_sessao(session_id)
        mensagem = types.Content(role="user", parts=[types.Part(text=texto)])
        return await self._executar(session_id, mensagem)

    async def responder_confirmacao(
        self, session_id: str, confirmacao_id: str, confirmado: bool
    ) -> dict:
        session = await self._obter_sessao(session_id)
        pendentes = {p["id"] for p in _confirmacoes_pendentes(session)}
        if confirmacao_id not in pendentes:
            raise ConfirmacaoNaoPendente(confirmacao_id)
        # O Runner acha a chamada pelo id da resposta, usa o invocation_id dela
        # e roteia para o agente autor do pedido (o especialista), que
        # reexecuta a tool original com tool_context.tool_confirmation.
        mensagem = types.Content(
            role="user",
            parts=[
                types.Part(
                    function_response=types.FunctionResponse(
                        id=confirmacao_id,
                        name=NOME_CONFIRMACAO,
                        response={"confirmed": bool(confirmado)},
                    )
                )
            ],
        )
        return await self._executar(session_id, mensagem)

    async def confirmacoes_pendentes(self, session_id: str) -> list[dict]:
        session = await self._obter_sessao(session_id)
        return await _enriquecer(_confirmacoes_pendentes(session))

    async def listar_eventos(self, session_id: str) -> list[dict]:
        session = await self._obter_sessao(session_id)
        return [
            ev.model_dump(mode="json", by_alias=True, exclude_none=True)
            for ev in session.events
        ]
