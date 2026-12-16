# Skills genéricas (paquetes)

Una **skill** es una capacidad empaquetada como contenido versionado (instrucciones + referencias + ejemplos) que el
AI Engine expone como **herramienta de lectura** del agente. Se habilita por agente en *Agente → Herramientas → Skills*.

No confundir con el **catálogo de skills del tenant** (`/skills` en la consola, platform-api): esas son definiciones
`http`/`prompt` que crea cada organización para usar como nodos de flujos. Los paquetes de esta carpeta son
**genéricos**: se versionan con el código y están disponibles para todos los tenants.

## Estructura

```
backend/skills/
  README.md                  ← este archivo
  <key>/                     ← una carpeta por skill; el nombre ES la clave (kebab-case)
    skill.json               ← manifiesto (contrato, ver abajo)
    SKILL.md                 ← instrucciones al modelo (system prompt base)
    references/*.md          ← material de consulta; se adjunta solo lo que el pedido necesita
    assets/*                 ← ejemplos few-shot, plantillas
    LICENSE / NOTICE.md      ← obligatorio si el contenido viene de terceros
```

El código que las ejecuta vive en `backend/src/clasificacion_langchain/skills/` y **no se toca para sumar una skill**.

## Sumar una skill

1. Crea `backend/skills/<key>/` con `skill.json` y `SKILL.md`.
2. Corre `python -m pytest backend/tests/test_fase24_skill_packages.py`. `test_bundled_packages_are_valid` valida
   todos los paquetes de la carpeta. Un manifiesto inválido **no tumba el motor**: se omite y aparece en
   `GET /api/internal/ai/skills` bajo `invalid`.
3. Reinicia el AI Engine. La skill aparece en *Herramientas → Skills* de cada agente (apagada por defecto).

## `skill.json` (schema_version 1)

| Campo | Qué es |
|---|---|
| `key` | Igual al nombre de la carpeta. `^[a-z][a-z0-9-]{1,47}$` |
| `version` | Semver del paquete. Súbelo en cada cambio; queda guardado en cada artefacto generado |
| `name`, `summary`, `category`, `icon` | Lo que ve el usuario en la consola (`icon` = clase PrimeIcons) |
| `upstream` | Opcional: `repo`, `commit`, `license` si adapta contenido de terceros |
| `tool.name` | Nombre de función para el LLM (`snake_case`, único entre todas las skills) |
| `tool.description` | Cuándo usarla y qué pasarle. Es lo que decide si el agente la llama: sé explícito |
| `tool.side_effect` | Siempre `read`. Las escrituras van por flujos con confirmación, nunca por skills |
| `tool.params` | `name`, `type` (`string`/`number`/`boolean`/`enum`/`list`), `required`, `description`, `enum` |
| `prompt.instructions` | Archivo base del system prompt |
| `prompt.always` | Referencias que se adjuntan siempre |
| `prompt.select` | `{param, options: {valor: [archivos]}}`: adjunta referencias según un parámetro enum (debe cubrir todos sus valores) |
| `model.tier` | `standard` (modelo del tenant) o `high` (candidatos `SKILLS_MODEL_*`, con fallback al del tenant) |
| `model.max_output_tokens`, `model.timeout_seconds` | Límites de la generación |
| `output.kind` | `text` (respuesta directa al agente, síncrona) o `html_artifact` (página con link, en segundo plano) |
| `output.title_param`, `output.max_bytes` | Título del artefacto y tamaño máximo |
| `output.checks` | Verificadores deterministas (solo `html_artifact`): `svg_geometry`, `svg_node_spacing`, `svg_bounds`, `svg_coverage`, `plan_conformance` |
| `output.max_repairs` | 0–2 reintentos: los hallazgos vuelven al modelo como feedback; se guarda el intento con menor puntaje |

## Tipos de salida

- **`text`**: el resultado vuelve al agente como texto en el mismo turno. Para transformaciones cortas (resumir,
  redactar, clasificar con un método propio).
- **`html_artifact`**: responde al instante con un link (`/api/public/skill-artifacts/<id>`) y genera en segundo
  plano. El link muestra "generando" y luego el documento. El HTML se sanea (sin scripts, iframes ni manejadores) y
  se sirve con CSP `sandbox`. Contenido en disco local o en el bucket S3 (`DOC_STORAGE_BACKEND=s3`).

### Verificación y reparación

Tras generar, cada verificador de `output.checks` revisa el documento. Si hay hallazgos y quedan reparaciones, se le
devuelven al modelo (mismo modelo, misma conversación) para que corrija. Se guarda el intento con **menor puntaje
ponderado** (`CHECK_WEIGHTS`: un error de contenido pesa más que un detalle geométrico) y el resumen queda en
`quality` del artefacto (`attempts`, `chosen_attempt`, `score`, `findings`, `passed`).

| Verificador | Qué detecta | Peso |
|---|---|---|
| `plan_conformance` | Flechas dibujadas ≠ conexiones del `<!-- PLAN -->` que el modelo escribió | 5 |
| `svg_coverage` | Nombres propios/técnicos del pedido que no aparecen en el diagrama | 5 |
| `svg_bounds` | Cajas o textos fuera del `viewBox` | 3 |
| `svg_node_spacing` | Cajas conectadas que se tocan o superponen | 2 |
| `svg_geometry` | Port de `verify_geometry.py` del original: diagonales, puertos en esquinas o compartidos, flechas superpuestas o sobre bordes, etiquetas tapadas | 1 |

Un verificador nuevo = una función en `skills/checks/` + su nombre en `CHECKS` (y su peso). Validarlo contra los
ejemplos del paquete: no debe reportar nada sobre un diagrama correcto.

Un tipo de salida nuevo (p. ej. `png` para WhatsApp) = un handler en `skills/outputs.py` + su entrada en
`OUTPUT_KINDS` de `skills/manifest.py`.

## Buenas prácticas para el contenido

- Escribe `SKILL.md` para un generador **sin usuario**: nada de "pregunta al usuario", "corre este script" ni
  "confirma antes". El agente ya decidió; la skill ejecuta.
- Adjunta referencias por selección (`prompt.select`) en vez de mandar todo: cada archivo cuesta tokens en cada llamada.
- Los ejemplos completos (`assets/example-*`) son el mayor salto de calidad por token: inclúyelos.
- Si adaptas contenido de terceros, copia su `LICENSE`, documenta el origen en `NOTICE.md` y fija `upstream.commit`.

## Skills instaladas

| Clave | Herramienta | Salida | Origen |
|---|---|---|---|
| `diagram-design` | `crear_diagrama` | `html_artifact` | [cathrynlavery/diagram-design](https://github.com/cathrynlavery/diagram-design) (MIT) |
