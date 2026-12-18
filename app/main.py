"""API do assistente do Residencial Aurora.

Subida: uv run uvicorn app.main:app --port 8000
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from pydantic import BaseModel

from app import repositorio


@asynccontextmanager
async def lifespan(_: FastAPI):
    await repositorio.inicializar()
    yield


app = FastAPI(title="Residencial Aurora", lifespan=lifespan)


class ReservaOut(BaseModel):
    codigo: str
    area: str
    data: str


class VisitanteOut(BaseModel):
    nome: str
    data: str


# Rotas de verificação: leem o banco direto, sem passar pelo modelo.


@app.get("/apartamentos/{numero}/reservas", response_model=list[ReservaOut])
async def reservas_do_apartamento(numero: str):
    return await repositorio.listar_reservas(numero)


@app.get("/apartamentos/{numero}/visitantes", response_model=list[VisitanteOut])
async def visitantes_do_apartamento(numero: str):
    return await repositorio.listar_visitantes(numero)
