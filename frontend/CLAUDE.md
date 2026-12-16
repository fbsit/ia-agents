# Frontend — Agent Platform Console

Next.js 16 + PrimeReact + Tailwind v4. Consume `platform-api` (Spring Boot) en `:8081`.

Lee también `../AGENTS.md` para contexto global del repo.

## Stack

| Componente | Versión |
|---|---|
| Next.js | 16.2.2 (App Router) |
| React | 19.2.4 |
| PrimeReact | 10.9.7 (Lara Light Teal) |
| Tailwind CSS | v4 |
| TypeScript | 5.x |
| ESLint | 9.x |

## Estructura

```
src/
  app/                          # App Router pages
    page.tsx                    # Login (página principal /)
    layout.tsx                  # Root layout (Manrope + IBM Plex Mono fonts)
    globals.css                 # Tailwind v4 + estilos globales (~1700 líneas)
    register/page.tsx           # Registro
    onboarding/page.tsx         # Creación de organización post-login
    dashboard/page.tsx          # Dashboard principal
    agents/
      page.tsx                  # Lista de agentes
      new/page.tsx              # Crear agente
      [id]/page.tsx             # Detalle de agente
      [id]/setup/               # Wizard de configuración
      [id]/knowledge/           # Gestión de documentos
      [id]/playground/          # Chat de prueba
      [id]/metrics/             # Métricas del agente
      [id]/deploy/              # Canales (WhatsApp, webchat)
    skills/page.tsx             # Catálogo de skills
    flows/page.tsx              # Catálogo de flows
    skill-flows/                # (vacio - pendiente)
    configuracion/page.tsx      # Configuración LLM por tenant
    public/widget/              # Webchat embebido público

  components/
    console-side-nav.tsx        # Sidebar de navegación (useSyncExternalStore)
    agent-module-tabs.tsx       # Tabs de detalle de agente

  lib/
    platform-api.ts             # Cliente API (~1070 líneas, todas las llamadas a platform-api)
    session.ts                  # Session management (localStorage)
```

## Cómo correr

```bash
cd frontend
npm install
# opcional: .env.local con NEXT_PUBLIC_PLATFORM_API_BASE_URL=http://localhost:8081
npm run dev
```

## Convenciones y patrones

- **"use client"** en todos los componentes interactivos (no hay Server Components aún)
- **PrimeReact** para UI: Card, Button, InputText, Password, Tag, Message, FileUpload, etc.
- **Tailwind v4** con `@theme inline` en globals.css para tokens de diseño
- **Fonts**: Manrope (sans) + IBM Plex Mono (mono) vía `next/font/google`
- **API calls**: todas en `lib/platform-api.ts`, fetch directo con `Authorization: Bearer`
- **Session**: localStorage via `lib/session.ts` (accessToken, refreshToken, email)
- **CSS**: ~1700 líneas en globals.css con clases utilitarias tipo `console-*`
- **Navegación**: sidebar en `console-side-nav.tsx` con `useSyncExternalStore` para sesión

## Pages

| Ruta | Descripción |
|---|---|
| `/` | Login |
| `/register` | Crear usuario |
| `/onboarding` | Crear organización post-registro |
| `/dashboard` | Panel principal |
| `/agents` | Lista de agentes |
| `/agents/new` | Crear agente |
| `/agents/[id]` | Detalle (setup/knowledge/playground/metrics/deploy) |
| `/skills` | Skills catalog |
| `/flows` | Flows catalog |
| `/configuracion` | Config LLM por tenant |

## API base

`NEXT_PUBLIC_PLATFORM_API_BASE_URL` (default `http://localhost:8081`).
Todas las rutas auth llevan `Bearer` token del localStorage.
