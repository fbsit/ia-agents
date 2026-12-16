# AI Engine Internal Contract (Phase 1)

This document defines the internal request/response contract between `platform-api` (Spring Boot) and the AI engine (`backend/chat_api.py`).

## Scope for Phase 1-2

- Define canonical payloads for agent creation and agent chat.
- Define mandatory tenant and trace headers.
- Define transport config keys in Spring.
- Implement Spring proxy endpoints:
  - `POST /agents`
  - `GET /agents`
  - `PATCH /agents/{agentId}`
  - `DELETE /agents/{agentId}`
  - `GET /agents/{agentId}/documents`
  - `POST /agents/{agentId}/documents`
  - `DELETE /agents/{agentId}/documents/{documentId}`
  - `POST /agents/{agentId}/index/rebuild`
  - `GET /agents/{agentId}/index/status`
  - `GET /agents/{agentId}/setup-status`
  - `GET /agents/{agentId}/feedback/summary`
  - `GET /agents/{agentId}/widget-config`
  - `GET /agents/{agentId}/channels/whatsapp/config`
  - `PUT /agents/{agentId}/channels/whatsapp/config`
  - `POST /agents/{agentId}/channels/whatsapp/validate`
  - `POST /agents/{agentId}/chat`
  - `POST /agents/{agentId}/feedback`
  - `GET /agents/{agentId}/retrieval/compare`
  - `POST /agents/{agentId}/retrieval/decision`
  - `GET /agents/{agentId}/retrieval/decision-history`
  - `POST /agents/{agentId}/index/builds`
  - `GET /agents/{agentId}/index/builds/{buildId}`

## Internal headers

- `X-Company-Id`: effective tenant key.
- `X-Org-Id`: organization context resolved by Spring.
- `X-User-Id`: authenticated user in Spring.
- `X-Request-Id`: correlation id propagated end-to-end.
- `X-Platform-Signature`: HMAC signature for trusted gateway requests (phase 4 hardening).
- `X-Platform-Timestamp`: unix epoch seconds used in signature verification.

### Signature scheme (active)

- Algorithm: `HMAC-SHA256`.
- Secret source:
  - Spring: `app.ai-engine.shared-secret`
  - Python: `AI_ENGINE_SHARED_SECRET`
- Canonical string:

```text
{timestamp}\n{company_id}\n{org_id}\n{user_id}\n{request_id}
```

- Signature format: lowercase hex digest in `X-Platform-Signature`.
- Timestamp tolerance in Python: `+- 300s`.

## Agent create payload (Spring -> Python)

Internal route in Python used by Spring:

- `POST /internal/ai/agents`

Request body (`AiAgentCreateRequest`):

- `name`
- `objective`
- `tone`
- `description`
- `rag_backend`
- `generation_provider`
- `use_openai_generation`
- `openai_model`
- `clubhx_tenant_id` (opcional; UUID del tenant en ClubHx/whsflow: habilita el flujo de venta del agente)
- `clubhx_shop_domain` (opcional; dominio con el que la tienda esta conectada en ClubHx)

Response body (`AiAgentResponse`):

- `agent_id`
- `org_id`
- `company_id`
- `name`
- `objective`
- `tone`
- `description`
- `rag_backend`
- `generation_provider`
- `use_openai_generation`
- `openai_model`
- `knowledge_dir`
- `index_path`
- `indexed_at`
- `documents_count`
- `clubhx_tenant_id`
- `clubhx_shop_domain`
- `commerce_enabled`

## Agent chat payload (Spring -> Python)

Internal route in Python used by Spring:

- `POST /internal/ai/agents/{agent_id}/chat`

## Agent list payload (Spring -> Python)

Internal route in Python used by Spring:

- `GET /internal/ai/agents`

Response body:

- `List<AiAgentResponse>`

## Agent update payload (Spring -> Python)

Internal route in Python used by Spring:

- `PATCH /internal/ai/agents/{agent_id}`

Request body (`AiAgentUpdateRequest`):

- `name`
- `objective`
- `tone`
- `description`
- `rag_backend`
- `generation_provider`
- `use_openai_generation`
- `openai_model`

Response body:

- `AiAgentResponse`

Spring calls the engine through `JdkClientHttpRequestFactory` (`java.net.http`, HTTP/1.1): `HttpURLConnection` does not support `PATCH`.

## Agent config versions (Spring -> Python)

Every config save (agent `PATCH`, memory, tools, voice and budget `PUT`) records a version of the agent's whole editable
config in the engine (`agents/versions.py`, table `agent_config_versions`). Documents are not versioned.

- `GET /internal/ai/agents/{agent_id}/versions`: list, newest first, with changed sections
- `GET /internal/ai/agents/{agent_id}/versions/compare?from_v=&to_v=`: field-by-field changes
- `GET /internal/ai/agents/{agent_id}/versions/{number}`: snapshot, changes vs previous, changes a restore would apply
- `POST /internal/ai/agents/{agent_id}/versions/{number}/restore`: applies it section by section (a failing section is
  reported in `failed`, the rest is applied) and records a new version

Spring proxies the same paths under `/agents/{agentId}/versions` (`AgentVersionController`); restore is audited as
`agent.version.restore`.

## Agent delete payload (Spring -> Python)

Internal route in Python used by Spring:

- `DELETE /internal/ai/agents/{agent_id}`

Response body (`AiDeleteResponse`):

- `status`
- `agent_id`

## Agent documents payload (Spring -> Python)

Internal route in Python used by Spring:

- `GET /internal/ai/agents/{agent_id}/documents`
- `POST /internal/ai/agents/{agent_id}/documents`
- `DELETE /internal/ai/agents/{agent_id}/documents/{document_id}`

Response body:

- `List<AiAgentDocumentResponse>`

Upload request (`AiAgentDocumentUploadRequest`):

- `filename`
- `content_base64`
- `operational_section`

Delete response:

- `status`
- `document_id`

## Agent index payloads (Spring -> Python)

Internal routes in Python used by Spring:

- `POST /internal/ai/agents/{agent_id}/index/rebuild`
- `GET /internal/ai/agents/{agent_id}/index/status`

Response bodies:

- rebuild: `AiAgentIndexResponse`
- status: `AiAgentIndexStatusResponse`

## Agent setup/widget/channels payloads (Spring -> Python)

Internal routes in Python used by Spring:

- `GET /internal/ai/agents/{agent_id}/setup-status`
- `GET /internal/ai/agents/{agent_id}/feedback/summary`
- `GET /internal/ai/agents/{agent_id}/widget-config`
- `GET /internal/ai/agents/{agent_id}/channels/whatsapp/config`
- `PUT /internal/ai/agents/{agent_id}/channels/whatsapp/config`
- `POST /internal/ai/agents/{agent_id}/channels/whatsapp/validate`

Additional header used for public URL composition in these routes:

- `X-Public-Base-Url`

Request body (`AiAgentChatRequest`):

- `message`
- `top_k`
- `session_id`
- `use_openai_generation`
- `generation_provider`
- `generation_model`

Response body (`AiAgentChatResponse`):

- `agent_id`
- `company_id`
- `session_id`
- `answer`
- `sources[]`
- `intent_label`
- `route`
- `route_reason`
- `response_mode`
- `fallback_applied`
- `retrieval_min_score`

## Feedback, retrieval y reindexado asincrono (Spring -> Python)

Rutas internas en Python (`api/routes/internal.py`, misma logica que las rutas autenticadas via
`api/support/agent_views.py`). El agente se valida contra `X-Company-Id` + `X-Org-Id` (404 si no
pertenece al tenant). Spring las expone en `AgentQualityController` con el tenant resuelto por
membresia (`company_id` / `org_id` por query o en el cuerpo; Spring los quita del cuerpo antes de
reenviarlo).

| Python (interna) | Spring (consola) | Rol | Cuerpo | Respuesta |
|---|---|---|---|---|
| `POST /internal/ai/agents/{id}/feedback` | `POST /agents/{id}/feedback` | operator | `{rating: "up"\|"down", question, answer, sources?: [], comment?, expected_answer?, session_id?, source_channel?}` | `AgentFeedbackSummaryPayload` `{company_id, agent_id, feedback_total, thumbs_up, thumbs_down, positive_rate, with_comment, with_expected_answer}`; 400 si `rating` invalido |
| `GET /internal/ai/agents/{id}/retrieval/compare?since_days=30` | `GET /agents/{id}/retrieval/compare?since_days=30` | operator | - | `RetrievalComparisonPayload` `{company_id, agent_id, current_backend, baseline_backend, current, baseline, grounded_rate_delta, fallback_rate_delta, score_delta, latency_delta_ms}`; `current`/`baseline` = `{backend, queries_total, answers_with_sources, fallback_count, avg_retrieval_score, avg_latency_ms}` |
| `POST /internal/ai/agents/{id}/retrieval/decision` | `POST /agents/{id}/retrieval/decision` | admin | `{decision (2-80), current_backend, baseline_backend?, reason (6-800), grounded_rate_delta?, fallback_rate_delta?, score_delta?, latency_delta_ms?}`; backends: `auto\|tfidf\|dense_openai\|hybrid` | `RagDecisionRecordPayload` `{recorded_at, agent_id, company_id, decision, current_backend, baseline_backend, reason, *_delta}`; 400 si invalido |
| `GET /internal/ai/agents/{id}/retrieval/decision-history` | `GET /agents/{id}/retrieval/decision-history` | operator | - | `List<RagDecisionRecordPayload>` (ultimas 20) |
| `POST /internal/ai/agents/{id}/index/builds` | `POST /agents/{id}/index/builds` | admin | opcional | **202** `AgentIndexBuildPayload` |
| `GET /internal/ai/agents/{id}/index/builds/{buildId}` | `GET /agents/{id}/index/builds/{buildId}` | operator | - | 200 `AgentIndexBuildPayload`, 404 si no existe |

`AgentIndexBuildPayload` = `{build_id, agent_id, status: "queued"|"running"|"done"|"failed", backend?, total_documents?, total_chunks?, error?, created_at?, started_at?, finished_at? (ISO UTC), duration_ms?}`.
`GET /index/status` agrega `latest_build` (mismo payload o `null`); en Spring es `AiAgentIndexBuildResponse`.
Los builds se proxean con `AiEngineClient.internalExchange`, que conserva el status HTTP del motor (202/404).

## Plan, cobro y panel de plataforma (Spring -> Python)

| Spring | Python (`/internal/ai...`) | Rol |
|---|---|---|
| `GET /billing` | `GET /billing` | operator |
| `POST /billing/checkout` `{plan_key, currency, provider?, email?, success_url, cancel_url}` | igual | admin (auditado `billing.checkout`) |
| `POST /billing/cancel` | igual | admin (auditado `billing.cancel`) |
| `GET /platform/me` | — (Spring responde `{platform_admin}`) | cualquiera |
| `GET /platform/overview`, `GET /platform/tenants` | igual | `PLATFORM_ADMIN_EMAILS` |
| `PUT /platform/tenants/{company_id}`, `POST /platform/tenants/{company_id}/payments` | igual | `PLATFORM_ADMIN_EMAILS` (auditado `platform.*`) |

Las rutas `/platform/*` se firman con `X-Company-Id: __platform__` y `X-Org-Id: __platform__`; el motor las rechaza con
cualquier otro tenant. Los webhooks de pago no pasan por Spring: `POST {motor publico}/api/public/billing/webhooks/stripe|mercadopago`.
Propiedad nueva: `app.platform.admin-emails` (`PLATFORM_ADMIN_EMAILS`).

## Biblioteca de conocimiento (Spring -> Python)

| Spring | Motor |
|---|---|
| `GET /agents/{id}/library` | `GET /internal/ai/agents/{id}/library` (ajustes, tokens sin secreto, por revisar, publicadas, aportes, `mcp_url`) |
| `PUT /agents/{id}/library/settings` | `{enabled, review_threshold}` |
| `POST /agents/{id}/library/tokens` | `{label}` -> incluye `token` una sola vez |
| `POST /agents/{id}/library/tokens/{tokenId}/revoke` | |
| `POST /agents/{id}/library/contributions` | `{text, project?, author?}` aporte manual (mismo clasificador) |
| `GET /agents/{id}/library/entries/{entryId}` | detalle con historial |
| `POST /agents/{id}/library/entries/{entryId}/approve\|update\|discard` | `{title?, kind?, system?, tags?, summary?, body?}` |

El MCP de los developers no pasa por Spring: `POST /api/public/library/mcp` en el motor, autenticado con el token `bib_...` (Bearer).

## Roles y miembros (solo Spring)

Los roles viven en `memberships.role` de platform-api y no viajan al motor (las rutas internas
confian en el gateway firmado). Valores: `admin` y `operator`. El historico `owner` se migra a
`admin` al arrancar (`schema.sql`) y, si aparece, se trata como `admin`. El creador de una org es
`admin`.

Regla centralizada (`security/OrgRoleGuard`): cada punto que resuelve la org efectiva del request
(`AiGatewayService.resolveContext`, `CatalogService`, `ConnectionsService`,
`StandardActionsService`, `CommerceWorkflowService`, `OrgMembersService`) llama
`OrgRoleGuard.enforce(rol en esa org)`. El rol requerido sale del endpoint: `@RequireRole(...)` si
lo tiene, si no GET/HEAD/OPTIONS = `operator` y POST/PUT/PATCH/DELETE = `admin`. Excepciones
anotadas como `operator`: chat (`POST /agents/{id}/chat`), feedback, todo `/agents/{id}/evaluation/*`,
`POST /media/transcriptions`, atencion humana (`/conversations/{sid}/reply|takeover|release`),
voz de prueba (`/voice/turn|speak|transcribe`), confirmar/cancelar acciones del chat y
`POST /agents/{id}/commerce/simulate`. El token de integracion (`app.integration.service-token`)
no tiene rol y no pasa por esta regla. `POST /orgs` lo puede hacer cualquier usuario autenticado.

Rechazo: `403 {"detail": "Esta accion requiere rol admin en la organizacion", "code": "ROLE_FORBIDDEN", "required_role": "admin"}`.

La consola conoce el rol del usuario por org en `GET /me` (`memberships[].{org_id, role}`) y en
`GET /orgs` (`[].role`), ya normalizados a `admin|operator`.

Miembros (`TenancyController` + `OrgMembersService`):

| Metodo y ruta | Rol | Cuerpo | Respuesta |
|---|---|---|---|
| `GET /orgs/{orgId}/members` | operator | - | `[{user_id, email, role, created_at}]` |
| `POST /orgs/{orgId}/members` | admin | `{email, role: "admin"\|"operator"}` | 201 miembro; 404 si el email no esta registrado; 409 si ya es miembro; 400 rol invalido |
| `PATCH /orgs/{orgId}/members/{userId}` | admin | `{role}` | 200 miembro; 404 si no es miembro; 409 si deja la org sin admin |
| `DELETE /orgs/{orgId}/members/{userId}` | admin | - | `{status: "removed", org_id, user_id}`; 409 si es el ultimo admin |

Solo se agregan usuarios ya registrados (no hay invitaciones pendientes). Un cambio de membresia
invalida el cache de identidad del gateway (`MembershipChangedEvent`), asi el rol nuevo rige en el
request siguiente.

## Error envelope

When Python returns a controlled error, Spring maps it with:

- `code`
- `detail`
- `request_id`

Type reference in Spring: `AiErrorResponse`.

## Spring configuration keys

- `app.ai-engine.base-url`
- `app.ai-engine.path-prefix` (default `/api`; the Python app mounts every router, including `/internal/ai/*`, under that prefix)
- `app.ai-engine.connect-timeout`
- `app.ai-engine.read-timeout`
- `app.ai-engine.shared-secret`

Mapped by `AiEngineProperties`.

## Rutinas programadas y avisos

| Metodo | Ruta interna | Cuerpo |
|---|---|---|
| GET | `/internal/ai/agents/{id}/routines` | — (rutinas, avisos recientes, corridas, limites) |
| POST | `/internal/ai/agents/{id}/routines` | `{name, prompt, schedule, timezone?, active_from?, active_to?, enabled?}` |
| PUT | `/internal/ai/agents/{id}/routines/{routine_id}` | mismos campos, parcial |
| DELETE | `/internal/ai/agents/{id}/routines/{routine_id}` | — |
| POST | `/internal/ai/agents/{id}/routines/{routine_id}/run` | — (corre ahora, en segundo plano) |
| POST | `/internal/ai/agents/{id}/routines/settings` (PUT) | `{agent_tools}` |
| POST | `/internal/ai/agents/{id}/proposals/{action_id}/approve` o `/reject` | — (bandeja: una sola ejecucion; vencidas no corren) |
| POST | `/internal/ai/agents/{id}/routines/proposals/resume` | — (reanuda las propuestas pausadas por el disyuntor) |
| POST | `/internal/ai/agents/{id}/notifications/claim` | — (el escritorio recoge avisos no entregados) |
| POST | `/internal/ai/agents/{id}/notifications/{notification_id}/read` | — |

`schedule` es `{"kind": "daily", "time": "HH:MM", "days": [0..6]}` (0 = lunes) o `{"kind": "interval", "hours": 1..24}`. Spring las proxea en `AgentRoutinesController` y audita crear, editar, borrar y correr.


## Tareas largas en segundo plano

| Metodo | Ruta interna | Cuerpo |
|---|---|---|
| GET | `/internal/ai/agents/{id}/tasks` | — (tareas recientes, limites, `proposals_paused`) |
| POST | `/internal/ai/agents/{id}/tasks` | `{request, title?, budget_usd?, max_steps?}` (encarga y pide el plan en segundo plano) |
| GET | `/internal/ai/agents/{id}/tasks/{task_id}` | — |
| POST | `/internal/ai/agents/{id}/tasks/{task_id}/approve` | `{budget_usd?, max_steps?}` (aprueba el plan y la encola; solo desde `esperando_aprobacion`) |
| POST | `/internal/ai/agents/{id}/tasks/{task_id}/reject` | — |
| POST | `/internal/ai/agents/{id}/tasks/{task_id}/cancel` | — (solo antes de que empiece a ejecutarse) |
| POST | `/internal/ai/agents/{id}/tasks/local/claim` | `{runner_id}` → `{task: {task_id, phase: plan\|run, prompt, mcp: {url, token}, limits} \| null}` (runner de Jarvis con Claude Code) |
| POST | `/internal/ai/agents/{id}/tasks/{task_id}/local/plan` | `{runner_id, plan, cost_usd?}` |
| POST | `/internal/ai/agents/{id}/tasks/{task_id}/local/result` | `{runner_id, ok, result, cost_usd?, detail?}` (el motor valida y guarda el borrador) |
| POST | `/public/tasks/mcp` | JSON-RPC MCP con `Authorization: Bearer tsk_mcp_...` (no pasa por Spring; el runner lo llama directo) |

Estados: `planificando` → `esperando_aprobacion` (vence a las 24 h) → `en_cola` → `ejecutando` → `terminada` | `incompleta` (llego a un tope) | `propuso` (dejo una propuesta en la bandeja) | `fallida`; ademas `rechazada`, `cancelada`, `vencida`. Spring las proxea en `AgentTasksController` y audita encargar, aprobar, rechazar y cancelar.
