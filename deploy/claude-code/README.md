# Jarvis en Claude Code

Conecta cualquier sesión de Claude Code a la biblioteca de Jarvis para que:

- al abrir la sesión, Claude reciba los **estándares de construcción** del proyecto (hook `SessionStart`);
- durante el trabajo pueda **preguntarle** a Jarvis (`preguntar`) y leer estándares (`ver_estandares`);
- al terminar **suba lo importante** que aprendió (`subir_conocimiento`). Lo decide Claude; no se manda nada automático.
  Jarvis lo clasifica, lo une con lo que ya existe o lo deja por revisar en la consola.

## Instalación (una vez por persona)

1. En la consola: Agente Jarvis → Biblioteca → activa la biblioteca y "El agente consulta la biblioteca…", y crea un
   acceso con tu nombre (el token se muestra una sola vez).
2. Registra el MCP para todas tus sesiones:

   ```bash
   claude mcp add --scope user --transport http jarvis <motor>/api/public/library/mcp --header "Authorization: Bearer bib_..."
   ```

3. Crea `~/.jarvis/claude-code.json` con `mcp_url`, `token` y, si quieres, el mapa `proyectos` (carpeta → proyecto y
   cliente). Ver el encabezado de `jarvis_hook.py`.
4. Agrega el hook en `~/.claude/settings.json`:

   ```json
   {"hooks": {"SessionStart": [{"matcher": "startup|resume|clear", "hooks": [
     {"type": "command", "command": "python \"<ruta>/jarvis_hook.py\"", "timeout": 10}]}]}}
   ```

Si el motor no responde, el hook no imprime nada y la sesión sigue igual.

## Estándares

Un estándar es una entrada de tipo "Estándar de construcción" etiquetada con el proyecto o el cliente (o `general` si
aplica a todos). Se crean subiéndolos por MCP, desde la consola o pidiéndoselos a Jarvis por voz.
