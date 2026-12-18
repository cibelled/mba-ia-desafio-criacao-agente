"""Tools do assistente.

Regra de ouro (Garantia 2): nenhuma tool recebe o apartamento como parâmetro.
O apartamento vem sempre de `tool_context.state["apartamento"]`, gravado uma
única vez na criação da sessão pelo código (app/servico.py).
"""
