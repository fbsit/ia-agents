"use client";

import { Button } from "primereact/button";
import { Card } from "primereact/card";
import { InputText } from "primereact/inputtext";
import { Message } from "primereact/message";
import { Tag } from "primereact/tag";
import { useRouter } from "next/navigation";
import { type FormEvent, useEffect, useState } from "react";
import { createOrganization, listOrganizations } from "@/lib/platform-api";
import { clearSession, readSession } from "@/lib/session";

export default function OnboardingPage() {
  const router = useRouter();
  const [organizationName, setOrganizationName] = useState("Mi organizacion");
  const [companyId, setCompanyId] = useState("");
  const [loading, setLoading] = useState(false);
  const [checking, setChecking] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    const bootstrap = async () => {
      const session = readSession();
      if (!session) {
        router.replace("/");
        return;
      }

      try {
        const organizations = await listOrganizations(session.accessToken);
        if (organizations.length > 0) {
          router.replace("/dashboard");
          return;
        }
      } catch (exc) {
        clearSession();
        setError(exc instanceof Error ? exc.message : "Sesion invalida. Inicia sesion nuevamente.");
        window.setTimeout(() => router.replace("/"), 900);
        return;
      } finally {
        setChecking(false);
      }
    };

    void bootstrap();
  }, [router]);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const session = readSession();
    if (!session) {
      router.replace("/");
      return;
    }

    setLoading(true);
    setError("");
    try {
      await createOrganization(session.accessToken, {
        organization_name: organizationName,
        company_id: companyId.trim() || undefined,
      });
      router.push("/dashboard");
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo crear la organizacion");
    } finally {
      setLoading(false);
    }
  };

  if (checking) {
    return (
      <div className="console-shell">
        <main className="console-main login-main">
          <Card title="Onboarding" subTitle="Validando acceso" className="console-card login-card" />
        </main>
      </div>
    );
  }

  return (
    <div className="console-shell">
      <main className="console-main login-main">
        <section className="login-grid">
          <aside className="console-card login-side" aria-label="Contexto de onboarding">
            <Tag value="paso obligatorio" severity="warning" rounded className="login-badge" />
            <h1>Crea tu organizacion</h1>
            <p>Para trabajar en modo multi-tenant necesitas al menos una organizacion activa.</p>
          </aside>

          <Card title="Onboarding" subTitle="Configuracion de organizacion" className="console-card login-card">
            <form className="login-form" onSubmit={handleSubmit}>
              <div className="field-group login-field-group">
                <label htmlFor="organization-name">Nombre de organizacion</label>
                <InputText
                  id="organization-name"
                  value={organizationName}
                  onChange={(event) => setOrganizationName(event.target.value)}
                  placeholder="Acme Support"
                />
              </div>

              <div className="field-group login-field-group">
                <label htmlFor="company-id">Company ID (opcional)</label>
                <InputText
                  id="company-id"
                  value={companyId}
                  onChange={(event) => setCompanyId(event.target.value)}
                  placeholder="acme-support"
                />
              </div>

              <div className="console-actions login-actions">
                <Button type="submit" label="Crear organizacion" loading={loading} className="console-action-btn" />
              </div>
            </form>

            {error ? (
              <div className="console-feedback">
                <Message severity="error" text={error} />
              </div>
            ) : null}
          </Card>
        </section>
      </main>
    </div>
  );
}
