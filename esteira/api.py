"""API HTTP da esteira, em http://localhost:8000."""

import logging
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from esteira import diretorio
from esteira.servico import Esteira, PedidoInexistente, PendenciaInexistente, RespostaInvalida


class NovoPedido(BaseModel):
    texto: str = Field(min_length=1)


class Resposta(BaseModel):
    pendencia_id: str
    resposta: dict[str, Any]


@asynccontextmanager
async def ciclo_de_vida(app: FastAPI):
    app.state.esteira = Esteira()
    yield
    await app.state.esteira.runner.close()
    await diretorio.toolset.close()


app = FastAPI(title="Esteira de acessos da Nimbus", lifespan=ciclo_de_vida)


def _esteira(request: Request) -> Esteira:
    return request.app.state.esteira


@app.post("/pedidos", status_code=201)
async def abrir_pedido(corpo: NovoPedido, request: Request) -> dict[str, Any]:
    return await _esteira(request).abrir(corpo.texto)


@app.post("/pedidos/{pedido_id}/respostas")
async def responder_pendencia(pedido_id: str, corpo: Resposta, request: Request) -> dict[str, Any]:
    try:
        return await _esteira(request).responder(pedido_id, corpo.pendencia_id, corpo.resposta)
    except PedidoInexistente:
        raise HTTPException(404, "pedido não encontrado")
    except PendenciaInexistente:
        raise HTTPException(409, "não existe pendência com esse id nesse pedido")
    except RespostaInvalida as erro:
        raise HTTPException(422, str(erro))


@app.get("/pedidos/{pedido_id}")
async def consultar_pedido(pedido_id: str, request: Request) -> dict[str, Any]:
    try:
        return _esteira(request).consultar(pedido_id)
    except PedidoInexistente:
        raise HTTPException(404, "pedido não encontrado")


@app.get("/pedidos/{pedido_id}/trilha")
async def consultar_trilha(pedido_id: str, request: Request) -> list[dict[str, Any]]:
    try:
        _esteira(request).consultar(pedido_id)
    except PedidoInexistente:
        raise HTTPException(404, "pedido não encontrado")
    return _esteira(request).banco.trilha(pedido_id)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    uvicorn.run(app, host="127.0.0.1", port=8000)
