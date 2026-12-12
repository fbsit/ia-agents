# Tokens de diseño (fuente única de colores y tipografía)

Condensado de `references/style-guide.md` del paquete original (MIT, © Cathryn Lavery). Usa los valores del tema pedido.

## Roles de color

| Rol | Uso | Claro | Oscuro |
|---|---|---|---|
| `paper` | Fondo de página y relleno de nodos | `#f5f5f5` | `#2d3142` |
| `paper-2` | Fondo de contenedor, relleno secundario | `#ececec` | `#393e53` |
| `ink` | Texto y trazo principal | `#2d3142` | `#f5f5f5` |
| `muted` | Texto secundario, flechas por defecto | `#4f5d75` | `#bfc0c0` |
| `soft` | Subetiquetas, etiquetas de límites | `#5a6580` | `#949eb2` |
| `rule` | Bordes finos | `rgba(45,49,66,0.12)` | `rgba(245,245,245,0.12)` |
| `rule-solid` | Bordes fuertes, líneas base | `#bfc0c0` | `rgba(191,192,192,0.25)` |
| `accent` | Foco: 1–2 elementos como máximo | `#bf4520` | `#f08a59` |
| `accent-tint` | Relleno de cajas con borde accent | `rgba(191,69,32,0.08)` | `rgba(240,138,89,0.10)` |
| `link` | Llamadas HTTP/API, flechas externas | `#2e5aa8` | `#739fdf` |

Inversión claro → oscuro: todo `rgba(45,49,66,X)` pasa a `rgba(245,245,245,X)` con la misma opacidad.

## Tratamiento por tipo de nodo

| Tipo | Relleno | Borde |
|---|---|---|
| Focal (1–2) | `accent-tint` | `accent` 1.5px |
| Backend / API / paso | `paper` | `ink` 1px |
| Almacén / estado / BD | `paper-2` | `muted` 1px |
| Externo / nube | `paper` | `link` 1px |
| Entrada / usuario | `paper` | `soft` 1px |
| Opcional / asíncrono | `paper` | `muted` 1px punteado `4,3` |
| Seguridad / límite de zona | sin relleno | `rule-solid` 1px punteado `6,4`, etiqueta eyebrow arriba a la izquierda |

## Tipografía

| Rol | Familia | Tamaño | Peso | Uso |
|---|---|---|---|---|
| `title` | Instrument Serif | 1.75rem | 400 | H1 de la página |
| `node-name` | Geist (sans) | 12px | 600 | Nombres legibles |
| `sublabel` | Geist Mono | 9px | 400 | Puerto, protocolo, URL, tipo |
| `eyebrow` | Geist Mono | 7–8px | 500, tracking 0.18em, mayúsculas | Etiquetas de tipo, ejes |
| `arrow-label` | Geist Mono | 8px | 400, tracking 0.06em | Etiquetas de flecha |
| `callout` | Instrument Serif itálica | 14px | 400 | Notas editoriales |

```html
<link href="https://fonts.googleapis.com/css2?family=Instrument+Serif:ital@0;1&family=Geist:wght@400;500;600&family=Geist+Mono:wght@400;500;600&display=swap" rel="stylesheet">
```

Fallbacks: `Geist, system-ui, sans-serif`; `"Geist Mono", ui-monospace, monospace`; `"Instrument Serif", Georgia, serif`.
