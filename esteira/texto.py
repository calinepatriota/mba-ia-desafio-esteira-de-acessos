"""Normalização de texto em português."""

import unicodedata


def normalizar(texto: str) -> str:
    """Minúsculas, sem acentos e com um único espaço entre as palavras."""
    decomposto = unicodedata.normalize("NFKD", texto.casefold())
    sem_acentos = "".join(c for c in decomposto if not unicodedata.combining(c))
    return " ".join(sem_acentos.split())
