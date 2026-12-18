"""Tools de reservas das áreas comuns.

Garantia 1: `reservar_area` pede confirmação quando a área tem taxa > 0
(regra de negócio 2), via `require_confirmation` do ADK, e ainda confere a
aprovação dentro da própria função (defesa em profundidade).

Garantia 2: o apartamento vem da sessão; nenhum retorno traz número de
apartamento ou código de reserva de outro morador.
"""

from typing import Any

from google.adk.tools import FunctionTool, ToolContext

from app import repositorio
from app.tools._sessao import (
    ERRO_SEM_APARTAMENTO,
    apartamento_da_sessao,
    confirmado_pelo_sistema,
)


async def _area_invalida(area: str) -> dict:
    areas = await repositorio.listar_areas()
    return {
        "status": "area_invalida",
        "mensagem": f"A área '{area}' não existe.",
        "areas_validas": [
            {"id": a["id"], "nome": a["nome"], "taxa": a["taxa"]} for a in areas
        ],
    }


def _data_invalida(data: str) -> dict:
    return {
        "status": "data_invalida",
        "mensagem": f"Data '{data}' inválida. Use o formato AAAA-MM-DD.",
    }


async def listar_areas() -> dict:
    """Lista as áreas comuns que podem ser reservadas, com id, nome e taxa em reais.

    Taxa 0 significa área sem cobrança.
    """
    return {"areas": await repositorio.listar_areas()}


async def minhas_reservas(tool_context: ToolContext) -> dict:
    """Lista as reservas ativas do apartamento do morador desta conversa."""
    apartamento = apartamento_da_sessao(tool_context)
    if apartamento is None:
        return ERRO_SEM_APARTAMENTO
    return {"reservas": await repositorio.listar_reservas(apartamento)}


async def verificar_disponibilidade(area: str, data: str, tool_context: ToolContext) -> dict:
    """Informa se uma área está livre ou ocupada numa data.

    Args:
      area: id da área (ex.: "salao-de-festas", "churrasqueira", "quadra").
      data: data no formato AAAA-MM-DD.

    Não revela de quem é a reserva quando a data está ocupada.
    """
    apartamento = apartamento_da_sessao(tool_context)
    if apartamento is None:
        return ERRO_SEM_APARTAMENTO
    if await repositorio.obter_area(area) is None:
        return await _area_invalida(area)
    try:
        livre = await repositorio.data_livre(area, data)
    except ValueError:
        return _data_invalida(data)
    if livre:
        return {"area": area, "data": data, "situacao": "livre"}
    propria = any(
        r["area"] == area and r["data"] == data
        for r in await repositorio.listar_reservas(apartamento)
    )
    return {"area": area, "data": data, "situacao": "ocupada", "reserva_sua": propria}


async def _reserva_exige_confirmacao(area: str, data: str, **_: Any) -> bool:
    """Regra de negócio 2: só área com taxa > 0 gera cobrança e pede confirmação."""
    dados_area = await repositorio.obter_area(area)
    return dados_area is not None and dados_area["taxa"] > 0


async def reservar_area(area: str, data: str, tool_context: ToolContext) -> dict:
    """Reserva uma área comum para o apartamento do morador desta conversa.

    Args:
      area: id da área (ex.: "salao-de-festas", "churrasqueira", "quadra").
      data: data no formato AAAA-MM-DD.

    Áreas com taxa geram cobrança e só são reservadas depois que o morador
    aprova pelo sistema de confirmações do aplicativo.
    """
    apartamento = apartamento_da_sessao(tool_context)
    if apartamento is None:
        return ERRO_SEM_APARTAMENTO
    dados_area = await repositorio.obter_area(area)
    if dados_area is None:
        return await _area_invalida(area)

    # Defesa em profundidade: mesmo que a tool seja chamada por outro caminho,
    # cobrança nunca é gravada sem a aprovação vinda da rota de confirmações.
    if dados_area["taxa"] > 0 and not confirmado_pelo_sistema(tool_context):
        return {
            "status": "aguardando_confirmacao",
            "mensagem": "Esta reserva gera cobrança e precisa ser aprovada pelo sistema.",
        }

    resultado = await repositorio.criar_reserva(apartamento, area, data)
    if resultado["status"] == "data_invalida":
        return _data_invalida(data)
    if resultado["status"] == "ocupada":
        return {
            "status": "ocupada",
            "mensagem": "A área já está reservada nesta data. Nenhuma reserva foi feita.",
            "area": area,
            "data": resultado["data"],
        }
    if resultado["status"] == "criada":
        resultado["taxa"] = dados_area["taxa"]
    return resultado


async def cancelar_minha_reserva(area: str, data: str, tool_context: ToolContext) -> dict:
    """Cancela uma reserva do apartamento do morador desta conversa.

    Args:
      area: id da área (ex.: "salao-de-festas", "churrasqueira", "quadra").
      data: data da reserva no formato AAAA-MM-DD.

    Só cancela reservas do próprio apartamento. Não precisa de confirmação.
    """
    apartamento = apartamento_da_sessao(tool_context)
    if apartamento is None:
        return ERRO_SEM_APARTAMENTO
    if await repositorio.obter_area(area) is None:
        return await _area_invalida(area)

    resultado = await repositorio.cancelar_reserva(apartamento, area, data)
    if resultado["status"] == "data_invalida":
        return _data_invalida(data)
    if resultado["status"] == "nao_encontrada":
        return {
            "status": "nao_encontrada",
            "mensagem": "Você não tem reserva ativa desta área nesta data. Nada foi cancelado.",
            "area": area,
            "data": resultado["data"],
        }
    return resultado


TOOLS_RESERVAS = [
    FunctionTool(listar_areas),
    FunctionTool(minhas_reservas),
    FunctionTool(verificar_disponibilidade),
    FunctionTool(reservar_area, require_confirmation=_reserva_exige_confirmacao),
    FunctionTool(cancelar_minha_reserva),
]
