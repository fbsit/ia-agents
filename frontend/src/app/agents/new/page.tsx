"use client";

import { Button } from "primereact/button";
import { Card } from "primereact/card";
import { InputText } from "primereact/inputtext";
import { Message } from "primereact/message";
import { useRouter, useSearchParams } from "next/navigation";
import { type FormEvent, useMemo, useState } from "react";
import { ConsoleSideNav } from "@/components/console-side-nav";
import { createAgent } from "@/lib/platform-api";
import { readSession } from "@/lib/session";

const STEPS = ["Identidad", "Configuracion IA", "Resumen"] as const;

export default function NewAgentPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  // Alta acotada a un tenant (p. ej. desde /tenants/[orgId]): ?company_id=...&org_id=...
  const scopedOrgId = searchParams.get("org_id") ?? "";
  const [step, setStep] = useState(0);

  const [name, setName] = useState("Soporte General");
  const [objective, setObjective] = useState("Resolver preguntas operativas de clientes");
  const [tone, setTone] = useState("profesional");
  const [description, setDescription] = useState("Agente inicial de soporte multi-tenant");
  const [companyId, setCompanyId] = useState(() => searchParams.get("company_id") ?? "");
  const [clubhxTenantId, setClubhxTenantId] = useState("");
  const [clubhxShopDomain, setClubhxShopDomain] = useState("");
  const [clubhxStorefrontUrl, setClubhxStorefrontUrl] = useState("");

  const [ragBackend, setRagBackend] = useState<"auto" | "tfidf" | "dense_openai" | "hybrid">("auto");
  const [generationProvider, setGenerationProvider] = useState<"auto" | "openai" | "anthropic">("auto");
  const [openaiModel, setOpenaiModel] = useState("gpt-4o-mini");
  const [useOpenAiGeneration, setUseOpenAiGeneration] = useState(false);

  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const canContinue = useMemo(() => {
    if (step === 0) {
      return name.trim().length > 0 && objective.trim().length > 0;
    }
    if (step === 1) {
      return openaiModel.trim().length > 0;
    }
    return true;
  }, [name, objective, openaiModel, step]);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (step < STEPS.length - 1) {
      setStep((prev) => prev + 1);
      return;
    }

    const session = readSession();
    if (!session) {
      router.replace("/");
      return;
    }

    setLoading(true);
    setError("");
    try {
      const agent = await createAgent(session.accessToken, {
        name,
        objective,
        tone,
        description,
        company_id: companyId.trim() || undefined,
        org_id: scopedOrgId || undefined,
        rag_backend: ragBackend,
        generation_provider: generationProvider,
        use_openai_generation: useOpenAiGeneration,
        openai_model: openaiModel,
        clubhx_tenant_id: clubhxTenantId.trim() || undefined,
        clubhx_shop_domain: clubhxShopDomain.trim() || undefined,
        clubhx_storefront_url: clubhxStorefrontUrl.trim() || undefined,
      });
      router.push(`/agents/${agent.agent_id}/setup?company_id=${encodeURIComponent(agent.company_id)}`);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "No se pudo crear el agente");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main agents-main">
          <Card title="Crear agente" subTitle="Flujo guiado" className="console-card login-card">
            <ol className="wizard-steps" aria-label="Pasos de creacion">
              {STEPS.map((label, index) => (
                <li key={label} className={`wizard-step${index === step ? " is-active" : ""}${index < step ? " is-done" : ""}`}>
                  <span>{index + 1}</span>
                  <p>{label}</p>
                </li>
              ))}
            </ol>

            <form className="login-form" onSubmit={handleSubmit}>
              {step === 0 ? (
                <>
                  <div className="field-group login-field-group">
                    <label htmlFor="agent-name">Nombre</label>
                    <InputText id="agent-name" value={name} onChange={(event) => setName(event.target.value)} />
                  </div>

                  <div className="field-group login-field-group">
                    <label htmlFor="agent-objective">Objetivo</label>
                    <InputText id="agent-objective" value={objective} onChange={(event) => setObjective(event.target.value)} />
                  </div>

                  <div className="field-group login-field-group">
                    <label htmlFor="agent-tone">Tono</label>
                    <InputText id="agent-tone" value={tone} onChange={(event) => setTone(event.target.value)} />
                  </div>

                  <div className="field-group login-field-group">
                    <label htmlFor="agent-description">Descripcion</label>
                    <InputText id="agent-description" value={description} onChange={(event) => setDescription(event.target.value)} />
                  </div>

                  <div className="field-group login-field-group">
                    <label htmlFor="agent-company-id">Company ID</label>
                    <InputText
                      id="agent-company-id"
                      value={companyId}
                      onChange={(event) => setCompanyId(event.target.value)}
                      placeholder="Opcional si tienes una sola organizacion"
                    />
                  </div>

                  <div className="field-group login-field-group">
                    <label htmlFor="agent-clubhx-tenant">ClubHx tenant ID (ventas)</label>
                    <InputText
                      id="agent-clubhx-tenant"
                      value={clubhxTenantId}
                      onChange={(event) => setClubhxTenantId(event.target.value)}
                      placeholder="UUID del tenant en ClubHx. Vacio = sin flujo de venta"
                    />
                  </div>

                  <div className="field-group login-field-group">
                    <label htmlFor="agent-clubhx-shop">ClubHx shop domain</label>
                    <InputText
                      id="agent-clubhx-shop"
                      value={clubhxShopDomain}
                      onChange={(event) => setClubhxShopDomain(event.target.value)}
                      placeholder="Dominio de la tienda conectada, p. ej. mitienda.up.railway.app"
                    />
                  </div>

                  <div className="field-group login-field-group">
                    <label htmlFor="agent-clubhx-storefront">ClubHx storefront URL</label>
                    <InputText
                      id="agent-clubhx-storefront"
                      value={clubhxStorefrontUrl}
                      onChange={(event) => setClubhxStorefrontUrl(event.target.value)}
                      placeholder="Sitio publico de la tienda, p. ej. https://mitienda.cl (no el shop domain)"
                    />
                  </div>
                </>
              ) : null}

              {step === 1 ? (
                <>
                  <div className="field-group login-field-group">
                    <label htmlFor="agent-rag-backend">RAG backend</label>
                    <select id="agent-rag-backend" value={ragBackend} onChange={(event) => setRagBackend(event.target.value as typeof ragBackend)}>
                      <option value="auto">auto</option>
                      <option value="tfidf">tfidf</option>
                      <option value="dense_openai">dense_openai</option>
                      <option value="hybrid">hybrid</option>
                    </select>
                  </div>

                  <div className="field-group login-field-group">
                    <label htmlFor="agent-generation-provider">Generation provider</label>
                    <select
                      id="agent-generation-provider"
                      value={generationProvider}
                      onChange={(event) => setGenerationProvider(event.target.value as typeof generationProvider)}
                    >
                      <option value="auto">auto</option>
                      <option value="openai">openai</option>
                      <option value="anthropic">anthropic</option>
                    </select>
                  </div>

                  <div className="field-group login-field-group">
                    <label htmlFor="agent-openai-model">Modelo OpenAI</label>
                    <InputText id="agent-openai-model" value={openaiModel} onChange={(event) => setOpenaiModel(event.target.value)} />
                  </div>

                  <div className="field-group login-field-group">
                    <label htmlFor="agent-openai-generation">Usar OpenAI generation</label>
                    <select
                      id="agent-openai-generation"
                      value={useOpenAiGeneration ? "true" : "false"}
                      onChange={(event) => setUseOpenAiGeneration(event.target.value === "true")}
                    >
                      <option value="false">false</option>
                      <option value="true">true</option>
                    </select>
                  </div>
                </>
              ) : null}

              {step === 2 ? (
                <div className="wizard-review">
                  <p><strong>Nombre:</strong> {name}</p>
                  <p><strong>Objetivo:</strong> {objective}</p>
                  <p><strong>Tono:</strong> {tone}</p>
                  <p><strong>Company ID:</strong> {companyId || "auto"}</p>
                  <p><strong>RAG:</strong> {ragBackend}</p>
                  <p><strong>Provider:</strong> {generationProvider}</p>
                  <p><strong>Modelo:</strong> {openaiModel}</p>
                </div>
              ) : null}

              <div className="console-actions login-actions">
                <Button
                  type="button"
                  label="Atras"
                  severity="secondary"
                  disabled={step === 0 || loading}
                  onClick={() => setStep((prev) => Math.max(0, prev - 1))}
                  className="console-action-btn"
                />
                <Button
                  type="submit"
                  label={step === STEPS.length - 1 ? "Crear y continuar" : "Siguiente"}
                  loading={loading}
                  disabled={!canContinue}
                  className="console-action-btn"
                />
              </div>
            </form>

            {error ? (
              <div className="console-feedback">
                <Message severity="error" text={error} />
              </div>
            ) : null}
          </Card>
        </main>
      </div>
    </div>
  );
}
