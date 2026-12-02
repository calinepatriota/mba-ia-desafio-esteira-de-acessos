"""Plugin do ADK que alimenta a trilha com o que passa pelo Runner.

Perguntas e respostas humanas, saída do modelo e erros são capturados aqui. O
pedido conferido, o plano e cada chamada aos sistemas são auditados no ponto em
que acontecem (workflow.py e sistemas.py).
"""

import logging
from typing import Any

from google.adk.plugins.base_plugin import BasePlugin

from esteira.armazenamento import Armazenamento

log = logging.getLogger("esteira.auditoria")

PEDIDO_DE_ENTRADA = "adk_request_input"


class PluginDeAuditoria(BasePlugin):
    def __init__(self, banco: Armazenamento) -> None:
        super().__init__(name="auditoria")
        self.banco = banco

    async def on_user_message_callback(self, *, invocation_context, user_message) -> None:
        pedido_id = invocation_context.session.id
        for parte in user_message.parts or []:
            if parte.text:
                self.banco.auditar(pedido_id, "pedido_recebido", {"texto": parte.text})
            resposta = parte.function_response
            if resposta and resposta.name == PEDIDO_DE_ENTRADA:
                etapa = "decisao_do_gestor" if resposta.id.startswith("aprovacao-") else "resposta_do_rh"
                self.banco.auditar(pedido_id, etapa, {"pendencia_id": resposta.id, "resposta": resposta.response})

    async def on_event_callback(self, *, invocation_context, event) -> None:
        for chamada in event.get_function_calls():
            if chamada.name != PEDIDO_DE_ENTRADA:
                continue
            args: dict[str, Any] = chamada.args or {}
            tipo = (args.get("payload") or {}).get("tipo")
            etapa = "aguardando_gestor" if tipo == "aprovacao" else "pergunta_ao_rh"
            self.banco.auditar(
                invocation_context.session.id,
                etapa,
                {"pendencia_id": chamada.id, "mensagem": args.get("message"), "dados": args.get("payload")},
            )

    async def after_model_callback(self, *, callback_context, llm_response) -> None:
        partes = (llm_response.content.parts if llm_response.content else None) or []
        texto = "".join(p.text for p in partes if p.text and not p.thought)
        if texto and not llm_response.partial:
            self.banco.auditar(
                callback_context.session.id,
                "resposta_do_modelo",
                {"agente": callback_context.agent_name, "texto": texto},
            )

    async def on_model_error_callback(self, *, callback_context, llm_request, error) -> None:
        log.warning("pedido=%s erro do modelo: %s", callback_context.session.id, error)
        self.banco.auditar(callback_context.session.id, "erro_do_modelo", {"erro": str(error)})
