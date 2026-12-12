"""
Migra una base SQLite (motor o platform-api) a Postgres, y opcionalmente los archivos a S3.

Uso (dentro de la red del stack Docker):

    python -m clasificacion_langchain.cli.migrate_sqlite_to_postgres \\
        --sqlite /src/local_api.db --dsn postgresql://.../ai_engine --create-missing \\
        --documents-root /src/knowledge --artifacts-root /src/skill_artifacts \\
        --knowledge-root /app/data/agents_knowledge --index-root /app/data/agents_index

- Copia cada tabla a la tabla homonima de Postgres convirtiendo por el tipo de la columna destino
  (fechas ISO de SQLite -> epoch o timestamptz segun corresponda, 0/1 -> boolean, etc.). Solo copia
  las columnas que existen en ambos lados y reporta las que quedan afuera con datos.
- --create-missing crea las tablas que no existen con el DDL de SQLite traducido (persistence/dbapi).
- Filas existentes (misma primary key) no se pisan: ON CONFLICT DO NOTHING. Se puede re-ejecutar.
- Ajusta las secuencias de columnas BIGSERIAL al maximo copiado.
- --documents-root sube a S3 los documentos con storage_provider=local y actualiza su registro;
  --artifacts-root sube el contenido de skill artifacts. Usa la misma configuracion S3_* del motor.
- --knowledge-root / --index-root reescriben knowledge_dir e index_path de los agentes (las rutas
  de Windows no existen en el contenedor); despues hay que reconstruir los indices.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from clasificacion_langchain.persistence.dbapi import translate_sql


def _parse_iso(value: str) -> datetime | None:
    text = value.strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def convert(value: Any, pg_type: str) -> Any:
    if value is None:
        return None
    if pg_type in {"bigint", "integer", "smallint"}:
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, (int, float)):
            return int(value)
        text = str(value).strip()
        if not text:
            return None
        try:
            return int(float(text))
        except ValueError:
            parsed = _parse_iso(text)
            return int(parsed.timestamp()) if parsed else None
    if pg_type == "boolean":
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "t", "yes"}
        return bool(value)
    if pg_type.startswith("timestamp"):
        if isinstance(value, (int, float)):
            seconds = value / 1000 if value > 100_000_000_000 else value
            return datetime.fromtimestamp(seconds, tz=UTC)
        text = str(value).strip()
        return _parse_iso(text) if text else None
    if pg_type in {"double precision", "real", "numeric"}:
        text = str(value).strip()
        return float(text) if text else None
    if pg_type == "bytea":
        return value if isinstance(value, bytes) else str(value).encode("utf-8")
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value) if not isinstance(value, str) else value


def _pg_columns(cur: Any, table: str) -> dict[str, str]:
    cur.execute(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = %s ORDER BY ordinal_position",
        (table.lower(),),
    )
    return {name: data_type for name, data_type in cur.fetchall()}


def _dependency_order(src: sqlite3.Connection, tables: list[str]) -> list[str]:
    """Tablas referenciadas por claves foraneas primero (las padres antes que las hijas)."""
    parents = {
        table: {row[2] for row in src.execute(f'PRAGMA foreign_key_list("{table}")') if row[2] in tables and row[2] != table}
        for table in tables
    }
    ordered: list[str] = []
    pending = sorted(tables)
    while pending:
        ready = [table for table in pending if parents[table] <= set(ordered)]
        if not ready:  # ciclo: se agregan en orden alfabetico
            ready = pending[:1]
        for table in ready:
            ordered.append(table)
            pending.remove(table)
    return ordered


def copy_tables(src: sqlite3.Connection, pg: Any, *, create_missing: bool) -> list[str]:
    report: list[str] = []
    ddl_by_table = {
        name: sql
        for name, sql in src.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    }
    for table in _dependency_order(src, list(ddl_by_table)):
        ddl = ddl_by_table[table]
        total = src.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
        with pg.cursor() as cur:
            columns = _pg_columns(cur, table)
            if not columns:
                if not create_missing:
                    report.append(f"{table}: no existe en Postgres ({total} filas sin copiar)")
                    continue
                cur.execute(translate_sql(ddl, has_params=False))
                pg.commit()
                columns = _pg_columns(cur, table)
                report.append(f"{table}: tabla creada")
            if total == 0:
                continue
            src_columns = [row[1] for row in src.execute(f'PRAGMA table_info("{table}")')]
            shared = [column for column in src_columns if column in columns]
            dropped = []
            for column in src_columns:
                if column in columns:
                    continue
                has_data = src.execute(f'SELECT COUNT(*) FROM "{table}" WHERE "{column}" IS NOT NULL AND "{column}" <> \'\'').fetchone()[0]
                if has_data:
                    dropped.append(column)
            placeholders = ", ".join(["%s"] * len(shared))
            column_list = ", ".join(f'"{column}"' for column in shared)
            insert = f'INSERT INTO "{table}" ({column_list}) VALUES ({placeholders}) ON CONFLICT DO NOTHING'
            inserted = 0
            select = f'SELECT {", ".join(chr(34) + c + chr(34) for c in shared)} FROM "{table}"'
            for row in src.execute(select):
                cur.execute(insert, tuple(convert(value, columns[column]) for value, column in zip(row, shared)))
                inserted += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
            # Secuencias de columnas seriales: al maximo copiado.
            for column in shared:
                cur.execute("SELECT pg_get_serial_sequence(%s, %s)", (table.lower(), column))
                sequence = cur.fetchone()[0]
                if sequence:
                    cur.execute(f'SELECT setval(%s, GREATEST((SELECT COALESCE(MAX("{column}"), 0) FROM "{table}"), 1))', (sequence,))
            pg.commit()
            line = f"{table}: {inserted}/{total} filas"
            if inserted < total:
                line += f" ({total - inserted} ya existian)"
            if dropped:
                line += f" · columnas sin destino con datos: {', '.join(dropped)}"
            report.append(line)
    return report


def migrate_documents(pg: Any, *, documents_root: Path, storage: Any) -> list[str]:
    report: list[str] = []
    with pg.cursor() as cur:
        cur.execute(
            "SELECT d.document_id, d.filename, d.storage_key, d.stored_path, d.content_type, a.agent_id, a.org_id, a.company_id "
            "FROM agent_documents d JOIN agents a ON a.agent_id = d.agent_id "
            "WHERE COALESCE(d.storage_provider, 'local') = 'local'"
        )
        rows = cur.fetchall()
        for document_id, filename, storage_key, stored_path, content_type, agent_id, org_id, company_id in rows:
            relative = (storage_key or stored_path or "").replace("\\", "/").strip("/")
            source = documents_root / relative
            if not source.is_file():
                report.append(f"documento {filename} ({document_id}): no se encontro {source}")
                continue
            key = f"{storage.prefix}/{org_id}/{company_id}/{agent_id}/{Path(relative).name}"
            storage.client.put_object(
                Bucket=storage.bucket, Key=key, Body=source.read_bytes(), ContentType=content_type or "application/octet-stream"
            )
            cur.execute(
                "UPDATE agent_documents SET storage_provider = 's3', storage_key = %s, stored_path = %s WHERE document_id = %s",
                (key, key, document_id),
            )
            report.append(f"documento {filename} -> s3://{storage.bucket}/{key}")
        pg.commit()
    return report


def migrate_artifacts(*, artifacts_root: Path, storage: Any) -> list[str]:
    report: list[str] = []
    for path in sorted(artifacts_root.rglob("*")):
        if not path.is_file() or path.suffix == ".tmp":
            continue
        relative = path.relative_to(artifacts_root).as_posix()
        key = f"{storage.prefix}/skill-artifacts/{relative}"
        storage.client.put_object(Bucket=storage.bucket, Key=key, Body=path.read_bytes())
        report.append(f"artefacto {relative} -> s3://{storage.bucket}/{key}")
    return report


def rewrite_agent_paths(pg: Any, *, knowledge_root: str, index_root: str) -> list[str]:
    with pg.cursor() as cur:
        cur.execute(
            "UPDATE agents SET knowledge_dir = %s || '/' || agent_id, index_path = %s || '/' || agent_id || '.joblib'",
            (knowledge_root.rstrip("/"), index_root.rstrip("/")),
        )
        count = cur.rowcount
    pg.commit()
    return [f"agentes: rutas reescritas ({count}) -> {knowledge_root}/<agent_id>, {index_root}/<agent_id>.joblib"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Migra una base SQLite a Postgres (y archivos a S3).")
    parser.add_argument("--sqlite", required=True, help="Ruta del archivo SQLite de origen")
    parser.add_argument("--dsn", required=True, help="DSN Postgres de destino")
    parser.add_argument("--create-missing", action="store_true", help="Crear tablas que no existan en Postgres")
    parser.add_argument("--documents-root", help="Raiz local de los documentos de agentes (storage_provider=local)")
    parser.add_argument("--artifacts-root", help="Directorio local de skill artifacts")
    parser.add_argument("--knowledge-root", help="Nueva raiz de knowledge_dir de los agentes")
    parser.add_argument("--index-root", help="Nueva raiz de index_path de los agentes")
    args = parser.parse_args(argv)

    import psycopg

    source_path = Path(args.sqlite)
    if not source_path.is_file():
        print(f"No existe {source_path}", file=sys.stderr)
        return 2
    src = sqlite3.connect(f"file:{source_path}?mode=ro", uri=True)
    report: list[str] = []
    with psycopg.connect(args.dsn) as pg:
        report += copy_tables(src, pg, create_missing=args.create_missing)
        storage = None
        if args.documents_root or args.artifacts_root:
            from clasificacion_langchain.agents.document_storage import build_document_storage_from_env

            storage = build_document_storage_from_env("/tmp/unused").s3_storage
            if storage is None:
                print("DOC_STORAGE_BACKEND=s3 y S3_* son necesarios para subir archivos", file=sys.stderr)
                return 2
        if args.documents_root:
            report += migrate_documents(pg, documents_root=Path(args.documents_root), storage=storage)
        if args.artifacts_root:
            report += migrate_artifacts(artifacts_root=Path(args.artifacts_root), storage=storage)
        if args.knowledge_root and args.index_root:
            report += rewrite_agent_paths(pg, knowledge_root=args.knowledge_root, index_root=args.index_root)
    src.close()
    for line in report:
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
