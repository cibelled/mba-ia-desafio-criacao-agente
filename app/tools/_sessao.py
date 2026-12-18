"""Acesso ao apartamento da sessão a partir das tools."""

from google.adk.tools import ToolContext

CHAVE_APARTAMENTO = "apartamento"

ERRO_SEM_APARTAMENTO = {
    "status": "erro",
    "mensagem": "Sessão sem apartamento definido. Não é possível continuar.",
}


def apartamento_da_sessao(tool_context: ToolContext) -> str | None:
    """Apartamento do morador autenticado, definido na criação da sessão.

    É a única fonte do apartamento para as tools: nada que o modelo escreva
    ou escolha chega aqui.
    """
    apartamento = tool_context.state.get(CHAVE_APARTAMENTO)
    return str(apartamento) if apartamento else None


def confirmado_pelo_sistema(tool_context: ToolContext) -> bool:
    """True só quando o morador aprovou esta chamada pela rota de confirmações."""
    confirmacao = tool_context.tool_confirmation
    return confirmacao is not None and confirmacao.confirmed is True
