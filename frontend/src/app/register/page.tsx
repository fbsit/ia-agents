"use client";

import { Button } from "primereact/button";
import { Card } from "primereact/card";
import { InputText } from "primereact/inputtext";
import { Message } from "primereact/message";
import { Password } from "primereact/password";
import { Tag } from "primereact/tag";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";
import { register } from "@/lib/platform-api";

type Notice = {
  severity: "success" | "error" | "info";
  text: string;
};

export default function RegisterPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [notice, setNotice] = useState<Notice | null>(null);
  const [loading, setLoading] = useState(false);

  const handleRegister = async () => {
    setLoading(true);
    setNotice(null);

    try {
      const payload = await register(email, password);
      setNotice({ severity: "success", text: `Usuario creado: ${payload.email}. Redirigiendo a login...` });
      window.setTimeout(() => {
        router.push("/");
      }, 900);
    } catch (error) {
      setNotice({
        severity: "error",
        text: error instanceof Error ? error.message : "No se pudo registrar",
      });
    } finally {
      setLoading(false);
    }
  };

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void handleRegister();
  };

  return (
    <div className="console-shell">
      <main className="console-main login-main">
        <section className="login-grid">
          <aside className="console-card login-side" aria-label="Contexto de registro">
            <Tag value="alta de usuario" severity="success" rounded className="login-badge" />
            <h1>Crear cuenta de acceso</h1>
            <p>Registra un usuario para operar la consola y luego inicia sesion desde la pantalla principal.</p>
          </aside>

          <Card title="Crear usuario" subTitle="Registro inicial" className="console-card login-card">
            <form className="login-form" onSubmit={handleSubmit}>
              <div className="field-group login-field-group">
                <InputText
                  id="register-email"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  placeholder="ops@empresa.com"
                  aria-label="Email"
                  autoComplete="email"
                />
              </div>

              <div className="field-group login-field-group">
                <Password
                  inputId="register-password"
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  placeholder="Crea un password"
                  feedback={false}
                  toggleMask
                  autoComplete="new-password"
                  aria-label="Password"
                />
              </div>

              <div className="console-actions login-actions">
                <Button type="submit" label="Crear usuario" loading={loading} className="console-action-btn" />
              </div>

              <p className="auth-switch-text">
                Ya tienes cuenta? <Link href="/">Volver a login</Link>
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
