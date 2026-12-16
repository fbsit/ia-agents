# Producción en un servidor

Guía para sacar la plataforma de un PC y dejarla en un servidor con HTTPS, respaldos diarios fuera de la máquina y
alertas. Usa el mismo `docker-compose.yml` del desarrollo más `docker-compose.prod.yml`, que agrega Caddy como
proxy con certificados automáticos y cierra los puertos internos.

## 1. Servidor

- Un VPS Linux (Ubuntu 24.04) con 4 vCPU, 8 GB de RAM y 80 GB de disco alcanza para empezar: Hetzner, DigitalOcean,
  Lightsail, Vultr o una VM de GCP/Azure.
- Docker con el plugin compose: `curl -fsSL https://get.docker.com | sh`.
- Firewall: abrir solo 22 (SSH), 80 y 443.

## 2. Dominios

Tres registros DNS tipo A apuntando a la IP del servidor:

| Variable | Ejemplo | Qué sirve |
|---|---|---|
| `CONSOLE_DOMAIN` | `consola.tuempresa.cl` | la consola |
| `API_DOMAIN` | `api.tuempresa.cl` | platform-api (lo que llama la consola) |
| `ENGINE_DOMAIN` | `motor.tuempresa.cl` | solo lo público del motor: webhooks de WhatsApp y de pagos, widget, artefactos |

## 3. Configuración

```bash
git clone <repo> agentes && cd agentes
cp .env.docker.example .env.docker
```

En `.env.docker`, además de los secretos de siempre (generar cada uno con `openssl rand -hex 32`):

```bash
CONSOLE_DOMAIN=consola.tuempresa.cl
API_DOMAIN=api.tuempresa.cl
ENGINE_DOMAIN=motor.tuempresa.cl
ACME_EMAIL=ops@tuempresa.cl            # avisos de Let's Encrypt
PLATFORM_ADMIN_EMAILS=tu@tuempresa.cl  # quién ve el panel Plataforma
CONNECTIONS_ENCRYPTION_KEY=...         # fijarla desde el primer día (ver deploy/BACKUPS.md)
ALERT_WEBHOOK_URL=https://hooks.slack.com/services/...   # canal de alertas
BACKUP_S3_BUCKET=...                   # respaldo diario, en OTRO proveedor o región
BACKUP_ENCRYPTION_PASSPHRASE=...
```

Para documentos e índices se puede seguir con el RustFS del compose (vive en el volumen `s3data` del servidor) o
apuntar `S3_ENDPOINT_URL` a un bucket administrado (R2, S3, GCS). Con un bucket administrado los documentos sobreviven
aunque se pierda el servidor.

Las claves de OpenAI/Anthropic de la plataforma, ClubHx y Google van en `backend/.env` (lo lee el motor) o en
`.env.docker`. Cada empresa configura su propia clave LLM en la consola.

## 4. Levantar

```bash
docker compose --env-file .env.docker -f docker-compose.yml -f docker-compose.prod.yml up -d --build
docker compose --env-file .env.docker -f docker-compose.yml -f docker-compose.prod.yml ps
```

Caddy saca los certificados solo la primera vez que alguien entra a cada dominio. Para no escribir los `-f` cada vez:
`export COMPOSE_FILE=docker-compose.yml:docker-compose.prod.yml`.

Si vienes de una instalación existente (este PC), migra los datos con el respaldo: `./deploy/backup.sh` aquí,
copiar la carpeta al servidor y `./deploy/restore.sh backups/<fecha>` allá (ver deploy/BACKUPS.md).

## 5. Webhooks externos

| Servicio | URL a configurar | Dónde |
|---|---|---|
| WhatsApp (Meta) | la que muestra Canales → WhatsApp de cada conexión (`https://ENGINE_DOMAIN/api/webhooks/whatsapp/<clave>`) | developers.facebook.com → tu app → WhatsApp → Configuración; suscribir `messages` |
| Stripe | `https://ENGINE_DOMAIN/api/public/billing/webhooks/stripe` | dashboard.stripe.com → Developers → Webhooks; eventos `checkout.session.completed`, `invoice.paid`, `invoice.payment_failed`, `customer.subscription.updated`, `customer.subscription.deleted`. El secreto `whsec_...` va en `STRIPE_WEBHOOK_SECRET` |
| Mercado Pago | `https://ENGINE_DOMAIN/api/public/billing/webhooks/mercadopago` | Tus integraciones → Webhooks; temas `subscription_preapproval` y `subscription_authorized_payment`. La clave secreta va en `MERCADOPAGO_WEBHOOK_SECRET` |
| Google (Gmail, Calendar) | `https://API_DOMAIN/connections/oauth/gmail/callback` | Google Cloud Console → credenciales OAuth |

## 6. Verificar

```bash
curl -s https://motor.tuempresa.cl/health                         # {"status":"ok"...}
curl -s -o /dev/null -w "%{http_code}\n" https://motor.tuempresa.cl/api/internal/ai/agents   # 404: lo interno no se publica
docker compose exec worker python -m clasificacion_langchain.cli.send_test_alert   # llega al canal de alertas
docker compose run --rm backup python3 /backup/backup_offsite.py --once            # primer respaldo
```

Después: entrar a la consola, crear la organización, subir un documento, probar el agente, conectar WhatsApp y mandar
un mensaje real.

## 7. Operación

- **Actualizar:** `git pull && docker compose up -d --build` (con `COMPOSE_FILE` definido). Las migraciones de tablas
  son automáticas al arrancar.
- **Escalar el trabajo en segundo plano:** `docker compose up -d --scale worker=3`.
- **Alertas** (canal de `ALERT_WEBHOOK_URL`): errores 5xx, cola fallida o atascada, caídas del LLM, entrega de WhatsApp
  bajo 99%, contenido con instrucciones escondidas, tope de gasto de agentes, pagos fallidos y respaldos.
- **Respaldos:** diarios y cifrados en `BACKUP_S3_BUCKET`. Probar una restauración al mes (deploy/BACKUPS.md).
- **Logs:** `docker compose logs -f ai-engine worker platform-api`.
