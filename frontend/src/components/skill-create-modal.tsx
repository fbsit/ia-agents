"use client";

import "./skill-create-modal.css";
import {
  type ChangeEvent,
  type DragEvent,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { createSkill, publishSkill, type SkillPayload } from "@/lib/platform-api";
import { readSession } from "@/lib/session";

/* ============================================================
   Tipos y constantes
   ============================================================ */

type Mode = "openapi" | "manual" | "python";

type JsonObject = Record<string, unknown>;

export type SkillCreateResult = {
  skill: SkillPayload;
  publishedVersion: number | null;
  publishError: string | null;
};

type SkillCreateModalProps = {
  orgId: string;
  companyId: string;
  orgLabel?: string;
  /** Tipos ya presentes en el catalogo (campo `type` de las definiciones). */
  catalogTypes: string[];
  onClose: () => void;
  onCreated: (result: SkillCreateResult) => void | Promise<void>;
};

const FUNCTION_NAME_RE = /^[a-z][a-z0-9_]{2,63}$/;
const NAME_MAX = 120;
const DESCRIPTION_MAX = 500;
const FILE_MAX_BYTES = 2 * 1024 * 1024;
const BASE_TYPES = ["http", "prompt", "email", "custom"];
/** Claves que se rellenan desde el formulario y sustituyen a las del editor JSON. */
const RESERVED_KEYS = ["type", "name", "description"] as const;
const HTTP_METHODS = ["get", "post", "put", "patch", "delete", "head", "options"] as const;

const TEMPLATES: Record<string, JsonObject> = {
  http: {
    method: "POST",
    url: "https://api.example.com/v1/recurso",
    input_schema: {
      type: "object",
      properties: { id: { type: "string", description: "Identificador del recurso" } },
      required: ["id"],
    },
  },
  prompt: {
    template: "Responde de forma clara y breve a: {{message}}",
    input_schema: {
      type: "object",
      properties: { message: { type: "string", description: "Mensaje del usuario" } },
      required: ["message"],
    },
  },
  email: {
    input_schema: {
      type: "object",
      properties: {
        to: { type: "string", format: "email" },
        subject: { type: "string" },
        body: { type: "string" },
      },
      required: ["to", "subject"],
    },
  },
};
const DEFAULT_TEMPLATE: JsonObject = {
  input_schema: { type: "object", properties: {}, required: [] },
};

function templateFor(type: string): string {
  return JSON.stringify(TEMPLATES[type] ?? DEFAULT_TEMPLATE, null, 2);
}

const TEMPLATE_TEXTS = new Set([...Object.keys(TEMPLATES).map((key) => templateFor(key)), templateFor("__default__")]);

/* ============================================================
   Utilidades
   ============================================================ */

function isObject(value: unknown): value is JsonObject {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function toSnakeCase(raw: string): string {
  const base = raw
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .replace(/_+/g, "_");
  if (!base) {
    return "";
  }
  const prefixed = /^[a-z]/.test(base) ? base : `fn_${base}`;
  return prefixed.slice(0, 64).replace(/_+$/g, "");
}

type JsonCheck = { ok: true; value: JsonObject } | { ok: false; message: string };

function positionToLineCol(text: string, position: number): { line: number; col: number } {
  const before = text.slice(0, position);
  const lines = before.split("\n");
  return { line: lines.length, col: lines[lines.length - 1].length + 1 };
}

function checkJsonObject(text: string): JsonCheck {
  if (!text.trim()) {
    return { ok: false, message: "El editor está vacío. Escribe un objeto JSON, por ejemplo {}." };
  }
  try {
    const parsed: unknown = JSON.parse(text);
    if (!isObject(parsed)) {
      return { ok: false, message: "La definición debe ser un objeto JSON ({ ... }), no un array ni un valor suelto." };
    }
    return { ok: true, value: parsed };
  } catch (exc) {
    const detail = exc instanceof Error ? exc.message : String(exc);
    const lineCol = detail.match(/line (\d+) column (\d+)/);
    const pos = detail.match(/position (\d+)/);
    let where = "";
    if (lineCol) {
      where = `Línea ${lineCol[1]}, columna ${lineCol[2]}`;
    } else if (pos) {
      const { line, col } = positionToLineCol(text, Number(pos[1]));
      where = `Línea ${line}, columna ${col}`;
    } else if (/end of JSON|Unexpected end/i.test(detail)) {
      const { line, col } = positionToLineCol(text, text.length);
      where = `Línea ${line}, columna ${col} (fin del texto)`;
    }
    const cleaned = detail
      .replace(/^JSON\.parse:\s*/, "")
      .replace(/\s*\(line \d+ column \d+\)/, "")
      .replace(/\s*at position \d+/, "")
      .replace(/\s+in JSON$/, "");
    return { ok: false, message: where ? `${where}: ${cleaned}` : cleaned };
  }
}

function schemaStats(def: JsonObject | null): { params: number; required: number } {
  if (!def) {
    return { params: 0, required: 0 };
  }
  for (const key of ["input_schema", "parameters"]) {
    const schema = def[key];
    if (isObject(schema)) {
      const props = isObject(schema.properties) ? Object.keys(schema.properties).length : 0;
      const required = Array.isArray(schema.required) ? schema.required.length : 0;
      return { params: props, required };
    }
  }
  return { params: 0, required: 0 };
}

/* ---------- Resaltado de sintaxis ligero (sin innerHTML) ---------- */

const TOKEN_RE = /("(?:\\u[a-fA-F0-9]{4}|\\[^u]|[^\\"])*"(\s*:)?|\b(?:true|false|null)\b|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|[{}[\],])/g;

function highlightJson(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let index = 0;
  for (const match of text.matchAll(TOKEN_RE)) {
    const start = match.index ?? 0;
    if (start > last) {
      out.push(text.slice(last, start));
    }
    const token = match[0];
    let cls = "scm-tk-num";
    if (token.startsWith('"')) {
      cls = match[2] ? "scm-tk-key" : "scm-tk-str";
    } else if (token === "true" || token === "false") {
      cls = "scm-tk-bool";
    } else if (token === "null") {
      cls = "scm-tk-null";
    } else if (/^[{}[\],]$/.test(token)) {
      cls = "scm-tk-punct";
    }
    if (match[2]) {
      const keyPart = token.slice(0, token.length - match[2].length);
      out.push(
        <span key={index++} className={cls}>
          {keyPart}
        </span>,
      );
      out.push(
        <span key={index++} className="scm-tk-punct">
          {match[2]}
        </span>,
      );
    } else {
      out.push(
        <span key={index++} className={cls}>
          {token}
        </span>,
      );
    }
    last = start + token.length;
  }
  if (last < text.length) {
    out.push(text.slice(last));
  }
  return out;
}

/* ============================================================
   OpenAPI 3.x / Swagger 2 (solo JSON)
   ============================================================ */

type OpenApiOperation = {
  key: string;
  method: string;
  path: string;
  summary: string;
  description: string;
  operationId: string;
  op: JsonObject;
  pathItem: JsonObject;
};

type ParsedSpec = {
  doc: JsonObject;
  version: string;
  title: string;
  baseUrl: string;
  operations: OpenApiOperation[];
};

type SpecResult = { ok: true; spec: ParsedSpec } | { ok: false; message: string } | null;

function resolvePointer(doc: JsonObject, ref: string): unknown {
  if (!ref.startsWith("#/")) {
    return undefined;
  }
  let node: unknown = doc;
  for (const rawPart of ref.slice(2).split("/")) {
    const part = rawPart.replace(/~1/g, "/").replace(/~0/g, "~");
    if (!isObject(node) || !(part in node)) {
      return undefined;
    }
    node = node[part];
  }
  return node;
}

/** Expande $ref locales (components/schemas o definitions) con limite de profundidad y proteccion de ciclos. */
function expandSchema(doc: JsonObject, schema: unknown, depth = 0, seen: string[] = []): unknown {
  if (Array.isArray(schema)) {
    return schema.map((item) => expandSchema(doc, item, depth, seen));
  }
  if (!isObject(schema)) {
    return schema;
  }
  if (typeof schema.$ref === "string") {
    const ref = schema.$ref;
    const refName = ref.split("/").pop() ?? ref;
    const target = depth < 4 && !seen.includes(ref) ? resolvePointer(doc, ref) : undefined;
    if (!isObject(target)) {
      return { type: "object", description: `Esquema ${refName} no expandido` };
    }
    return expandSchema(doc, target, depth + 1, [...seen, ref]);
  }
  const out: JsonObject = {};
  for (const [key, value] of Object.entries(schema)) {
    if (key === "xml" || key === "example" || key === "examples") {
      continue;
    }
    out[key] = isObject(value) || Array.isArray(value) ? expandSchema(doc, value, depth, seen) : value;
  }
  return out;
}

function resolveObject(doc: JsonObject, value: unknown): JsonObject | null {
  if (isObject(value) && typeof value.$ref === "string") {
    const target = resolvePointer(doc, value.$ref);
    return isObject(target) ? target : null;
  }
  return isObject(value) ? value : null;
}

function computeBaseUrl(doc: JsonObject): string {
  if (typeof doc.openapi === "string") {
    const servers = Array.isArray(doc.servers) ? doc.servers : [];
    const first = isObject(servers[0]) ? servers[0] : null;
    if (!first || typeof first.url !== "string") {
      return "";
    }
    let url = first.url;
    if (isObject(first.variables)) {
      for (const [name, variable] of Object.entries(first.variables)) {
        if (isObject(variable) && variable.default !== undefined) {
          url = url.split(`{${name}}`).join(String(variable.default));
        }
      }
    }
    return url.replace(/\/+$/, "");
  }
  const host = typeof doc.host === "string" ? doc.host : "";
  const basePath = typeof doc.basePath === "string" ? doc.basePath : "";
  const schemes = Array.isArray(doc.schemes) ? doc.schemes.filter((s): s is string => typeof s === "string") : [];
  const scheme = schemes.includes("https") ? "https" : (schemes[0] ?? "https");
  const prefix = host ? `${scheme}://${host}` : "";
  return `${prefix}${basePath}`.replace(/\/+$/, "");
}

function parseOpenApi(text: string): SpecResult {
  const trimmed = text.trim();
  if (!trimmed) {
    return null;
  }
  let doc: unknown;
  try {
    doc = JSON.parse(trimmed);
  } catch (exc) {
    if (!trimmed.startsWith("{") && /^\s*(openapi|swagger)\s*:/m.test(trimmed)) {
      return {
        ok: false,
        message: "Parece YAML. Este importador solo admite JSON: convierte la especificación a JSON antes de pegarla.",
      };
    }
    const check = checkJsonObject(trimmed);
    return { ok: false, message: check.ok ? String(exc) : `JSON no válido. ${check.message}` };
  }
  if (!isObject(doc)) {
    return { ok: false, message: "La especificación debe ser un objeto JSON." };
  }
  const isOas3 = typeof doc.openapi === "string" && doc.openapi.startsWith("3");
  const isSwagger2 = doc.swagger === "2.0" || doc.swagger === 2;
  if (!isOas3 && !isSwagger2) {
    return { ok: false, message: 'No se reconoce la versión: se esperaba "openapi": "3.x" o "swagger": "2.0".' };
  }
  if (!isObject(doc.paths)) {
    return { ok: false, message: 'La especificación no contiene "paths".' };
  }
  const operations: OpenApiOperation[] = [];
  for (const [path, rawItem] of Object.entries(doc.paths)) {
    const pathItem = resolveObject(doc, rawItem);
    if (!pathItem) {
      continue;
    }
    for (const method of HTTP_METHODS) {
      const op = pathItem[method];
      if (!isObject(op)) {
        continue;
      }
      operations.push({
        key: `${method} ${path}`,
        method: method.toUpperCase(),
        path,
        summary: typeof op.summary === "string" ? op.summary : "",
        description: typeof op.description === "string" ? op.description : "",
        operationId: typeof op.operationId === "string" ? op.operationId : "",
        op,
        pathItem,
      });
    }
  }
  if (operations.length === 0) {
    return { ok: false, message: "No se encontraron operaciones HTTP en paths." };
  }
  const info = isObject(doc.info) ? doc.info : {};
  return {
    ok: true,
    spec: {
      doc,
      version: isOas3 ? `OpenAPI ${String(doc.openapi)}` : "Swagger 2.0",
      title: typeof info.title === "string" ? info.title : "Especificación sin título",
      baseUrl: computeBaseUrl(doc),
      operations,
    },
  };
}

function buildHttpDefinition(spec: ParsedSpec, operation: OpenApiOperation): JsonObject {
  const { doc } = spec;
  const properties: JsonObject = {};
  const required: string[] = [];
  const addProp = (name: string, schema: unknown, isRequired: boolean) => {
    properties[name] = schema;
    if (isRequired && !required.includes(name)) {
      required.push(name);
    }
  };

  const rawParams = [
    ...(Array.isArray(operation.pathItem.parameters) ? operation.pathItem.parameters : []),
    ...(Array.isArray(operation.op.parameters) ? operation.op.parameters : []),
  ];
  const params = new Map<string, JsonObject>();
  for (const raw of rawParams) {
    const param = resolveObject(doc, raw);
    if (param && typeof param.name === "string" && typeof param.in === "string") {
      params.set(`${param.in}:${param.name}`, param);
    }
  }

  for (const param of params.values()) {
    const location = String(param.in);
    const name = String(param.name);
    if (location === "path" || location === "query" || location === "formData") {
      let schema: JsonObject;
      if (isObject(param.schema)) {
        schema = expandSchema(doc, param.schema) as JsonObject;
      } else {
        schema = {};
        for (const key of ["type", "format", "enum", "items", "default", "minimum", "maximum"]) {
          if (param[key] !== undefined) {
            schema[key] = key === "items" ? expandSchema(doc, param[key]) : param[key];
          }
        }
        if (!schema.type) {
          schema.type = "string";
        }
      }
      if (typeof param.description === "string" && !schema.description) {
        schema = { ...schema, description: param.description };
      }
      addProp(name, schema, location === "path" || param.required === true);
    } else if (location === "body" && isObject(param.schema)) {
      mergeBody(expandSchema(doc, param.schema), param.required === true);
    }
  }

  function mergeBody(bodySchema: unknown, bodyRequired: boolean) {
    if (isObject(bodySchema) && isObject(bodySchema.properties)) {
      const bodyReq = Array.isArray(bodySchema.required) ? bodySchema.required.map(String) : [];
      for (const [name, schema] of Object.entries(bodySchema.properties)) {
        addProp(name, schema, bodyReq.includes(name));
      }
    } else if (bodySchema !== undefined) {
      addProp("body", bodySchema, bodyRequired);
    }
  }

  const requestBody = resolveObject(doc, operation.op.requestBody);
  if (requestBody && isObject(requestBody.content)) {
    const json = requestBody.content["application/json"];
    if (isObject(json) && json.schema !== undefined) {
      mergeBody(expandSchema(doc, json.schema), requestBody.required === true);
    }
  }

  const inputSchema: JsonObject = { type: "object", properties };
  if (required.length > 0) {
    inputSchema.required = required;
  }
  return {
    method: operation.method,
    url: `${spec.baseUrl}${operation.path}`,
    input_schema: inputSchema,
  };
}

/* ============================================================
   Componente
   ============================================================ */

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export function SkillCreateModal({ orgId, companyId, orgLabel, catalogTypes, onClose, onCreated }: SkillCreateModalProps) {
  const uid = useId();
  const ids = {
    title: `${uid}-title`,
    subtitle: `${uid}-subtitle`,
    name: `${uid}-name`,
    fn: `${uid}-fn`,
    fnHelp: `${uid}-fn-help`,
    desc: `${uid}-desc`,
    descCount: `${uid}-desc-count`,
    type: `${uid}-type`,
    editor: `${uid}-editor`,
    editorStatus: `${uid}-editor-status`,
    spec: `${uid}-spec`,
    specStatus: `${uid}-spec-status`,
    file: `${uid}-file`,
    panel: `${uid}-panel`,
  };

  const [mode, setMode] = useState<Mode>("manual");
  const [name, setName] = useState("");
  const [functionName, setFunctionName] = useState("");
  const [fnTouched, setFnTouched] = useState(false);
  const [description, setDescription] = useState("");
  const [skillType, setSkillType] = useState("http");
  const [editorText, setEditorText] = useState(() => templateFor("http"));
  const [specText, setSpecText] = useState("");
  const [specFileName, setSpecFileName] = useState("");
  const [fileError, setFileError] = useState("");
  const [dragOver, setDragOver] = useState(false);
  const [selectedOpKey, setSelectedOpKey] = useState("");
  const [submitting, setSubmitting] = useState<null | "draft" | "publish">(null);
  const [submitError, setSubmitError] = useState("");
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const [copied, setCopied] = useState<"idle" | "ok" | "error">("idle");
  const [showErrors, setShowErrors] = useState(false);

  const dialogRef = useRef<HTMLDivElement | null>(null);
  const nameInputRef = useRef<HTMLInputElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const keepEditingRef = useRef<HTMLButtonElement | null>(null);
  const openerRef = useRef<Element | null>(null);
  const tabRefs = useRef<Record<Mode, HTMLButtonElement | null>>({ openapi: null, manual: null, python: null });

  const typeChoices = useMemo(
    () => Array.from(new Set([...catalogTypes.filter((t) => t && t !== "sin_tipo"), ...BASE_TYPES])).sort(),
    [catalogTypes],
  );

  const dirty =
    name.trim() !== "" ||
    functionName.trim() !== "" ||
    description.trim() !== "" ||
    specText.trim() !== "" ||
    !TEMPLATE_TEXTS.has(editorText);

  /* ---------- Derivados: validacion y definicion final ---------- */

  const editorCheck = useMemo(() => checkJsonObject(editorText), [editorText]);
  const specResult = useMemo(() => parseOpenApi(specText), [specText]);
  const spec = specResult && specResult.ok ? specResult.spec : null;
  const selectedOp = spec?.operations.find((op) => op.key === selectedOpKey) ?? null;

  const nameError = !name.trim()
    ? "El nombre es obligatorio."
    : name.trim().length > NAME_MAX
      ? `Máximo ${NAME_MAX} caracteres.`
      : "";
  const fnError = !functionName
    ? "El function name es obligatorio."
    : !FUNCTION_NAME_RE.test(functionName)
      ? "Usa snake_case: empieza por letra minúscula, solo a-z, 0-9 y _, entre 3 y 64 caracteres."
      : "";
  const descError = description.length > DESCRIPTION_MAX ? `Máximo ${DESCRIPTION_MAX} caracteres.` : "";

  const definition: JsonObject | null = useMemo(() => {
    const head: JsonObject = { name: functionName, description: description.trim() };
    if (mode === "manual") {
      if (!editorCheck.ok) {
        return null;
      }
      const rest = { ...editorCheck.value };
      for (const key of RESERVED_KEYS) {
        delete rest[key];
      }
      return { type: skillType, ...head, ...rest };
    }
    if (mode === "openapi" && spec && selectedOp) {
      return { type: "http", ...head, ...buildHttpDefinition(spec, selectedOp) };
    }
    return null;
  }, [mode, editorCheck, skillType, functionName, description, spec, selectedOp]);

  const definitionText = definition ? JSON.stringify(definition, null, 2) : "";
  const stats = schemaStats(definition);
  const reservedInEditor =
    mode === "manual" && editorCheck.ok ? RESERVED_KEYS.filter((key) => key in editorCheck.value) : [];

  const modeError =
    mode === "manual"
      ? editorCheck.ok
        ? ""
        : "Corrige el JSON de la definición."
      : mode === "openapi"
        ? !spec
          ? "Carga una especificación OpenAPI válida."
          : !selectedOp
            ? "Selecciona una operación."
            : ""
        : "Este modo aún no está disponible.";
  const isValid = !nameError && !fnError && !descError && !modeError && definition !== null;

  /* ---------- Sugerencia automatica de function name ---------- */

  const handleNameChange = (value: string) => {
    setName(value);
    if (!fnTouched) {
      setFunctionName(toSnakeCase(value));
    }
  };

  /* ---------- Apertura, cierre, foco y scroll ---------- */

  useEffect(() => {
    openerRef.current = document.activeElement;
    const { overflow, paddingRight } = document.body.style;
    const scrollbar = window.innerWidth - document.documentElement.clientWidth;
    document.body.style.overflow = "hidden";
    if (scrollbar > 0) {
      document.body.style.paddingRight = `${scrollbar}px`;
    }
    window.requestAnimationFrame(() => nameInputRef.current?.focus());
    return () => {
      document.body.style.overflow = overflow;
      document.body.style.paddingRight = paddingRight;
      const opener = openerRef.current;
      if (opener instanceof HTMLElement && opener.isConnected) {
        window.requestAnimationFrame(() => opener.focus());
      }
    };
  }, []);

  const requestClose = useCallback(() => {
    if (submitting) {
      return;
    }
    if (dirty) {
      setConfirmDiscard(true);
      return;
    }
    onClose();
  }, [dirty, onClose, submitting]);

  useEffect(() => {
    if (confirmDiscard) {
      keepEditingRef.current?.focus();
    }
  }, [confirmDiscard]);

  const handleKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape") {
      event.stopPropagation();
      if (confirmDiscard) {
        setConfirmDiscard(false);
        return;
      }
      requestClose();
      return;
    }
    if (event.key !== "Tab" || !dialogRef.current) {
      return;
    }
    const nodes = Array.from(dialogRef.current.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
      (node) => node.offsetParent !== null || node === document.activeElement,
    );
    if (nodes.length === 0) {
      event.preventDefault();
      return;
    }
    const first = nodes[0];
    const last = nodes[nodes.length - 1];
    const active = document.activeElement;
    if (event.shiftKey && (active === first || !dialogRef.current.contains(active))) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && (active === last || !dialogRef.current.contains(active))) {
      event.preventDefault();
      first.focus();
    }
  };

  const handleBackdropMouseDown = (event: React.MouseEvent<HTMLDivElement>) => {
    if (event.target !== event.currentTarget || submitting) {
      return;
    }
    if (dirty) {
      setConfirmDiscard(true);
      return;
    }
    onClose();
  };

  /* ---------- Tabs ---------- */

  const TABS: Array<{ key: Mode; label: string; icon: string; disabled?: boolean; badge?: string }> = [
    { key: "openapi", label: "Importar OpenAPI", icon: "pi pi-file-import", badge: "JSON" },
    { key: "manual", label: "Definición manual (JSON)", icon: "pi pi-code" },
    { key: "python", label: "Script Python", icon: "pi pi-server", disabled: true, badge: "Próximamente" },
  ];
  const enabledTabs = TABS.filter((tab) => !tab.disabled).map((tab) => tab.key);

  const handleTabKeyDown = (event: ReactKeyboardEvent<HTMLButtonElement>) => {
    if (event.key !== "ArrowRight" && event.key !== "ArrowLeft" && event.key !== "Home" && event.key !== "End") {
      return;
    }
    event.preventDefault();
    const index = enabledTabs.indexOf(mode);
    let next = index;
    if (event.key === "ArrowRight") next = (index + 1) % enabledTabs.length;
    if (event.key === "ArrowLeft") next = (index - 1 + enabledTabs.length) % enabledTabs.length;
    if (event.key === "Home") next = 0;
    if (event.key === "End") next = enabledTabs.length - 1;
    const key = enabledTabs[next];
    setMode(key);
    tabRefs.current[key]?.focus();
  };

  /* ---------- Tipo y editor ---------- */

  const handleTypeChange = (value: string) => {
    setSkillType(value);
    if (TEMPLATE_TEXTS.has(editorText)) {
      setEditorText(templateFor(value));
    }
  };

  const formatEditor = () => {
    if (editorCheck.ok) {
      setEditorText(JSON.stringify(editorCheck.value, null, 2));
    }
  };

  /* ---------- OpenAPI: pegar / subir ---------- */

  const applyOperation = (op: OpenApiOperation) => {
    setSelectedOpKey(op.key);
    const suggestedName = op.summary || op.operationId || `${op.method} ${op.path}`;
    setName(suggestedName.slice(0, NAME_MAX));
    const fn = toSnakeCase(op.operationId || `${op.method}_${op.path.replace(/[{}]/g, "")}`);
    setFunctionName(fn);
    setFnTouched(true);
    setDescription((op.description || op.summary || "").trim().slice(0, DESCRIPTION_MAX));
  };

  const handleSpecTextChange = (value: string) => {
    setSpecText(value);
    setSpecFileName("");
    setFileError("");
    setSelectedOpKey("");
  };

  const loadFile = async (file: File | undefined | null) => {
    setFileError("");
    if (!file) {
      return;
    }
    if (/\.ya?ml$/i.test(file.name)) {
      setFileError("Los archivos YAML no se admiten: solo se puede importar JSON.");
      return;
    }
    if (file.size > FILE_MAX_BYTES) {
      setFileError("El archivo supera 2 MB.");
      return;
    }
    try {
      const text = await file.text();
      setSpecText(text);
      setSpecFileName(file.name);
      setSelectedOpKey("");
    } catch {
      setFileError("No se pudo leer el archivo.");
    }
  };

  const handleFileInput = (event: ChangeEvent<HTMLInputElement>) => {
    void loadFile(event.target.files?.[0]);
    event.target.value = "";
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragOver(false);
    void loadFile(event.dataTransfer.files?.[0]);
  };

  const sendToManual = () => {
    if (!definition) {
      return;
    }
    const rest = { ...definition };
    for (const key of RESERVED_KEYS) {
      delete rest[key];
    }
    setSkillType("http");
    setEditorText(JSON.stringify(rest, null, 2));
    setMode("manual");
  };

  /* ---------- Copiar ---------- */

  const handleCopy = async () => {
    if (!definitionText) {
      return;
    }
    try {
      await navigator.clipboard.writeText(definitionText);
      setCopied("ok");
    } catch {
      setCopied("error");
    }
    window.setTimeout(() => setCopied("idle"), 2000);
  };

  /* ---------- Envio ---------- */

  const submit = async (publish: boolean) => {
    setShowErrors(true);
    if (!isValid || !definition || submitting) {
      return;
    }
    const session = readSession();
    if (!session) {
      setSubmitError("La sesión ha caducado. Vuelve a iniciar sesión.");
      return;
    }
    setSubmitting(publish ? "publish" : "draft");
    setSubmitError("");
    let created: SkillPayload;
    try {
      created = await createSkill(session.accessToken, {
        org_id: orgId,
        company_id: companyId,
        name: name.trim(),
        description: description.trim(),
        definition_json: JSON.stringify(definition),
        status: "draft",
      });
    } catch (exc) {
      setSubmitError(exc instanceof Error ? exc.message : "No se pudo crear la skill");
      setSubmitting(null);
      return;
    }
    let publishedVersion: number | null = null;
    let publishError: string | null = null;
    if (publish) {
      try {
        const result = await publishSkill(session.accessToken, created.skill_id, { org_id: orgId, company_id: companyId });
        publishedVersion = result.published_version;
      } catch (exc) {
        publishError = exc instanceof Error ? exc.message : "No se pudo publicar la skill";
      }
    }
    setSubmitting(null);
    await onCreated({ skill: created, publishedVersion, publishError });
  };

  /* ---------- Render ---------- */

  const fieldErr = (msg: string) => (showErrors && msg ? msg : "");
  const nameMsg = fieldErr(nameError);
  const fnMsg = functionName ? fnError : fieldErr(fnError);

  const renderCommonFields = () => (
    <div className="scm-fields">
      <div className="scm-field">
        <label className="scm-label" htmlFor={ids.name}>
          Nombre de la skill <span className="scm-req" aria-hidden="true">*</span>
        </label>
        <input
          ref={nameInputRef}
          id={ids.name}
          className={`scm-input${nameMsg ? " is-invalid" : ""}`}
          value={name}
          maxLength={NAME_MAX + 20}
          required
          aria-required="true"
          aria-invalid={Boolean(nameMsg)}
          aria-describedby={nameMsg ? `${ids.name}-err` : undefined}
          placeholder="Ej. Alta de contacto en CRM"
          autoComplete="off"
          onChange={(event) => handleNameChange(event.target.value)}
          onBlur={() => setShowErrors(true)}
        />
        {nameMsg ? (
          <p id={`${ids.name}-err`} className="scm-error-text">
            {nameMsg}
          </p>
        ) : null}
      </div>

      <div className="scm-field">
        <label className="scm-label" htmlFor={ids.fn}>
          Function name (LLM call) <span className="scm-req" aria-hidden="true">*</span>
        </label>
        <input
          id={ids.fn}
          className={`scm-input scm-input--mono${fnMsg ? " is-invalid" : ""}`}
          value={functionName}
          spellCheck={false}
          autoComplete="off"
          required
          aria-required="true"
          aria-invalid={Boolean(fnMsg)}
          aria-describedby={ids.fnHelp}
          placeholder="crear_contacto_crm"
          onChange={(event) => {
            setFnTouched(true);
            setFunctionName(event.target.value);
          }}
        />
        <p id={ids.fnHelp} className={fnMsg ? "scm-error-text" : "scm-help"}>
          {fnMsg || (fnTouched ? "snake_case, 3-64 caracteres." : "Se sugiere a partir del nombre.")}
        </p>
      </div>

      <div className="scm-field scm-field--full">
        <div className="scm-label-row">
          <label className="scm-label" htmlFor={ids.desc}>
            Descripción para el modelo
          </label>
          <span id={ids.descCount} className={`scm-counter${descError ? " is-over" : ""}`} aria-live="polite">
            {description.length} / {DESCRIPTION_MAX} caracteres
          </span>
        </div>
        <textarea
          id={ids.desc}
          className={`scm-input scm-textarea${descError ? " is-invalid" : ""}`}
          value={description}
          rows={3}
          aria-invalid={Boolean(descError)}
          aria-describedby={ids.descCount}
          placeholder="Cuándo debe invocarla el agente y qué hace."
          onChange={(event) => setDescription(event.target.value)}
        />
        {descError ? <p className="scm-error-text">{descError}</p> : null}
      </div>
    </div>
  );

  const renderManual = () => (
    <>
      {renderCommonFields()}
      <div className="scm-field">
        <label className="scm-label" htmlFor={ids.type}>
          Tipo
        </label>
        <div className="scm-select-wrap">
          <select id={ids.type} className="scm-input scm-select" value={skillType} onChange={(event) => handleTypeChange(event.target.value)}>
            {typeChoices.map((type) => (
              <option key={type} value={type}>
                {type}
              </option>
            ))}
          </select>
          <i className="pi pi-chevron-down" aria-hidden="true" />
        </div>
      </div>

      <div className="scm-field scm-field--full">
        <div className="scm-label-row">
          <label className="scm-label" htmlFor={ids.editor}>
            Parámetros y configuración (JSON)
          </label>
          <div className="scm-label-actions">
            <button type="button" className="scm-link-btn" onClick={formatEditor} disabled={!editorCheck.ok}>
              <i className="pi pi-align-left" aria-hidden="true" />
              Formatear
            </button>
            <span className={`scm-badge ${editorCheck.ok ? "scm-badge--ok" : "scm-badge--bad"}`}>
              <i className={editorCheck.ok ? "pi pi-check-circle" : "pi pi-times-circle"} aria-hidden="true" />
              {editorCheck.ok ? "JSON válido" : "JSON no válido"}
            </span>
          </div>
        </div>
        <textarea
          id={ids.editor}
          className={`scm-input scm-code-input${editorCheck.ok ? "" : " is-invalid"}`}
          value={editorText}
          spellCheck={false}
          autoCapitalize="off"
          autoCorrect="off"
          rows={10}
          aria-invalid={!editorCheck.ok}
          aria-describedby={ids.editorStatus}
          onChange={(event) => setEditorText(event.target.value)}
        />
        <p id={ids.editorStatus} className={editorCheck.ok ? "scm-help" : "scm-error-text"} aria-live="polite">
          {editorCheck.ok
            ? reservedInEditor.length > 0
              ? `Las claves ${reservedInEditor.join(", ")} se sustituyen por los campos del formulario.`
              : "type, name y description se toman del formulario; el resto se envía tal cual."
            : editorCheck.message}
        </p>
      </div>
    </>
  );

  const renderOpenApi = () => (
    <>
      <section className="scm-source" aria-labelledby={`${ids.spec}-head`}>
        <div className="scm-source-head">
          <h3 id={`${ids.spec}-head`} className="scm-section-title">
            <i className="pi pi-download" aria-hidden="true" />
            Fuente OpenAPI
          </h3>
          <span className="scm-chip scm-chip--ok">OpenAPI 3.x · Swagger 2.0 · JSON</span>
        </div>

        <div
          className={`scm-drop${dragOver ? " is-over" : ""}`}
          onDragOver={(event) => {
            event.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={handleDrop}
        >
          <i className="pi pi-upload scm-drop-icon" aria-hidden="true" />
          <div>
            <p>
              Arrastra un archivo <code>.json</code> o{" "}
              <button type="button" className="scm-inline-btn" onClick={() => fileInputRef.current?.click()}>
                selecciónalo
              </button>
            </p>
            <small>Se procesa en el navegador; no se envía a ningún servidor. YAML no está soportado.</small>
          </div>
          <input
            ref={fileInputRef}
            id={ids.file}
            type="file"
            accept=".json,application/json"
            className="scm-sr"
            tabIndex={-1}
            aria-label="Seleccionar archivo JSON de especificación"
            onChange={handleFileInput}
          />
        </div>
        {fileError ? (
          <p className="scm-error-text" role="alert">
            {fileError}
          </p>
        ) : null}

        <div className="scm-field scm-field--full">
          <div className="scm-label-row">
            <label className="scm-label" htmlFor={ids.spec}>
              O pega la especificación (JSON)
            </label>
            {specFileName ? <span className="scm-counter">{specFileName}</span> : null}
          </div>
          <textarea
            id={ids.spec}
            className={`scm-input scm-code-input scm-code-input--spec${specResult && !specResult.ok ? " is-invalid" : ""}`}
            value={specText}
            spellCheck={false}
            rows={6}
            placeholder='{ "openapi": "3.0.3", "info": { ... }, "paths": { ... } }'
            aria-describedby={ids.specStatus}
            onChange={(event) => handleSpecTextChange(event.target.value)}
          />
          <p
            id={ids.specStatus}
            className={specResult && !specResult.ok ? "scm-error-text" : "scm-help"}
            aria-live="polite"
          >
            {specResult === null
              ? "Pega el JSON o sube un archivo para listar sus operaciones."
              : specResult.ok
                ? `${specResult.spec.version} · ${specResult.spec.title} · ${specResult.spec.operations.length} operaciones · base ${specResult.spec.baseUrl || "(sin servidor declarado)"}`
                : specResult.message}
          </p>
        </div>
      </section>

      {spec ? (
        <fieldset className="scm-ops">
          <legend className="scm-label">Operación a convertir en skill</legend>
          <div className="scm-ops-list">
            {spec.operations.map((op) => {
              const checked = op.key === selectedOpKey;
              return (
                <label key={op.key} className={`scm-op${checked ? " is-checked" : ""}`}>
                  <input
                    type="radio"
                    name={`${uid}-op`}
                    value={op.key}
                    checked={checked}
                    onChange={() => applyOperation(op)}
                  />
                  <span className={`scm-method scm-method--${op.method.toLowerCase()}`}>{op.method}</span>
                  <span className="scm-op-path">{op.path}</span>
                  <span className="scm-op-summary">{op.summary || op.operationId || "Sin resumen"}</span>
                </label>
              );
            })}
          </div>
        </fieldset>
      ) : null}

      {selectedOp ? (
        <>
          {renderCommonFields()}
          <button type="button" className="scm-link-btn scm-to-manual" onClick={sendToManual} disabled={!definition}>
            <i className="pi pi-pencil" aria-hidden="true" />
            Editar la definición generada en modo manual
          </button>
        </>
      ) : null}
    </>
  );

  const renderPreview = () => (
    <aside className="scm-preview" aria-label="Especificación function calling">
      <div className="scm-preview-head">
        <h3 className="scm-section-title">
          <i className="pi pi-code" aria-hidden="true" />
          Especificación function calling
        </h3>
        <button
          type="button"
          className="scm-icon-btn"
          onClick={() => void handleCopy()}
          disabled={!definitionText}
          aria-label="Copiar especificación"
          title={copied === "ok" ? "Copiado" : copied === "error" ? "No se pudo copiar" : "Copiar"}
        >
          <i className={copied === "ok" ? "pi pi-check" : copied === "error" ? "pi pi-times" : "pi pi-copy"} aria-hidden="true" />
        </button>
        <span className="scm-sr" aria-live="polite">
          {copied === "ok" ? "Especificación copiada" : copied === "error" ? "No se pudo copiar" : ""}
        </span>
      </div>
      {definitionText ? (
        <pre className="scm-code" tabIndex={0} aria-label="JSON que se enviará como definición">
          {highlightJson(definitionText)}
        </pre>
      ) : (
        <div className="scm-code scm-code--empty">
          <i className="pi pi-info-circle" aria-hidden="true" />
          <span>
            {mode === "openapi"
              ? spec
                ? "Selecciona una operación para generar la definición."
                : "Carga una especificación para generar la definición."
              : mode === "manual"
                ? "Corrige el JSON del editor para ver la definición."
                : "No disponible."}
          </span>
        </div>
      )}
      <dl className="scm-summary">
        <div>
          <dt>Tipo</dt>
          <dd>{definition ? String(definition.type) : "—"}</dd>
        </div>
        <div>
          <dt>Método</dt>
          <dd>{definition && typeof definition.method === "string" ? definition.method.toUpperCase() : "—"}</dd>
        </div>
        <div>
          <dt>Parámetros</dt>
          <dd>{definition ? stats.params : "—"}</dd>
        </div>
        <div>
          <dt>Requeridos</dt>
          <dd>{definition ? stats.required : "—"}</dd>
        </div>
      </dl>
      <p className="scm-preview-note">Es exactamente el JSON que se guarda como definición de la skill.</p>
    </aside>
  );

  const busy = submitting !== null;
  const blockers = [nameError, fnError, descError, modeError].filter(Boolean);

  const content = (
    <div className="scm-backdrop" onMouseDown={handleBackdropMouseDown}>
      <div
        ref={dialogRef}
        className="scm-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={ids.title}
        aria-describedby={ids.subtitle}
        aria-busy={busy}
        onKeyDown={handleKeyDown}
      >
        <header className="scm-header">
          <span className="scm-header-icon" aria-hidden="true">
            <i className="pi pi-bolt" />
          </span>
          <div className="scm-header-copy">
            <div className="scm-title-row">
              <h2 id={ids.title}>Crear nueva skill de IA</h2>
              <span className="scm-chip scm-chip--cyan">Function calling</span>
              {orgLabel ? <span className="scm-chip scm-chip--org">{orgLabel}</span> : null}
            </div>
            <p id={ids.subtitle}>
              Define una función ejecutable a mano o impórtala desde una especificación OpenAPI / Swagger en JSON.
            </p>
          </div>
          <button type="button" className="scm-close" aria-label="Cerrar" onClick={requestClose} disabled={busy}>
            <i className="pi pi-times" aria-hidden="true" />
          </button>
        </header>

        <div className="scm-tabs" role="tablist" aria-label="Modo de creación">
          {TABS.map((tab) => {
            const active = mode === tab.key;
            return (
              <button
                key={tab.key}
                ref={(node) => {
                  tabRefs.current[tab.key] = node;
                }}
                type="button"
                role="tab"
                id={`${uid}-tab-${tab.key}`}
                aria-selected={active}
                aria-controls={ids.panel}
                aria-disabled={tab.disabled || undefined}
                tabIndex={active ? 0 : -1}
                className={`scm-tab${active ? " is-active" : ""}${tab.disabled ? " is-disabled" : ""}`}
                onClick={() => {
                  if (!tab.disabled) {
                    setMode(tab.key);
                  }
                }}
                onKeyDown={handleTabKeyDown}
                title={tab.disabled ? "La plataforma todavía no admite skills con script Python" : undefined}
              >
                <i className={tab.icon} aria-hidden="true" />
                <span className="scm-tab-label">{tab.label}</span>
                {tab.badge ? <span className={`scm-tab-badge${tab.disabled ? " is-muted" : ""}`}>{tab.badge}</span> : null}
              </button>
            );
          })}
        </div>

        <div className="scm-body" id={ids.panel} role="tabpanel" aria-labelledby={`${uid}-tab-${mode}`}>
          <div className="scm-grid">
            <div className="scm-form-col">{mode === "manual" ? renderManual() : renderOpenApi()}</div>
            <div className="scm-preview-col">{renderPreview()}</div>
          </div>
        </div>

        <footer className="scm-footer">
          {submitError ? (
            <div className="ds-alert ds-alert--danger scm-alert" role="alert">
              <i className="pi pi-exclamation-triangle" aria-hidden="true" />
              <div>
                <strong>No se pudo crear la skill</strong>
                <span>{submitError}</span>
              </div>
            </div>
          ) : null}
          {confirmDiscard ? (
            <div className="scm-confirm" role="alertdialog" aria-labelledby={`${uid}-confirm`}>
              <p id={`${uid}-confirm`}>
                <i className="pi pi-exclamation-circle" aria-hidden="true" />
                Hay cambios sin guardar. ¿Descartarlos y cerrar?
              </p>
              <div className="scm-actions">
                <button
                  ref={keepEditingRef}
                  type="button"
                  className="ds-btn ds-btn--outline scm-btn"
                  onClick={() => setConfirmDiscard(false)}
                >
                  Seguir editando
                </button>
                <button type="button" className="ds-btn scm-btn scm-btn--danger" onClick={onClose}>
                  Descartar cambios
                </button>
              </div>
            </div>
          ) : (
            <div className="scm-footer-row">
              <p className="scm-footer-note">
                <i className="pi pi-info-circle" aria-hidden="true" />
                <span>
                  La skill se crea en borrador; publicarla la deja disponible para los agentes.
                  {dirty && blockers.length > 0 ? <strong className="scm-footer-block"> Pendiente: {blockers[0]}</strong> : null}
                </span>
              </p>
              <div className="scm-actions">
                <button type="button" className="ds-btn ds-btn--outline scm-btn" onClick={requestClose} disabled={busy}>
                  Cancelar
                </button>
                <button
                  type="button"
                  className="ds-btn ds-btn--secondary scm-btn"
                  disabled={busy || !isValid}
                  onClick={() => void submit(false)}
                >
                  <i className={submitting === "draft" ? "pi pi-spin pi-spinner" : "pi pi-save"} aria-hidden="true" />
                  Crear borrador
                </button>
                <button
                  type="button"
                  className="ds-btn ds-btn--primary scm-btn"
                  disabled={busy || !isValid}
                  onClick={() => void submit(true)}
                >
                  <i className={submitting === "publish" ? "pi pi-spin pi-spinner" : "pi pi-send"} aria-hidden="true" />
                  Crear y publicar
                </button>
              </div>
            </div>
          )}
        </footer>
      </div>
    </div>
  );

  return createPortal(content, document.body);
}
