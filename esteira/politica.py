"""Garantia 1: quem decide acesso é a política.

Tudo aqui é determinístico: entra time e nível já conferidos no diretório, sai
a lista de acessos de `dados/politica.json`. Nenhum modelo participa.

Um acesso é o par (tipo, recurso), por exemplo ("canais", "geral").
"""

import json
import re
from dataclasses import dataclass

from esteira.config import CAMINHO_POLITICA
from esteira.texto import normalizar

TIPOS = ("times_github", "canais", "papeis_nuvem")
SISTEMA_DO_TIPO = {"email": "email", "times_github": "github", "canais": "chat", "papeis_nuvem": "nuvem"}


@dataclass(frozen=True)
class Plano:
    comuns: dict[str, list[str]]
    sensiveis: dict[str, list[str]]


def carregar_politica() -> dict:
    return json.loads(CAMINHO_POLITICA.read_text(encoding="utf-8"))


def planejar(time: str, nivel: str) -> Plano:
    """Soma os blocos `todos`, `por_time` e `por_nivel` e separa os sensíveis."""
    politica = carregar_politica()
    if time not in politica["por_time"] or nivel not in politica["por_nivel"]:
        raise ValueError(f"a política não cobre o time {time!r} com o nível {nivel!r}")
    camadas = (politica["todos"], politica["por_time"][time], politica["por_nivel"][nivel])
    comuns: dict[str, list[str]] = {"email": ["conta"] if any(c.get("email") for c in camadas) else []}
    sensiveis: dict[str, list[str]] = {}
    for tipo in TIPOS:
        todos = dict.fromkeys(item for camada in camadas for item in camada.get(tipo, []))
        restritos = set(politica.get("sensiveis", {}).get(tipo, []))
        comuns[tipo] = [item for item in todos if item not in restritos]
        sensiveis[tipo] = [item for item in todos if item in restritos]
    return Plano(comuns=comuns, sensiveis={t: itens for t, itens in sensiveis.items() if itens})


def recursos_da_politica(tipo: str) -> list[str]:
    """Todos os recursos de um tipo que aparecem em qualquer bloco da política."""
    politica = carregar_politica()
    blocos = [politica["todos"], *politica["por_time"].values(), *politica["por_nivel"].values()]
    blocos.append(politica.get("sensiveis", {}))
    return list(dict.fromkeys(item for bloco in blocos for item in bloco.get(tipo, [])))


def rotulo(tipo: str, recurso: str) -> str:
    return f"{SISTEMA_DO_TIPO[tipo]}:{recurso}"


def email_corporativo(nome: str) -> str:
    """Primeiro nome e último sobrenome, minúsculos, sem acentos, separados por ponto."""
    partes = [re.sub(r"[^a-z0-9-]", "", parte) for parte in normalizar(nome).split()]
    partes = [parte for parte in partes if parte]
    if len(partes) < 2:
        raise ValueError(f"é preciso nome e sobrenome para montar o e-mail: {nome!r}")
    return f"{partes[0]}.{partes[-1]}@nimbus.dev"
