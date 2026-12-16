This frontend now consumes auth from `platform-api` (Spring Boot) and keeps Python backend focused on AI services.

## Getting Started

1) Configure local env:

```bash
copy .env.local.example .env.local
```

Default value:

- `NEXT_PUBLIC_PLATFORM_API_BASE_URL=http://localhost:8081`

2) Run the development server:

```bash
npm run dev
# or
yarn dev
# or
pnpm dev
# or
bun dev
```

3) Open [http://localhost:3000](http://localhost:3000) with your browser.

The home page includes a basic auth flow wired to:

- `POST /auth/register`
- `POST /auth/login`
- `GET /me`
- `POST /orgs`
- `GET /orgs`

You can start editing the page by modifying `src/app/page.tsx`.

This project uses [`next/font`](https://nextjs.org/docs/app/building-your-application/optimizing/fonts) to automatically optimize and load [Geist](https://vercel.com/font), a new font family for Vercel.

## Notes

- PrimeReact is enabled globally in `src/app/layout.tsx`.
- For local full flow, start `platform-api` before testing auth in frontend.
