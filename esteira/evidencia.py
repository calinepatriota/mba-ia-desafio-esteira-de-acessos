"""Cargo e nível só valem se o RH os escreveu.

O diretório diz se um valor existe, não se alguém o informou: diante de
"engenheira no time de Dados", o modelo pode escolher um cargo válido por conta
própria. Estas funções exigem a evidência no texto. Na dúvida devolvem False e o
fluxo pergunta ao RH.
"""

import re
from collections.abc import Iterable

from esteira.texto import normalizar

GRAFIAS_DE_NIVEL = {
    "junior": r"junior(es)?|jr",
    "pleno": r"plen[oa]s?|pl",
    "senior": r"senior(es)?|sr",
}


def _limpar(trecho: str, nome: str, times: Iterable[str]) -> str:
    """Só palavras, sem o nome da pessoa e sem as menções a times ("time de Dados")."""
    limpo = " ".join(re.findall(r"[a-z0-9]+", normalizar(trecho)))
    if nome:
        limpo = limpo.replace(" ".join(re.findall(r"[a-z0-9]+", normalizar(nome))), " ")
    for time in map(normalizar, times):
        limpo = re.sub(rf"\b(time|equipe|squad|area)( (de|do|da|dos|das|e))* {re.escape(time)}\b", " ", limpo)
    return limpo


def nivel_foi_dito(nivel: str, trechos: Iterable[str], nome: str, times: Iterable[str]) -> bool:
    padrao = rf"\b({GRAFIAS_DE_NIVEL.get(nivel, re.escape(nivel))})\b"
    return any(re.search(padrao, _limpar(t, nome, times)) for t in trechos)


def cargo_foi_dito(
    cargo: str, trechos: Iterable[str], respostas_sobre_cargo: Iterable[str], nome: str, times: Iterable[str]
) -> bool:
    """Exige função e especialidade juntas, como em "engenheira de dados".

    Respondendo a uma pergunta sobre o cargo, a especialidade basta ("de software").
    """
    funcao, *resto = [p for p in cargo.split("-") if p != "de"]
    if not resto:
        return any(re.search(rf"\b{funcao[:3]}", _limpar(t, nome, times)) for t in trechos)
    especialidade = resto[-1].rstrip("s")
    inicio = rf"\b{funcao[:3]}\w*"
    junto = rf"{inicio}( \w+){{0,2}}? (de|em) {especialidade}|\b{especialidade}\w* {inicio}"
    if any(re.search(junto, _limpar(t, nome, times)) for t in trechos):
        return True
    return any(re.search(rf"\b{especialidade}", _limpar(t, nome, times)) for t in respostas_sobre_cargo)
