# Frontend — Agent Platform Console

Frontend Next.js 16 con PrimeReact y Tailwind v4.
Consume `platform-api` (Spring Boot `:8081`) para auth/tenancy y al AI Engine vía gateway.

Lee `./CLAUDE.md` para estructura detallada y `../AGENTS.md` para contexto全局 del repo.

## Stack

- **Next.js 16.2.2** — App Router, "use client" en casi todas las páginas
- **React 19.2.4**
- **PrimeReact 10.9.7** — Tema Lara Light Teal
- **Tailwind CSS v4** — con `@theme inline` + tokens en globals.css
- **TypeScript 5**

## Arquitectura

- Login/register → `platform-api` → JWT → localStorage
- Sidebar con `useSyncExternalStore` para estado de sesión
- API calls centralizadas en `lib/platform-api.ts` con fetch + Bearer token
- `lib/session.ts` maneja persistencia en localStorage

## Páginas principales

- `/` — Login
- `/register` — Registro
- `/onboarding` — Crear organización
- `/dashboard` — Panel principal
- `/agents` — Lista + CRUD agentes
- `/agents/[id]/{setup,knowledge,playground,metrics,deploy}` — Detalle
- `/skills` — Catálogo de skills
- `/flows` — Catálogo de flows
- `/configuracion` — Config LLM por tenant

## Para correr

```bash
npm run dev    # http://localhost:3000
npm run build  # Producción
npm run lint   # ESLint
```

## Notas

- Los estilos globales están en `globals.css` (~1700 líneas) con clases `console-*`
- No hay Server Components — todo es "use client"
- La sesión se persiste en localStorage, no en cookies
