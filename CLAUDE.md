# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Qué es este repo

Monorepo de una plataforma SaaS multi-tenant de agentes conversacionales (arquitectura "Option A", ver `AGENTS.md` §10):

| Dir | Rol | Puerto |
|---|---|---|
| `backend/` | **AI Engine** — FastAPI + LangGraph + RAG + scikit-learn. Dueño de agentes, conocimiento, retrieval, generación LLM, workflow de checkout comercial y evaluación. Persiste agentes/usuarios/orgs por sí mismo (SQLite por defecto). | 8080 (docs) / 8000 (Docker) |
| `platform-api/` | **API Gateway/BFF en Spring Boot** — auth, tenancy, catálogo de skills/flows; proxea los endpoints de agentes a Python vía `/internal/ai/*` con headers HMAC. | 8081 |
| `frontend/` | **Consola Next.js 16** — habla solo con `platform-api` (`NEXT_PUBLIC_PLATFORM_API_BASE_URL`, default `:8081`). Nunca llama a Python directo. | 3000 |
| `archive/` | Frontend legacy, solo referencia. | — |

Los mapas detallados por proyecto están en `backend/CLAUDE.md` (módulo por módulo, env vars, flujo de request) y `frontend/CLAUDE.md`. `AGENTS.md` en la raíz tiene las convenciones globales y la decisión Option A. Leer esos archivos antes de editar el árbol correspondiente; este archivo cubre solo hechos transversales y comandos.

Los directorios con nombre hash (`0e673e82…`, `ebf57484…`, `backend/9b825f91…`) son artefactos de storage de conocimiento/documentos por tenant (clave `company_id`), no código.

## Comandos

Todos desde la raíz del repo salvo que se indique. Python 3.13 en uso local; el Dockerfile usa 3.12.

### Backend (Python)

```bash
# setup (desde backend/)
python -m venv .venv && .venv\Scripts\activate && pip install -r requirements.txt
copy .env.example .env   # AUTH_SECRET_KEY es obligatoria

# correr API (las rutas se montan bajo /api, health en /health)
uvicorn backend.chat_api:app --host 0.0.0.0 --port 8080

# tests — los archivos de test insertan backend/src en sys.path, así que esto funciona desde la raíz
python -m pytest backend/tests
python -m pytest backend/tests/test_whatsapp_checkout_graph.py
python -m pytest backend/tests/test_whatsapp_checkout_resolver.py::test_resolver_handles_payment_to_boleta_to_order_confirmation
python -m pytest backend/tests -k checkout

# chequeo de sintaxis (no hay linter configurado)
python -m compileall backend/chat_api.py backend/src

# stack Docker (API + Redis + worker de evaluación)
cd backend && docker compose up --build
```

**Los módulos CLI necesitan `backend/src` en el path.** A diferencia de `chat_api.py` y los tests, `clasificacion_langchain/cli/*.py` no insertan `sys.path`, así que desde la raíz:

```bash
# PowerShell
$env:PYTHONPATH="backend/src"; python -m clasificacion_langchain.cli.train_model --source csv --csv-path backend/data/sample_tweets.csv
# bash
PYTHONPATH=backend/src python -m clasificacion_langchain.cli.build_rag_index --knowledge-dir backend/knowledge_base --backend auto --index-path backend/models/rag_index.joblib
PYTHONPATH=backend/src python -m clasificacion_langchain.cli.train_model --task intent --source csv --csv-path backend/data/intent_router_dataset_template.csv --model-path backend/models/intent_router.joblib
PYTHONPATH=backend/src python -m clasificacion_langchain.cli.ask_hybrid_agent --question "..." --company-id empresa_a --index-path backend/models/rag_index.joblib
PYTHONPATH=backend/src python -m clasificacion_langchain.cli.worker            # evaluacion + cola de segundo plano
PYTHONPATH=backend/src python -m clasificacion_langchain.cli.migrate_agent_documents --backend s3 --db-path data/local_api.db --dry-run
```

Los defaults de los CLI (`--csv-path`, `--model-path`) asumen cwd en la raíz del repo. Un launcher único `python -m clasificacion_langchain.cli <cmd>` es el objetivo planificado (`backend/architecture/CLI_STRATEGY.md`) pero todavía no existe.

### Stack completo en Docker (Postgres + Redis + S3)

`docker-compose.yml` de la raiz levanta todo: Postgres 16 (bases `ai_engine` y `platform_api`), Redis, RustFS (S3 local) + `s3-init` que crea el bucket, motor (`:8080`), `worker` (evaluacion + cola de segundo plano, escalable con `--scale worker=N`), Spring (`:8081`) y consola (`:3000`). En esta maquina Docker corre dentro de WSL (Ubuntu), no hay Docker Desktop.

```bash
cp .env.docker.example .env.docker      # secretos; .env.docker esta en .gitignore
wsl -d Ubuntu -u root -- sh -c 'cd /mnt/c/Users/Felipe/Desktop/clasificacion-langchain-demo && docker compose --env-file .env.docker up -d --build'
```

Migrar una instalacion SQLite existente: `python -m clasificacion_langchain.cli.migrate_sqlite_to_postgres --sqlite <db> --dsn <postgres> --create-missing` (una vez por base: motor y Spring; para el motor agregar `--documents-root`, `--artifacts-root`, `--knowledge-root /app/data/agents_knowledge --index-root /app/data/agents_index`, y despues reconstruir indices). No pisa filas existentes; se puede re-ejecutar. La clave de cifrado de conectores (`data/connections.key`) va en `CONNECTIONS_ENCRYPTION_KEY`.

El motor tambien lee `backend/.env` (claves de proveedores); lo de `.env.docker` y el bloque `environment` del compose tienen prioridad. `backend/docker-compose.yml` es el compose viejo (SQLite) y queda solo como referencia.

### platform-api (Spring Boot, JDK 21)

```bash
cd platform-api
.\mvnw.cmd spring-boot:run     # o ./run.ps1 — setea JAVA_HOME al temurin21 de scoop y carga .env
.\mvnw.cmd test
```

`app.auth.jwt.secret` debe tener ≥32 chars. `app.ai-engine.shared-secret` debe ser igual a `AI_ENGINE_SHARED_SECRET` en Python. `HttpAiEngineClient` arma las URLs como `base-url + path-prefix + /internal/ai/...`; el path prefix por defecto es `/api` (`AI_ENGINE_PATH_PREFIX`) porque Python monta todas sus rutas bajo ese prefijo.

### Frontend (Next.js)

```bash
cd frontend
npm install
npm run dev
npm run build
npm run lint      # ESLint 9 flat config; no hay script de test
```

## Hechos de arquitectura que cruzan archivos

**Shim HTTP fino, servicios gordos.** `backend/chat_api.py` solo arregla `sys.path` e importa `clasificacion_langchain.api.app:app`. `api/app.py` construye FastAPI, monta un router por dominio (`api/routes/*.py`) bajo `/api`, y guarda un único `RuntimeContainer` (de `api/runtime.py:build_runtime`) en `app.state.runtime`. Los routers solo validan payloads, resuelven auth/tenant/acceso al agente vía `api/dependencies.py`, llaman a un servicio y serializan. **Nunca agregar lógica de negocio en `chat_api.py`, `api/app.py` ni en un router** — `backend/CHAT_API_DIRECTIVE.md` es el conjunto de reglas vinculante. El comportamiento nuevo va en `agents/*`, `agents/commerce/*`, `chat/*`, `channels/*`, `rag/*`.

**El aislamiento de tenant es por `company_id` en todo lado.** Claves de sesión, fingerprints de la política conversacional, índices de retrieval, filas de auditoría, paths de storage de documentos y directorios de conocimiento están todos scopeados por `company_id` (+ `agent_id` / `session_id`). `TenancyService.resolve_company_id()` decide el tenant efectivo a partir del request, la org activa del principal, o una única membership. No introducir un camino que lo saltee.

**Flujo de un request de chat de agente** (`AgentService.chat()` en `agents/service.py`, ~1300 líneas, es el coordinador): `AgentIntentOrchestrator.decide()` → `ConversationPolicyEngine` (detección de repetición por SHA1; 3ra repetición = respuesta genérica sin LLM, 4ta+ = respuesta cacheada) → `RoleContext` desde `agents/role_knowledge.py` (roles `whatsapp_seller` / `web_support_seller`, conocimiento compartido en `backend/knowledge/shared/`) → `RAGPipeline.answer()` → `enforce_channel_response_contract()` (WhatsApp ≈420 chars, web ≈560) → auditoría → post-procesamiento commerce (timeout/resume). El canal (`whatsapp|widget|api|internal`) se resuelve *antes* de la lógica del agente y cambia el contrato de respuesta y el workflow permitido.

**El flujo commerce corre antes del RAG.** `AgentService.chat()` llama a `_resolve_commerce_answer()`, que construye el cliente ClubHx por agente (`agents/commerce/tenant_config.py`: primero `agent.clubhx_tenant_id` / `agent.clubhx_shop_domain` guardados en la BD y editables por API y consola; `CLUBHX_TENANT_MAP` y `CLUBHX_TENANT_ID` son solo fallback de entorno) y ejecuta `routing.resolve_shared_commerce_payload()` con los resolvers inyectados; si devuelve payload (búsqueda, carrito, OTP, despacho, pago, orden) esa es la respuesta y se persiste el estado; si no, sigue el RAG. Sin ClubHx configurado para la empresa el paso se omite. El contrato real de tools se consulta en `POST /ai/tools/contracts` de ClubHx; hoy son 10 (`get_product_availability`, `get_shipping_options`, `get_payment_options`, `send_verification_code`, `verify_verification_code`, `login_with_code`, `create_address`, `create_order_draft`, `create_payment_link`, `get_order_status`). La autenticación del cliente es solo por OTP verificado por ClubHx; ninguna frase del usuario autentica.

**El checkout comercial es su propio LangGraph** en `agents/commerce/`: plan → guard → execute_or_block → map, sobre un dataclass `WhatsAppCheckoutState` que se persiste en el `SessionSummary` de 38 campos vía `persistence.py`. Las transiciones de etapa las valida `agents/commerce_workflow.py:resolve_transition`; las llamadas a tools las filtra `guards.py` antes de pegarle a ClubHx (`integrations/clubhx.py`). La mayoría de la suite de tests cubre este paquete.

**Las escaleras de fallback son deliberadas.** Backend RAG `auto` → dense OpenAI si hay key, si no TF-IDF; fallas de dense/hybrid caen a TF-IDF en vez de 500. Falla del LLM remoto cae a `ExtractiveAnswerGenerator` con un aviso. Los providers LLM (OpenAI, Anthropic) se llaman con `urllib` crudo; intencionalmente no hay SDK `openai`/`anthropic` en `requirements.txt`.

**Claves LLM: cada tenant usa la suya.** `settings/llm_keys.py` decide la clave efectiva: la del tenant (`/settings/llm`) o, solo si `LLM_PLATFORM_KEY_FALLBACK` lo permite (`false` por defecto, `true`, o lista de `company_id`), la de plataforma (`OPENAI_API_KEY`/`ANTHROPIC_API_KEY`). `AgentService._tenant_*_api_key` devuelve esa clave efectiva; chat, reindexado, evaluacion, acciones, voz y flujos corren dentro de `tenant_scope(company_id)`, y las capas bajas (embeddings, generadores, commerce) leen el entorno con `env_key()`, que dentro del scope respeta la politica. Codigo nuevo que llame a un LLM para un tenant: usar la clave efectiva o correr dentro del scope, nunca `os.getenv("OPENAI_API_KEY")` directo. Fuera de un scope (CLI, scripts) la clave del entorno se usa como siempre.

**Patrón repository/store.** Identidad, agentes, settings LLM y auditoría de chat tienen implementaciones InMemory + SQLite + Postgres propias, elegidas por `PERSISTENCE_BACKEND` en `runtime/builders.py`. El resto de los stores (memoria, conectores, flujos, commerce, skills, voz, coding, uso, evaluación, telemetría) se escriben una sola vez contra la API de sqlite3 y abren la conexión con `persistence/dbapi.connect(path)`: con `PERSISTENCE_BACKEND=postgres` (+ `POSTGRES_DSN`/`DATABASE_URL`) devuelve una conexión Postgres que traduce el dialecto (`?`, `INSERT OR IGNORE/REPLACE`, `IFNULL`, `LIKE`, `MAX(a,b)`, `rowid`, `PRAGMA table_info`, tipos de DDL). SQL nuevo en esos stores debe quedarse en ese subconjunto. Para probar la suite contra Postgres: `DBAPI_TEST_POSTGRES_DSN=postgresql://... python -m pytest backend/tests` (un schema por archivo SQLite de cada test). Sesiones/estado: `CHAT_SESSION_BACKEND`, `AGENT_CHAT_SESSION_BACKEND` (Redis si hay `REDIS_URL`).

**Almacenamiento S3 genérico.** `DOC_STORAGE_BACKEND=s3` + `S3_BUCKET`, `S3_REGION`, `S3_ENDPOINT_URL`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `S3_FORCE_PATH_STYLE` (los `RUSTFS_*`/`AWS_*` quedan como alias). AWS: sin endpoint (o rol IAM sin claves). GCS: endpoint `https://storage.googleapis.com` + claves HMAC. RustFS/MinIO/R2: su endpoint. Ver `.env.docker.example`. Con `DOC_STORAGE_BACKEND=s3`, `RoutedDocumentStorage` tambien persiste los indices `.joblib` en el bucket (`<prefix>/indexes/`) y `AgentService.ensure_index_local()` los baja a disco cuando faltan: en Railway el filesystem es efimero.

**Trabajo en segundo plano = cola durable.** `operations/background_jobs.py`: con `REDIS_URL` (o `BACKGROUND_JOBS_BACKEND=redis`) la extraccion de memoria, los artefactos de skills, el reindexado asincrono (`agents/index_builds.py`: `POST /agents/{id}/index/builds` → 202 y la consola consulta `GET .../index/builds/{build_id}`; sin el corte de 30 s de Spring), las corridas de evaluacion RAG y las ejecuciones de flujos disparados por Gmail/Slack se encolan como fila en `background_jobs` (fuente de verdad, via dbapi) + `job_id` en Redis; los consume `cli/worker.py` (servicio `worker`) y, si `BACKGROUND_WORKER_EMBEDDED` no es false, un hilo del motor. `claim()` atomico evita ejecuciones dobles, el barrido reencola lo perdido o colgado y reintenta hasta `BACKGROUND_JOB_MAX_ATTEMPTS`. Los payloads son JSON con ids (el handler recarga el agente) y cada job corre en `tenant_scope`. Sin Redis cada servicio usa su pool de hilos local como antes; `inline` es para tests. Trabajo nuevo en segundo plano: registrar un handler con `jobs.register(kind, fn)`, no abrir otro `ThreadPoolExecutor`. Con indices en S3 y varias replicas, `ensure_index_local` reemplaza una copia local mas vieja que `agent.indexed_at` (el worker reindexa, el motor baja la nueva).

**Operacion.** `operations/alerts.py`: el middleware `Http5xxRecorder` y `record_event()` guardan eventos (`http_5xx`, `llm_fallback`, `index_fallback`) en `ops_events`; el worker evalua reglas (5xx, cola fallida/atascada, tasa de fallback y de errores de chat) cada `ALERT_CHECK_SECONDS` y avisa en el log (`ops_alert`) y en `ALERT_WEBHOOK_URL` si esta. El worker escribe un latido (`/tmp/worker-heartbeat`) que usa el healthcheck del compose. Respaldos: `deploy/backup.sh` / `deploy/restore.sh` y el servicio `backup` del compose (diario, cifrado, a `BACKUP_S3_*`; ver `deploy/BACKUPS.md`). Produccion en un servidor: `docker-compose.prod.yml` + Caddy con HTTPS (`deploy/PRODUCCION.md`). Probar el canal de alertas: `python -m clasificacion_langchain.cli.send_test_alert`. CI: `.github/workflows/ci.yml` (motor sobre SQLite y Postgres, Spring, imagenes). `CHAT_AUTH_COMPAT_MODE` es `false` por defecto: `/chat` legacy exige token.

**Planes, cobro y limites por empresa.** `billing/` (motor): catalogo de planes con precio por moneda y limites (`plans.py`, reemplazable con `BILLING_PLANS_JSON`), suscripcion por `company_id`, pagos y eventos de proveedor idempotentes (`store.py`). Los proveedores implementan `PaymentProvider` (`providers.py`: Stripe, Mercado Pago y manual por transferencia); se elige por moneda (`BILLING_CURRENCY_ROUTES`) y sumar uno es otro adaptador. Webhooks publicos firmados en `/api/public/billing/webhooks/{proveedor}` (llegan directo al motor, como los de WhatsApp). `TenantGuard` corre al inicio de `AgentService.chat()`, antes del tope de gasto del agente: estado de la suscripcion (prueba vencida, atraso mas alla de `BILLING_GRACE_DAYS`, suspendida), cuota mensual de turnos (libro de uso) y tasa de mensajes por empresa y por cliente final (Redis si hay). Sin suscripcion rige `BILLING_DEFAULT_PLAN` (`interno` = sin cobro ni cuota). Spring: `/billing*` (admin para contratar o cancelar) y `/platform/*` solo para `PLATFORM_ADMIN_EMAILS`, que viaja al motor con `company_id=__platform__`. Consola: Configuracion → Plan y facturacion, y Plataforma.

**WhatsApp en produccion.** `channels/whatsapp_inbound.py`: con cola durable cada mensaje entrante es un job `whatsapp_inbound` (el webhook responde al tiro); los audios se bajan con el token de la conexion y se transcriben con el STT del canal de voz. Las respuestas salen por la bandeja `whatsapp_outbox` (`channels/whatsapp_delivery.py`): reintentos con espera creciente para errores temporales, sin reintento para los permanentes, y acuses de Meta (`statuses`) para medir la tasa de entrega por conexion (alerta bajo 99%).

**Contenido externo = datos, no ordenes.** `agents/injection.py`: el conocimiento recuperado y los resultados de herramientas se marcan como datos en el prompt, se buscan patrones de inyeccion (evento `prompt_injection_suspected`) y una escritura propuesta despues de leer contenido sospechoso, o con un destinatario sacado de ese contenido, queda marcada como riesgosa y no se confirma con un "si" por chat. Cache de prompts: `llm_cache.py` (marcas de Anthropic; los tokens cacheados se cobran con descuento en el tope).

**Skills genéricas = paquetes de contenido.** `backend/skills/<key>/` (manifiesto `skill.json` + `SKILL.md` + referencias) se exponen como herramientas de lectura del agente vía `clasificacion_langchain/skills/` (`SkillService`, inyectado en `ToolAgent.skills` igual que la memoria). Sumar una skill no requiere código: ver `backend/skills/README.md` y `backend/architecture/SKILL_PACKAGES.md`. Las de salida `html_artifact` responden con un link `/api/public/skill-artifacts/<id>` y generan en segundo plano (Spring corta a 30 s). No confundir con el catálogo de skills del tenant en platform-api (definiciones `http`/`prompt` para nodos de flujo).

**Biblioteca de conocimiento por MCP.** `library/`: cada developer conecta su Claude Code al servidor MCP del motor (`POST /api/public/library/mcp`, JSON-RPC, token `bib_...` por persona creado en Consola → Agente → Biblioteca; el token identifica autor y agente). Herramientas: `preguntar` (pasa la pregunta al chat normal del agente, canal `api`, una sesion por token y por dia; devuelve respuesta y fuentes con el titulo de la entrada), `subir_conocimiento`, `buscar_conocimiento`, `leer_entrada`, `ver_catalogo`. Por aporte, el LLM del tenant (dentro de `tenant_scope` + `agent_spend`) clasifica (tipo, sistema, titulo, etiquetas), ordena sin inventar y decide nueva / actualizar (fusiona con una entrada parecida) / duplicado. Si la seguridad supera el umbral y no hay inyeccion sospechosa se publica como documento normal del agente (`biblioteca-<id>.md`, reindexado asincrono, entra al RAG); si no, queda por revisar en la consola. Sin LLM la clasificacion es por palabras clave y todo va a revision. No toca el conocimiento subido a mano. Con `agent_tools` (opt-in por agente en la consola) el propio agente usa la biblioteca como herramientas (`library/agent_tools.py`, inyectado en `ToolAgent.library`): `buscar_en_biblioteca` y `leer_entrada_biblioteca` en todo canal, y `guardar_en_biblioteca` (escritura, con confirmacion) solo en `voice`/`internal`. El parametro `cliente` queda como etiqueta, filtra la busqueda y limita la fusion a entradas de ese cliente. Asi Jarvis concentra el conocimiento de todos los clientes sin mezclarlos. Tipo `estandar` = estandar de construccion de un proyecto (etiquetado con el proyecto/cliente, o `general`); `ver_estandares` del MCP los devuelve y el hook `deploy/claude-code/jarvis_hook.py` (SessionStart) los inyecta en cada sesion de Claude Code y recuerda subir lo importante al terminar (ver `deploy/claude-code/README.md`).

**Rutinas programadas (autonomia etapa 1).** `routines/`: instrucciones que el agente corre solo en un horario (`daily` con hora y dias, o `interval` de 1 a 24 h, zona horaria y ventana `active_from`/`active_to`). El barrido es un `extra_jobs` del `TriggerRuntime`; cada disparo se reclama atomicamente (`next_run_at` esperado) y se encola como job `routine_run`. Cada corrida es un turno nuevo de `AgentService.chat(channel="schedule")`: `ToolAgent.tools_for` deja solo herramientas `side_effect=read` en ese canal (impuesto en codigo), y si no hay nada que avisar el agente responde `NO_REPLY` y no se crea aviso. Topes `ROUTINES_MAX_PER_AGENT` y `ROUTINES_MAX_RUNS_PER_DAY`; el gasto pasa por el chat (tope del agente y plan). Los avisos quedan en `agent_notifications` (consola: Agente -> Rutinas) y el escritorio de Jarvis los recoge con `POST /agents/{id}/notifications/claim` desde el runner (consulta saliente, sin puertos abiertos en el PC). Jarvis tiene `programar_rutina` (escritura, con confirmacion), `ver_rutinas` y `ver_avisos` solo en `voice`/`internal`. El canal `mcp` (preguntas por el MCP de la biblioteca) solo ofrece lectura de la biblioteca. Con `mcp_library_only` (ajuste de la biblioteca, apagado por defecto) esas preguntas solo recuperan entradas de la biblioteca (`rag/source_scope.py` filtra los chunks en los indices), no los documentos personales subidos a mano. **Aprobaciones (etapa 2):** `agents/risk.py` decide en codigo el nivel de cada herramienta: `proceder` (lectura), `confirmar` (escritura), `boton` (dificil de deshacer: cancelar/editar eventos, sobrescribir rangos; un "si" por chat o voz no la confirma) y `nunca` (`AGENT_TOOLS_DENY`: no se ofrece y `ToolAgent.confirm` la rechaza con 403). Una rutina con `can_propose` corre en el canal `schedule_propose` (lecturas + escrituras que una rutina puede proponer, sin `NEVER_FROM_ROUTINES`); la accion queda pendiente 24 h en `agent_proposals` y solo se aprueba con el boton de la bandeja (`POST /agents/{id}/proposals/{action_id}/approve|reject`, una sola ejecucion). Las acciones solo-boton del chat tambien entran a la bandeja (`ToolAgent.on_pending`). Disyuntor: 3 rechazos o bloqueos seguidos, o 20 en el dia, pausan las propuestas y avisan; se reanudan desde la consola.

**Herramientas locales del PC (autonomia etapa 3).** `local_tools/` (motor) + `clients/jarvis_local/local_tools.py` (lo que corre en el PC; jarvis-voice usa una copia y `jarvis_local_runner.py`). El runner anuncia por latido `{web, browser, folders: [alias]}` (las rutas reales quedan en `~/.jarvis/local-tools.json` del PC), toma trabajos de `local_tool_jobs` y devuelve el resultado; todo con consultas salientes, sin puertos abiertos en el PC. Herramientas tipadas de lectura, sin shell: `buscar_en_web` (DuckDuckGo), `leer_pagina_web` (requests o Playwright aislado: perfil nuevo, sin descargas, bloquea IPs privadas), `listar_archivos` y `leer_archivo`. El motor valida argumentos y espera hasta `LOCAL_TOOL_TIMEOUT_SECONDS`; las guardas finales (ruta real dentro de la carpeta, sin enlaces que escapen, sin archivos sensibles ni binarios, solo hosts publicos en cada redireccion) estan en el PC. Solo en `voice`/`internal` y rutinas (`schedule`), nunca en whatsapp, widget, api ni mcp; el resultado pasa por las guardas de inyeccion como cualquier herramienta. Solo en canales en vivo del dueno (`voice`, `internal`, `mobile`; nunca rutinas ni tareas) hay dos acciones: `poner_en_youtube` (solo texto de busqueda; el PC arma la URL de youtube.com) y `usar_navegador` (Claude Code con `--chrome` en el Chrome real del dueno, sitios de `sitios_navegador` en `~/.jarvis/local-tools.json`, por defecto solo youtube.com; sin JavaScript, formularios ni archivos, y el hook `clients/jarvis_local/browser_guard.py` niega cualquier navegacion fuera de la lista). Con el navegador disponible, `poner_en_youtube` abre el video ahi y salta los anuncios.

**Tareas largas en segundo plano (autonomia etapa 4).** `tasks/`: encargos de varios pasos ("investiga tres proveedores y dejame una comparacion"). El job `agent_task_plan` pide al LLM del tenant un plan corto sin herramientas (dentro de `agent_spend`); la tarea queda `esperando_aprobacion` y solo se aprueba con boton (`POST /agents/{id}/tasks/{task_id}/approve`, con presupuesto USD y pasos; vence a las 24 h). Al aprobar, el job `agent_task_run` corre `AgentService.chat(channel="task")` dentro de `agents/run_limits.run_limits(...)`: el loop del `ToolAgent` usa ese tope de pasos (en vez de `MAX_TOOL_STEPS`), mide el gasto con los tokens reales del turno y respeta un plazo (`TASKS_TIMEOUT_SECONDS`); al tocar un tope deja de ofrecer herramientas y el modelo entrega lo que tiene (`incompleta`). El canal `task` ofrece lecturas y las escrituras que una rutina puede proponer (`risk.allowed_in_routine`); una escritura queda en la bandeja (origen `tarea`, cuenta en el disyuntor) y con el disyuntor abierto corre en `task_read` (solo lectura). El paso `en_cola -> ejecutando` es atomico: una tarea reencolada no corre dos veces. El resultado es siempre un borrador: queda en la tarea y, con biblioteca activa, como entrada por revisar (`LibraryService.submit(force_review=...)`, nunca entra sola al RAG); se avisa por `agent_notifications`. Jarvis tiene `encargar_tarea` (escritura, confirmar) y `ver_tareas` en `voice`/`internal`, con el mismo opt-in que las rutinas por conversacion; una rutina o tarea nunca encarga otra (`NEVER_FROM_ROUTINES`). Topes: `TASKS_DEFAULT_STEPS` (20)/`TASKS_MAX_STEPS` (max 25), `TASKS_DEFAULT_BUDGET_USD`/`TASKS_MAX_BUDGET_USD`, `TASKS_MAX_ACTIVE_PER_AGENT`, `TASKS_MAX_PER_DAY`, `TASKS_MAX_OUTPUT_TOKENS`. Consola: Agente -> Tareas.

**Tareas en el PC con Claude Code (lo mas barato primero).** `TASKS_EXECUTOR` (`auto` por defecto, `local`, `api`): si el runner de Jarvis anuncia `claude_code` en su latido, el plan y la ejecucion los hace Claude Code en el PC del dueno con su cuenta (`executor=local`, sin gasto de API); la API del tenant es respaldo cuando el PC no toma la tarea en `TASKS_LOCAL_CLAIM_SECONDS` (90). Jarvis coordina: `POST /agents/{id}/tasks/local/claim` devuelve las instrucciones que arma el motor (encargo, plan aprobado, estandares de la biblioteca, reglas) y un token `tsk_mcp_` que solo vale para esa tarea y su plazo; Claude Code usa las herramientas de Jarvis por `POST /api/public/tasks/mcp` (`tasks/mcp.py`: canal de la tarea, solo lecturas en el plan, cada llamada cuenta un paso con `use_step` atomico, resultados crudos marcados como datos, escrituras = una propuesta deterministica en la bandeja) y WebSearch; sin consola, archivos, edicion ni WebFetch (`jarvis-voice/jarvis_task_runner.py`, `--strict-mcp-config`, `--permission-mode dontAsk`, carpeta vacia). Jarvis valida el resultado (`validate_draft`: largo, inyecciones, afirmaciones de envios) y lo guarda por revisar, catalogado sin LLM. URL del MCP para el runner: `TASKS_MCP_BASE_URL` (o `PUBLIC_WIDGET_API_BASE_URL`).

**El dueno por WhatsApp (su asistente en el celular).** `channels/whatsapp_owner.py`: la conexion de WhatsApp tiene `owner_numbers` (consola: Numeros del dueno); un mensaje de esos numeros, y solo si la conexion tiene App Secret (firma de Meta verificada), va al chat en el canal `mobile`: rol asistente personal, herramientas del dueno (como `voice`/`internal`: PC, rutinas, tareas, biblioteca, codigo), la memoria del dueno de las rutinas y respuestas de hasta 3500 caracteres. Los demas numeros siguen siendo clientes (`whatsapp`), salvo que la conexion tenga `owner_only` (consola: Solo el dueno): entonces se ignoran sin llegar al agente ni a su memoria. El canal no lleva "whatsapp" en el nombre a proposito (eso activa el rol vendedor y el corte de 420). Si el dueno manda un audio, la respuesta vuelve como nota de voz con la voz de Agente -> Voz (`send_voice_reply`: TTS, subida a `/{phone}/media` y mensaje `audio`; si la respuesta no cabe en el audio el texto completo va aparte, y si falla la voz va solo el texto). Las acciones pendientes llegan con botones interactivos: `cfm:`/`cnl:` confirman una escritura normal, `apr:`/`rej:` deciden lo que solo se aprueba con boton (via `RoutineService.decide`, igual que la bandeja) y `tap:`/`trj:` aprueban o rechazan el plan de una tarea; solo cuentan si los aprieta el dueno. Los avisos (`RoutineStore.notify(..., actions=)` + `listeners`) llegan al celular con `OwnerNotifier` si el dueno escribio en las ultimas 24 h (regla de Meta para texto libre; tabla `whatsapp_owner_windows`); si no, quedan en la consola y el escritorio.

**La voz es un canal del agente.** `channels/voice/` (fase 25): `POST /internal/ai/agents/{id}/voice/turn` hace voz → texto → `AgentService.chat(channel="voice")` → texto → voz, así que hereda RAG, memoria, herramientas y skills. Proveedores por env (`VOICE_STT=chileno,openai`: Whisper large-v3 + LoRA chileno de HablaIP en GPU local, solo con `requirements-voice-local.txt`; `VOICE_TTS=edge,openai`). En el canal voice el **rol lo decide la configuración de voz del agente** (`agent_voice_settings`, resolver registrado en `role_knowledge.set_role_resolver`), no el canal. Spring proxea `/agents/{id}/voice/*`, el chat del agente y la confirmacion de acciones con el timeout largo (180 s): un turno con herramientas del PC pasa los 30 s normales. Clientes: página Agente → Voz de la consola y Jarvis de escritorio (`Desktop/jarvis-voice`, cliente delgado).

**Tareas de código delegadas a un runner local** (`coding/`, fase 26). El agente tiene la herramienta `tarea_de_codigo` (escritura → confirmación) solo si está habilitado (`coding_settings`) y en canales del dueño (`voice`/`internal`, nunca WhatsApp ni widget); `ToolAgent.tools_for(agent, channel)` recibe el canal para eso. El motor solo encola (`coding_jobs`); el runner de Jarvis (`Desktop/jarvis-voice/jarvis_runner.py`) toma la tarea vía `/agents/{id}/coding/*`, corre Claude Code con la cuenta del usuario en un worktree desde una foto de la carpeta, valida y reporta. Nada de push/merge automático.

**Contrato Spring ↔ Python** documentado en `platform-api/docs/ai-engine-internal-contract.md`: rutas internas bajo `/internal/ai/*` en `api/routes/internal.py` (las vistas de índice, setup, widget y WhatsApp se comparten con las rutas autenticadas vía `api/support/agent_views.py`), headers `X-Company-Id`, `X-Org-Id`, `X-User-Id`, `X-Request-Id`, y HMAC-SHA256 en `X-Platform-Signature` sobre `timestamp\ncompany_id\norg_id\nuser_id\nrequest_id` (tolerancia ±300s). Sin `AI_ENGINE_SHARED_SECRET` las rutas internas responden 503, salvo `AI_ENGINE_ALLOW_UNSIGNED_INTERNAL=true` (solo tests/dev). El secreto JWT de Spring se pasa por `APP_AUTH_JWT_SECRET`. Cambiar ambos lados juntos; la identidad del tenant debe propagarse sin mapeos con pérdida. Los webhooks de WhatsApp son propiedad de un channel gateway externo; Python solo expone `/internal/ai/media/transcriptions` y `/internal/ai/agents/{id}/chat` para él.

## Convenciones que vale saber (más allá de PEP 8)

- `from __future__ import annotations` en todos los módulos; `TypedDict(total=False)` para estado LangGraph, `dataclass(slots=True)` para config/containers.
- Logs estructurados: `logger.info("event_name key=value key2=value2")`; el ruteo commerce usa `_trace_route()`.
- Env parseado con `os.getenv("X", "default")` + `_env_bool()` explícito; nunca hardcodear company ids, verify tokens ni nombres de modelo en rutas.
- ML: fit de transforms solo en el split de train, `random_state` explícito, un único artefacto joblib con pipeline + encoder + métricas.
- Los textos de cara al usuario (CLI, Streamlit, respuestas del agente) están en español.
- Los tests viven en `backend/tests/test_*.py` y son pytest plano sin conftest ni fixtures; cada archivo bootstrapea `sys.path` por su cuenta.

## Desfasajes conocidos a tener en cuenta

- Las docs (`backend/README.md`, `backend/CLAUDE.md`) listan los endpoints del backend sin el prefijo `/api` que `api/app.py` sí aplica.
- `AGENTS.md` menciona `npm run test` para el frontend; ese script no existe.
- `backend/CLAUDE.md` referencia `docs/whatsapp-checkout-workflow.md`, que ya no existe, y es anterior a varios módulos de `agents/commerce/` (`checkout_resolver.py`, `intent_parser.py`, `extractors.py`, `routing.py`, `widget_payload.py`).
- Generados/ignorados: `backend/models/`, `backend/logs/`, `backend/.env`, `frontend/.env.local`. Los `hs_err_pid*.log` / `replay_pid*.log` de la raíz son crash dumps de la JVM, se pueden ignorar.
