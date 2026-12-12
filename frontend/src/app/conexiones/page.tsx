"use client";

/* Fase 17: las conexiones viven dentro de cada tenant (/tenants/{orgId}?tab=conexiones).
   Esta ruta solo redirige para no romper enlaces ni redirecciones OAuth antiguas. */

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect } from "react";
import { listOrganizations } from "@/lib/platform-api";
import { readSession } from "@/lib/session";

function RedirectToTenant() {
  const router = useRouter();
  const searchParams = useSearchParams();

  useEffect(() => {
    const session = readSession();
    if (!session) {
      router.replace("/");
      return;
    }
    const forward = new URLSearchParams();
    ["ok", "error", "provider"].forEach((key) => {
      const value = searchParams.get(key);
      if (value) {
        forward.set(key, value);
      }
    });
    const go = async () => {
      let orgId = searchParams.get("org");
      if (!orgId) {
        try {
          const orgs = await listOrganizations(session.accessToken);
          orgId = orgs[0]?.org_id ?? null;
        } catch {
          orgId = null;
        }
      }
      if (!orgId) {
        router.replace("/tenants");
        return;
      }
      forward.set("tab", "conexiones");
      router.replace(`/tenants/${encodeURIComponent(orgId)}?${forward.toString()}`);
    };
    void go();
  }, [router, searchParams]);

  return (
    <p className="ds-mono-muted" style={{ padding: 24 }} role="status">
      Las conexiones ahora están dentro de cada tenant. Redirigiendo…
    </p>
  );
}

export default function ConexionesRedirectPage() {
  return (
    <Suspense fallback={null}>
      <RedirectToTenant />
    </Suspense>
  );
}
