"use client";

import { Button } from "primereact/button";
import { Card } from "primereact/card";
import { InputText } from "primereact/inputtext";
import { Message } from "primereact/message";
import { Tag } from "primereact/tag";
import { type ChangeEvent, useCallback, useEffect, useMemo, useState } from "react";
import { ConsoleSideNav } from "@/components/console-side-nav";
import {
  getTenantLlmSettings,
  listOrganizations,
  type OrganizationPayload,
  refreshAuth,
  type TenantLlmSettingsPayload,
  updateTenantLlmSettings,
} from "@/lib/platform-api";
import { clearSession, isAuthSessionError, readSession, updateSessionTokens } from "@/lib/session";

type LlmUiDraft = {
  openaiKey: string;
  anthropicKey: string;
  clearOpenaiKey: boolean;
  clearAnthropicKey: boolean;
};

function getDraftStorageKey(companyId: string): string {
  return `llm-ui-draft:${companyId}`;
}

function readDraft(companyId: string): LlmUiDraft | null {
  if (!companyId) {
    return null;
  }
  try {
    const raw = window.localStorage.getItem(getDraftStorageKey(companyId));
    if (!raw) {
      return null;
    }
    const parsed = JSON.parse(raw) as Partial<LlmUiDraft>;
    return {
      openaiKey: typeof parsed.openaiKey === "string" ? parsed.openaiKey : "",
      anthropicKey: typeof parsed.anthropicKey === "string" ? parsed.anthropicKey : "",
      clearOpenaiKey: Boolean(parsed.clearOpenaiKey),
      clearAnthropicKey: Boolean(parsed.clearAnthropicKey),
    };
  } catch {
    return null;
  }
}

function writeDraft(companyId: string, draft: LlmUiDraft): void {
  if (!companyId) {
    return;
  }
  window.localStorage.setItem(getDraftStorageKey(companyId), JSON.stringify(draft));
}

export default function ConfiguracionPage() {
  const [organizations, setOrganizations] = useState<OrganizationPayload[]>([]);
  const [selectedCompanyId, setSelectedCompanyId] = useState("");
  const [settings, setSettings] = useState<TenantLlmSettingsPayload | null>(null);
  const [openaiKey, setOpenaiKey] = useState("");
  const [anthropicKey, setAnthropicKey] = useState("");
  const [clearOpenaiKey, setClearOpenaiKey] = useState(false);
  const [clearAnthropicKey, setClearAnthropicKey] = useState(false);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  const selectedOrg = useMemo(
    () => organizations.find((item) => item.company_id === selectedCompanyId) ?? null,
    [organizations, selectedCompanyId]
  );

  const tokenPreview = useCallback((token: string | undefined): string => {
    if (!token) {
      return "<empty>";
    }
    if (token.length <= 12) {
      return `${token.slice(0, 3)}...(${token.length})`;
    }
    return `${token.slice(0, 6)}...${token.slice(-4)} (${token.length})`;
  }, []);

  const tryRefreshSession = useCallback(async (): Promise<string | null> => {
    const current = readSession();
    if (!current) {
      return null;
    }

    try {
      console.info("[config] auth:refresh:start", {
        refreshToken: tokenPreview(current.refreshToken),
      });
      const tokens = await refreshAuth(current.refreshToken);
      updateSessionTokens({
        accessToken: tokens.access_token,
        refreshToken: tokens.refresh_token,
      });
      console.info("[config] auth:refresh:ok", {
        accessToken: tokenPreview(tokens.access_token),
      });
      return tokens.access_token;
    } catch (exc) {
      const message = exc instanceof Error ? exc.message : "refresh failed";
      console.error("[config] auth:refresh:error", { message });
      return null;
    }
  }, [tokenPreview]);

  useEffect(() => {
    const bootstrap = async () => {
      const session = readSession();
      if (!session) {
        window.location.assign("/");
        return;
      }

      setLoading(true);
      setError("");
      try {
        console.info("[config] bootstrap:listOrganizations:start", {
          accessToken: tokenPreview(session.accessToken),
        });
        const orgs = await listOrganizations(session.accessToken);
        console.info("[config] bootstrap:listOrganizations:ok", {
          organizations: orgs.length,
        });
        setOrganizations(orgs);
        if (orgs.length > 0) {
          setSelectedCompanyId(orgs[0].company_id);
        }
      } catch (exc) {
        const message = exc instanceof Error ? exc.message : "No se pudo cargar configuracion";
        console.error("[config] bootstrap:listOrganizations:error", {
          message,
          accessToken: tokenPreview(session.accessToken),
        });
        if (isAuthSessionError(message)) {
          console.warn("[config] auth-redirect:bootstrap", { message });
          clearSession();
          window.location.assign("/");
          return;
        }
        setError(message);
      } finally {
        setLoading(false);
      }
    };

    void bootstrap();
  }, [tokenPreview]);

  useEffect(() => {
    if (!selectedCompanyId) {
      return;
    }

    const loadSettings = async () => {
      const session = readSession();
      if (!session) {
        window.location.assign("/");
        return;
      }

      setLoading(true);
      setError("");
      setSuccess("");
      try {
        console.info("[config] settings:get:start", {
          companyId: selectedCompanyId,
          orgId: selectedOrg?.org_id ?? null,
          accessToken: tokenPreview(session.accessToken),
        });
        const payload = await getTenantLlmSettings(session.accessToken, {
          companyId: selectedCompanyId,
          orgId: selectedOrg?.org_id,
        });
        console.info("[config] settings:get:ok", {
          companyId: payload.company_id,
          provider: payload.generation_provider,
          hasOpenAI: payload.has_openai_api_key,
          hasAnthropic: payload.has_anthropic_api_key,
        });
        setSettings(payload);
      } catch (exc) {
        const message = exc instanceof Error ? exc.message : "No se pudo leer settings LLM";
        console.error("[config] settings:get:error", {
          message,
          companyId: selectedCompanyId,
          orgId: selectedOrg?.org_id ?? null,
          accessToken: tokenPreview(session.accessToken),
        });
        if (isAuthSessionError(message)) {
          const refreshedAccessToken = await tryRefreshSession();
          if (refreshedAccessToken) {
            try {
              console.info("[config] settings:get:retry-after-refresh", {
                companyId: selectedCompanyId,
                orgId: selectedOrg?.org_id ?? null,
              });
              const payload = await getTenantLlmSettings(refreshedAccessToken, {
                companyId: selectedCompanyId,
                orgId: selectedOrg?.org_id,
              });
              setSettings(payload);
              return;
            } catch (retryExc) {
              const retryMessage = retryExc instanceof Error ? retryExc.message : "No se pudo leer settings LLM";
              console.error("[config] settings:get:retry:error", { retryMessage });
            }
          }

          console.warn("[config] auth-redirect:settings-get", { message });
          clearSession();
          window.location.assign("/");
          return;
        }
        setError(message);
      } finally {
        setLoading(false);
      }
    };

    void loadSettings();
  }, [selectedCompanyId, selectedOrg?.org_id, tokenPreview, tryRefreshSession]);

  useEffect(() => {
    if (!selectedCompanyId) {
      return;
    }
    const draft = readDraft(selectedCompanyId);
    setOpenaiKey(draft?.openaiKey ?? "");
    setAnthropicKey(draft?.anthropicKey ?? "");
    setClearOpenaiKey(draft?.clearOpenaiKey ?? false);
    setClearAnthropicKey(draft?.clearAnthropicKey ?? false);
  }, [selectedCompanyId]);

  useEffect(() => {
    if (!selectedCompanyId) {
      return;
    }
    writeDraft(selectedCompanyId, {
      openaiKey,
      anthropicKey,
      clearOpenaiKey,
      clearAnthropicKey,
    });
  }, [selectedCompanyId, openaiKey, anthropicKey, clearOpenaiKey, clearAnthropicKey]);

  const handleSave = async () => {
    const session = readSession();
    if (!session) {
      window.location.assign("/");
      return;
    }

    if (!selectedCompanyId) {
      setError("Selecciona una company para guardar las llaves.");
      return;
    }

    setSaving(true);
    setError("");
    setSuccess("");
    try {
      console.info("[config] settings:update:start", {
        companyId: selectedCompanyId,
        hasOpenAIInput: openaiKey.trim().length > 0,
        hasAnthropicInput: anthropicKey.trim().length > 0,
        clearOpenaiKey,
        clearAnthropicKey,
        accessToken: tokenPreview(session.accessToken),
      });
      const payload = await updateTenantLlmSettings(session.accessToken, {
        company_id: selectedCompanyId,
        openai_api_key: openaiKey.trim() || undefined,
        anthropic_api_key: anthropicKey.trim() || undefined,
        clear_openai_api_key: clearOpenaiKey,
        clear_anthropic_api_key: clearAnthropicKey,
      });
      console.info("[config] settings:update:ok", {
        companyId: payload.company_id,
        hasOpenAI: payload.has_openai_api_key,
        hasAnthropic: payload.has_anthropic_api_key,
      });
      setSettings(payload);
      if (clearOpenaiKey) {
        setOpenaiKey("");
      }
      if (clearAnthropicKey) {
        setAnthropicKey("");
      }
      setClearOpenaiKey(false);
      setClearAnthropicKey(false);
      setSuccess("Llaves LLM guardadas correctamente.");
    } catch (exc) {
      const message = exc instanceof Error ? exc.message : "No se pudieron guardar las llaves";
      console.error("[config] settings:update:error", {
        message,
        companyId: selectedCompanyId,
        accessToken: tokenPreview(session.accessToken),
      });
      if (isAuthSessionError(message)) {
        console.warn("[config] auth-redirect:settings-update", { message });
        clearSession();
        window.location.assign("/");
        return;
      }
      setError(message);
    } finally {
      setSaving(false);
    }
  };

  const handleCompanyChange = (event: ChangeEvent<HTMLSelectElement>) => {
    setSelectedCompanyId(event.target.value);
  };

  return (
    <div className="console-shell">
      <div className="console-app-layout">
        <ConsoleSideNav />
        <main className="console-main agents-main">
          <section className="agents-toolbar console-card">
            <div>
              <h1>Configuracion</h1>
              <p>Gestiona las llaves de proveedor LLM por tenant para habilitar respuestas generativas.</p>
            </div>
            <Tag value="llm keys" severity="success" rounded />
          </section>

          {error ? <Message severity="error" text={error} /> : null}
          {success ? <Message severity="success" text={success} /> : null}

          <Card className="console-card agent-card" title="Llaves LLM" subTitle="OpenAI y Anthropic por company">
            <div className="field-group">
              <label htmlFor="company-select">Company</label>
              <select
                id="company-select"
                className="p-inputtext"
                value={selectedCompanyId}
                onChange={handleCompanyChange}
                disabled={loading || organizations.length === 0}
              >
                {organizations.length === 0 ? <option value="">Sin companies</option> : null}
                {organizations.map((org) => (
                  <option key={`${org.org_id}-${org.company_id}`} value={org.company_id}>
                    {org.name} - {org.company_id}
                  </option>
                ))}
              </select>
            </div>

            <div className="field-group">
              <label htmlFor="openai-key">OpenAI API key</label>
              <InputText
                id="openai-key"
                type="password"
                value={openaiKey}
                onChange={(event) => setOpenaiKey(event.target.value)}
                placeholder="sk-..."
              />
              <label>
                <input
                  type="checkbox"
                  checked={clearOpenaiKey}
                  onChange={(event) => setClearOpenaiKey(event.target.checked)}
                />{" "}
                Limpiar llave OpenAI guardada
              </label>
              <small>Guardada: {settings?.openai_api_key_masked ?? "no configurada"}</small>
            </div>

            <div className="field-group">
              <label htmlFor="anthropic-key">Anthropic API key</label>
              <InputText
                id="anthropic-key"
                type="password"
                value={anthropicKey}
                onChange={(event) => setAnthropicKey(event.target.value)}
                placeholder="sk-ant-..."
              />
              <label>
                <input
                  type="checkbox"
                  checked={clearAnthropicKey}
                  onChange={(event) => setClearAnthropicKey(event.target.checked)}
                />{" "}
                Limpiar llave Anthropic guardada
              </label>
              <small>Guardada: {settings?.anthropic_api_key_masked ?? "no configurada"}</small>
            </div>

            <div className="console-actions login-actions">
              <Button
                label="Guardar llaves"
                onClick={() => void handleSave()}
                loading={saving}
                disabled={loading || !selectedCompanyId}
                className="console-action-btn"
              />
            </div>
          </Card>
        </main>
      </div>
    </div>
  );
}
