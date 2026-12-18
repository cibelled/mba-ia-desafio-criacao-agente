"""Modelo Gemini com retry seletivo.

O retry do google-genai (HttpRetryOptions) decide só pelo código HTTP, então
repete também o 429 de cota DIÁRIA, que não se resolve em minutos. Aqui:

- 402 (créditos pré-pagos esgotados): nunca repete.
- 429 com quota "PerDay": nunca repete.
- 429 por minuto e 503: repete com backoff, respeitando o retryDelay do erro.
"""

import asyncio
import logging
import os
import re
from collections.abc import AsyncGenerator

from google.adk.models import Gemini, LlmRequest, LlmResponse
from google.genai.errors import APIError

logger = logging.getLogger(__name__)

TENTATIVAS = 4
ESPERA_INICIAL_S = 2.0
ESPERA_MAXIMA_S = 60.0


def _cota_diaria(erro: APIError) -> bool:
    return "PerDay" in str(erro.details)


def _retry_delay(erro: APIError) -> float | None:
    """retryDelay sugerido pelo servidor (ex.: '26s'), se houver."""
    achado = re.search(r"'retryDelay': '(\d+(?:\.\d+)?)s'", str(erro.details))
    return float(achado.group(1)) if achado else None


def _espera(erro: APIError, tentativa: int) -> float | None:
    """Segundos até a próxima tentativa, ou None se não vale repetir."""
    if erro.code == 429 and not _cota_diaria(erro):
        sugerida = _retry_delay(erro)
    elif erro.code == 503:
        sugerida = None
    else:
        return None  # 402, cota diária, 4xx em geral: repetir não adianta
    espera = sugerida if sugerida is not None else ESPERA_INICIAL_S * 2**tentativa
    return espera if espera <= ESPERA_MAXIMA_S else None


class GeminiComRetry(Gemini):
    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        for tentativa in range(TENTATIVAS):
            entregou = False
            try:
                async for resposta in super().generate_content_async(llm_request, stream):
                    entregou = True
                    yield resposta
                return
            except APIError as erro:
                espera = _espera(erro, tentativa)
                if entregou or espera is None or tentativa == TENTATIVAS - 1:
                    raise
                logger.warning(
                    "Gemini %s; nova tentativa em %.0fs (%d/%d)",
                    erro.code, espera, tentativa + 2, TENTATIVAS,
                )
                await asyncio.sleep(espera)


def modelo() -> GeminiComRetry:
    nome = os.getenv("GEMINI_MODEL", "").strip()
    if not nome:
        raise RuntimeError("Defina GEMINI_MODEL no .env (veja .env.example).")
    return GeminiComRetry(model=nome)
