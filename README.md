# Acesso na medida: a esteira de acessos da Nimbus

Um pedido do RH em texto livre vira exatamente os acessos previstos em `dados/politica.json`, criados uma única vez, com aprovação do gestor para o que é sensível. Construído com Google ADK 2.15.1.

> O modelo lê o pedido, a política decide o acesso e o código garante que ele aconteça uma vez só.

## Arquitetura

### O grafo

Definido em [`esteira/workflow.py`](esteira/workflow.py), na função `criar_workflow`.

```mermaid
flowchart TD
    S([START]) --> M[montar_entrada]
    M --> I[[interpretador<br/>LlmAgent]]
    I --> C{conferir}
    C -- perguntar --> P[/perguntar_rh<br/>RequestInput/]
    P --> M
    C -- admissao --> PA[planejar_admissao]
    PA --> AE[admitir_email] & AG[admitir_github] & AC[admitir_chat] & AN[admitir_nuvem]
    PA --> G[/portao_gestor<br/>RequestInput/]
    AE & AG & AC & AN --> JS((juntar_sistemas))
    G --> AS[aplicar_sensiveis]
    JS & AS --> JA((juntar_admissao))
    JA --> F[concluir]
    C -- desligamento --> PD[planejar_desligamento]
    PD --> DE[desligar_email] & DG[desligar_github] & DC[desligar_chat] & DN[desligar_nuvem]
    DE & DG & DC & DN --> JD((juntar_desligamento))
    JD --> F
```

### O agente

Há um único agente, o `interpretador` ([`esteira/agente.py`](esteira/agente.py)). Ele recebe o catálogo do diretório, o texto do RH e as respostas já dadas, e devolve um `PedidoExtraido` (output schema): tipo, nome, time, cargo e nível.

- **Sem ferramentas.** Quem consulta o diretório são os nós de código, pelo MCP. Isso gasta uma única chamada ao modelo por leitura, evita a resposta vazia depois de uma ferramenta e tira do modelo a decisão sobre o que é válido.
- **Sem política.** O agente não conhece a lista de acessos e não tem como mexer nela.
- **`include_contents="none"`.** Cada leitura parte da entrada montada em código, que já traz o pedido e todas as perguntas e respostas.
- **Modelo `gemini-3.5-flash-lite`.** Medido neste projeto, respondeu em cerca de 1 s e acertou os casos de teste de interpretação; o `gemini-3.5-flash` levou 48 s numa chamada. Para trocar, use `ESTEIRA_MODELO`.
- **Resiliência.** Retentativa HTTP no cliente do Gemini, `RetryConfig` no agente e um `after_model_callback` que transforma resposta vazia em erro, para o nó ser repetido.

### Os nós

| Nó | Tipo | O que faz e por quê |
|---|---|---|
| `montar_entrada` | código | Busca times, cargos e níveis no MCP e junta pedido e respostas. É o ponto de volta do laço de perguntas. |
| `interpretador` | agente | A única etapa não determinística: transforma texto em campos. |
| `conferir` | código, com rota | Confere cada campo no diretório via MCP. Descarta nome, time, cargo ou nível que não aparecem no que o RH escreveu ([`esteira/evidencia.py`](esteira/evidencia.py)). Roteia para `perguntar`, `admissao` ou `desligamento`. |
| `perguntar_rh` | `RequestInput` | Pausa até o RH responder. Nada foi escrito até aqui. |
| `planejar_admissao` | código | Aplica a política ([`esteira/politica.py`](esteira/politica.py)), separa os sensíveis e busca o gestor no MCP. |
| `admitir_email`, `admitir_github`, `admitir_chat`, `admitir_nuvem` | código, em paralelo | Um ramo por sistema, cada um com sua própria retentativa. |
| `portao_gestor` | `RequestInput` | Ramo irmão dos quatro: pausa só a parte sensível. Sem acesso sensível, segue direto. |
| `aplicar_sensiveis` | código | Cria os sensíveis somente se a resposta for `aprovado: true`. |
| `juntar_sistemas`, `juntar_admissao`, `juntar_desligamento` | `JoinNode` | O pedido só conclui quando todos os ramos terminam. |
| `planejar_desligamento` | código | Define o escopo: tudo o que a pessoa tiver. |
| `desligar_email`, `desligar_github`, `desligar_chat`, `desligar_nuvem` | código, em paralelo | Revogam e conferem cada sistema. |
| `concluir` | código | Marca o pedido como concluído na sessão. |

### Em volta do grafo

| Arquivo | Papel |
|---|---|
| [`esteira/api.py`](esteira/api.py) | Rotas do contrato (FastAPI). |
| [`esteira/servico.py`](esteira/servico.py) | `App` retomável, `Runner` e `DatabaseSessionService` em SQLite. Um pedido é uma sessão. |
| [`esteira/diretorio.py`](esteira/diretorio.py) | `McpToolset` do ADK, chamado a partir dos nós de código. |
| [`esteira/sistemas.py`](esteira/sistemas.py) | Cliente dos quatro sistemas: consultar, escrever, conferir. |
| [`esteira/auditoria.py`](esteira/auditoria.py) | Plugin do ADK que alimenta a trilha. |
| [`esteira/armazenamento.py`](esteira/armazenamento.py) | Pedidos, acessos efetivados e trilha, em `var/esteira.db`. |

### Trilha de auditoria

`GET /pedidos/{id}/trilha` devolve, em ordem, itens com `horario`, `etapa` e `detalhe`:

| Etapa | Origem |
|---|---|
| `pedido_recebido`, `resposta_do_rh`, `decisao_do_gestor` | plugin, `on_user_message_callback` |
| `pergunta_ao_rh`, `aguardando_gestor` | plugin, `on_event_callback` |
| `resposta_do_modelo`, `erro_do_modelo` | plugin, `after_model_callback` e `on_model_error_callback` |
| `pedido_extraido`, `pedido_conferido` | nó `conferir` |
| `plano_de_acessos`, `plano_de_revogacao`, `pedido_concluido` | nós de código |
| `chamada_sistema` | `Sistemas._chamar`, uma por tentativa, com status ou erro |
| `pedido_falhou` | `Esteira._executar` |

## Garantias

### 1. Quem decide acesso é a política

[`esteira/politica.py`](esteira/politica.py), função `planejar`:

```python
camadas = (politica["todos"], politica["por_time"][time], politica["por_nivel"][nivel])
```

Os nós de concessão leem apenas o plano que saiu dali (`ctx.state["plano"]["comuns"][tipo]`, em `no_de_concessao`).

**Por que não depende do modelo:** o schema `PedidoExtraido` não tem campo de acesso. Do modelo só saem time e nível, e eles passam por `conferir`, que os valida contra o diretório e exige que o RH os tenha escrito. O e-mail também é calculado em código (`email_corporativo`).

### 2. Nada sensível sem o gestor

[`esteira/politica.py`](esteira/politica.py), `planejar`, separa o que está no bloco `sensiveis`:

```python
sensiveis[tipo] = [item for item in todos if item in restritos]
```

[`esteira/workflow.py`](esteira/workflow.py): `portao_gestor` emite o `RequestInput` com o gestor do time, e `aplicar_sensiveis` só escreve com o booleano `True`:

```python
if node_input.get("aprovado") is not True:
    return {"aprovado": False}
```

[`esteira/servico.py`](esteira/servico.py): `responder` aceita apenas o id da pendência aberta, sob uma trava por pedido (senão, 409), e `_validar` exige um booleano. As sessões ficam em SQLite, então a espera sobrevive a um reinício.

**Por que não depende do modelo:** o modelo não participa de nenhum passo entre o plano e a escrita. Um texto do RH dizendo "já está aprovado" não muda nada, porque a aprovação só entra pela rota de respostas.

### 3. Cada acesso acontece uma vez só

[`esteira/sistemas.py`](esteira/sistemas.py), `_convergir`:

```python
if await presente() == desejado:
    return False
try:
    await escrever()
except FalhaTransitoria:
    if await presente() != desejado:
        raise
```

- **Consulta antes de escrever**, em todos os sistemas. É o que protege a nuvem, que não tem chave de idempotência.
- **Consulta depois do erro**, que reconhece o "gravou e respondeu 504". As consultas não são afetadas pelas falhas.
- **Chat** leva também `Idempotency-Key` determinística (`admissao:{canal}:{email}`).
- **Retentativa** pelo ADK: `INSISTIR`, em [`esteira/workflow.py`](esteira/workflow.py), repete o nó apenas para `FalhaTransitoria`. A repetição recomeça pelas consultas e pula o que já está feito.
- **Retomada**: ao responder uma pendência, o ADK reaproveita pelos eventos da sessão os nós já concluídos. Mesmo que algum rodasse de novo, a consulta prévia impediria a duplicata.

**Por que não depende do modelo:** nenhuma escrita é uma ferramenta de agente. Todas saem de nós de código.

### 4. Os quatro sistemas em paralelo

[`esteira/workflow.py`](esteira/workflow.py), nas arestas:

```python
(planejar_admissao, (*concessoes, portao_gestor)),
(concessoes, juntar_sistemas),
```

e, no desligamento:

```python
(planejar_desligamento, revogacoes, juntar_desligamento, concluir),
```

**Por que não depende do modelo:** o paralelismo é a forma do grafo. Dentro de um sistema as chamadas são em fila, de propósito, para a consulta prévia não concorrer com ela mesma.

### 5. Desligamento não deixa sobra

[`esteira/sistemas.py`](esteira/sistemas.py): `revogar_github` e `revogar_chat` percorrem **todos** os times e canais da política (`recursos_da_politica`), não só os do cargo atual. `revogar_nuvem` remove cada atribuição listada para o e-mail, pelo id, e termina com uma conferência:

```python
if await self._atribuicoes(email):
    raise FalhaTransitoria(f"ainda há papéis na nuvem para {email}")
```

Toda rota de remoção leva o e-mail da pessoa (ou o id de uma atribuição dela), então ninguém mais é afetado. O e-mail vem do diretório, via MCP.

**Por que não depende do modelo:** o modelo só diz o nome. Se o diretório não encontrar exatamente aquela pessoa, o fluxo pergunta ao RH.

### Limitações encontradas e como foram contornadas

- **Até onde o fluxo insiste.** `INSISTIR` permite 30 tentativas por nó, com espera máxima de 5 s, cerca de dois minutos ou mais por sistema. O limite é uma escolha desta solução: se o sistema não voltar, o pedido termina como `falhou`, com o erro na trilha, em vez de prender a chamada HTTP para sempre. Para insistir mais, aumente `max_attempts`.
- **A saída do agente não chega ao plugin como saída de nó.** A trilha registra o texto do modelo em `after_model_callback` e o pedido estruturado no nó `conferir`.
- **As escritas não são ferramentas**, então os callbacks de ferramenta do plugin não as veem. Cada chamada HTTP é auditada em `Sistemas._chamar`.
- **Um nó com `RequestInput` pausa só o próprio ramo.** O portão do gestor é um ramo irmão dos quatro sistemas, e um segundo `JoinNode` reúne tudo antes de concluir.
- **O modelo preenchia o que faltava com um valor válido.** Diante de "engenheira plena no time de Dados", devolveu `engenheiro-de-software`. Conferir no diretório não basta, então cargo e nível só valem com evidência no texto, e o nome do time não conta como especialidade do cargo. Uma grafia não prevista gera uma pergunta ao RH, nunca um chute.
- **O modelo se apegava a um valor já recusado.** Com todas as perguntas antigas na entrada, que citam o valor inválido, ele chegou a repetir "Jurídico" depois da resposta "Dados". `montar_entrada` agora envia só a última pergunta e marca a resposta mais recente como a que corrige as demais. A conferência no diretório já impedia qualquer escrita.
- **Limite do plano gratuito.** No `gemini-3.5-flash-lite` são 15 chamadas por minuto. O cliente do Gemini repete o 429 com espera crescente; sob rajada, um pedido pode demorar cerca de um minuto.
- **O ADK registra um traceback a cada nó repetido.** Com falhas ligadas nos sistemas, os `Node execution failed` no terminal são tentativas intermediárias; o resultado do pedido está na resposta da API e na trilha.
- **Sessões persistidas pedem o extra `db`**: a dependência é `google-adk[db]==2.15.1`.

### Fora do escopo

Autenticação, mudança de time ou nível, readmissão, reinício da API no meio das escritas e pedidos simultâneos.

## Como rodar

### Pré-requisitos

- Python 3.12 ou superior
- [uv](https://docs.astral.sh/uv/)
- Uma chave do [Google AI Studio](https://aistudio.google.com/apikey)

### Variáveis do `.env`

```bash
cp .env.example .env
```

| Variável | Obrigatória | Padrão |
|---|---|---|
| `GOOGLE_API_KEY` | sim | |
| `ESTEIRA_MODELO` | não | `gemini-3.5-flash-lite` |
| `NIMBUS_SISTEMAS_URL` | não | `http://localhost:8100` |
| `NIMBUS_DIRETORIO_URL` | não | `http://localhost:8765/mcp` |

### Subir

Três terminais, a partir da raiz do projeto:

```bash
uv sync
uv run nimbus-sistemas     # terminal 1: http://localhost:8100
uv run nimbus-diretorio    # terminal 2: http://localhost:8765/mcp
uv run esteira-api         # terminal 3: http://localhost:8000
```

### Usar

```bash
curl -s -X POST localhost:8000/pedidos -H 'content-type: application/json' \
  -d '{"texto": "Admissão da Beatriz Nunes, engenheira de software sênior no time de Plataforma, entra dia 01/04."}'

curl -s -X POST localhost:8000/pedidos/PEDIDO_ID/respostas -H 'content-type: application/json' \
  -d '{"pendencia_id": "PENDENCIA_ID", "resposta": {"aprovado": true}}'

curl -s localhost:8000/pedidos/PEDIDO_ID/trilha
```

O estado da API (pedidos, trilha e sessões) fica em `var/`. Para começar do zero, pare a API, apague `var/esteira.db` e `var/sessoes.db` e chame `curl -X POST localhost:8100/admin/reset`.
