"""Tools de consulta ao regulamento interno (Garantia 4).

O regulamento é recortado pelos cabeçalhos "## Capítulo": as tools devolvem
só os títulos ou um único capítulo, nunca o arquivo inteiro. Elas são usadas
apenas pelo especialista de regulamento, que roda como AgentTool numa sessão
própria e descartável: o texto do capítulo não entra nos eventos da sessão
do morador.
"""

import re
from functools import lru_cache

from google.adk.tools import FunctionTool

from app import config

ARQUIVO_REGULAMENTO = config.DADOS_DIR / "regulamento.md"
_CABECALHO = re.compile(r"^## (Capítulo [IVXLC]+: .+)$", re.MULTILINE)


@lru_cache(maxsize=1)
def _capitulos() -> tuple[tuple[str, str], ...]:
    """((titulo, texto), ...) na ordem do arquivo; o índice + 1 é o número."""
    texto = ARQUIVO_REGULAMENTO.read_text(encoding="utf-8")
    cabecalhos = list(_CABECALHO.finditer(texto))
    capitulos = []
    for i, cabecalho in enumerate(cabecalhos):
        fim = cabecalhos[i + 1].start() if i + 1 < len(cabecalhos) else len(texto)
        capitulos.append((cabecalho.group(1), texto[cabecalho.end():fim].strip()))
    return tuple(capitulos)


def listar_capitulos() -> dict:
    """Lista o número e o título de cada capítulo do regulamento interno."""
    return {
        "capitulos": [
            {"numero": i, "titulo": titulo}
            for i, (titulo, _) in enumerate(_capitulos(), start=1)
        ]
    }


def ler_capitulo(numero: int) -> dict:
    """Devolve o texto completo de UM capítulo do regulamento.

    Args:
      numero: número do capítulo (1 = Capítulo I, 4 = Capítulo IV, ...),
        conforme listar_capitulos.
    """
    capitulos = _capitulos()
    if not 1 <= numero <= len(capitulos):
        return {
            "status": "capitulo_inexistente",
            "mensagem": f"Use um número de 1 a {len(capitulos)}.",
        }
    titulo, texto = capitulos[numero - 1]
    return {"numero": numero, "titulo": titulo, "texto": texto}


TOOLS_REGULAMENTO = [FunctionTool(listar_capitulos), FunctionTool(ler_capitulo)]
