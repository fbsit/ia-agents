# Respaldos

Qué hay que respaldar para recuperar la plataforma completa:

| Dato | Dónde vive | Cómo se respalda |
|---|---|---|
| Agentes, usuarios, memoria, conectores, flujos, cola, telemetría | Postgres `ai_engine` | `pg_dump -Fc` |
| Organizaciones, catálogo, auditoría de Spring | Postgres `platform_api` | `pg_dump -Fc` |
| Documentos, índices `.joblib`, artefactos de skills | Bucket S3 (`S3_BUCKET`) | tar.gz de todos los objetos |
| Configuración de WhatsApp por agente, base SQLite de respaldo, `connections.key` si no hay variable | Volumen `enginedata` | tar.gz del volumen |
| `CONNECTIONS_ENCRYPTION_KEY` | `.env.docker` | **Aparte**, en un gestor de secretos |

La clave de cifrado de conectores no va en el mismo respaldo que los tokens cifrados: quien tenga los dos puede leer
los tokens de Gmail, Slack y WhatsApp de todos los tenants. Guárdala en el gestor de secretos del equipo. Sin ella, los
tokens restaurados quedan ilegibles y cada tenant tiene que reconectar sus cuentas. Si la variable está vacía, el
motor genera `connections.key` dentro del volumen y `backup.sh` avisa: conviene definirla en `.env.docker` antes del
primer respaldo de producción (el valor actual se puede copiar desde `data/connections.key` del volumen).

## Respaldo diario automático fuera de la máquina (recomendado)

El servicio `backup` del compose (`deploy/backup_offsite.py`) respalda todo lo de la tabla de arriba cada día a
`BACKUP_HOUR_UTC`, lo cifra con `BACKUP_ENCRYPTION_PASSPHRASE` (AES-256) y lo sube a un bucket **de otro proveedor o
región** (`BACKUP_S3_*` en `.env.docker`; sirve AWS S3, Cloudflare R2, Backblaze B2, GCS). Borra los respaldos con más de
`BACKUP_KEEP_DAYS` días. Cada corrida deja `backup_ok` o `backup_failed` en `ops_events`, y el worker avisa en
`ALERT_WEBHOOK_URL` si falla o si pasan `ALERT_BACKUP_MAX_AGE_HOURS` (26) sin un respaldo exitoso.

```bash
docker compose --env-file .env.docker run --rm backup python3 /backup/backup_offsite.py --once   # probarlo ya
```

Restaurar uno de esos respaldos:

```bash
aws s3 cp s3://<bucket>/agentes-respaldos/<fecha>.tar.enc .          # o rclone / la consola del proveedor
openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -in <fecha>.tar.enc -out <fecha>.tar   # pide la passphrase
tar xf <fecha>.tar -C backups/
./deploy/restore.sh backups/<fecha>
```

La passphrase va al gestor de secretos, igual que `CONNECTIONS_ENCRYPTION_KEY`: sin ella el respaldo no sirve.

## Uso

```bash
# desde la raiz del repo, donde corre docker compose (en esta maquina: dentro de WSL)
./deploy/backup.sh                       # backups/<fecha UTC>/ + SHA256SUMS; conserva los ultimos 14
BACKUP_KEEP=30 BACKUP_DIR=/mnt/respaldos ./deploy/backup.sh
BACKUP_OFFSITE_CMD='rclone copy {dir} remoto:agentes/{name}' ./deploy/backup.sh   # copia fuera de la maquina

./deploy/restore.sh backups/20261207T030000Z   # verifica checksums, pide escribir "restaurar"
```

Programarlo (cron dentro de WSL o del servidor):

```cron
0 3 * * * cd /ruta/al/repo && ./deploy/backup.sh >> backups/backup.log 2>&1
```

## Probar la restauración

Un respaldo que nunca se restauró no está probado. Una vez por mes: levantar el stack en otra máquina o con otro
nombre de proyecto (`docker compose -p agentes-prueba ...`), correr `restore.sh` y verificar que la consola entra, un
agente responde y un conector sigue conectado.

## En la nube

Con Postgres y buckets administrados (Railway, AWS RDS + S3, GCP), usar los respaldos automáticos del proveedor
(PITR de Postgres, versionado del bucket) además de este script; `backup.sh` sirve igual apuntando `ENV_FILE` a un
compose que use esos servicios.
