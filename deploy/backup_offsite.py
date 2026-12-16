"""
Respaldo diario fuera de la maquina (servicio `backup` del docker-compose). Ver deploy/BACKUPS.md.

Cada dia a BACKUP_HOUR_UTC (3 por defecto):
  1. pg_dump de ai_engine y platform_api (por la red del compose).
  2. Todos los objetos del bucket de documentos/indices (S3_*) -> bucket.tar.gz.
  3. El volumen del motor (montado en /enginedata, solo lectura) -> enginedata.tar.gz.
  4. SHA256SUMS y un solo archivo <fecha>.tar, cifrado con BACKUP_ENCRYPTION_PASSPHRASE (AES-256, openssl) si esta.
  5. Subida al bucket de respaldo BACKUP_S3_* (otro proveedor o region que el de produccion) y borrado de los
     respaldos con mas de BACKUP_KEEP_DAYS dias.
  6. Evento `backup_ok` / `backup_failed` en ops_events: el worker avisa si falla o si pasan
     ALERT_BACKUP_MAX_AGE_HOURS sin un respaldo exitoso.

Sin BACKUP_S3_BUCKET no hace nada (lo dice en el log). `--once` corre un respaldo y termina (para probarlo).
El contenido del .tar es el mismo que deja deploy/backup.sh, asi que deploy/restore.sh sirve para restaurarlo.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path


def log(message: str) -> None:
    print(f"[backup {dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%M:%S}] {message}", flush=True)


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def s3_client(prefix: str):
    import boto3
    import botocore

    kwargs = {"region_name": env(f"{prefix}REGION") or None}
    endpoint = env(f"{prefix}ENDPOINT_URL")
    if endpoint:
        kwargs["endpoint_url"] = endpoint
    if env(f"{prefix}ACCESS_KEY_ID"):
        kwargs["aws_access_key_id"] = env(f"{prefix}ACCESS_KEY_ID")
        kwargs["aws_secret_access_key"] = env(f"{prefix}SECRET_ACCESS_KEY")
    force = env(f"{prefix}FORCE_PATH_STYLE").lower()
    style = "path" if force in {"1", "true"} or (endpoint and force not in {"0", "false"}) else "auto"
    return boto3.client("s3", config=botocore.config.Config(s3={"addressing_style": style}), **kwargs)


def pg_env() -> dict[str, str]:
    return {**os.environ, "PGHOST": env("PGHOST", "postgres"), "PGUSER": env("POSTGRES_USER", "agentes"), "PGPASSWORD": env("POSTGRES_PASSWORD")}


def dump_databases(out: Path) -> None:
    for db in ("ai_engine", "platform_api"):
        log(f"pg_dump {db}")
        subprocess.run(["pg_dump", "-Fc", "-d", db, "-f", str(out / f"{db}.dump")], check=True, env=pg_env())


def dump_bucket(out: Path) -> int:
    target = out / "bucket.tar.gz"
    count = 0
    with tarfile.open(target, "w:gz") as tar:
        if env("DOC_STORAGE_BACKEND", "local") != "s3" or not env("S3_BUCKET"):
            return 0
        s3 = s3_client("S3_")
        bucket = env("S3_BUCKET")
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket):
            for item in page.get("Contents", []):
                body = s3.get_object(Bucket=bucket, Key=item["Key"])["Body"].read()
                info = tarfile.TarInfo(item["Key"])
                info.size = len(body)
                info.mtime = item["LastModified"].timestamp()
                tar.addfile(info, io.BytesIO(body))
                count += 1
    log(f"bucket: {count} objetos")
    return count


def dump_volume(out: Path) -> None:
    source = Path(env("BACKUP_ENGINE_DATA", "/enginedata"))
    with tarfile.open(out / "enginedata.tar.gz", "w:gz") as tar:
        if source.is_dir():
            for child in sorted(source.iterdir()):
                tar.add(child, arcname=child.name)


def checksums(out: Path) -> None:
    lines = []
    for path in sorted(out.iterdir()):
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
        lines.append(f"{digest.hexdigest()}  ./{path.name}")
    (out / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")


def bundle(out: Path, stamp: str, workdir: Path) -> Path:
    archive = workdir / f"{stamp}.tar"
    with tarfile.open(archive, "w") as tar:
        tar.add(out, arcname=stamp)
    passphrase = env("BACKUP_ENCRYPTION_PASSPHRASE")
    if not passphrase:
        log("AVISO: sin BACKUP_ENCRYPTION_PASSPHRASE el respaldo se sube sin cifrar")
        return archive
    encrypted = archive.with_suffix(".tar.enc")
    subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-salt", "-in", str(archive), "-out", str(encrypted),
                    "-pass", "env:BACKUP_ENCRYPTION_PASSPHRASE"], check=True)
    archive.unlink()
    return encrypted


def upload_and_prune(archive: Path) -> str:
    s3 = s3_client("BACKUP_S3_")
    bucket = env("BACKUP_S3_BUCKET")
    prefix = env("BACKUP_S3_PREFIX", "agentes-respaldos").strip("/")
    key = f"{prefix}/{archive.name}"
    s3.upload_file(str(archive), bucket, key)
    keep_days = int(env("BACKUP_KEEP_DAYS", "30") or 30)
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=keep_days)
    removed = 0
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=f"{prefix}/"):
        for item in page.get("Contents", []):
            if item["LastModified"] < cutoff and item["Key"] != key:
                s3.delete_object(Bucket=bucket, Key=item["Key"])
                removed += 1
    log(f"subido s3://{bucket}/{key}; borrados {removed} respaldos con mas de {keep_days} dias")
    return key


def report(kind: str, detail: str) -> None:
    """Evento para las alertas del worker (operations/alerts.py). Nunca rompe el respaldo."""
    text = detail.replace("'", "''")[:280]
    sql = f"INSERT INTO ops_events (kind, detail, created_at) VALUES ('{kind}', '{text}', {time.time()})"
    try:
        subprocess.run(["psql", "-d", "ai_engine", "-v", "ON_ERROR_STOP=1", "-q", "-c", sql], check=True, env=pg_env(), capture_output=True)
    except subprocess.CalledProcessError as exc:
        log(f"no se pudo registrar el evento {kind}: {exc.stderr.decode(errors='ignore')[:200]}")


def run_once() -> bool:
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    workdir = Path(tempfile.mkdtemp(prefix="respaldo-"))
    out = workdir / stamp
    out.mkdir()
    started = time.time()
    try:
        dump_databases(out)
        objects = dump_bucket(out)
        dump_volume(out)
        checksums(out)
        archive = bundle(out, stamp, workdir)
        size_mb = archive.stat().st_size / 1_048_576
        key = upload_and_prune(archive)
        report("backup_ok", f"{key} ({size_mb:.1f} MB, {objects} objetos, {int(time.time() - started)} s)")
        log("respaldo listo")
        return True
    except Exception as exc:  # noqa: BLE001 - se reporta y se reintenta al dia siguiente
        log(f"ERROR: {type(exc).__name__}: {exc}")
        report("backup_failed", f"{type(exc).__name__}: {exc}")
        return False
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def seconds_until_next(hour: int) -> float:
    now = dt.datetime.now(dt.timezone.utc)
    target = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if target <= now:
        target += dt.timedelta(days=1)
    return (target - now).total_seconds()


def main() -> int:
    if not env("BACKUP_S3_BUCKET"):
        log("sin BACKUP_S3_BUCKET: no hay destino externo, no se respalda (ver deploy/BACKUPS.md)")
        if "--once" in sys.argv:
            return 1
        while True:
            time.sleep(86400)
    if "--once" in sys.argv:
        return 0 if run_once() else 1
    hour = int(env("BACKUP_HOUR_UTC", "3") or 3)
    log(f"respaldo diario a las {hour:02d}:00 UTC hacia s3://{env('BACKUP_S3_BUCKET')}/{env('BACKUP_S3_PREFIX', 'agentes-respaldos')}")
    while True:
        time.sleep(seconds_until_next(hour))
        run_once()


if __name__ == "__main__":
    sys.exit(main())
