/* Fase 18: nodos de Google Workspace (Calendar, Drive, Sheets). Los campos reflejan el
   registro del motor (flows/tool_registry.py), que es quien valida en cada ejecucion. */

export type WorkspaceField = {
  name: string;
  label: string;
  type?: "string" | "number" | "boolean" | "list";
  required?: boolean;
  multiline?: boolean;
  placeholder?: string;
};

export type WorkspaceNodeSpec = {
  type: string;
  family: "calendar" | "drive" | "sheets";
  label: string;
  icon: string;
  summary: string;
  sideEffect: "read" | "write";
  fields: WorkspaceField[];
  outputs: string[];
};

const TZ: WorkspaceField = { name: "timezone", label: "Zona horaria", placeholder: "America/Santiago" };
const CAL: WorkspaceField = { name: "calendar_id", label: "Calendario", placeholder: "primary" };

export const WORKSPACE_NODES: WorkspaceNodeSpec[] = [
  {
    type: "google.calendar.list_events", family: "calendar", label: "Listar eventos", icon: "pi-calendar", summary: "Eventos en un rango", sideEffect: "read",
    fields: [CAL, { name: "time_min", label: "Desde (ISO 8601)", placeholder: "2026-11-25T09:00" }, { name: "time_max", label: "Hasta (ISO 8601)" }, { name: "query", label: "Texto a buscar" }, TZ, { name: "max_results", label: "Máximo", type: "number" }],
    outputs: ["count", "events"],
  },
  {
    type: "google.calendar.create_event", family: "calendar", label: "Crear evento", icon: "pi-calendar-plus", summary: "Evento con invitados y Meet opcional", sideEffect: "write",
    fields: [{ name: "title", label: "Título", required: true }, { name: "start", label: "Inicio (ISO 8601)", required: true, placeholder: "2026-11-25T10:00" }, { name: "end", label: "Término (ISO 8601)", required: true }, TZ, { name: "attendees", label: "Asistentes (correos, coma)", type: "list" }, { name: "description", label: "Descripción", multiline: true }, { name: "location", label: "Lugar" }, { name: "conferencing", label: "Agregar Google Meet", type: "boolean" }, CAL],
    outputs: ["event_id", "title", "start", "end", "html_link", "meet_link"],
  },
  {
    type: "google.calendar.update_event", family: "calendar", label: "Actualizar evento", icon: "pi-pencil", summary: "Cambia horario, título o asistentes", sideEffect: "write",
    fields: [{ name: "event_id", label: "event_id", required: true }, { name: "title", label: "Nuevo título" }, { name: "start", label: "Nuevo inicio (ISO)" }, { name: "end", label: "Nuevo término (ISO)" }, { name: "attendees", label: "Asistentes", type: "list" }, { name: "description", label: "Descripción", multiline: true }, { name: "location", label: "Lugar" }, TZ, CAL],
    outputs: ["event_id", "title", "start", "end"],
  },
  {
    type: "google.calendar.cancel_event", family: "calendar", label: "Cancelar evento", icon: "pi-calendar-times", summary: "Elimina el evento y avisa", sideEffect: "write",
    fields: [{ name: "event_id", label: "event_id", required: true }, CAL],
    outputs: ["event_id", "cancelled"],
  },
  {
    type: "google.calendar.find_free_slots", family: "calendar", label: "Horarios libres", icon: "pi-clock", summary: "freeBusy en días hábiles", sideEffect: "read",
    fields: [{ name: "time_min", label: "Desde (ISO 8601)", required: true }, { name: "time_max", label: "Hasta (ISO 8601)", required: true }, { name: "duration_minutes", label: "Duración (min)", type: "number" }, TZ, { name: "work_start", label: "Inicio jornada", placeholder: "09:00" }, { name: "work_end", label: "Fin jornada", placeholder: "18:00" }, { name: "calendar_ids", label: "Calendarios (coma)", type: "list" }, { name: "max_slots", label: "Máximo de horarios", type: "number" }],
    outputs: ["count", "slots", "timezone"],
  },
  {
    type: "google.drive.search_files", family: "drive", label: "Buscar archivos", icon: "pi-search", summary: "Por nombre o contenido · hasta 25", sideEffect: "read",
    fields: [{ name: "query", label: "Texto a buscar" }, { name: "mime_type", label: "Tipo MIME (opcional)" }, { name: "max_results", label: "Máximo (1-25)", type: "number" }],
    outputs: ["count", "files"],
  },
  {
    type: "google.drive.get_file_text", family: "drive", label: "Leer texto de archivo", icon: "pi-file", summary: "Docs, Sheets (CSV), PDF, texto", sideEffect: "read",
    fields: [{ name: "file_id", label: "file_id", required: true }, { name: "max_chars", label: "Máximo de caracteres", type: "number" }],
    outputs: ["name", "text", "truncated", "web_link"],
  },
  {
    type: "google.drive.create_text_file", family: "drive", label: "Crear archivo", icon: "pi-file-plus", summary: "Texto o Google Doc", sideEffect: "write",
    fields: [{ name: "name", label: "Nombre", required: true }, { name: "content", label: "Contenido", required: true, multiline: true }, { name: "folder_id", label: "Carpeta (opcional)" }, { name: "as_google_doc", label: "Crear como Google Doc", type: "boolean" }],
    outputs: ["file_id", "name", "web_link"],
  },
  {
    type: "google.sheets.read_range", family: "sheets", label: "Leer rango", icon: "pi-table", summary: "Rango A1", sideEffect: "read",
    fields: [{ name: "spreadsheet_id", label: "spreadsheet_id", required: true }, { name: "range", label: "Rango A1", required: true, placeholder: "Hoja1!A1:D50" }],
    outputs: ["rows", "row_count", "range"],
  },
  {
    type: "google.sheets.append_rows", family: "sheets", label: "Agregar filas", icon: "pi-plus", summary: "Al final de la tabla", sideEffect: "write",
    fields: [{ name: "spreadsheet_id", label: "spreadsheet_id", required: true }, { name: "range", label: "Rango A1 de la tabla", required: true }, { name: "rows", label: "Filas (JSON [[...]] o CSV)", required: true, multiline: true }],
    outputs: ["updated_range", "updated_rows"],
  },
  {
    type: "google.sheets.update_range", family: "sheets", label: "Actualizar rango", icon: "pi-pencil", summary: "Reemplaza valores", sideEffect: "write",
    fields: [{ name: "spreadsheet_id", label: "spreadsheet_id", required: true }, { name: "range", label: "Rango A1", required: true }, { name: "rows", label: "Valores (JSON o CSV)", required: true, multiline: true }],
    outputs: ["updated_range", "updated_cells"],
  },
  {
    type: "google.sheets.find_rows", family: "sheets", label: "Buscar filas", icon: "pi-filter", summary: "columna = valor", sideEffect: "read",
    fields: [{ name: "spreadsheet_id", label: "spreadsheet_id", required: true }, { name: "range", label: "Rango con encabezado", required: true }, { name: "column", label: "Columna", required: true }, { name: "value", label: "Valor", required: true }, { name: "max_results", label: "Máximo", type: "number" }],
    outputs: ["count", "rows", "header"],
  },
];

export const WORKSPACE_BY_TYPE: Record<string, WorkspaceNodeSpec> = Object.fromEntries(WORKSPACE_NODES.map((spec) => [spec.type, spec]));
