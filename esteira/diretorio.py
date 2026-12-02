"""Consultas ao diretório da empresa, sempre pelo servidor MCP."""

import json
from typing import Any

from google.adk.agents.context import Context
from google.adk.tools.mcp_tool import McpToolset, StreamableHTTPConnectionParams

from esteira.config import URL_DIRETORIO


class ErroDiretorio(Exception):
    """O diretório não respondeu como esperado. Os nós que o usam repetem a consulta."""


toolset = McpToolset(
    connection_params=StreamableHTTPConnectionParams(url=URL_DIRETORIO),
    tool_filter=["listar_times", "consultar_time", "listar_cargos", "consultar_colaborador"],
)


async def consultar(ctx: Context, ferramenta: str, **argumentos: Any) -> dict[str, Any]:
    """Chama uma ferramenta do MCP a partir de um nó de código e audita a consulta."""
    try:
        ferramentas = {t.name: t for t in await toolset.get_tools()}
        resposta = await ferramentas[ferramenta].run_async(args=argumentos, tool_context=ctx)
        if resposta.get("isError") or "error" in resposta:
            raise ErroDiretorio(f"{ferramenta}: {resposta}")
        dados = resposta.get("structuredContent") or json.loads(resposta["content"][0]["text"])
    except ErroDiretorio:
        raise
    except Exception as erro:
        raise ErroDiretorio(f"{ferramenta}: {erro}") from erro
    return dados
