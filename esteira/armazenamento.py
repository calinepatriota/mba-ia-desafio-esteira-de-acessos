"""Pedidos, acessos efetivados e trilha de auditoria, persistidos em SQLite."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from esteira.config import PASTA_VAR

ESQUEMA = """
CREATE TABLE IF NOT EXISTS pedidos (
    id TEXT PRIMARY KEY,
    situacao TEXT NOT NULL,
    pendencia TEXT,
    pedido TEXT
);
CREATE TABLE IF NOT EXISTS acessos (
    pedido_id TEXT NOT NULL,
    operacao TEXT NOT NULL,
    recurso TEXT NOT NULL,
    UNIQUE (pedido_id, operacao, recurso)
);
CREATE TABLE IF NOT EXISTS trilha (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    pedido_id TEXT NOT NULL,
    horario TEXT NOT NULL,
    etapa TEXT NOT NULL,
    detalhe TEXT NOT NULL
);
"""


class Armazenamento:
    def __init__(self, caminho: Path = PASTA_VAR / "esteira.db") -> None:
        caminho.parent.mkdir(parents=True, exist_ok=True)
        self.caminho = caminho
        with self._conexao() as banco:
            banco.executescript(ESQUEMA)

    @contextmanager
    def _conexao(self) -> Iterator[sqlite3.Connection]:
        banco = sqlite3.connect(self.caminho, timeout=30)
        try:
            with banco:
                yield banco
        finally:
            banco.close()

    # Pedidos

    def criar_pedido(self, pedido_id: str) -> None:
        with self._conexao() as banco:
            banco.execute("INSERT INTO pedidos (id, situacao) VALUES (?, 'falhou')", (pedido_id,))

    def definir_situacao(self, pedido_id: str, situacao: str, pendencia: dict | None = None) -> None:
        with self._conexao() as banco:
            banco.execute(
                "UPDATE pedidos SET situacao = ?, pendencia = ? WHERE id = ?",
                (situacao, _json(pendencia), pedido_id),
            )

    def definir_pedido(self, pedido_id: str, pedido: dict) -> None:
        with self._conexao() as banco:
            banco.execute("UPDATE pedidos SET pedido = ? WHERE id = ?", (_json(pedido), pedido_id))

    def obter(self, pedido_id: str) -> dict[str, Any] | None:
        """Devolve o pedido no formato do contrato da API, ou None se não existir."""
        with self._conexao() as banco:
            linha = banco.execute(
                "SELECT situacao, pendencia, pedido FROM pedidos WHERE id = ?", (pedido_id,)
            ).fetchone()
            if linha is None:
                return None
            acessos = banco.execute(
                "SELECT operacao, recurso FROM acessos WHERE pedido_id = ? ORDER BY rowid", (pedido_id,)
            ).fetchall()
        situacao, pendencia, pedido = linha
        return {
            "pedido_id": pedido_id,
            "situacao": situacao,
            "pendencia": json.loads(pendencia) if pendencia else None,
            "pedido": json.loads(pedido) if pedido else None,
            "acessos": {
                "criados": [r for op, r in acessos if op == "criado"],
                "revogados": [r for op, r in acessos if op == "revogado"],
            },
        }

    def registrar_acesso(self, pedido_id: str, operacao: str, recurso: str) -> None:
        with self._conexao() as banco:
            banco.execute("INSERT OR IGNORE INTO acessos VALUES (?, ?, ?)", (pedido_id, operacao, recurso))

    # Trilha

    def auditar(self, pedido_id: str, etapa: str, detalhe: Any) -> None:
        horario = datetime.now().astimezone().isoformat(timespec="milliseconds")
        with self._conexao() as banco:
            banco.execute(
                "INSERT INTO trilha (pedido_id, horario, etapa, detalhe) VALUES (?, ?, ?, ?)",
                (pedido_id, horario, etapa, _json(detalhe)),
            )

    def trilha(self, pedido_id: str) -> list[dict[str, Any]]:
        with self._conexao() as banco:
            linhas = banco.execute(
                "SELECT horario, etapa, detalhe FROM trilha WHERE pedido_id = ? ORDER BY seq", (pedido_id,)
            ).fetchall()
        return [{"horario": h, "etapa": e, "detalhe": json.loads(d)} for h, e, d in linhas]


def _json(valor: Any) -> str | None:
    return None if valor is None else json.dumps(valor, ensure_ascii=False, default=str)
