from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from clasificacion_langchain.persistence.dbapi import CompatRow, split_script, translate_sql  # noqa: E402


def test_placeholders_and_percent_escaping() -> None:
    sql = "SELECT * FROM t WHERE a = ? AND b LIKE '%x?%' AND c = ?"
    assert translate_sql(sql, has_params=True) == "SELECT * FROM t WHERE a = %s AND b ILIKE '%%x?%%' AND c = %s"
    # Sin parametros psycopg no interpreta '%': no se escapa.
    assert translate_sql("SELECT '%' FROM t", has_params=False) == "SELECT '%' FROM t"


def test_sqlite_functions() -> None:
    assert translate_sql("SELECT IFNULL(a, '') FROM t", has_params=False) == "SELECT COALESCE(a, '') FROM t"
    assert translate_sql("UPDATE t SET v = MAX(t.v, excluded.v)", has_params=False) == "UPDATE t SET v = GREATEST(t.v, excluded.v)"
    # MAX agregado (un argumento) no se toca.
    assert translate_sql("SELECT MAX(v), MIN(w) FROM t", has_params=False) == "SELECT MAX(v), MIN(w) FROM t"
    assert translate_sql("SELECT * FROM t ORDER BY created_at, rowid", has_params=False).endswith("ORDER BY created_at, ctid")


def test_ddl_types() -> None:
    ddl = "CREATE TABLE IF NOT EXISTS t (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, score REAL, raw BLOB, name TEXT)"
    out = translate_sql(ddl, has_params=False)
    assert "id BIGSERIAL PRIMARY KEY" in out
    assert "ts BIGINT NOT NULL" in out and "score DOUBLE PRECISION" in out and "raw BYTEA" in out
    # Fuera de DDL, INTEGER (p. ej. en un CAST) no se reescribe.
    assert translate_sql("SELECT CAST(x AS INTEGER) FROM t", has_params=False) == "SELECT CAST(x AS INTEGER) FROM t"


def test_split_script_respects_string_literals() -> None:
    script = "CREATE TABLE a (x TEXT DEFAULT 'a;b');\nCREATE INDEX i ON a(x);\n"
    assert split_script(script) == ["CREATE TABLE a (x TEXT DEFAULT 'a;b')", "CREATE INDEX i ON a(x)"]


def test_compat_row_behaves_like_sqlite_row() -> None:
    row = CompatRow(["id", "name"], (7, "ana"))
    assert row[0] == 7 and row["name"] == "ana"
    assert dict(row) == {"id": 7, "name": "ana"}
    assert row.keys() == ["id", "name"]
