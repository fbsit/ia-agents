"""
Conexion unica para los stores escritos contra sqlite3: SQLite local o Postgres.

Los stores (memoria, conectores, flujos, commerce, skills, voz, coding, uso,
evaluacion, ...) se escribieron con `sqlite3.connect(path)`, SQL con `?` y
`row_factory = sqlite3.Row`. En vez de duplicar cada uno con una version
Postgres, abren la conexion con `connect(path)` de este modulo:

- `PERSISTENCE_BACKEND=postgres` (o `POSTGRES_DSN` / `DATABASE_URL` sin backend
  explicito): devuelve `PgCompatConnection`, que traduce el dialecto SQLite que
  usan los stores y emula la API de sqlite3 (filas por indice y por nombre,
  `executescript`, `with conn:` = transaccion, errores `sqlite3.*`).
- En cualquier otro caso: `sqlite3.connect(path)` tal cual.

Dialecto traducido: placeholders `?`, `INSERT OR IGNORE/REPLACE`, `IFNULL`,
`LIKE` (case-insensitive como en SQLite), `MAX(a, b)`/`MIN(a, b)` escalares,
`rowid`, `PRAGMA table_info` y tipos de DDL (`AUTOINCREMENT`, `INTEGER` ->
`BIGINT` porque guardamos timestamps en ms, `REAL`, `BLOB`). Lo que no esta en
esa lista no se traduce: SQL nuevo en estos stores debe limitarse a ese
subconjunto (o ser SQL estandar).
"""

from __future__ import annotations

import os
import queue
import re
import sqlite3
import threading
from decimal import Decimal
from typing import Any, Iterable, Sequence

from clasificacion_langchain.persistence import pg_connections


# --------------------------------------------------------------------- config
def shared_postgres_dsn() -> str | None:
    """DSN de Postgres si la persistencia es postgres; None si se usa SQLite."""
    backend = os.getenv("PERSISTENCE_BACKEND", "").strip().lower()
    dsn = os.getenv("POSTGRES_DSN", "").strip() or os.getenv("DATABASE_URL", "").strip()
    if backend == "postgres" or (not backend and dsn):
        if not dsn:
            raise ValueError("POSTGRES_DSN o DATABASE_URL es requerido cuando PERSISTENCE_BACKEND=postgres")
        return dsn
    return None


def connect(db_path: str, *, timeout: float = 30, check_same_thread: bool = True) -> Any:
    """Reemplazo de `sqlite3.connect(db_path, ...)` que respeta PERSISTENCE_BACKEND."""
    test_dsn = os.getenv("DBAPI_TEST_POSTGRES_DSN", "").strip()
    if test_dsn:
        return PgCompatConnection(_schema_scoped_dsn(test_dsn, str(db_path)))
    dsn = shared_postgres_dsn()
    if dsn:
        return PgCompatConnection(dsn)
    return sqlite3.connect(db_path, timeout=timeout, check_same_thread=check_same_thread)


_TEST_SCHEMAS: dict[str, str] = {}
_TEST_SCHEMAS_LOCK = threading.Lock()


def _schema_scoped_dsn(base_dsn: str, db_path: str) -> str:
    """Solo tests (DBAPI_TEST_POSTGRES_DSN): un schema por archivo SQLite, para aislar cada test
    igual que su archivo temporal y correr la suite entera contra Postgres."""
    import hashlib

    import psycopg

    with _TEST_SCHEMAS_LOCK:
        cached = _TEST_SCHEMAS.get(db_path)
        if cached:
            return cached
        schema = "t_" + hashlib.sha1(db_path.encode("utf-8")).hexdigest()[:16]
        with psycopg.connect(base_dsn, autocommit=True) as conn:
            conn.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
        separator = "&" if "?" in base_dsn else "?"
        scoped = f"{base_dsn}{separator}options=-csearch_path%3D{schema}"
        _TEST_SCHEMAS[db_path] = scoped
        return scoped


# ------------------------------------------------------------------ traduccion
_PRAGMA_TABLE_INFO = re.compile(r"^\s*PRAGMA\s+table_info\s*\(\s*['\"]?(\w+)['\"]?\s*\)\s*;?\s*$", re.IGNORECASE)
_PRAGMA_ANY = re.compile(r"^\s*PRAGMA\b", re.IGNORECASE)
_DDL = re.compile(r"^\s*(CREATE\s+TABLE|ALTER\s+TABLE)\b", re.IGNORECASE)
_INSERT_OR = re.compile(r"^\s*INSERT\s+OR\s+(IGNORE|REPLACE)\s+INTO\s+(\w+)", re.IGNORECASE)
_DML = re.compile(r"^\s*(INSERT|UPDATE|DELETE|REPLACE)\b", re.IGNORECASE)
_INSERT_COLUMNS = re.compile(r"^\s*INSERT\s+INTO\s+\w+\s*\(([^)]*)\)", re.IGNORECASE)


def _split_code_and_strings(sql: str) -> list[tuple[bool, str]]:
    """Parte el SQL en tramos (es_codigo, texto) separando los literales '...'."""
    parts: list[tuple[bool, str]] = []
    buf: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            if buf:
                parts.append((True, "".join(buf)))
                buf = []
            j = i + 1
            while j < n:
                if sql[j] == "'":
                    if j + 1 < n and sql[j + 1] == "'":
                        j += 2
                        continue
                    break
                j += 1
            parts.append((False, sql[i : j + 1]))
            i = j + 1
            continue
        buf.append(ch)
        i += 1
    if buf:
        parts.append((True, "".join(buf)))
    return parts


def _scalar_minmax(code: str) -> str:
    """MAX(a, b) / MIN(a, b) escalares de SQLite -> GREATEST / LEAST."""
    out: list[str] = []
    pattern = re.compile(r"\b(MAX|MIN)\s*\(", re.IGNORECASE)
    pos = 0
    for match in pattern.finditer(code):
        if match.start() < pos:
            continue
        depth, j, top_comma = 1, match.end(), False
        while j < len(code) and depth:
            if code[j] == "(":
                depth += 1
            elif code[j] == ")":
                depth -= 1
            elif code[j] == "," and depth == 1:
                top_comma = True
            j += 1
        if top_comma:
            name = "GREATEST" if match.group(1).upper() == "MAX" else "LEAST"
            out.append(code[pos : match.start()])
            out.append(name + "(")
            pos = match.end()
    out.append(code[pos:])
    return "".join(out)


def _translate_code(code: str, *, ddl: bool, has_params: bool) -> str:
    if has_params:
        code = code.replace("%", "%%").replace("?", "%s")
    code = re.sub(r"\bIFNULL\s*\(", "COALESCE(", code, flags=re.IGNORECASE)
    code = re.sub(r"(?<!I)\bLIKE\b", "ILIKE", code, flags=re.IGNORECASE)
    code = re.sub(r"\browid\b", "ctid", code, flags=re.IGNORECASE)
    code = _scalar_minmax(code)
    if ddl:
        code = re.sub(r"\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b", "BIGSERIAL PRIMARY KEY", code, flags=re.IGNORECASE)
        code = re.sub(r"\bINTEGER\b", "BIGINT", code, flags=re.IGNORECASE)
        code = re.sub(r"\bREAL\b", "DOUBLE PRECISION", code, flags=re.IGNORECASE)
        code = re.sub(r"\bBLOB\b", "BYTEA", code, flags=re.IGNORECASE)
    return code


def translate_sql(sql: str, *, has_params: bool) -> str:
    """Traduce una sentencia del dialecto SQLite de los stores a Postgres (sin INSERT OR)."""
    ddl = bool(_DDL.match(sql))
    if has_params:
        # psycopg interpreta '%' en toda la consulta (tambien dentro de literales) cuando hay parametros.
        pieces = [
            _translate_code(text, ddl=ddl, has_params=True) if is_code else text.replace("%", "%%")
            for is_code, text in _split_code_and_strings(sql)
        ]
    else:
        pieces = [
            _translate_code(text, ddl=ddl, has_params=False) if is_code else text
            for is_code, text in _split_code_and_strings(sql)
        ]
    return "".join(pieces).strip().rstrip(";")


def split_script(script: str) -> list[str]:
    statements: list[str] = []
    current: list[str] = []
    for is_code, text in _split_code_and_strings(script):
        if not is_code:
            current.append(text)
            continue
        chunks = text.split(";")
        for index, chunk in enumerate(chunks):
            current.append(chunk)
            if index < len(chunks) - 1:
                statement = "".join(current).strip()
                if statement:
                    statements.append(statement)
                current = []
    tail = "".join(current).strip()
    if tail:
        statements.append(tail)
    return statements


# ------------------------------------------------------------------------ filas
class CompatRow(tuple):
    """Fila accesible por indice y por nombre, como sqlite3.Row (dict(row) funciona)."""

    _names: tuple[str, ...] = ()

    def __new__(cls, names: Sequence[str], values: Iterable[Any]) -> "CompatRow":
        row = super().__new__(cls, tuple(values))
        row._names = tuple(names)
        return row

    def keys(self) -> list[str]:
        return list(self._names)

    def __getitem__(self, key: Any) -> Any:  # type: ignore[override]
        if isinstance(key, str):
            try:
                return tuple.__getitem__(self, self._names.index(key))
            except ValueError:
                raise IndexError(f"No item with that key: {key}") from None
        return tuple.__getitem__(self, key)


def _normalize_value(value: Any) -> Any:
    # SUM/AVG de Postgres devuelven numeric (Decimal); SQLite devolvia int/float.
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, memoryview):
        return bytes(value)
    return value


def _row_factory(cursor: Any):
    names = [column.name for column in (cursor.description or [])]

    def make_row(values: Sequence[Any]) -> CompatRow:
        return CompatRow(names, (_normalize_value(value) for value in values))

    return make_row


class _ListCursor:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows
        self.rowcount = len(rows)
        self.description = None

    def fetchone(self) -> Any:
        return self._rows.pop(0) if self._rows else None

    def fetchall(self) -> list[Any]:
        rows, self._rows = self._rows, []
        return rows

    def __iter__(self):
        return iter(self.fetchall())


# --------------------------------------------------------------------- errores
def _map_error(exc: Exception) -> Exception:
    import psycopg

    if isinstance(exc, psycopg.errors.IntegrityError):
        return sqlite3.IntegrityError(str(exc))
    if isinstance(exc, (psycopg.errors.ProgrammingError, psycopg.errors.OperationalError)):
        return sqlite3.OperationalError(str(exc))
    if isinstance(exc, psycopg.Error):
        return sqlite3.DatabaseError(str(exc))
    return exc


def _adapt_params(params: Any) -> Any:
    if params is None:
        return None
    if isinstance(params, dict):
        return {key: int(value) if isinstance(value, bool) else value for key, value in params.items()}
    # SQLite guarda booleanos como 0/1 en columnas INTEGER; Postgres no castea bool -> bigint.
    return tuple(int(value) if isinstance(value, bool) else value for value in params)


# ------------------------------------------------------------------- conexion
_TABLE_META: dict[tuple[str, str], tuple[list[str], list[str]]] = {}
_TABLE_META_LOCK = threading.Lock()


class PgCompatConnection:
    """Conexion Postgres con la superficie de sqlite3.Connection que usan los stores.

    Semantica: las sentencias abren una transaccion implicita; `with conn:` hace commit
    (o rollback si hubo excepcion) y devuelve la conexion al pool. Un error dentro de la
    transaccion revierte solo esa sentencia (savepoint), como en SQLite, para que los
    `try: ALTER TABLE ... except sqlite3.OperationalError` sigan funcionando.
    """

    row_factory: Any = None  # aceptado y ignorado: las filas siempre son CompatRow

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._conn: Any = None

    # -- ciclo de vida
    def _raw(self) -> Any:
        if self._conn is None:
            self._conn = _acquire(self._dsn)
        return self._conn

    def _in_transaction(self) -> bool:
        if self._conn is None:
            return False
        from psycopg import pq

        return self._conn.info.transaction_status == pq.TransactionStatus.INTRANS

    def commit(self) -> None:
        if self._in_transaction():
            self._conn.execute("COMMIT")

    def rollback(self) -> None:
        if self._in_transaction():
            self._conn.execute("ROLLBACK")

    def close(self) -> None:
        conn = self._conn
        if conn is None:
            return
        try:
            self.rollback()
        except Exception:  # noqa: BLE001
            self._conn = None
            pg_connections._discard(conn)
            return
        self._conn = None
        _release(self._dsn, conn)

    def __enter__(self) -> "PgCompatConnection":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            if exc_type is None:
                self.commit()
            else:
                self.rollback()
        finally:
            self.close()

    def __del__(self) -> None:  # conexiones abiertas sin `with` ni close()
        try:
            self.close()
        except Exception:  # noqa: BLE001
            pass

    # -- ejecucion
    def execute(self, sql: str, params: Any = None) -> Any:
        table_info = _PRAGMA_TABLE_INFO.match(sql)
        if table_info:
            return _ListCursor(self._table_info(table_info.group(1)))
        if _PRAGMA_ANY.match(sql):
            return _ListCursor([])
        has_params = bool(params)
        statement = self._rewrite_insert_or(sql, has_params=has_params)
        return self._run(statement, _adapt_params(params) if has_params else None)

    def executemany(self, sql: str, seq_of_params: Iterable[Any]) -> Any:
        cursor = None
        for params in seq_of_params:
            cursor = self.execute(sql, params)
        return cursor

    def executescript(self, script: str) -> Any:
        self.commit()  # como sqlite3: confirma lo pendiente antes del script
        for statement in split_script(script):
            self.execute(statement)
        self.commit()
        return _ListCursor([])

    def cursor(self) -> "PgCompatConnection":
        return self

    def _run(self, statement: str, params: Any) -> Any:
        conn = self._raw()
        cursor = conn.cursor(row_factory=_row_factory)
        try:
            # Como sqlite3: la transaccion implicita se abre solo antes de escribir. Lecturas y DDL
            # fuera de ella van en autocommit y no dejan locks tomados (si no, un SELECT de un
            # store bloqueaba el CREATE/ALTER de otro hasta el commit).
            # BEGIN/SAVEPOINT van por conn.execute (otro cursor): el cursor devuelto debe conservar
            # rowcount y filas de la sentencia, no los del RELEASE.
            if _DML.match(statement) and not self._in_transaction():
                conn.execute("BEGIN")
            if self._in_transaction():
                conn.execute("SAVEPOINT dbapi_stmt")
                try:
                    cursor.execute(statement, params)
                except Exception:
                    conn.execute("ROLLBACK TO SAVEPOINT dbapi_stmt")
                    raise
                conn.execute("RELEASE SAVEPOINT dbapi_stmt")
            else:
                cursor.execute(statement, params)
        except Exception as exc:  # noqa: BLE001
            mapped = _map_error(exc)
            if mapped is exc:
                raise
            raise mapped from exc
        return cursor

    # -- dialecto que necesita metadatos
    def _table_meta(self, table: str) -> tuple[list[str], list[str]]:
        key = (self._dsn, table.lower())
        with _TABLE_META_LOCK:
            cached = _TABLE_META.get(key)
        if cached is not None:
            return cached
        conn = self._raw()
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = %s ORDER BY ordinal_position",
                (table.lower(),),
            )
            columns = [row[0] for row in cursor.fetchall()]
            cursor.execute(
                "SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid "
                "AND a.attnum = ANY(i.indkey) WHERE i.indrelid = to_regclass(%s) AND i.indisprimary",
                (table.lower(),),
            )
            primary_key = [row[0] for row in cursor.fetchall()]
        meta = (columns, primary_key)
        if columns:
            with _TABLE_META_LOCK:
                _TABLE_META[key] = meta
        return meta

    def _table_info(self, table: str) -> list[CompatRow]:
        columns, primary_key = self._table_meta(table)
        # Una ALTER TABLE posterior agrega columnas: no cachear el resultado del PRAGMA.
        with _TABLE_META_LOCK:
            _TABLE_META.pop((self._dsn, table.lower()), None)
        names = ("cid", "name", "type", "notnull", "dflt_value", "pk")
        return [CompatRow(names, (index, name, "", 0, None, int(name in primary_key))) for index, name in enumerate(columns)]

    def _rewrite_insert_or(self, sql: str, *, has_params: bool) -> str:
        match = _INSERT_OR.match(sql)
        if not match:
            return translate_sql(sql, has_params=has_params)
        mode, table = match.group(1).upper(), match.group(2)
        plain = "INSERT INTO " + table + sql[match.end() :]
        translated = translate_sql(plain, has_params=has_params)
        if mode == "IGNORE":
            return translated + " ON CONFLICT DO NOTHING"
        columns, primary_key = self._table_meta(table)
        if not primary_key:
            raise sqlite3.OperationalError(f"INSERT OR REPLACE sobre {table} sin primary key en Postgres")
        explicit = _INSERT_COLUMNS.match(plain)
        inserted = [item.strip().strip('"').lower() for item in explicit.group(1).split(",")] if explicit else columns
        updates = [column for column in inserted if column not in primary_key]
        conflict = ", ".join(primary_key)
        if not updates:
            return f"{translated} ON CONFLICT ({conflict}) DO NOTHING"
        assignments = ", ".join(f"{column} = EXCLUDED.{column}" for column in updates)
        return f"{translated} ON CONFLICT ({conflict}) DO UPDATE SET {assignments}"


# ------------------------------------------------------------------------ pool
# Pool propio (clave distinta a la de pg_connections): estas conexiones van en autocommit y
# los repos Postgres dedicados esperan conexiones transaccionales.
def _pool_key(dsn: str) -> str:
    return "dbapi::" + dsn


def _acquire(dsn: str) -> Any:
    import psycopg

    pool = pg_connections._pool_for(_pool_key(dsn))
    while True:
        try:
            candidate = pool.get_nowait()
        except queue.Empty:
            return psycopg.connect(dsn, autocommit=True)
        if pg_connections._is_usable(candidate):
            return candidate
        pg_connections._discard(candidate)


def _release(dsn: str, conn: Any) -> None:
    # En modo test cada archivo SQLite es un schema (y un DSN) distinto: un pool por test
    # acumularia conexiones ociosas hasta agotar max_connections. Ahi se cierran.
    if not pg_connections._is_usable(conn) or os.getenv("DBAPI_TEST_POSTGRES_DSN", "").strip():
        pg_connections._discard(conn)
        return
    try:
        pg_connections._pool_for(_pool_key(dsn)).put_nowait(conn)
    except queue.Full:
        pg_connections._discard(conn)
