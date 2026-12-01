"""Postgres access: one small synchronous pool and dict-row helpers."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any

from pgvector.psycopg import register_vector
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from .config import settings

_pool: ConnectionPool | None = None


def _configure(conn):
    register_vector(conn)


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(settings.database_url, min_size=1, max_size=10, open=True, configure=_configure,
                               kwargs={"row_factory": dict_row, "autocommit": True})
    return _pool


def q(sql: str, params: Any = None) -> list[dict]:
    with pool().connection() as c:
        cur = c.execute(sql, params)
        return cur.fetchall() if cur.description else []


def q1(sql: str, params: Any = None) -> dict | None:
    rows = q(sql, params)
    return rows[0] if rows else None


@contextmanager
def tx():
    with pool().connection() as c, c.transaction():
        yield c


def J(v: Any) -> Jsonb:
    return Jsonb(v)


def migrate():
    """Apply the schema. The vector extension must exist before register_vector runs."""
    import psycopg

    with psycopg.connect(settings.database_url, autocommit=True) as c:
        c.execute((Path(__file__).parent / "schema.sql").read_text())
