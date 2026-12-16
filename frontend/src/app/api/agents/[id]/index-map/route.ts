import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { NextRequest, NextResponse } from "next/server";

/**
 * Respaldo local del mapa de conocimiento (solo entorno de desarrollo).
 *
 * Si el gateway todavia no expone GET /agents/{id}/index/map (por ejemplo, porque
 * Spring no se reinicio tras agregar la ruta), la consola calcula el mapa aqui
 * mismo con el modulo de Python del AI Engine, leyendo el indice del agente desde
 * disco. Antes de calcular nada verifica acceso llamando al gateway con el token
 * del usuario, asi que no expone indices de otros tenants.
 */
export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const PLATFORM_API_BASE_URL = process.env.NEXT_PUBLIC_PLATFORM_API_BASE_URL ?? "http://localhost:8081";

function firstExisting(candidates: string[]): string | undefined {
  return candidates.find((candidate) => fs.existsSync(candidate));
}

function runPython(python: string, args: string[], cwd: string): Promise<{ code: number; stdout: string; stderr: string }> {
  return new Promise((resolve) => {
    const child = spawn(python, args, { cwd, windowsHide: true });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk) => (stdout += chunk.toString()));
    child.stderr.on("data", (chunk) => (stderr += chunk.toString()));
    child.on("error", (error) => resolve({ code: 1, stdout, stderr: String(error) }));
    child.on("close", (code) => resolve({ code: code ?? 1, stdout, stderr }));
  });
}

export async function GET(request: NextRequest, context: { params: Promise<{ id: string }> }) {
  const { id } = await context.params;
  if (!/^[A-Za-z0-9_-]{6,64}$/.test(id)) {
    return NextResponse.json({ detail: "agent_id invalido" }, { status: 400 });
  }
  const authorization = request.headers.get("authorization");
  if (!authorization) {
    return NextResponse.json({ detail: "No autenticado" }, { status: 401 });
  }

  const search = request.nextUrl.search;
  const access = await fetch(`${PLATFORM_API_BASE_URL}/agents/${encodeURIComponent(id)}/index/status${search}`, {
    headers: { Authorization: authorization },
    cache: "no-store",
  });
  if (!access.ok) {
    return new NextResponse(await access.text(), {
      status: access.status,
      headers: { "Content-Type": access.headers.get("content-type") ?? "application/json" },
    });
  }

  const root = path.resolve(process.cwd(), "..");
  const backendSrc = path.join(root, "backend", "src");
  const python =
    firstExisting([
      path.join(root, "backend", ".venv", "Scripts", "python.exe"),
      path.join(root, "backend", ".venv", "bin", "python"),
    ]) ?? "python";
  const indexPath =
    firstExisting([
      path.join(root, "models", "agents", `${id}.joblib`),
      path.join(root, "backend", "models", "agents", `${id}.joblib`),
    ]) ?? path.join(root, "models", "agents", `${id}.joblib`);

  const code = [
    "import sys, json",
    "sys.path.insert(0, sys.argv[1])",
    "from clasificacion_langchain.rag.index_map import build_index_map_from_path",
    "data = build_index_map_from_path(sys.argv[2])",
    "print(json.dumps(data, default=lambda o: o.item() if hasattr(o, 'item') else str(o)))",
  ].join("\n");

  const result = await runPython(python, ["-c", code, backendSrc, indexPath], root);
  if (result.code !== 0) {
    return NextResponse.json(
      { detail: `No se pudo construir el mapa del indice: ${result.stderr.trim().split("\n").slice(-1)[0] ?? "error"}` },
      { status: 500 }
    );
  }
  const lastLine = result.stdout.trim().split("\n").slice(-1)[0] ?? "{}";
  return new NextResponse(lastLine, { status: 200, headers: { "Content-Type": "application/json" } });
}
