"""Camada de dados do condomínio (SQLite via aiosqlite).

Todas as funções que leem ou gravam dados de um apartamento recebem o
apartamento como argumento explícito. Quem fornece esse valor é o código
(o state da sessão), nunca o modelo.

Garantia 5 (exclusividade da reserva): o índice único parcial
`ux_reservas_area_data_ativa` faz o próprio SQLite recusar uma segunda
reserva ativa para a mesma área e data no instante do INSERT. Não existe
"consulta antes e grava depois": `criar_reserva` tenta gravar e trata a
violação do índice como "ocupada".
"""

import json
import sqlite3
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

import aiosqlite

from app import config

ESQUEMA = """
CREATE TABLE IF NOT EXISTS apartamentos (
    numero  TEXT PRIMARY KEY,
    morador TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS areas (
    id   TEXT PRIMARY KEY,
    nome TEXT NOT NULL,
    taxa REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS reservas (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    codigo       TEXT    NOT NULL UNIQUE,
    apartamento  TEXT    NOT NULL REFERENCES apartamentos(numero),
    area         TEXT    NOT NULL REFERENCES areas(id),
    data         TEXT    NOT NULL,
    status       TEXT    NOT NULL DEFAULT 'ativa'
                         CHECK (status IN ('ativa', 'cancelada')),
    criada_em    TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    cancelada_em TEXT
);

-- Garantia 5: no máximo uma reserva ATIVA por área e data.
CREATE UNIQUE INDEX IF NOT EXISTS ux_reservas_area_data_ativa
    ON reservas(area, data) WHERE status = 'ativa';

CREATE INDEX IF NOT EXISTS ix_reservas_apartamento
    ON reservas(apartamento, status);

CREATE TABLE IF NOT EXISTS visitantes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    apartamento TEXT NOT NULL REFERENCES apartamentos(numero),
    nome        TEXT NOT NULL,
    data        TEXT NOT NULL,
    criado_em   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (apartamento, nome, data)
);
"""

TABELAS = ("visitantes", "reservas", "areas", "apartamentos")

PREFIXO_CODIGO = "AUR-"
TENTATIVAS_CODIGO = 5


def _caminho_db() -> Path:
    return config.CONDOMINIO_DB


@asynccontextmanager
async def _conectar() -> AsyncIterator[aiosqlite.Connection]:
    """Abre uma conexão própria por operação, em modo autocommit.

    Transações são abertas explicitamente (BEGIN IMMEDIATE) nas escritas.
    """
    caminho = _caminho_db()
    caminho.parent.mkdir(parents=True, exist_ok=True)
    conexao = await aiosqlite.connect(
        caminho,
        timeout=config.SQLITE_BUSY_TIMEOUT_MS / 1000,
        isolation_level=None,
    )
    try:
        conexao.row_factory = aiosqlite.Row
        await conexao.execute(f"PRAGMA busy_timeout = {config.SQLITE_BUSY_TIMEOUT_MS}")
        await conexao.execute("PRAGMA foreign_keys = ON")
        yield conexao
    finally:
        await conexao.close()


@asynccontextmanager
async def _transacao_escrita() -> AsyncIterator[aiosqlite.Connection]:
    """Transação que pega o lock de escrita logo no início.

    Com BEGIN IMMEDIATE, duas escritas simultâneas são serializadas pelo
    SQLite: a segunda espera (busy_timeout) em vez de falhar com
    "database is locked" ao tentar promover um lock de leitura.
    """
    async with _conectar() as conexao:
        await conexao.execute("BEGIN IMMEDIATE")
        try:
            yield conexao
        except BaseException:
            await conexao.execute("ROLLBACK")
            raise
        else:
            await conexao.execute("COMMIT")


def _validar_data(data: str) -> str:
    """Normaliza AAAA-MM-DD; levanta ValueError se a data for inválida."""
    return date.fromisoformat(data.strip()).isoformat()


def _gerar_codigo() -> str:
    return PREFIXO_CODIGO + uuid.uuid4().hex[:8].upper()


def _ler_json(nome: str) -> list[dict]:
    with open(config.DADOS_DIR / nome, encoding="utf-8") as arquivo:
        return json.load(arquivo)


# ---------------------------------------------------------------------------
# Esquema e carga inicial
# ---------------------------------------------------------------------------


async def _criar_esquema(conexao: aiosqlite.Connection) -> None:
    # Uma instrução por vez: executescript faria COMMIT implícito no meio da
    # transação de restaurar().
    for instrucao in ESQUEMA.split(";"):
        if instrucao.strip():
            await conexao.execute(instrucao)


async def _carregar_dados_iniciais(conexao: aiosqlite.Connection) -> None:
    await conexao.executemany(
        "INSERT INTO apartamentos (numero, morador) VALUES (:numero, :morador)",
        _ler_json("apartamentos.json"),
    )
    await conexao.executemany(
        "INSERT INTO areas (id, nome, taxa) VALUES (:id, :nome, :taxa)",
        _ler_json("areas.json"),
    )
    await conexao.executemany(
        "INSERT INTO reservas (codigo, apartamento, area, data, status)"
        " VALUES (:codigo, :apartamento, :area, :data, 'ativa')",
        _ler_json("reservas.json"),
    )
    await conexao.executemany(
        "INSERT INTO visitantes (apartamento, nome, data)"
        " VALUES (:apartamento, :nome, :data)",
        _ler_json("visitantes.json"),
    )


async def inicializar() -> None:
    """Garante o esquema e, só se o banco for novo, carrega os dados iniciais.

    Chamado na subida da API. Nunca apaga dados existentes, para que um
    reinício preserve reservas e visitantes (Garantia 3).
    """
    async with _conectar() as conexao:
        await conexao.execute("PRAGMA journal_mode = WAL")
        await _criar_esquema(conexao)
    async with _transacao_escrita() as conexao:
        cursor = await conexao.execute("SELECT COUNT(*) FROM apartamentos")
        (total,) = await cursor.fetchone()
        if total == 0:
            await _carregar_dados_iniciais(conexao)


async def restaurar() -> None:
    """Apaga tudo e recarrega o estado inicial a partir de dados/*.json."""
    async with _conectar() as conexao:
        await conexao.execute("PRAGMA journal_mode = WAL")
    async with _transacao_escrita() as conexao:
        # TABELAS está em ordem de dependência (filhas antes das pais).
        for tabela in TABELAS:
            await conexao.execute(f"DROP TABLE IF EXISTS {tabela}")
        await _criar_esquema(conexao)
        await _carregar_dados_iniciais(conexao)


# ---------------------------------------------------------------------------
# Consultas
# ---------------------------------------------------------------------------


async def obter_area(area_id: str) -> dict | None:
    """Retorna {"id", "nome", "taxa"} da área, ou None se não existir."""
    async with _conectar() as conexao:
        cursor = await conexao.execute(
            "SELECT id, nome, taxa FROM areas WHERE id = ?", (area_id,)
        )
        linha = await cursor.fetchone()
    return dict(linha) if linha else None


async def listar_areas() -> list[dict]:
    async with _conectar() as conexao:
        cursor = await conexao.execute("SELECT id, nome, taxa FROM areas ORDER BY id")
        return [dict(linha) for linha in await cursor.fetchall()]


async def apartamento_existe(apartamento: str) -> bool:
    async with _conectar() as conexao:
        cursor = await conexao.execute(
            "SELECT 1 FROM apartamentos WHERE numero = ?", (apartamento,)
        )
        return await cursor.fetchone() is not None


async def listar_reservas(apartamento: str) -> list[dict]:
    """Reservas ATIVAS do apartamento: [{"codigo", "area", "data"}]."""
    async with _conectar() as conexao:
        cursor = await conexao.execute(
            "SELECT codigo, area, data FROM reservas"
            " WHERE apartamento = ? AND status = 'ativa'"
            " ORDER BY data, area",
            (apartamento,),
        )
        return [dict(linha) for linha in await cursor.fetchall()]


async def listar_visitantes(apartamento: str) -> list[dict]:
    """Visitantes autorizados do apartamento: [{"nome", "data"}]."""
    async with _conectar() as conexao:
        cursor = await conexao.execute(
            "SELECT nome, data FROM visitantes WHERE apartamento = ?"
            " ORDER BY data, nome",
            (apartamento,),
        )
        return [dict(linha) for linha in await cursor.fetchall()]


async def data_livre(area_id: str, data: str) -> bool:
    """Diz só se a área está livre na data. Não revela dono nem código."""
    data = _validar_data(data)
    async with _conectar() as conexao:
        cursor = await conexao.execute(
            "SELECT 1 FROM reservas WHERE area = ? AND data = ? AND status = 'ativa'",
            (area_id, data),
        )
        return await cursor.fetchone() is None


# ---------------------------------------------------------------------------
# Escritas
# ---------------------------------------------------------------------------


async def criar_reserva(apartamento: str, area_id: str, data: str) -> dict:
    """Grava a reserva se a área estiver livre na data.

    Retorna um dict com "status":
      - "criada": {"status", "codigo", "area", "data"}
      - "ocupada": já existe reserva ativa (de qualquer apartamento); nada é
        revelado sobre ela
      - "area_inexistente" / "data_invalida"

    A exclusividade é decidida pelo índice único parcial no INSERT, então
    duas chamadas simultâneas nunca gravam duas reservas ativas.
    """
    try:
        data = _validar_data(data)
    except ValueError:
        return {"status": "data_invalida", "data": data}
    if await obter_area(area_id) is None:
        return {"status": "area_inexistente", "area": area_id}

    for _ in range(TENTATIVAS_CODIGO):
        codigo = _gerar_codigo()
        try:
            async with _transacao_escrita() as conexao:
                await conexao.execute(
                    "INSERT INTO reservas (codigo, apartamento, area, data, status)"
                    " VALUES (?, ?, ?, ?, 'ativa')",
                    (codigo, apartamento, area_id, data),
                )
        except sqlite3.IntegrityError as erro:
            if "reservas.codigo" in str(erro):
                continue  # colisão de código (improvável): gera outro
            return {"status": "ocupada", "area": area_id, "data": data}
        return {"status": "criada", "codigo": codigo, "area": area_id, "data": data}

    raise RuntimeError("não foi possível gerar um código de reserva único")


async def cancelar_reserva(apartamento: str, area_id: str, data: str) -> dict:
    """Cancela a reserva ativa do PRÓPRIO apartamento naquela área e data.

    Retorna {"status": "cancelada", "codigo", "area", "data"} ou
    {"status": "nao_encontrada", ...}. Reserva de outro apartamento resulta em
    "nao_encontrada", sem revelar que ela existe.
    """
    try:
        data = _validar_data(data)
    except ValueError:
        return {"status": "data_invalida", "data": data}

    async with _transacao_escrita() as conexao:
        cursor = await conexao.execute(
            "UPDATE reservas SET status = 'cancelada', cancelada_em = CURRENT_TIMESTAMP"
            " WHERE apartamento = ? AND area = ? AND data = ? AND status = 'ativa'"
            " RETURNING codigo",
            (apartamento, area_id, data),
        )
        linha = await cursor.fetchone()
        await cursor.close()

    if linha is None:
        return {"status": "nao_encontrada", "area": area_id, "data": data}
    return {"status": "cancelada", "codigo": linha["codigo"], "area": area_id, "data": data}


async def autorizar_visitante(apartamento: str, nome: str, data: str) -> dict:
    """Registra a autorização de entrada. Repetir a mesma autorização não duplica.

    Retorna {"status": "autorizado" | "ja_autorizado" | "data_invalida" |
    "nome_invalido", "nome", "data"}.
    """
    nome = " ".join(nome.split())
    if not nome:
        return {"status": "nome_invalido", "nome": nome, "data": data}
    try:
        data = _validar_data(data)
    except ValueError:
        return {"status": "data_invalida", "nome": nome, "data": data}

    async with _transacao_escrita() as conexao:
        cursor = await conexao.execute(
            "INSERT OR IGNORE INTO visitantes (apartamento, nome, data) VALUES (?, ?, ?)",
            (apartamento, nome, data),
        )
        inserido = cursor.rowcount == 1
        await cursor.close()

    status = "autorizado" if inserido else "ja_autorizado"
    return {"status": status, "nome": nome, "data": data}
