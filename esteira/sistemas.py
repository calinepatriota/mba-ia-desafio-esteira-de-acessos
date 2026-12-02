"""Garantia 3: cada acesso acontece uma vez só.

Toda escrita segue o mesmo roteiro: consultar, escrever só se preciso e, se a
escrita der erro, consultar de novo antes de concluir que falhou. As consultas
dizem a verdade mesmo quando o sistema grava e responde erro. Se o acesso
continua errado, sobe `FalhaTransitoria` e o ADK repete o nó, que recomeça pela
consulta. No chat a chamada ainda leva uma `Idempotency-Key` determinística.
"""

import logging
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from esteira.armazenamento import Armazenamento
from esteira.config import URL_SISTEMAS
from esteira.politica import recursos_da_politica, rotulo

log = logging.getLogger("esteira.sistemas")


class FalhaTransitoria(Exception):
    """Um sistema da Nimbus não confirmou a operação. Vale tentar de novo."""


class Sistemas:
    """Cliente dos quatro sistemas, ligado a um pedido para auditar cada chamada."""

    def __init__(self, banco: Armazenamento, pedido_id: str) -> None:
        self.banco = banco
        self.pedido_id = pedido_id
        self.http = httpx.AsyncClient(base_url=URL_SISTEMAS, timeout=30, trust_env=False)

    async def __aenter__(self) -> "Sistemas":
        return self

    async def __aexit__(self, *erro: object) -> None:
        await self.http.aclose()

    async def _chamar(self, metodo: str, caminho: str, aceitos: tuple[int, ...], **opcoes: Any) -> httpx.Response:
        detalhe: dict[str, Any] = {"metodo": metodo, "caminho": caminho}
        if "json" in opcoes:
            detalhe["corpo"] = opcoes["json"]
        try:
            resposta = await self.http.request(metodo, caminho, **opcoes)
        except httpx.HTTPError as erro:
            self.banco.auditar(self.pedido_id, "chamada_sistema", {**detalhe, "erro": repr(erro)})
            raise FalhaTransitoria(f"{metodo} {caminho}: {erro!r}") from erro
        resultado = {**detalhe, "status": resposta.status_code}
        if metodo != "GET" and resposta.content:
            resultado["resposta"] = resposta.json()
        self.banco.auditar(self.pedido_id, "chamada_sistema", resultado)
        log.info("pedido=%s %s %s -> %s", self.pedido_id, metodo, caminho, resposta.status_code)
        if resposta.status_code not in aceitos:
            raise FalhaTransitoria(f"{metodo} {caminho}: status {resposta.status_code}")
        return resposta

    async def _convergir(
        self,
        presente: Callable[[], Awaitable[bool]],
        escrever: Callable[[], Awaitable[Any]],
        desejado: bool,
    ) -> bool:
        """Leva o acesso ao estado desejado. Devolve False se já estava nele."""
        if await presente() == desejado:
            return False
        try:
            await escrever()
        except FalhaTransitoria:
            if await presente() != desejado:
                raise
        return True

    # Leituras

    async def _tem_conta(self, email: str) -> bool:
        resposta = await self._chamar("GET", "/email/contas", (200,))
        return email in resposta.json()["contas"]

    async def _no_time(self, time: str, email: str) -> bool:
        resposta = await self._chamar("GET", f"/github/times/{time}/membros", (200,))
        return email in resposta.json()["membros"]

    async def _no_canal(self, canal: str, email: str) -> bool:
        resposta = await self._chamar("GET", f"/chat/canais/{canal}/membros", (200,))
        return any(r["email"] == email for r in resposta.json()["registros"])

    async def _atribuicoes(self, email: str) -> list[dict[str, str]]:
        resposta = await self._chamar("GET", "/nuvem/papeis", (200,), params={"email": email})
        return resposta.json()["atribuicoes"]

    async def _tem_papel(self, papel: str, email: str) -> bool:
        return any(a["papel"] == papel for a in await self._atribuicoes(email))

    # Concessão

    async def conceder(self, tipo: str, recurso: str, email: str) -> None:
        match tipo:
            case "email":
                presente = lambda: self._tem_conta(email)
                escrever = lambda: self._chamar("POST", "/email/contas", (201, 409), json={"email": email})
            case "times_github":
                presente = lambda: self._no_time(recurso, email)
                escrever = lambda: self._chamar("PUT", f"/github/times/{recurso}/membros/{email}", (200,))
            case "canais":
                presente = lambda: self._no_canal(recurso, email)
                escrever = lambda: self._chamar(
                    "POST",
                    f"/chat/canais/{recurso}/membros",
                    (200, 201),
                    json={"email": email},
                    headers={"Idempotency-Key": f"admissao:{recurso}:{email}"},
                )
            case "papeis_nuvem":
                presente = lambda: self._tem_papel(recurso, email)
                escrever = lambda: self._chamar(
                    "POST", "/nuvem/papeis", (201,), json={"email": email, "papel": recurso}
                )
            case _:
                raise ValueError(f"tipo de acesso desconhecido: {tipo}")
        await self._convergir(presente, escrever, desejado=True)
        # Registra também quando já existia: numa repetição do nó, foi este pedido que criou.
        self.banco.registrar_acesso(self.pedido_id, "criado", rotulo(tipo, recurso))

    # Revogação (Garantia 5)

    async def _revogar(
        self, tipo: str, recurso: str, presente: Callable[[], Awaitable[bool]], caminho: str, aceitos: tuple[int, ...]
    ) -> None:
        escrever = lambda: self._chamar("DELETE", caminho, aceitos)
        if await self._convergir(presente, escrever, desejado=False):
            self.banco.registrar_acesso(self.pedido_id, "revogado", rotulo(tipo, recurso))

    async def revogar_email(self, email: str) -> None:
        await self._revogar("email", "conta", lambda: self._tem_conta(email), f"/email/contas/{email}", (204, 404))

    async def revogar_github(self, email: str) -> None:
        for time in recursos_da_politica("times_github"):
            await self._revogar(
                "times_github",
                time,
                lambda time=time: self._no_time(time, email),
                f"/github/times/{time}/membros/{email}",
                (204,),
            )

    async def revogar_chat(self, email: str) -> None:
        for canal in recursos_da_politica("canais"):
            await self._revogar(
                "canais",
                canal,
                lambda canal=canal: self._no_canal(canal, email),
                f"/chat/canais/{canal}/membros/{email}",
                (204,),
            )

    async def revogar_nuvem(self, email: str) -> None:
        # Cada atribuição é removida pelo seu id, inclusive as que a política não prevê.
        for atribuicao in await self._atribuicoes(email):
            identificador = atribuicao["id"]

            async def presente(identificador: str = identificador) -> bool:
                return any(a["id"] == identificador for a in await self._atribuicoes(email))

            await self._revogar(
                "papeis_nuvem", atribuicao["papel"], presente, f"/nuvem/papeis/{identificador}", (204, 404)
            )
        if await self._atribuicoes(email):
            raise FalhaTransitoria(f"ainda há papéis na nuvem para {email}")
