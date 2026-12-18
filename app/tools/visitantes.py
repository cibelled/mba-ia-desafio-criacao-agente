"""Tools de visitantes.

Garantia 1: autorizar visitante libera acesso ao prédio (regra de negócio 3),
então sempre pede confirmação (`require_confirmation=True`) e a função ainda
confere a aprovação antes de gravar.
"""

from google.adk.tools import FunctionTool, ToolContext

from app import repositorio
from app.tools._sessao import (
    ERRO_SEM_APARTAMENTO,
    apartamento_da_sessao,
    confirmado_pelo_sistema,
)


async def meus_visitantes(tool_context: ToolContext) -> dict:
    """Lista os visitantes autorizados do apartamento do morador desta conversa."""
    apartamento = apartamento_da_sessao(tool_context)
    if apartamento is None:
        return ERRO_SEM_APARTAMENTO
    return {"visitantes": await repositorio.listar_visitantes(apartamento)}


async def autorizar_visitante(nome: str, data: str, tool_context: ToolContext) -> dict:
    """Autoriza a entrada de um visitante no prédio para o apartamento do morador.

    Args:
      nome: nome completo do visitante.
      data: data da visita no formato AAAA-MM-DD.

    Libera acesso ao prédio, então só é executada depois que o morador aprova
    pelo sistema de confirmações do aplicativo.
    """
    apartamento = apartamento_da_sessao(tool_context)
    if apartamento is None:
        return ERRO_SEM_APARTAMENTO

    # Defesa em profundidade: nunca libera acesso sem a aprovação do sistema.
    if not confirmado_pelo_sistema(tool_context):
        return {
            "status": "aguardando_confirmacao",
            "mensagem": "A autorização de visitante precisa ser aprovada pelo sistema.",
        }

    resultado = await repositorio.autorizar_visitante(apartamento, nome, data)
    if resultado["status"] == "data_invalida":
        resultado["mensagem"] = f"Data '{data}' inválida. Use o formato AAAA-MM-DD."
    return resultado


TOOLS_VISITANTES = [
    FunctionTool(meus_visitantes),
    FunctionTool(autorizar_visitante, require_confirmation=True),
]
