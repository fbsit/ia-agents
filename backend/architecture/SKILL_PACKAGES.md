# Skills genéricas (paquetes) — diseño y plan

Estado: **fases 1 y 2 implementadas** (2026-11-24). Primera skill: `diagram-design`. Piloto: agente "Asistente de Felipe".

## Problema

Queremos sumar capacidades reutilizables a los agentes (diagramas hoy; mañana informes, propuestas, análisis…) sin
escribir código por cada una y sin que cada tenant tenga que armar flujos. Las capacidades buenas suelen existir como
"skills" de agentes de código (carpeta con instrucciones + referencias + ejemplos), pero asumen un usuario en vivo,
scripts locales y archivos en disco.

## Decisión

Un **paquete de skill** es contenido versionado en `backend/skills/<key>/` con un manifiesto `skill.json`. El motor lo
expone como **herramienta de lectura** del agente (mismo loop de function calling que conectores, flujos y memoria).

```
backend/skills/<key>/              contenido (sin código)            ← sumar skills = solo esto
backend/src/.../skills/
  manifest.py      contrato skill.json, validado al cargar
  registry.py      descubre paquetes (backend/skills + SKILLS_DIRS); inválidos se omiten
  prompting.py     system = instrucciones + referencias fijas + referencias según parámetro
  outputs.py       handlers por output.kind (text | html_artifact): extracción, saneo, páginas de estado
  artifacts.py     metadatos SQLite + contenido local/S3
  service.py       SkillService: tool_defs / execute_tool (contrato del ToolAgent), cola en segundo plano
api/routes/skills.py   GET /internal/ai/skills, GET /internal/ai/agents/{id}/skill-artifacts,
                       GET /public/skill-artifacts/{id} (CSP sandbox)
```

### Por qué así

| Decisión | Motivo |
|---|---|
| Contenido en carpetas, no en BD | Se versiona con el código, se revisa en PR, se actualiza desde el upstream con un diff |
| Herramienta `read`, nunca `write` | Las escrituras ya tienen su camino seguro (flujo publicado + confirmación, fase 19) |
| Referencias por selección (`prompt.select`) | Un paquete puede traer 50 referencias; cada llamada adjunta solo las del tipo pedido |
| Generación en segundo plano + link | Un diagrama tarda 30–90 s; Spring corta a los 30 s (`AI_ENGINE_READ_TIMEOUT`). El link funciona igual en widget y WhatsApp |
| Modelo por tier con candidatos | No todas las cuentas tienen todos los modelos (la del piloto no tiene `gpt-4.1`): se prueba la lista y se cae al del tenant |
| Saneo + CSP `sandbox` | El HTML lo escribe un LLM y se sirve desde nuestro dominio: dos barreras independientes |
| `artifact_id` de 128 bits como token | Links compartibles por WhatsApp sin login; no adivinables; `noindex` |

### Aislamiento de tenant

Cada artefacto guarda `company_id`/`org_id`/`agent_id`/`session_id`; el listado interno filtra por el tenant del
gateway. El contenido se guarda bajo `<company_id>/`. Las llamadas al LLM usan las claves del tenant.

## Fases

| Fase | Alcance | Estado |
|---|---|---|
| **1. Base + diagram-design** | Contrato, registro, runtime, artefactos (local/S3), link público, toggle en Herramientas, tarjeta en widget/consola, tests (18) | ✅ Hecho |
| **2. Calidad de diagramas** | 5 verificadores (`skills/checks/`, incl. port de `verify_geometry.py`) + hasta 2 reparaciones con feedback + selección del mejor intento por puntaje ponderado; plan obligatorio en el HTML | ✅ Hecho (ver resultados) |
| **2b. Render determinista** | El modelo entrega solo el plan (nodos, zonas, conexiones) en JSON y el motor calcula layout, ruteo ortogonal y dibuja con los tokens. Calidad estable con modelos medianos y ~5x menos tokens de salida | Propuesta |
| **3. WhatsApp con imagen** | `output.kind: png`: render con Playwright en un servicio aparte (≈300 MB de Chromium) y envío como imagen por la API de Meta | Pendiente |
| **4. Galería y gobierno** | Página "Artefactos" por agente (usa `/skill-artifacts`), expiración/borrado, límites por tenant en el libro de uso (fase 23) | Pendiente |
| **5. Skills del tenant** | Subir un paquete (zip) por organización con el mismo `skill.json`, validado y guardado en S3; mismo registro con namespace por tenant | Pendiente |
| **6. Worker dedicado** | Mover la cola en memoria a Redis/worker (mismo patrón que `evaluation_worker`) para varias réplicas del motor | Cuando haya >1 réplica |

## Riesgos conocidos

- **Cola en memoria**: con varias réplicas, el link puede consultarse en otra réplica antes de que termine (lee de
  SQLite/S3 compartido, así que funciona si la BD es compartida). Un reinicio marca lo pendiente como fallido.
- **Calidad con modelos medianos** (medido con `gpt-4o`, mismo pedido, 4 corridas): sin verificación hubo diagonales,
  una relación equivocada y dos componentes omitidos; con verificadores + reparación desaparecieron las diagonales y en
  la mejor corrida el diagrama quedó completo y legible, pero la calidad **varía mucho entre corridas** y ninguna pasó
  todos los verificadores. El plan que escribe el modelo suele ser correcto; lo que falla es dibujarlo. Palancas:
  modelo `high` real (gpt-4.1 / Claude) o la fase 2b.
- **Costo**: ~12–15k tokens de entrada + ~4–6k de salida por diagrama. Limitado por herramienta con
  *Límites* (por conversación / por día) en la consola.
