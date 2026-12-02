"""Execução dos pedidos: App, Runner e sessões persistidas.

Cada pedido é uma sessão do ADK (o id da sessão é o id do pedido). Pausas e
retomadas ficam nos eventos da sessão, gravados em SQLite, e por isso
sobrevivem a um reinício da API.
"""

import asyncio
import logging
import uuid
from typing import Any

from google.adk.apps import App, ResumabilityConfig
from google.adk.models import BaseLlm
from google.adk.runners import Runner
from google.adk.sessions import DatabaseSessionService
from google.genai import types

from esteira.agente import criar_interpretador
from esteira.armazenamento import Armazenamento
from esteira.auditoria import PEDIDO_DE_ENTRADA, PluginDeAuditoria
from esteira.config import PASTA_VAR
from esteira.workflow import criar_workflow

log = logging.getLogger("esteira.servico")

APP = "esteira"
USUARIO = "rh"


class PedidoInexistente(Exception):
    pass


class PendenciaInexistente(Exception):
    pass


class RespostaInvalida(Exception):
    pass


class Esteira:
    def __init__(self, modelo: BaseLlm | None = None) -> None:
        self.banco = Armazenamento()
        interpretador = criar_interpretador()
        if modelo is not None:
            interpretador.model = modelo
        self.sessoes = DatabaseSessionService(f"sqlite+aiosqlite:///{PASTA_VAR / 'sessoes.db'}")
        app = App(
            name=APP,
            root_agent=criar_workflow(interpretador, self.banco),
            plugins=[PluginDeAuditoria(self.banco)],
            resumability_config=ResumabilityConfig(is_resumable=True),
        )
        self.runner = Runner(app=app, session_service=self.sessoes)
        self._travas: dict[str, asyncio.Lock] = {}

    def consultar(self, pedido_id: str) -> dict[str, Any]:
        pedido = self.banco.obter(pedido_id)
        if pedido is None:
            raise PedidoInexistente(pedido_id)
        return pedido

    async def abrir(self, texto: str) -> dict[str, Any]:
        pedido_id = uuid.uuid4().hex
        self.banco.criar_pedido(pedido_id)
        await self.sessoes.create_session(app_name=APP, user_id=USUARIO, session_id=pedido_id)
        await self._executar(pedido_id, types.Content(role="user", parts=[types.Part(text=texto)]))
        return self.consultar(pedido_id)

    async def responder(self, pedido_id: str, pendencia_id: str, resposta: dict[str, Any]) -> dict[str, Any]:
        self.consultar(pedido_id)
        async with self._travas.setdefault(pedido_id, asyncio.Lock()):
            pendencia = self.consultar(pedido_id)["pendencia"]
            if pendencia is None or pendencia["id"] != pendencia_id:
                raise PendenciaInexistente(pendencia_id)
            resposta = _validar(pendencia["tipo"], resposta)
            # É assim que um cliente responde a uma pausa: devolvendo a resposta da chamada pendente.
            parte = types.Part(
                function_response=types.FunctionResponse(id=pendencia_id, name=PEDIDO_DE_ENTRADA, response=resposta)
            )
            await self._executar(pedido_id, types.Content(role="user", parts=[parte]))
        return self.consultar(pedido_id)

    async def _executar(self, pedido_id: str, mensagem: types.Content) -> None:
        """Roda o workflow até ele concluir, falhar ou parar esperando um humano."""
        pendencia = None
        try:
            async for evento in self.runner.run_async(user_id=USUARIO, session_id=pedido_id, new_message=mensagem):
                for chamada in evento.get_function_calls():
                    if chamada.name == PEDIDO_DE_ENTRADA:
                        dados = dict(chamada.args["payload"])
                        pendencia = {"id": chamada.id, "tipo": dados.pop("tipo"), "mensagem": chamada.args["message"], **dados}
            sessao = await self.sessoes.get_session(app_name=APP, user_id=USUARIO, session_id=pedido_id)
        except Exception as erro:
            log.exception("pedido=%s falhou", pedido_id)
            self.banco.definir_situacao(pedido_id, "falhou")
            self.banco.auditar(pedido_id, "pedido_falhou", {"erro": f"{type(erro).__name__}: {erro}"})
            return
        if pendencia:
            self.banco.definir_situacao(pedido_id, "aguardando_resposta", pendencia)
        elif sessao.state.get("concluido"):
            self.banco.definir_situacao(pedido_id, "concluido")
        else:
            self.banco.definir_situacao(pedido_id, "falhou")
            self.banco.auditar(pedido_id, "pedido_falhou", {"erro": "o workflow terminou sem concluir"})


def _validar(tipo: str, resposta: dict[str, Any]) -> dict[str, Any]:
    if tipo == "aprovacao":
        if not isinstance(resposta.get("aprovado"), bool):
            raise RespostaInvalida('responda com {"aprovado": true} ou {"aprovado": false}')
        return {"aprovado": resposta["aprovado"]}
    texto = resposta.get("texto")
    if not isinstance(texto, str) or not texto.strip():
        raise RespostaInvalida('responda com {"texto": "..."}')
    return {"texto": texto}
