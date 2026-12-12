# Respaldo diario fuera de la maquina (servicio `backup` del docker-compose; ver deploy/BACKUPS.md).
# Parte de postgres:16 para que pg_dump sea de la misma version que el servidor.
FROM postgres:16-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-boto3 openssl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY backup_offsite.py /backup/backup_offsite.py
ENTRYPOINT []
CMD ["python3", "/backup/backup_offsite.py"]
