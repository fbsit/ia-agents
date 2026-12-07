#!/usr/bin/env bash
# Restaura un respaldo hecho con deploy/backup.sh sobre el stack Docker. Ver deploy/BACKUPS.md.
#
#   ./deploy/restore.sh backups/20261207T030000Z            # pide confirmacion
#   RESTORE_YES=1 ./deploy/restore.sh backups/20261207T030000Z
#
# REEMPLAZA las bases ai_engine y platform_api, el contenido del bucket y el volumen enginedata.
set -euo pipefail

SRC="${1:?uso: deploy/restore.sh <directorio del respaldo>}"
ENV_FILE="${ENV_FILE:-.env.docker}"
COMPOSE=(docker compose --env-file "$ENV_FILE")
PROJECT="$("${COMPOSE[@]}" config --format json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])' 2>/dev/null || echo agentes)"
PGUSER="$(grep -E '^POSTGRES_USER=' "$ENV_FILE" 2>/dev/null | cut -d= -f2- || true)"
PGUSER="${PGUSER:-agentes}"

log() { printf '[restore %s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }

( cd "$SRC" && sha256sum -c SHA256SUMS )

if [ "${RESTORE_YES:-}" != "1" ]; then
  read -r -p "Esto reemplaza bases, bucket y volumen del proyecto '$PROJECT' con $SRC. Escribe 'restaurar': " answer
  [ "$answer" = "restaurar" ] || { echo "cancelado"; exit 1; }
fi

log "deteniendo motor, worker, spring y consola"
"${COMPOSE[@]}" stop ai-engine worker platform-api console

for db in ai_engine platform_api; do
  log "pg_restore $db"
  "${COMPOSE[@]}" exec -T postgres pg_restore -U "$PGUSER" -d "$db" --clean --if-exists --no-owner < "$SRC/$db.dump"
done

log "volumen enginedata"
docker run --rm -v "${PROJECT}_enginedata:/data" -v "$(cd "$SRC" && pwd):/in:ro" alpine \
  sh -c 'find /data -mindepth 1 -delete && tar xzf /in/enginedata.tar.gz -C /data'

log "bucket S3 (sobrescribe los objetos del respaldo; no borra objetos que no esten en el)"
"${COMPOSE[@]}" run --rm -T --no-deps -v "$(cd "$SRC" && pwd):/in:ro" ai-engine python - <<'PY'
import os, tarfile
import boto3, botocore
if os.environ.get("DOC_STORAGE_BACKEND", "local") != "s3":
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
with tarfile.open("/in/bucket.tar.gz", mode="r|gz") as tar:
    for member in tar:
        if member.isfile():
            s3.put_object(Bucket=bucket, Key=member.name, Body=tar.extractfile(member).read())
            count += 1
print(f"objetos restaurados: {count}")
PY

log "levantando servicios"
"${COMPOSE[@]}" up -d ai-engine worker platform-api console
log "listo. Si los indices no cargan, reindexa desde la consola (los .joblib viven en el bucket)."
