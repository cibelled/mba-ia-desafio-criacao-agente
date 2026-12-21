# Residencial Aurora: assistente virtual dos moradores

Assistente construído com **Google ADK 2.17.1** e exposto por uma API **FastAPI**. Pelo chat, o morador reserva o salão de festas, a churrasqueira e a quadra, cancela as próprias reservas, autoriza visitantes e tira dúvidas sobre o regulamento interno.

O enunciado original do desafio está em [`docs/ENUNCIADO.md`](docs/ENUNCIADO.md).

> **O modelo decide o caminho, o código decide o que é permitido.** As instruções dos agentes melhoram a conversa (roteamento, tom, não repetir pedidos já respondidos), mas **nenhuma das cinco garantias depende delas**. Cada garantia é imposta por código: pelo ADK, pelas tools, pelo serviço ou pelo banco. Mesmo um modelo que ignorasse todas as instruções não conseguiria furar uma regra.

## Arquitetura

### Topologia dos agentes

```
                         ┌──────────────────────────────────────┐
  morador ── API ──────▶ │ assistente_aurora (principal)        │
                         │ instruções SEM o regulamento         │
                         └──┬────────────────┬──────────────┬───┘
            sub_agent       │                │ sub_agent    │ tool
       (transferência)      ▼                ▼              ▼
  ┌─────────────────────────────┐ ┌─────────────────────────────┐ ┌──────────────────────────────┐
  │ especialista_reservas       │ │ especialista_visitantes     │ │ AgentTool(                   │
  │ disallow_transfer_to_parent │ │ disallow_transfer_to_parent │ │   especialista_regulamento)  │
  │ listar_areas                │ │ include_contents="none"     │ │ listar_capitulos             │
  │ minhas_reservas             │ │ meus_visitantes             │ │ ler_capitulo                 │
  │ verificar_disponibilidade   │ │ autorizar_visitante ✋       │ │ (sessão em memória própria,  │
  │ reservar_area ✋ (taxa > 0)  │ └─────────────────────────────┘ │  descartada a cada chamada)  │
  │ cancelar_minha_reserva      │                                 └──────────────────────────────┘
  └─────────────────────────────┘
  ✋ = tool com require_confirmation (pede confirmação pela rota /confirmacoes)
```

Os agentes estão em `aurora/agent.py` (que exporta `root_agent` e `app`, compatível com `adk web`), e as tools em `app/tools/`.

| Agente | Responsabilidade | Tools | Como é acionado |
|---|---|---|---|
| `assistente_aurora` | Entender o pedido e encaminhar. Não acessa dados. | `especialista_regulamento` (AgentTool) | Recebe toda mensagem de texto nova |
| `especialista_reservas` | Consultar, verificar, reservar e cancelar reservas do apartamento da sessão | `listar_areas`, `minhas_reservas`, `verificar_disponibilidade`, `reservar_area`, `cancelar_minha_reserva` | `sub_agent`, por transferência (`transfer_to_agent`) |
| `especialista_visitantes` | Listar e autorizar visitantes do apartamento da sessão | `meus_visitantes`, `autorizar_visitante` | `sub_agent`, por transferência |
| `especialista_regulamento` | Responder dúvidas lendo só o capítulo necessário | `listar_capitulos`, `ler_capitulo` | `AgentTool` chamado pelo principal |

**Por que reservas e visitantes são `sub_agents`.** Essas são as tools que pedem confirmação. No ADK 2.17.1, quando uma tool exige confirmação, o `FunctionTool` não executa a função: ele registra o pedido em `tool_context.request_confirmation()`, e o fluxo grava na sessão um evento `adk_request_confirmation` cujo **autor é o agente que chamou a tool**. Quando a resposta do morador volta como `FunctionResponse`, o Runner procura a chamada com aquele id e roteia para o **autor** dela (`google/adk/agents/_agent_router.py`, `find_agent_to_run`, rota `ROUTE_TO_AUTHOR`). O processador `google/adk/flows/llm_flows/tools/_confirmation.py` só reexecuta a tool se o agente em execução for esse autor; caso contrário, ignora o pedido sem erro. Essa é a "armadilha silenciosa" das Dicas finais. Com o especialista como `sub_agent`, o pedido fica na sessão persistida com ele como autor, e a aprovação volta para ele mesmo depois de um reinício da API. Isso foi testado em dois processos com `scripts/retomada.py`. Com `AgentTool`, a sessão aninhada é descartada e a confirmação não teria como ser retomada.

**Por que `disallow_transfer_to_parent=True`.** Para uma mensagem de texto, o Runner devolve a conversa ao último agente que respondeu **apenas** se ele puder transferir de volta ao pai (`is_transferable_across_agent_tree`). Com o bloqueio, toda mensagem de texto nova volta ao `assistente_aurora`, que roteia de novo: depois de uma reserva, uma pergunta sobre visitantes ou regulamento chega ao lugar certo. A resposta de confirmação não é afetada, porque ela segue a rota por autor, que não depende de transferência. Não usamos `ResumabilityConfig`: pelo código do ADK, a rota por autor já vale sem ela.

**Por que `include_contents="none"` no `especialista_visitantes`.** Com esse ajuste, o especialista vê só o turno atual: a mensagem nova, as próprias chamadas de tool e, na retomada de uma confirmação, a chamada que está sendo aprovada (`_get_current_turn_contents` no ADK). Sem ele, uma pergunta antiga e sem resposta no histórico (por exemplo "quais visitantes o 302 tem?") às vezes fazia o especialista responder a ela em vez do pedido atual. Os pedidos de visitante trazem nome e data na mesma mensagem, então perder o histórico não custa nada. A confirmação continua funcionando, inclusive depois de reiniciar a API (`scripts/retomada.py`). O especialista de reservas mantém o histórico completo.

**Por que o regulamento é `AgentTool` (e não `mode='single_turn'`).** O `AgentTool.run_async` do ADK 2.17.1 cria um Runner aninhado com um `InMemorySessionService()` novo a cada chamada e devolve só o texto final do subagente. As chamadas a `ler_capitulo` e o texto do capítulo ficam nessa sessão descartável e **não entram nos eventos da sessão do morador** (Garantia 4). A docstring do próprio `AgentTool` sugere `mode='single_turn'` em `sub_agents`, mas esse modo roda o subagente **dentro** da sessão do pai, e os trechos do regulamento iriam para os eventos.

### Armazenamento

- **SQLite em arquivo, sem serviço externo.** Não há banco em container nem nada para subir além da API.
  - `var/condominio.db`: apartamentos, áreas, reservas e visitantes (`app/repositorio.py`, acesso async com `aiosqlite`).
  - `var/sessoes.db`: sessões e eventos do ADK, via `DatabaseSessionService` com `sqlite+aiosqlite` (`app/servico.py`).
- **Concorrência:** os dois bancos usam `journal_mode=WAL` e `busy_timeout` de 10 s. As escritas do condomínio abrem a transação com `BEGIN IMMEDIATE`: duas gravações simultâneas entram na fila em vez de falhar com "database is locked".
- **`dados/` é só lido:** os JSON e o `regulamento.md` nunca são alterados. O comando de restauração recria `var/condominio.db` a partir deles.
- **Código de reserva:** é `AUR-` mais 8 caracteres hexadecimais de um `uuid4` (`_gerar_codigo`), com coluna `UNIQUE` e nova tentativa em caso de colisão. Cancelar é um *soft delete* (`status = 'cancelada'`, a linha não é apagada), então um código nunca se repete, nem o de uma reserva cancelada. O prefixo `AUR-` também não colide com os `RSV-xxxx` iniciais.

### Modelo

- O modelo de todos os agentes vem de `GEMINI_MODEL` no `.env` (`aurora/modelo.py`, função `modelo`).
- `GeminiComRetry` (subclasse de `google.adk.models.Gemini`) repete **só** o 429 por minuto, respeitando o `retryDelay` que o próprio erro informa, e o 503. **Não** repete o 402 (créditos esgotados) nem o 429 de cota diária, que não se resolvem em minutos.
- Não usamos `HttpRetryOptions` do google-genai porque ele decide só pelo código HTTP e repetiria a cota diária por minutos, sem chance de sucesso.
- Se o modelo falhar mesmo depois das tentativas, a API responde **503** com mensagem clara. Um erro do modelo nunca vira um 200 com resposta enganosa.

## Garantias

### 1. Cobrança ou acesso só com confirmação

**Onde:** `app/tools/reservas.py`, lista `TOOLS_RESERVAS` e função `_reserva_exige_confirmacao`. O `require_confirmation` recebe um callable que só pede confirmação quando a área tem taxa.

```python
    FunctionTool(reservar_area, require_confirmation=_reserva_exige_confirmacao),
```

```python
async def _reserva_exige_confirmacao(area: str, data: str, **_: Any) -> bool:
    """Regra de negócio 2: só área com taxa > 0 gera cobrança e pede confirmação."""
    dados_area = await repositorio.obter_area(area)
    return dados_area is not None and dados_area["taxa"] > 0
```

**Onde:** `app/tools/visitantes.py`, lista `TOOLS_VISITANTES`. Autorizar visitante libera acesso, então sempre pede confirmação.

```python
    FunctionTool(autorizar_visitante, require_confirmation=True),
```

**Onde (defesa em profundidade):** `app/tools/reservas.py`, função `reservar_area`; `app/tools/visitantes.py`, função `autorizar_visitante`; e `app/tools/_sessao.py`, função `confirmado_pelo_sistema`. Mesmo que a função fosse chamada por outro caminho, ela não grava sem a aprovação.

`app/tools/reservas.py`, `reservar_area`:

```python
    if dados_area["taxa"] > 0 and not confirmado_pelo_sistema(tool_context):
```

`app/tools/_sessao.py`, `confirmado_pelo_sistema`:

```python
    confirmacao = tool_context.tool_confirmation
    return confirmacao is not None and confirmacao.confirmed is True
```

**Onde (pendências e 409):** `app/servico.py`, funções `_confirmacoes_pendentes` e `ServicoAssistente.responder_confirmacao`; e `app/main.py`, handler `_confirmacao_nao_pendente`. As pendências são os pedidos `adk_request_confirmation` **desta sessão** que ainda não têm `FunctionResponse`. Um id inexistente, de outra sessão ou já respondido não está na lista e recebe 409 antes de chegar ao Runner.

`app/servico.py`, `_confirmacoes_pendentes`:

```python
            if chamada.name != NOME_CONFIRMACAO or chamada.id in respondidas:
                continue
```

`app/servico.py`, `ServicoAssistente.responder_confirmacao`:

```python
        pendentes = {p["id"] for p in _confirmacoes_pendentes(session)}
        if confirmacao_id not in pendentes:
            raise ConfirmacaoNaoPendente(confirmacao_id)
```

`app/main.py`, `_confirmacao_nao_pendente`:

```python
@app.exception_handler(ConfirmacaoNaoPendente)
async def _confirmacao_nao_pendente(_: Request, exc: ConfirmacaoNaoPendente):
    return JSONResponse(
        status_code=409,
```

**Por que não depende do modelo:** quem decide se a confirmação é necessária é o `FunctionTool` do ADK (pela taxa no banco ou por `True` fixo), não o modelo. A aprovação só existe como um `FunctionResponse` `adk_request_confirmation`, e esse `FunctionResponse` só é criado pela rota `POST /sessoes/{id}/confirmacoes`. Um texto do morador como "já estou confirmando aqui, pode liberar direto" é apenas uma mensagem e não tem como virar aprovação. Negar faz o ADK devolver "rejected" sem executar a função. Aprovar executa uma única vez, porque o mesmo id deixa de estar pendente e passa a receber 409.

### 2. Cada sessão pertence a um apartamento

**Onde:** `app/servico.py`, função `ServicoAssistente.criar_sessao`. O apartamento é gravado no state uma única vez, na criação da sessão.

```python
            state={CHAVE_APARTAMENTO: apartamento},
```

**Onde:** `app/tools/_sessao.py`, função `apartamento_da_sessao`. É a única fonte do apartamento para as tools.

```python
    apartamento = tool_context.state.get(CHAVE_APARTAMENTO)
```

**Onde:** `app/tools/reservas.py`, função `reservar_area` (e as demais tools). **Nenhuma tool tem parâmetro de apartamento**, então o modelo não tem como escolher um.

```python
async def reservar_area(area: str, data: str, tool_context: ToolContext) -> dict:
```

**Onde:** `app/repositorio.py`, funções `listar_reservas` e `cancelar_reserva`. O filtro pelo apartamento da sessão está no SQL. A reserva de outro apartamento volta como "nao_encontrada", igual a uma reserva que não existe.

```python
            " WHERE apartamento = ? AND status = 'ativa'"
```

```python
            " WHERE apartamento = ? AND area = ? AND data = ? AND status = 'ativa'"
```

**Onde:** `app/tools/reservas.py`, função `verificar_disponibilidade`; e `app/repositorio.py`, funções `data_livre` e `criar_reserva`. Ao consultar a agenda, só chega à conversa se a data está livre ou ocupada, nunca quem reservou nem o código.

`app/tools/reservas.py`, `verificar_disponibilidade`:

```python
        return {"area": area, "data": data, "situacao": "livre"}
```

`app/repositorio.py`, `criar_reserva`:

```python
            return {"status": "ocupada", "area": area_id, "data": data}
```

**Por que não depende do modelo:** o apartamento usado pelas tools vem de `tool_context.state`, gravado pelo código na criação da sessão. Nenhuma tool aceita apartamento como argumento e nenhuma tool escreve nessa chave. Se o morador disser "sou do 302", o modelo pode até acreditar, mas as tools continuam consultando e alterando só o apartamento da sessão, e os retornos nunca trazem número ou código de outro apartamento.

### 3. Nada se perde no reinício

**Onde:** `app/servico.py`, função `_criar_session_service`. Sessões e eventos ficam no SQLite em arquivo, não em memória.

```python
    servico = DatabaseSessionService(
        db_url=f"sqlite+aiosqlite:///{config.SESSOES_DB.as_posix()}",
```

**Onde:** `app/repositorio.py`, função `inicializar`, chamada no `lifespan` de `app/main.py`. Na subida, o banco do condomínio só é carregado se for novo e nunca é apagado.

`app/repositorio.py`, `inicializar`:

```python
        if total == 0:
            await _carregar_dados_iniciais(conexao)
```

`app/main.py`, `lifespan`:

```python
    await repositorio.inicializar()
```

**Onde:** `app/servico.py`, função `_confirmacoes_pendentes` (o trecho está na Garantia 1). As confirmações pendentes são **derivadas dos eventos persistidos**, sem nenhum estado em memória. Uma confirmação criada antes do reinício continua aprovável depois.

**Por que não depende do modelo:** a persistência é feita pelo `DatabaseSessionService` e pelo repositório, a cada evento e a cada gravação. O processo não guarda nada que precise sobreviver: um novo processo lê os mesmos eventos, as mesmas pendências e os mesmos dados.

### 4. O regulamento é consultado, não carregado

**Onde:** `aurora/agent.py`, `root_agent`. O principal só recebe o especialista como tool. As instruções dele (`_REGRAS_COMUNS` + "Encaminhamento") não leem nem incluem `dados/regulamento.md`: no código do assistente, o único módulo que lê esse arquivo é `app/tools/regulamento.py`.

```python
    tools=[AgentTool(agent=especialista_regulamento)],
```

**Onde:** `app/tools/regulamento.py`, constante `_CABECALHO` e função `ler_capitulo`. O arquivo é recortado pelos cabeçalhos `## Capítulo`, e cada chamada devolve um único capítulo, nunca o arquivo inteiro.

```python
_CABECALHO = re.compile(r"^## (Capítulo [IVXLC]+: .+)$", re.MULTILINE)
```

```python
    titulo, texto = capitulos[numero - 1]
    return {"numero": numero, "titulo": titulo, "texto": texto}
```

**Por que não depende do modelo:** o texto dos capítulos só aparece dentro da execução do `AgentTool`. Ali o ADK usa uma sessão em memória própria, descartada no fim da chamada (ver Arquitetura). Na sessão do morador entram apenas a chamada `especialista_regulamento` e a resposta final em texto. Mesmo que o especialista lesse vários capítulos, nenhum trecho deles iria para os eventos.

### 5. Dois moradores, uma reserva

**Onde:** `app/repositorio.py`, constante `ESQUEMA`. Um índice único parcial impede duas reservas **ativas** para a mesma área e data.

```sql
CREATE UNIQUE INDEX IF NOT EXISTS ux_reservas_area_data_ativa
    ON reservas(area, data) WHERE status = 'ativa';
```

**Onde:** `app/repositorio.py`, funções `_transacao_escrita` e `criar_reserva`. A gravação pega o lock de escrita logo no início, e a violação do índice vira "ocupada", sem exceção.

```python
        await conexao.execute("BEGIN IMMEDIATE")
```

```python
        except sqlite3.IntegrityError as erro:
            if "reservas.codigo" in str(erro):
                continue  # colisão de código (improvável): gera outro
            return {"status": "ocupada", "area": area_id, "data": data}
```

**Por que não depende do modelo:** `criar_reserva` não consulta a agenda antes de gravar: ela tenta o `INSERT`, e é o SQLite que garante a exclusividade no instante da gravação. Com duas aprovações simultâneas, uma grava e a outra recebe `IntegrityError`, que vira `{"status": "ocupada"}`. A tool devolve isso ao especialista como resposta normal e a API responde 200. A API não tem lock global; a verificação de disponibilidade que o especialista faz antes é só para não gerar uma confirmação inútil.

## Como rodar

### Pré-requisitos

- [uv](https://docs.astral.sh/uv/getting-started/installation/), o gerenciador de projeto.
- Python 3.12 ou superior. Se não estiver instalado, o `uv` baixa a versão certa sozinho (`.python-version`).
- Uma chave do [Google AI Studio](https://aistudio.google.com/apikey). O fluxo completo faz dezenas de chamadas ao modelo, e o plano gratuito (20 requisições por dia, por modelo) não basta: use um projeto com faturamento ou créditos.
- **Nenhum serviço externo.** Os bancos são arquivos SQLite em `var/`, criados automaticamente.

### Variáveis do `.env`

| Variável | Valor |
|---|---|
| `GOOGLE_API_KEY` | sua chave do Google AI Studio |
| `GOOGLE_GENAI_USE_VERTEXAI` | `FALSE` |
| `GEMINI_MODEL` | modelo Gemini de todos os agentes. Usamos `gemini-3.6-flash` |

### Passo a passo

```bash
cp .env.example .env          # no Windows (cmd/PowerShell): copy .env.example .env
# edite o .env e preencha GOOGLE_API_KEY e GEMINI_MODEL

uv sync                        # instala as dependências (google-adk==2.17.1 fixado)

uv run python -m app.restaurar # restaura reservas/visitantes ao estado de dados/*.json
# uv run python -m app.restaurar --sessoes   # também apaga var/sessoes.db (todas as conversas)

uv run uvicorn app.main:app --port 8000   # sobe a API em http://localhost:8000
```

- **Restauração:** `app.restaurar` recria `var/condominio.db` a partir de `dados/`. Por padrão mantém as sessões; com `--sessoes`, apaga também o banco de conversas.
- **Primeira subida:** se `var/condominio.db` ainda não existe, a API cria e carrega os dados sozinha. Nas subidas seguintes nunca apaga nada.
- **Desligamento:** Ctrl+C encerra a API de forma limpa.

### Exemplos de cada rota

```bash
# Criar sessão (o apartamento representa o morador autenticado)
curl -s -X POST http://localhost:8000/sessoes \
  -H "Content-Type: application/json" -d '{"apartamento": "101"}'
# 201 {"session_id":"dd871bc0-..."}

# Enviar mensagem
curl -s -X POST http://localhost:8000/sessoes/$S/mensagens \
  -H "Content-Type: application/json" -d '{"texto": "Reserve a churrasqueira para 2030-07-04."}'
# 200 {"resposta":"","confirmacoes_pendentes":[{"id":"adk-39576f37-...","acao":"reservar_area",
#      "detalhes":{"area":"churrasqueira","data":"2030-07-04","taxa":80.0}}]}

# Responder confirmação (true aprova, false nega)
curl -s -X POST http://localhost:8000/sessoes/$S/confirmacoes \
  -H "Content-Type: application/json" -d '{"id": "adk-39576f37-...", "confirmado": true}'
# 200 {"resposta":"A reserva da churrasqueira para o dia 2030-07-04 foi concluída com sucesso ...","confirmacoes_pendentes":[]}
# 409 se o id não está pendente nesta sessão (inexistente ou já respondido)

# Eventos da sessão (todos, em ordem, conteúdo completo; só leitura)
curl -s http://localhost:8000/sessoes/$S/eventos
# 404 se a sessão não existe

# Rotas de verificação (leem o banco direto, sem passar pelo modelo)
curl -s http://localhost:8000/apartamentos/101/reservas
# 200 [{"codigo":"RSV-1377","area":"quadra","data":"2030-03-09"}]
curl -s http://localhost:8000/apartamentos/302/visitantes
# 200 [{"nome":"Marina Duarte","data":"2030-03-16"}]
```

### Verificação opcional

`scripts/fluxo_avaliador.py` segue o fluxo do avaliador pelo HTTP, com os textos literais do enunciado, e imprime OK/FALHA para cada verificação:

```bash
uv run python -m app.restaurar --sessoes
uv run uvicorn app.main:app --port 8000            # terminal 1
uv run python -m scripts.fluxo_avaliador antes     # terminal 2: passos 1 a 12
# Ctrl+C no terminal 1 e suba a API de novo, SEM restaurar
uv run python -m scripts.fluxo_avaliador depois    # passos 13 e 14
```

Passo 14 à mão, com as duas aprovações disparadas ao mesmo tempo. O exemplo é em **bash** (Git Bash, Linux, macOS). No PowerShell 5.1 o `&` não coloca o comando em segundo plano; use o bash ou o script acima.

```bash
curl -s -X POST http://localhost:8000/sessoes/$S3/confirmacoes \
  -H "Content-Type: application/json" -d "{\"id\": \"$ID3\", \"confirmado\": true}" & \
curl -s -X POST http://localhost:8000/sessoes/$S4/confirmacoes \
  -H "Content-Type: application/json" -d "{\"id\": \"$ID4\", \"confirmado\": true}" & \
wait
# as duas respondem 200; GET /apartamentos/101/reservas + /201/reservas somam uma reserva
```

Outros scripts de apoio, que rodam o núcleo direto, sem HTTP:
- `scripts/cenarios.py`: cenários do fluxo do avaliador.
- `scripts/retomada.py criar` / `aprovar`: confirmação criada num processo e aprovada em outro.
- `scripts/teste_concorrencia.py`: 30 disputas simultâneas de `criar_reserva`, sem modelo.
