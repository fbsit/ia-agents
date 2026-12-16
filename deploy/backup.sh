#!/usr/bin/env bash
# Respaldo del stack Docker (docker-compose.yml de la raiz): Postgres (ai_engine y platform_api), el bucket S3 y el
# volumen de datos del motor. Ver deploy/BACKUPS.md.
#
#   ./deploy/backup.sh                 # deja backups/<fecha>/ y conserva los ultimos BACKUP_KEEP (default 14)
#   BACKUP_DIR=/mnt/respaldos ./deploy/backup.sh
#
# Se corre desde la raiz del repo, en la maquina donde corre docker compose (en esta maquina: dentro de WSL).
set -euo pipefail

ENV_FILE="${ENV_FILE:-.env.docker}"
BACKUP_DIR="${BACKUP_DIR:-backups}"
BACKUP_KEEP="${BACKUP_KEEP:-14}"
COMPOSE=(docker compose --env-file "$ENV_FILE")
PROJECT="$("${COMPOSE[@]}" config --format json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])' 2>/dev/null || echo agentes)"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="$BACKUP_DIR/$STAMP"
mkdir -p "$OUT"

log() { printf '[backup %s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }

PGUSER="$(grep -E '^POSTGRES_USER=' "$ENV_FILE" 2>/dev/null | cut -d= -f2- || true)"
PGUSER="${PGUSER:-agentes}"

for db in ai_engine platform_api; do
  log "pg_dump $db"
  "${COMPOSE[@]}" exec -T postgres pg_dump -U "$PGUSER" -Fc "$db" > "$OUT/$db.dump"
done

log "bucket S3 -> bucket.tar.gz"
# Se lee con las credenciales del propio motor (sirve igual para RustFS, AWS, GCS o R2).
"${COMPOSE[@]}" exec -T ai-engine python - > "$OUT/bucket.tar.gz" <<'PY'
import io, os, sys, tarfile
import boto3, botocore
if os.environ.get("DOC_STORAGE_BACKEND", "local") != "s3":
    tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz").close()
    raise SystemExit(0)
kwargs = {"region_name": os.environ.get("S3_REGION") or None}
if os.environ.get("S3_ENDPOINT_URL"):
    kwargs["endpoint_url"] = os.environ["S3_ENDPOINT_URL"]
if os.environ.get("S3_ACCESS_KEY_ID"):
    kwargs["aws_access_key_id"] = os.environ["S3_ACCESS_KEY_ID"]
    kwargs["aws_secret_access_key"] = os.environ["S3_SECRET_ACCESS_KEY"]
style = "path" if os.environ.get("S3_FORCE_PATH_STYLE", "").lower() in {"1", "true"} or os.environ.get("S3_ENDPOINT_URL") else "auto"
s3 = boto3.client("s3", config=botocore.config.Config(s3={"addressing_style": style}), **kwargs)
bucket = os.environ["S3_BUCKET"]
count = 0
with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz") as tar:
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        for item in page.get("Contents", []):
            body = s3.get_object(Bucket=bucket, Key=item["Key"])["Body"].read()
            info = tarfile.TarInfo(item["Key"])
            info.size = len(body)
            info.mtime = item["LastModified"].timestamp()
            tar.addfile(info, io.BytesIO(body))
            count += 1
print(f"objetos respaldados: {count}", file=sys.stderr)
PY

log "volumen enginedata -> enginedata.tar.gz"
docker run --rm -v "${PROJECT}_enginedata:/data:ro" -v "$(cd "$OUT" && pwd):/out" alpine \
  tar czf /out/enginedata.tar.gz -C /data .

if [ -z "$(grep -E '^CONNECTIONS_ENCRYPTION_KEY=.+' "$ENV_FILE" 2>/dev/null || true)" ]; then
  log "AVISO: CONNECTIONS_ENCRYPTION_KEY esta vacia; la clave vive en el volumen (connections.key) y quedo dentro de"
  log "       enginedata.tar.gz junto a los tokens cifrados. Definela en $ENV_FILE y guardala aparte (ver BACKUPS.md)."
fi

( cd "$OUT" && sha256sum ./* > SHA256SUMS )
log "listo: $OUT ($(du -sh "$OUT" | cut -f1))"

# Retencion: conserva los ultimos BACKUP_KEEP respaldos.
ls -1d "$BACKUP_DIR"/*/ 2>/dev/null | sort | head -n "-$BACKUP_KEEP" | while read -r old; do
  log "borrando respaldo viejo $old"
  rm -rf -- "$old"
done

# Copia fuera de la maquina (opcional): p. ej. BACKUP_OFFSITE_CMD='rclone copy {dir} remoto:respaldos/{name}'
if [ -n "${BACKUP_OFFSITE_CMD:-}" ]; then
  cmd="${BACKUP_OFFSITE_CMD//\{dir\}/$OUT}"
  cmd="${cmd//\{name\}/$STAMP}"
  log "copia externa: $cmd"
  bash -c "$cmd"
fi
