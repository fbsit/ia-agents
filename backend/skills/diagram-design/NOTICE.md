# Atribución

Este paquete adapta [cathrynlavery/diagram-design](https://github.com/cathrynlavery/diagram-design)
(commit `67dbb00176980741a909c84c124f86ef91bbf546`), publicado bajo licencia MIT (ver `LICENSE`).

| Archivo | Origen |
|---|---|
| `references/primitives-core.md`, `references/type-*.md` | Copia textual del original |
| `assets/example-*.html` | Copia textual del original (ejemplos few-shot) |
| `SKILL.md` | Condensado y adaptado a generación en servidor (sin scripts, sin onboarding) |
| `references/tokens.md` | Condensado de `references/style-guide.md` |

Para actualizar desde el original: reemplaza los archivos copiados, ajusta `upstream.commit` en `skill.json`
y sube `version`. Corre `python -m pytest backend/tests/test_skill_packages.py`.
