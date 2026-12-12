"use client";

import { Button } from "primereact/button";
import { Checkbox } from "primereact/checkbox";
import { Card } from "primereact/card";
import { InputText } from "primereact/inputtext";
import { Message } from "primereact/message";
import { Password } from "primereact/password";
import { Tag } from "primereact/tag";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useEffect, useState } from "react";
import { login } from "@/lib/platform-api";
import { isRememberEnabled, readRememberedEmail, readSession, saveSession } from "@/lib/session";
import { refreshSessionNow } from "@/components/session-keeper";
import "./login.css";

type Notice = {
  severity: "success" | "error" | "info";
  text: string;
};

export default function Home() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [notice, setNotice] = useState<Notice | null>(null);
  const [loading, setLoading] = useState(false);
  const [remember, setRemember] = useState(true);

  useEffect(() => {
    const rememberedEmail = readRememberedEmail();
    // Sincroniza el formulario con la preferencia guardada en este navegador.
    setRemember(isRememberEnabled());
    if (rememberedEmail) {
      setEmail(rememberedEmail);
    }

    const session = readSession();
    if (!session?.accessToken) {
      return;
    }
    // Sesión recordada: renueva el token si venció y entra directo.
    void refreshSessionNow().then(() => {
      if (readSession()) {
        router.replace("/dashboard");
      }
    });
  }, [router]);

  const handleLogin = async () => {
    setLoading(true);
    setNotice(null);

    try {
      const payload = await login(email, password);
      saveSession({
        accessToken: payload.tokens.access_token,
        refreshToken: payload.tokens.refresh_token,
        email: payload.email,
        remember,
      });
      router.push("/onboarding");
    } catch (error) {
      setNotice({
        severity: "error",
        text: error instanceof Error ? error.message : "No se pudo iniciar sesion",
      });
    } finally {
      setLoading(false);
    }
  };

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void handleLogin();
  };

  return (
    <div className="console-shell">
      <main className="console-main login-main">
        <section className="login-grid">
          <aside className="console-card login-side" aria-label="Contexto de acceso">
            <Tag value="acceso seguro" severity="success" rounded className="login-badge" />
            <h1>Bienvenido al panel</h1>
            <p>
              Inicia sesion para gestionar agentes, documentos y canales desde una unica consola.
            </p>
          </aside>

          <Card title="Iniciar sesion" subTitle="Acceso con credenciales" className="console-card login-card">
            <form className="login-form" onSubmit={handleSubmit}>
              <div className="field-group login-field-group">
                <InputText
                  id="email"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  placeholder="ops@empresa.com"
                  aria-label="Email"
                  autoComplete="email"
                />
              </div>

              <div className="field-group login-field-group">
                <Password
                  inputId="password"
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  placeholder="Tu password"
                  autoComplete="current-password"
                  feedback={false}
                  toggleMask
                />
              </div>

              <div className="login-remember">
                <Checkbox
                  inputId="remember"
                  checked={remember}
                  onChange={(event) => setRemember(Boolean(event.checked))}
                />
                <label htmlFor="remember" className="login-remember-label">
                  <span>Recordarme en este equipo</span>
                  <small>
                    {remember
                      ? "La sesión sigue abierta hasta 30 días, aunque cierres el navegador."
                      : "La sesión se cierra al cerrar el navegador."}
                  </small>
                </label>
              </div>

              <div className="console-actions login-actions">
                <Button type="submit" label="Ingresar" loading={loading} className="console-action-btn" />
              </div>

              <p className="auth-switch-text">
                No tienes cuenta? <Link href="/register">Crear usuario</Link>
              </p>
            </form>

            {notice ? (
              <div className="console-feedback">
                <Message severity={notice.severity} text={notice.text} />
              </div>
            ) : null}
          </Card>
        </section>
      </main>
    </div>
  );
}
