"""O grafo da esteira.

START -> montar_entrada -> interpretador -> conferir
conferir --perguntar--> perguntar_rh -> montar_entrada
conferir --admissao--> planejar_admissao -> (email | github | chat | nuvem) -> juntar_sistemas
                                         -> portao_gestor -> aplicar_sensiveis
                       (juntar_sistemas, aplicar_sensiveis) -> juntar_admissao -> concluir
conferir --desligamento--> planejar_desligamento -> (email | github | chat | nuvem)
                       -> juntar_desligamento -> concluir
"""

from typing import Any

from google.adk.agents import LlmAgent
from google.adk.agents.context import Context
from google.adk.events import Event, RequestInput
from google.adk.workflow import START, JoinNode, RetryConfig, Workflow, node
from google.genai import types

from esteira import diretorio, evidencia, politica
from esteira.armazenamento import Armazenamento
from esteira.sistemas import FalhaTransitoria, Sistemas
from esteira.texto import normalizar

# "Insiste até concluir": cerca de dois minutos de tentativas antes de o pedido falhar.
INSISTIR = RetryConfig(
    max_attempts=30, initial_delay=0.5, backoff_factor=2, max_delay=5, jitter=0, exceptions=[FalhaTransitoria]
)
INSISTIR_DIRETORIO = RetryConfig(max_attempts=5, initial_delay=1, max_delay=8)


def criar_workflow(interpretador: LlmAgent, banco: Armazenamento) -> Workflow:
    # Entendimento do pedido

    @node(retry_config=INSISTIR_DIRETORIO)
    async def montar_entrada(ctx: Context, node_input: Any):
        """Monta a entrada do agente: catálogo (via MCP), pedido original e respostas do RH."""
        texto = ctx.state.get("texto")
        conversa = list(ctx.state.get("conversa", []))
        if isinstance(node_input, types.Content):
            texto = "".join(p.text or "" for p in node_input.parts or [])
        else:
            conversa.append({"pergunta": ctx.state["pergunta"], "resposta": node_input["texto"]})
        catalogo = await diretorio.consultar(ctx, "listar_cargos")
        times = await diretorio.consultar(ctx, "listar_times")
        linhas = [
            "Catálogo do diretório:",
            "- times: " + ", ".join(t["nome"] for t in times["times"]),
            "- cargos: " + ", ".join(f"{c['id']} ({c['nome']})" for c in catalogo["cargos"]),
            "- níveis: " + ", ".join(catalogo["niveis"]),
            "",
            f"Pedido do RH: {texto}",
        ]
        if conversa:
            # Só a última pergunta vai junto: repetir as antigas, que citam valores já
            # recusados, faz o modelo insistir neles.
            anteriores, ultima = conversa[:-1], conversa[-1]
            if anteriores:
                linhas += ["", "Respostas anteriores do RH, da mais antiga para a mais nova:"]
                linhas += [f"- {troca['resposta']}" for troca in anteriores]
            linhas += [
                "",
                f"Última pergunta feita ao RH: {ultima['pergunta']}",
                f"Resposta mais recente do RH, que corrige tudo o que veio antes: {ultima['resposta']}",
            ]
        return Event(output="\n".join(linhas), state={"texto": texto, "conversa": conversa})

    @node(retry_config=INSISTIR_DIRETORIO)
    async def conferir(ctx: Context, node_input: dict):
        """Confere no diretório o que o agente extraiu e decide o rumo do pedido."""
        pedido_id = ctx.session.id
        banco.auditar(pedido_id, "pedido_extraido", node_input)
        conversa = ctx.state.get("conversa", [])
        trechos = [ctx.state["texto"], *(t["resposta"] for t in conversa)]
        dito = normalizar(" ".join(trechos))
        tipo = node_input.get("tipo")
        nome = (node_input.get("nome") or "").strip()
        # Um nome ou time que ninguém escreveu é invenção do modelo.
        if not all(parte in dito for parte in normalizar(nome).split()):
            nome = ""
        pedido: dict[str, Any] = {"tipo": tipo, "pessoa": nome or None, "time": None, "cargo": None, "nivel": None}
        duvidas: list[str] = []
        quem = nome or "a pessoa"
        if tipo is None:
            duvidas.append("O pedido é de admissão ou de desligamento?")
        if len(nome.split()) < 2:
            duvidas.append("Qual é o nome completo (nome e sobrenome) da pessoa?")

        if tipo == "desligamento" and not duvidas:
            achado = await diretorio.consultar(ctx, "consultar_colaborador", nome_ou_email=nome)
            if achado["encontrado"]:
                pedido.update(pessoa=achado["nome"], time=achado["time"], cargo=achado["cargo"], nivel=achado["nivel"])
                email = achado["email"]
            else:
                duvidas.append(
                    f"Não encontrei {nome} no diretório. Qual é o nome completo de quem está sendo desligado?"
                )

        if tipo == "admissao":
            times = (await diretorio.consultar(ctx, "listar_times"))["times"]
            catalogo = await diretorio.consultar(ctx, "listar_cargos")
            citado = (node_input.get("time") or "").strip()
            if citado and normalizar(citado) in dito:
                time = await diretorio.consultar(ctx, "consultar_time", nome_ou_id=citado)
            else:
                citado, time = "", {"encontrado": False}
            if time["encontrado"]:
                pedido["time"] = time["id"]
            else:
                aviso = f"O time {citado!r} não existe no diretório. " if citado else ""
                duvidas.append(f"{aviso}Qual é o time de {quem}? Opções: {', '.join(t['nome'] for t in times)}.")
            validos = {
                "cargo": [c["id"] for c in catalogo["cargos"]],
                "nivel": catalogo["niveis"],
            }
            nomes_dos_times = [t["nome"] for t in times]
            sobre_cargo = [t["resposta"] for t in conversa if "Qual é o cargo" in t["pergunta"]]
            for campo, opcoes in validos.items():
                valor = node_input.get(campo)
                rotulo = "nível" if campo == "nivel" else campo
                if valor not in opcoes:
                    aviso = f"O {rotulo} {valor!r} não existe no diretório. " if valor else ""
                elif campo == "cargo":
                    dito_pelo_rh = evidencia.cargo_foi_dito(valor, trechos, sobre_cargo, nome, nomes_dos_times)
                    aviso = None if dito_pelo_rh else ""
                else:
                    aviso = None if evidencia.nivel_foi_dito(valor, trechos, nome, nomes_dos_times) else ""
                if valor in opcoes and aviso is None:
                    pedido[campo] = valor
                else:
                    duvidas.append(f"{aviso}Qual é o {rotulo} de {quem}? Opções: {', '.join(opcoes)}.")
            if not duvidas:
                email = politica.email_corporativo(nome)

        banco.definir_pedido(pedido_id, pedido)
        if duvidas:
            pergunta = " ".join(duvidas)
            return Event(output=pergunta, route="perguntar", state={"pergunta": pergunta})
        banco.auditar(pedido_id, "pedido_conferido", {**pedido, "email": email})
        return Event(output=pedido, route=tipo, state={"pedido": pedido, "email": email})

    @node
    async def perguntar_rh(ctx: Context, node_input: str):
        numero = len(ctx.state.get("conversa", [])) + 1
        yield RequestInput(
            interrupt_id=f"pergunta-{ctx.session.id}-{numero}",
            message=node_input,
            payload={"tipo": "dado_faltante"},
        )

    # Admissão

    @node(retry_config=INSISTIR_DIRETORIO)
    async def planejar_admissao(ctx: Context, node_input: dict):
        """Garantia 1: a lista de acessos sai da política, em código."""
        plano = politica.planejar(node_input["time"], node_input["nivel"])
        time = await diretorio.consultar(ctx, "consultar_time", nome_ou_id=node_input["time"])
        dados = {"comuns": plano.comuns, "sensiveis": plano.sensiveis, "gestor": time["gestor"]}
        banco.auditar(ctx.session.id, "plano_de_acessos", dados)
        return Event(output=dados, state={"plano": dados})

    def no_de_concessao(nome: str, tipo: str):
        async def conceder(ctx: Context, node_input: Any):
            async with Sistemas(banco, ctx.session.id) as sistemas:
                for recurso in ctx.state["plano"]["comuns"][tipo]:
                    await sistemas.conceder(tipo, recurso, ctx.state["email"])
            return {"sistema": politica.SISTEMA_DO_TIPO[tipo]}

        return node(conceder, name=nome, retry_config=INSISTIR)

    concessoes = (
        no_de_concessao("admitir_email", "email"),
        no_de_concessao("admitir_github", "times_github"),
        no_de_concessao("admitir_chat", "canais"),
        no_de_concessao("admitir_nuvem", "papeis_nuvem"),
    )

    @node
    async def portao_gestor(ctx: Context, node_input: Any):
        """Garantia 2: havendo acesso sensível, este ramo para até o gestor responder."""
        plano = ctx.state["plano"]
        if not plano["sensiveis"]:
            yield Event(output={"aprovado": False})
            return
        acessos = [politica.rotulo(t, r) for t, itens in plano["sensiveis"].items() for r in itens]
        gestor, pessoa = plano["gestor"], ctx.state["pedido"]["pessoa"]
        yield RequestInput(
            interrupt_id=f"aprovacao-{ctx.session.id}",
            message=f"{gestor['nome']}, você aprova para {pessoa} os acessos sensíveis: {', '.join(acessos)}?",
            payload={"tipo": "aprovacao", "gestor": gestor, "acessos_sensiveis": acessos},
        )

    @node(retry_config=INSISTIR)
    async def aplicar_sensiveis(ctx: Context, node_input: dict):
        # Só o booleano True libera. Qualquer outra coisa é recusa.
        if node_input.get("aprovado") is not True:
            return {"aprovado": False}
        async with Sistemas(banco, ctx.session.id) as sistemas:
            for tipo, itens in ctx.state["plano"]["sensiveis"].items():
                for recurso in itens:
                    await sistemas.conceder(tipo, recurso, ctx.state["email"])
        return {"aprovado": True}

    # Desligamento (Garantia 5)

    @node
    async def planejar_desligamento(ctx: Context, node_input: dict):
        banco.auditar(ctx.session.id, "plano_de_revogacao", {"email": ctx.state["email"], "escopo": "tudo"})
        return {"email": ctx.state["email"]}

    def no_de_revogacao(sistema: str):
        async def revogar(ctx: Context, node_input: Any):
            async with Sistemas(banco, ctx.session.id) as sistemas:
                await getattr(sistemas, f"revogar_{sistema}")(ctx.state["email"])
            return {"sistema": sistema}

        return node(revogar, name=f"desligar_{sistema}", retry_config=INSISTIR)

    revogacoes = tuple(no_de_revogacao(s) for s in ("email", "github", "chat", "nuvem"))

    @node
    async def concluir(ctx: Context, node_input: Any):
        banco.auditar(ctx.session.id, "pedido_concluido", banco.obter(ctx.session.id)["acessos"])
        return Event(output="concluido", state={"concluido": True})

    juntar_sistemas = JoinNode(name="juntar_sistemas")
    juntar_admissao = JoinNode(name="juntar_admissao")
    juntar_desligamento = JoinNode(name="juntar_desligamento")

    return Workflow(
        name="esteira_de_acessos",
        edges=[
            (START, montar_entrada, interpretador, conferir),
            (conferir, {"perguntar": perguntar_rh, "admissao": planejar_admissao, "desligamento": planejar_desligamento}),
            (perguntar_rh, montar_entrada),
            # Garantia 4: leque com os quatro sistemas e o portão do gestor.
            (planejar_admissao, (*concessoes, portao_gestor)),
            (concessoes, juntar_sistemas),
            (portao_gestor, aplicar_sensiveis),
            ((juntar_sistemas, aplicar_sensiveis), juntar_admissao, concluir),
            (planejar_desligamento, revogacoes, juntar_desligamento, concluir),
        ],
    )
