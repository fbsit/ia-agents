/* Plantillas de flujos con Gmail y Slack (fase 16). Solo estructura del grafo:
   las conexiones, el agente y el canal se eligen después en el inspector. */

import { type FlowGraph, type FlowNodeType, serializeGraph } from "./flow-model";

export type FlowTemplate = {
  id: string;
  name: string;
  description: string;
  requirements: string[];
  graph: FlowGraph;
};

type NodeSpec = [id: string, type: FlowNodeType, name: string, x: number, y: number, config: Record<string, unknown>];

function build(nodes: NodeSpec[], edges: Array<[string, string, ("true" | "false")?]>): FlowGraph {
  return {
    nodes: nodes.map(([id, type, name, x, y, config]) => ({ id, type, name, position: { x, y }, config })),
    edges: edges.map(([source, target, handle]) => ({ id: `e_${source}_${target}`, source, target, ...(handle ? { sourceHandle: handle } : {}) })),
  };
}

const RESILIENT = { timeout_ms: 20000, retries: 1 };
const AGENT = { agent_id: "", timeout_ms: 45000, retries: 0 };

export const FLOW_TEMPLATES: FlowTemplate[] = [
  {
    id: "gmail-urgente-slack",
    name: "Correo urgente: resumen y aviso en Slack",
    description: "Cada correo no leído que coincida con el filtro de urgencia se resume con un agente y se avisa en un canal de Slack.",
    requirements: ["Conexión Gmail", "Agente", "Conexión Slack y canal"],
    graph: build(
      [
        ["n_mail", "trigger.gmail", "Correo urgente", 280, 40, { connection_id: "", query: 'is:unread (urgente OR urgent OR "lo antes posible")', labels: ["INBOX"] }],
        [
          "n_agent",
          "agent.rag",
          "Agente resume",
          280,
          180,
          {
            ...AGENT,
            message:
              "Resume en máximo 3 líneas el siguiente correo y señala la acción que pide.\nDe: {{ $input.from }}\nAsunto: {{ $input.subject }}\n\n{{ $input.body_text }}",
          },
        ],
        [
          "n_slack",
          "slack.post_message",
          "Aviso en Slack",
          280,
          320,
          {
            ...RESILIENT,
            connection_id: "",
            channel: "",
            text: "*Correo urgente* de {{ $node['Correo urgente'].output.from }}\n*Asunto:* {{ $node['Correo urgente'].output.subject }}\n\n{{ $input.answer }}",
            thread_ts: "",
            blocks: "",
          },
        ],
        ["n_end", "logic.end", "Fin", 280, 460, { response: { slack_ts: "{{ $input.ts }}", asunto: "{{ $node['Correo urgente'].output.subject }}" } }],
      ],
      [
        ["n_mail", "n_agent"],
        ["n_agent", "n_slack"],
        ["n_slack", "n_end"],
      ],
    ),
  },
  {
    id: "slack-mencion-rag",
    name: "Mención en Slack: agente RAG responde en el hilo",
    description: "Cuando mencionan al bot, el agente responde con su base de conocimiento en el mismo hilo. Sin fuentes, avisa y deriva a una persona.",
    requirements: ["Conexión Slack", "Agente con documentos indexados"],
    graph: build(
      [
        ["n_slack", "trigger.slack", "Mención en Slack", 280, 40, { connection_id: "", events: ["app_mention"], channels: [], text_contains: "" }],
        [
          "n_agent",
          "agent.rag",
          "Agente RAG",
          280,
          180,
          { ...AGENT, message: "{{ $input.text_clean }}", channel: "slack", session_id: "slack-{{ $input.channel }}-{{ $input.reply_thread_ts }}" },
        ],
        ["n_if", "logic.if", "Tiene fuentes", 280, 320, { left: "{{ $input.sources }}", op: "exists", right: "" }],
        [
          "n_guard",
          "logic.guardrail",
          "Guardrail",
          40,
          460,
          {
            text: "{{ $node['Agente RAG'].output.answer }}",
            max_length: 2500,
            forbidden_terms: [],
            require_non_empty: true,
            require_sources: true,
            sources: "{{ $node['Agente RAG'].output.sources }}",
          },
        ],
        [
          "n_reply",
          "slack.reply_thread",
          "Responder en hilo",
          40,
          600,
          {
            ...RESILIENT,
            connection_id: "",
            channel: "{{ $node['Mención en Slack'].output.channel }}",
            thread_ts: "{{ $node['Mención en Slack'].output.reply_thread_ts }}",
            text: "{{ $node['Agente RAG'].output.answer }}",
          },
        ],
        ["n_end", "logic.end", "Fin", 40, 740, { response: "" }],
        [
          "n_notice",
          "slack.reply_thread",
          "Aviso de derivación",
          520,
          460,
          {
            ...RESILIENT,
            connection_id: "",
            channel: "{{ $node['Mención en Slack'].output.channel }}",
            thread_ts: "{{ $node['Mención en Slack'].output.reply_thread_ts }}",
            text: "No encontré información en la base de conocimiento para responder esto. Una persona del equipo revisará tu consulta.",
          },
        ],
        ["n_handoff", "logic.handoff", "Derivar a humano", 520, 600, { reason: "Mención sin fuentes: {{ $node['Mención en Slack'].output.text_clean }}" }],
      ],
      [
        ["n_slack", "n_agent"],
        ["n_agent", "n_if"],
        ["n_if", "n_guard", "true"],
        ["n_guard", "n_reply"],
        ["n_reply", "n_end"],
        ["n_if", "n_notice", "false"],
        ["n_notice", "n_handoff"],
      ],
    ),
  },
  {
    id: "gmail-soporte-respuesta",
    name: "Soporte por correo: respuesta redactada por el agente",
    description: "El agente redacta la respuesta; si está respaldada por fuentes se envía, si no queda como borrador para revisión humana. Luego se marca como leído.",
    requirements: ["Conexión Gmail", "Agente con documentos indexados"],
    graph: build(
      [
        ["n_mail", "trigger.gmail", "Correo de soporte", 280, 40, { connection_id: "", query: "is:unread subject:(soporte OR ayuda OR problema)", labels: ["INBOX"] }],
        [
          "n_agent",
          "agent.rag",
          "Agente redacta",
          280,
          180,
          {
            ...AGENT,
            message:
              "Redacta una respuesta cordial, breve y precisa para este correo de soporte usando solo la base de conocimiento. Firma como Equipo de soporte.\n\nDe: {{ $input.from }}\nAsunto: {{ $input.subject }}\n\n{{ $input.body_text }}",
          },
        ],
        ["n_guard", "logic.guardrail", "Revisión automática", 280, 320, { text: "{{ $input.answer }}", max_length: 4000, forbidden_terms: [], require_non_empty: true, require_sources: false, sources: "" }],
        ["n_if", "logic.if", "Respaldada por fuentes", 280, 460, { left: "{{ $node['Agente redacta'].output.sources }}", op: "exists", right: "" }],
        [
          "n_send",
          "gmail.reply",
          "Enviar respuesta",
          40,
          600,
          { ...RESILIENT, connection_id: "", message_id: "{{ $node['Correo de soporte'].output.message_id }}", body: "{{ $node['Agente redacta'].output.answer }}", body_format: "text", reply_all: false, mode: "send" },
        ],
        [
          "n_draft",
          "gmail.reply",
          "Borrador para revisión",
          520,
          600,
          { ...RESILIENT, connection_id: "", message_id: "{{ $node['Correo de soporte'].output.message_id }}", body: "{{ $node['Agente redacta'].output.answer }}", body_format: "text", reply_all: false, mode: "draft" },
        ],
        [
          "n_label",
          "gmail.label",
          "Marcar leído",
          280,
          740,
          { ...RESILIENT, connection_id: "", message_id: "{{ $node['Correo de soporte'].output.message_id }}", add_labels: [], remove_labels: [], mark_as: "read" },
        ],
        ["n_end", "logic.end", "Fin", 280, 880, { response: { modo: "{{ $input.removed }}", hilo: "{{ $node['Correo de soporte'].output.thread_id }}" } }],
      ],
      [
        ["n_mail", "n_agent"],
        ["n_agent", "n_guard"],
        ["n_guard", "n_if"],
        ["n_if", "n_send", "true"],
        ["n_if", "n_draft", "false"],
        ["n_send", "n_label"],
        ["n_draft", "n_label"],
        ["n_label", "n_end"],
      ],
    ),
  },
  {
    id: "gmail-resumen-slack",
    name: "Resumen de correos no leídos en Slack",
    description: "Busca los no leídos de las últimas 24 h, el agente los resume por prioridad y publica el resumen en Slack. Ejecútalo con POST /flows/{id}/execute desde un cron.",
    requirements: ["Conexión Gmail", "Agente", "Conexión Slack y canal"],
    graph: build(
      [
        ["n_start", "trigger.webhook", "Ejecución programada", 280, 40, {}],
        ["n_search", "gmail.search", "Buscar no leídos", 280, 180, { ...RESILIENT, connection_id: "", query: "is:unread newer_than:1d", max_results: 20, include_body: false, body_max_chars: 1500 }],
        ["n_if", "logic.if", "Hay correos", 280, 320, { left: "{{ $input.count }}", op: ">", right: "0" }],
        [
          "n_agent",
          "agent.rag",
          "Agente resume",
          40,
          460,
          {
            ...AGENT,
            message:
              "Resume estos {{ $node['Buscar no leídos'].output.count }} correos no leídos agrupados por prioridad (remitente, asunto y acción sugerida):\n{{ $node['Buscar no leídos'].output.messages }}",
          },
        ],
        [
          "n_post",
          "slack.post_message",
          "Publicar resumen",
          40,
          600,
          { ...RESILIENT, connection_id: "", channel: "", text: "*Resumen de correos no leídos* ({{ $node['Buscar no leídos'].output.count }})\n\n{{ $input.answer }}", thread_ts: "", blocks: "" },
        ],
        ["n_end", "logic.end", "Fin", 40, 740, { response: "" }],
        ["n_none", "logic.end", "Sin correos", 520, 460, { response: { mensaje: "No hay correos no leídos en las últimas 24 h" } }],
      ],
      [
        ["n_start", "n_search"],
        ["n_search", "n_if"],
        ["n_if", "n_agent", "true"],
        ["n_agent", "n_post"],
        ["n_post", "n_end"],
        ["n_if", "n_none", "false"],
      ],
    ),
  },
];

/* ---------- Fase 18: flujos como herramienta del agente ---------- */

const TOOL = (tool_name: string, description: string, side_effect: "read" | "write", fields: Array<Record<string, unknown>>) => ({
  tool_name,
  description,
  side_effect,
  fields,
});

export const TOOL_TEMPLATES: FlowTemplate[] = [
  {
    id: "tool-responder-correo",
    name: "Herramienta: responder correo",
    description: "El agente busca el correo indicado, redacta la respuesta con su conocimiento y la envía en el mismo hilo (el usuario confirma antes del envío).",
    requirements: ["Cuenta Google del tenant", "Agente", "Publicar y habilitar en Agentes > Herramientas"],
    graph: build(
      [
        ["n_tool", "trigger.agent_tool", "Herramienta", 280, 40, TOOL("responder_correo", "Responde por correo a un mensaje recibido. Usala cuando el usuario pida contestar un correo concreto.", "write", [
          { name: "busqueda", type: "string", required: true, description: "Consulta de Gmail para ubicar el correo, ej. from:cliente@x.cl is:unread" },
          { name: "instrucciones", type: "string", required: true, description: "Qué debe decir la respuesta" },
        ])],
        ["n_search", "gmail.search", "Buscar correo", 280, 180, { ...RESILIENT, connection_id: "", query: "{{ $input.busqueda }}", max_results: 1, include_body: true, body_max_chars: 1500 }],
        ["n_if", "logic.if", "Encontrado", 280, 320, { left: "{{ $input.count }}", op: ">", right: "0" }],
        [
          "n_agent",
          "agent.rag",
          "Agente redacta",
          40,
          460,
          {
            ...AGENT,
            message:
              "Redacta una respuesta breve y cordial a este correo siguiendo estas instrucciones: {{ $node['Herramienta'].output.instrucciones }}\nAsunto: {{ $node['Buscar correo'].output.messages[0].subject }}\n\n{{ $node['Buscar correo'].output.messages[0].body_text }}",
          },
        ],
        [
          "n_reply",
          "gmail.reply",
          "Responder",
          40,
          600,
          { ...RESILIENT, connection_id: "", message_id: "{{ $node['Buscar correo'].output.messages[0].id }}", body: "{{ $input.answer }}", body_format: "text", reply_all: false, mode: "send" },
        ],
        ["n_end", "logic.end", "Fin", 40, 740, { response: { enviado: "{{ $input.message_id }}", hilo: "{{ $input.thread_id }}" } }],
        ["n_none", "logic.end", "Sin correo", 520, 460, { response: { error: "No encontré un correo con esa búsqueda" } }],
      ],
      [
        ["n_tool", "n_search"],
        ["n_search", "n_if"],
        ["n_if", "n_agent", "true"],
        ["n_agent", "n_reply"],
        ["n_reply", "n_end"],
        ["n_if", "n_none", "false"],
      ],
    ),
  },
  {
    id: "tool-agendar-reunion",
    name: "Herramienta: agendar reunión",
    description: "Busca el primer horario libre en el rango pedido y crea el evento con invitados (el usuario confirma antes de agendar).",
    requirements: ["Cuenta Google con permiso de Calendar", "Publicar y habilitar en Agentes > Herramientas"],
    graph: build(
      [
        ["n_tool", "trigger.agent_tool", "Herramienta", 280, 40, TOOL("agendar_reunion", "Agenda una reunión en el primer horario libre dentro de un rango. Usala cuando pidan coordinar o agendar una reunión.", "write", [
          { name: "titulo", type: "string", required: true, description: "Título de la reunión" },
          { name: "asistentes", type: "string", required: false, description: "Correos separados por coma" },
          { name: "desde", type: "string", required: true, description: "Inicio del rango ISO 8601" },
          { name: "hasta", type: "string", required: true, description: "Fin del rango ISO 8601" },
          { name: "duracion", type: "number", required: false, description: "Minutos (30 por defecto)" },
        ])],
        [
          "n_free",
          "google.calendar.find_free_slots",
          "Horarios libres",
          280,
          180,
          { ...RESILIENT, connection_id: "", time_min: "{{ $input.desde }}", time_max: "{{ $input.hasta }}", duration_minutes: "{{ $input.duracion }}", timezone: "", work_start: "09:00", work_end: "18:00", calendar_ids: [], max_slots: 3 },
        ],
        ["n_if", "logic.if", "Hay horario", 280, 320, { left: "{{ $input.count }}", op: ">", right: "0" }],
        [
          "n_create",
          "google.calendar.create_event",
          "Crear evento",
          40,
          460,
          {
            timeout_ms: 30000,
            retries: 0,
            connection_id: "",
            title: "{{ $node['Herramienta'].output.titulo }}",
            start: "{{ $input.slots[0].start }}",
            end: "{{ $input.slots[0].end }}",
            timezone: "",
            attendees: "{{ $node['Herramienta'].output.asistentes }}",
            description: "",
            location: "",
            conferencing: true,
            calendar_id: "",
          },
        ],
        ["n_end", "logic.end", "Fin", 40, 600, { response: { evento: "{{ $input.event_id }}", inicio: "{{ $input.start }}", enlace: "{{ $input.html_link }}" } }],
        ["n_none", "logic.end", "Sin horario", 520, 460, { response: { error: "No hay horarios libres en ese rango" } }],
      ],
      [
        ["n_tool", "n_free"],
        ["n_free", "n_if"],
        ["n_if", "n_create", "true"],
        ["n_create", "n_end"],
        ["n_if", "n_none", "false"],
      ],
    ),
  },
  {
    id: "tool-buscar-archivo",
    name: "Herramienta: buscar archivo en Drive",
    description: "Busca un archivo en Google Drive y devuelve su texto (Docs, Sheets como CSV, PDF o texto; sin OCR) al agente.",
    requirements: ["Cuenta Google con permiso de Drive", "Publicar y habilitar en Agentes > Herramientas"],
    graph: build(
      [
        ["n_tool", "trigger.agent_tool", "Herramienta", 280, 40, TOOL("buscar_archivo", "Busca un documento en Google Drive y devuelve su contenido en texto.", "read", [
          { name: "consulta", type: "string", required: true, description: "Nombre o contenido a buscar" },
        ])],
        ["n_search", "google.drive.search_files", "Buscar en Drive", 280, 180, { ...RESILIENT, connection_id: "", query: "{{ $input.consulta }}", mime_type: "", max_results: 5 }],
        ["n_if", "logic.if", "Encontrado", 280, 320, { left: "{{ $input.count }}", op: ">", right: "0" }],
        ["n_text", "google.drive.get_file_text", "Leer texto", 40, 460, { ...RESILIENT, connection_id: "", file_id: "{{ $input.files[0].file_id }}", max_chars: 8000 }],
        ["n_end", "logic.end", "Fin", 40, 600, { response: { nombre: "{{ $input.name }}", enlace: "{{ $input.web_link }}", texto: "{{ $input.text }}" } }],
        ["n_none", "logic.end", "Sin resultados", 520, 460, { response: { error: "No encontré archivos con esa búsqueda" } }],
      ],
      [
        ["n_tool", "n_search"],
        ["n_search", "n_if"],
        ["n_if", "n_text", "true"],
        ["n_text", "n_end"],
        ["n_if", "n_none", "false"],
      ],
    ),
  },
  {
    id: "tool-registrar-planilla",
    name: "Herramienta: registrar en planilla",
    description: "Agrega una fila (nombre, correo, detalle) a una planilla de Google Sheets del tenant (el usuario confirma antes de escribir).",
    requirements: ["Cuenta Google con permiso de Sheets", "spreadsheet_id y rango en el nodo", "Publicar y habilitar en Agentes > Herramientas"],
    graph: build(
      [
        ["n_tool", "trigger.agent_tool", "Herramienta", 280, 40, TOOL("registrar_en_planilla", "Registra un contacto o solicitud como nueva fila en la planilla del equipo.", "write", [
          { name: "nombre", type: "string", required: true, description: "Nombre de la persona" },
          { name: "correo", type: "string", required: false, description: "Correo de contacto" },
          { name: "detalle", type: "string", required: true, description: "Detalle de la solicitud" },
        ])],
        [
          "n_append",
          "google.sheets.append_rows",
          "Agregar fila",
          280,
          180,
          { timeout_ms: 30000, retries: 0, connection_id: "", spreadsheet_id: "", range: "Hoja1!A1:D1", rows: '[["{{ $input.nombre }}", "{{ $input.correo }}", "{{ $input.detalle }}"]]' },
        ],
        ["n_end", "logic.end", "Fin", 280, 320, { response: { registrado: "{{ $input.updated_range }}" } }],
      ],
      [
        ["n_tool", "n_append"],
        ["n_append", "n_end"],
      ],
    ),
  },
];

FLOW_TEMPLATES.push(...TOOL_TEMPLATES);

/* ---------- Fase 21: recordatorios desde la memoria de cada persona ---------- */

FLOW_TEMPLATES.push({
  id: "memoria-recordatorio-correo",
  name: "Recordatorio de evento por correo",
  description:
    "Cuando un evento que una persona le contó al agente (ej. una entrevista) está a un día de su fecha, le envía un recordatorio por correo. Solo personas con correo conocido (identidad verificada en el widget o usuario de consola).",
  requirements: ["Memoria del agente activa", "Cuenta Google del tenant (Gmail)"],
  graph: build(
    [
      ["n_due", "trigger.memory_due", "Evento por vencer", 280, 40, { agent_id: "", lead_minutes: 1440, types: ["evento"] }],
      ["n_if", "logic.if", "Tiene correo", 280, 180, { left: "{{ $input.subject.email }}", op: "exists", right: "" }],
      [
        "n_send",
        "gmail.send",
        "Enviar recordatorio",
        40,
        320,
        {
          ...RESILIENT,
          connection_id: "",
          to: "{{ $node['Evento por vencer'].output.subject.email }}",
          cc: "",
          subject: "Recordatorio: {{ $node['Evento por vencer'].output.memory.content }}",
          body: "Hola {{ $node['Evento por vencer'].output.subject.display_name }},\n\nTe recordamos: {{ $node['Evento por vencer'].output.memory.content }}\nFecha: {{ $node['Evento por vencer'].output.due_label }}\n\nSaludos.",
          body_format: "text",
          reply_to_message_id: "",
          mode: "send",
        },
      ],
      ["n_end", "logic.end", "Fin", 40, 460, { response: { recordatorio: "enviado" } }],
      ["n_skip", "logic.end", "Sin correo", 520, 320, { response: { recordatorio: "omitido: la persona no tiene correo conocido" } }],
    ],
    [
      ["n_due", "n_if"],
      ["n_if", "n_send", "true"],
      ["n_send", "n_end"],
      ["n_if", "n_skip", "false"],
    ],
  ),
});

export function templateGraphJson(template: FlowTemplate): string {
  return serializeGraph(template.graph);
}
