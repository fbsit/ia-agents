"""Fase 20: totales reales y paginacion en consultas, triage de Gmail por etiquetas y tarjetas agrupadas."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
import pytest

from test_fase16_connectors import _gmail_message  # noqa: E402
from test_fase18_agent_tools import GoogleApis, _bind_standard, _chat, _connect_google, _enable, _llm  # noqa: E402

from clasificacion_langchain.agents.tool_policies import (  # noqa: E402
    _relative, email_category, group_emails, normalize_display, page_label, summary_for_llm,
)
from clasificacion_langchain.connectors import google_api  # noqa: E402
from clasificacion_langchain.flows.tool_registry import TOOL_SPECS, json_schema  # noqa: E402
from test_fase18_agent_tools import _load_app15, _setup_agent, _tmp_db  # noqa: E402

CATEGORY_LABELS = [
    ["UNREAD", "INBOX", "CATEGORY_UPDATES", "IMPORTANT"],   # importante (alerta de empleo)
    ["UNREAD", "INBOX", "CATEGORY_PERSONAL"],               # personal
    ["UNREAD", "INBOX", "CATEGORY_PROMOTIONS", "IMPORTANT"],  # promociones (importante no gana a promociones)
    ["UNREAD", "INBOX", "CATEGORY_PROMOTIONS"],
    ["UNREAD", "INBOX", "CATEGORY_PROMOTIONS"],
    ["UNREAD", "INBOX", "CATEGORY_PROMOTIONS"],
    ["UNREAD", "INBOX", "CATEGORY_SOCIAL"],
    ["UNREAD", "INBOX", "CATEGORY_UPDATES"],
    ["UNREAD", "INBOX", "CATEGORY_FORUMS"],
    ["UNREAD", "INBOX", "STARRED", "CATEGORY_PROMOTIONS"],  # destacado -> importante
]


class TriageApis(GoogleApis):
    """messages.list con paginacion real (maxResults / pageToken / resultSizeEstimate) y users.labels.get."""

    def __init__(self) -> None:
        super().__init__()
        self.ordered: list[str] = []
        self.estimate: int | None = None
        self.label_counts = {"INBOX": {"messagesUnread": 23}, "UNREAD": {"messagesTotal": 30},
                             "SPAM": {"messagesUnread": 4}, "TRASH": {"messagesUnread": 3}}
        self.list_params: list[dict] = []
        self.calendar_pages = {None: (["e1", "e2"], "cal-p2"), "cal-p2": (["e3"], None)}

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        base = "/gmail/v1/users/me"
        if url.host == "gmail.googleapis.com" and url.path == f"{base}/messages" and request.method == "GET":
            params = dict(url.params)
            self.list_params.append(params)
            size = int(params.get("maxResults", "100"))
            start = int(params.get("pageToken") or 0)
            ids = self.ordered[start:start + size]
            body = {"messages": [{"id": item, "threadId": f"th-{item}"} for item in ids],
                    "resultSizeEstimate": self.estimate if self.estimate is not None else len(self.ordered)}
            if start + size < len(self.ordered):
                body["nextPageToken"] = str(start + size)
            return httpx.Response(200, json=body)
        if url.host == "gmail.googleapis.com" and url.path.startswith(f"{base}/labels/"):
            self.calls.append(request)
            label = url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"id": label, **self.label_counts.get(label, {})})
        if url.host == "www.googleapis.com" and url.path.endswith("/events") and request.method == "GET":
            ids, next_token = self.calendar_pages[url.params.get("pageToken")]
            body = {"items": [{"id": item, "summary": f"Evento {item}", "start": {"dateTime": "2026-11-25T10:00:00-03:00"},
                               "end": {"dateTime": "2026-11-25T11:00:00-03:00"}} for item in ids]}
            if next_token:
                body["nextPageToken"] = next_token
            return httpx.Response(200, json=body)
        return super().handle(request)


def _mailbox(apis: TriageApis, count: int) -> None:
    apis.ordered = [f"m{i:02d}" for i in range(count)]
    for index, message_id in enumerate(apis.ordered):
        message = _gmail_message(message_id, subject=f"Asunto {index}", labels=CATEGORY_LABELS[index % len(CATEGORY_LABELS)])
        message["internalDate"] = str(int(datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc).timestamp() * 1000) - index * 60000)
        apis.messages[message_id] = message


@pytest.fixture()
def env(monkeypatch: pytest.MonkeyPatch):
    client = _load_app15(monkeypatch, _tmp_db())
    headers, internal, agent_id, org_id = _setup_agent(client)
    runtime = client.app.state.runtime
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "gid")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "gsecret")
    monkeypatch.delenv("REDIS_URL", raising=False)
    apis = TriageApis()
    runtime.connection_service.transport = apis.transport()
    return {"client": client, "headers": headers, "internal": internal, "agent_id": agent_id, "org_id": org_id, "runtime": runtime, "apis": apis}


def _tool_msgs(llm, request_index: int) -> list[dict]:
    return [json.loads(m["content"]) if m["content"].startswith("{") else m["content"]
            for m in llm.requests[request_index]["messages"] if m["role"] == "tool"]


def _gmail_agent(env, **extra) -> str:
    conn = _connect_google(env)
    _enable(env, connector_tools=["gmail.search", "gmail.get"], connections={"gmail": conn},
            limits={"gmail.search": {"max_results": 10}}, output={"gmail.search": {"mode": "cards", "max_items": 10}}, **extra)
    return conn


# ------------------------------------------------------------------ totales


def test_inbox_unread_total_is_exact_from_labels_get(env, monkeypatch) -> None:
    _mailbox(env["apis"], 23)
    _gmail_agent(env)
    llm = _llm(env, monkeypatch, [{"calls": [("gmail_search", {"query": "in:inbox is:unread", "max_results": 5})]}, {"text": "ok"}])
    block = _chat(env, "que correos sin leer tengo")["display_blocks"][0]
    assert block["total"] == 23 and block["total_exact"] is True and block["has_more"] is True
    assert block["summary_label"] == "Mostrando 5 de 23 no leídos" and block["count"] == 5
    view = _tool_msgs(llm, 1)[0]
    assert view["resumen"]["total_texto"] == "23" and view["resumen"]["total_exacto"] is True and view["resumen"]["hay_mas"] is True
    assert any(call.url.path.endswith("/labels/INBOX") for call in env["apis"].calls)


def test_plain_unread_discounts_spam_and_trash(env, monkeypatch) -> None:
    _mailbox(env["apis"], 23)
    _gmail_agent(env)
    _llm(env, monkeypatch, [{"calls": [("gmail_search", {"query": "is:unread"})]}, {"text": "ok"}])
    block = _chat(env, "no leidos")["display_blocks"][0]
    assert block["total"] == 30 - 4 - 3 and block["total_exact"] is True


def test_filtered_query_counts_ids_and_falls_back_to_estimate(env, monkeypatch) -> None:
    _mailbox(env["apis"], 23)
    _gmail_agent(env)
    _llm(env, monkeypatch, [{"calls": [("gmail_search", {"query": "is:unread newer_than:1d"})]}, {"text": "ok"}])
    block = _chat(env, "no leidos de hoy")["display_blocks"][0]
    assert block["total"] == 23 and block["total_exact"] is True
    counted = [p for p in env["apis"].list_params if p.get("maxResults") == "500"]
    assert counted and "fields" in counted[0]
    # Mas de 500: no se cuenta todo, se informa el estimado de Gmail como aproximado.
    _mailbox(env["apis"], 620)
    env["apis"].estimate = 640
    llm = _llm(env, monkeypatch, [{"calls": [("gmail_search", {"query": "is:unread newer_than:7d"})]}, {"text": "ok"}])
    block = _chat(env, "no leidos de la semana", session="s2")["display_blocks"][0]
    assert block["total"] == 640 and block["total_exact"] is False and block["summary_label"] == "Mostrando 10 de ~640 no leídos"
    assert _tool_msgs(llm, 1)[0]["resumen"]["total_texto"] == "~640 (aprox.)"


def test_all_results_fit_in_page_is_exact_without_extra_calls(env, monkeypatch) -> None:
    _mailbox(env["apis"], 4)
    _gmail_agent(env)
    _llm(env, monkeypatch, [{"calls": [("gmail_search", {"query": "from:cliente@correo.cl"})]}, {"text": "ok"}])
    block = _chat(env, "correos del cliente")["display_blocks"][0]
    assert block["total"] == 4 and block["total_exact"] and not block["has_more"] and block["summary_label"] == "4 correos"
    assert len(env["apis"].list_params) == 1


# ------------------------------------------------------- tope y paginacion


def test_omitted_max_results_defaults_to_configured_cap_and_schema_hides_token(env, monkeypatch) -> None:
    _mailbox(env["apis"], 23)
    _gmail_agent(env)
    llm = _llm(env, monkeypatch, [{"calls": [("gmail_search", {"query": "is:unread newer_than:1d"})]}, {"text": "ok"}])
    _chat(env, "todos mis no leidos")
    assert env["apis"].list_params[0]["maxResults"] == "10"
    tool = next(t for t in llm.requests[0]["tools"] if t["function"]["name"] == "gmail_search")["function"]
    props = tool["parameters"]["properties"]
    assert "page_token" not in props and props["pagina_siguiente"]["type"] == "boolean"
    assert "Omitelo para traer 10" in props["max_results"]["description"]
    assert "nunca inventes un total" in tool["description"]
    system = llm.requests[0]["messages"][0]["content"]
    assert "Nunca afirmes un total" in system and "pagina_siguiente=true" in system
    assert "page_token" not in json_schema(TOOL_SPECS["gmail.search"].params)["properties"]


def test_ver_mas_continues_last_search_server_side(env, monkeypatch) -> None:
    _mailbox(env["apis"], 23)
    _gmail_agent(env)
    llm = _llm(env, monkeypatch, [
        {"calls": [("gmail_search", {"query": "is:unread newer_than:1d"})]}, {"text": "ok"},
        {"calls": [("gmail_search", {"query": "cualquier cosa", "pagina_siguiente": True})]}, {"text": "ok"},
        {"calls": [("gmail_search", {"query": "x", "pagina_siguiente": True})]}, {"text": "ok"},
        {"calls": [("gmail_search", {"query": "x", "pagina_siguiente": True})]}, {"text": "No hay mas."},
    ])
    first = _chat(env, "no leidos de hoy")["display_blocks"][0]
    assert first["offset"] == 0 and first["has_more"] and "next_page_token" not in json.dumps(first)
    second = _chat(env, "Muéstrame los siguientes correos")["display_blocks"][0]
    page_calls = [p for p in env["apis"].list_params if p.get("pageToken")]
    assert page_calls[0]["q"] == "is:unread newer_than:1d" and page_calls[0]["pageToken"] == "10"
    assert second["summary_label"] == "Mostrando 11-20 de 23 no leídos" and second["items"][0]["message_id"] == "m10"
    third = _chat(env, "mas")["display_blocks"][0]
    assert third["summary_label"] == "Mostrando 21-23 de 23 no leídos" and third["has_more"] is False
    last = _chat(env, "mas")
    assert not last["display_blocks"] and "No hay una pagina siguiente" in _tool_msgs(llm, 7)[0]


def test_ver_mas_is_scoped_to_the_conversation(env, monkeypatch) -> None:
    _mailbox(env["apis"], 23)
    _gmail_agent(env)
    llm = _llm(env, monkeypatch, [{"calls": [("gmail_search", {"query": "is:unread newer_than:1d"})]}, {"text": "ok"},
                                  {"calls": [("gmail_search", {"query": "x", "pagina_siguiente": True})]}, {"text": "ok"}])
    _chat(env, "no leidos", session="a")
    other = _chat(env, "siguientes", session="b")
    assert not other["display_blocks"] and "No hay una pagina siguiente" in _tool_msgs(llm, 3)[0]


# ------------------------------------------------------- triage y tarjetas


def test_category_mapping_uses_gmail_labels_only() -> None:
    assert email_category(["CATEGORY_UPDATES", "IMPORTANT"]) == "importante"
    assert email_category(["CATEGORY_PROMOTIONS", "IMPORTANT"]) == "promociones"
    assert email_category(["CATEGORY_PROMOTIONS", "STARRED"]) == "importante"
    assert email_category(["CATEGORY_PERSONAL"]) == "personal"
    assert email_category(["CATEGORY_UPDATES"]) == "notificaciones"
    assert email_category(["CATEGORY_SOCIAL"]) == "social"
    assert email_category(["CATEGORY_FORUMS"]) == "foros"
    assert email_category(["INBOX"]) == "sin_categoria"


def test_display_groups_order_collapse_sender_split_and_actions(env, monkeypatch) -> None:
    _mailbox(env["apis"], 10)
    env["apis"].messages["m01"]["payload"]["headers"][0]["value"] = '"beBee Empleos" <alertas@bebee.com>'
    conn = _gmail_agent(env)
    _enable(env, connector_tools=["gmail.search", "gmail.get"], connections={"gmail": conn}, bindings=_bind_standard(env, "gmail.label", conn),
            limits={"gmail.search": {"max_results": 10}})
    llm = _llm(env, monkeypatch, [{"calls": [("gmail_search", {"query": "is:unread"})]}, {"text": "Tienes 23 sin leer; te muestro 10."}])
    block = _chat(env, "no leidos")["display_blocks"][0]
    assert [g["label"] for g in block["groups"]] == ["Importante", "Personal", "Notificaciones", "Foros", "Redes sociales", "Promociones"]
    promos = block["groups"][-1]
    assert promos["count"] == 4 and promos["collapsed"] is True and block["groups"][0]["collapsed"] is False
    beBee = next(item for item in block["items"] if item["message_id"] == "m01")
    assert beBee["from_name"] == "beBee Empleos" and beBee["from_email"] == "alertas@bebee.com"
    assert block["actions"] == {"read": True, "reply": False, "mark_read": True, "more": True}
    view = _tool_msgs(llm, 1)[0]
    assert view["resumen"]["por_categoria"]["Promociones"] == 4 and "sin listas" in view["instruccion"]
    assert len(json.dumps(view)) < 4000  # compacto: no se recorta


def test_relative_dates_in_santiago(monkeypatch) -> None:
    monkeypatch.setenv("TOOL_LIMITS_TIMEZONE", "America/Santiago")
    now = datetime(2026, 11, 23, 15, 0, tzinfo=timezone.utc)  # 12:00 en Santiago (UTC-3)
    assert _relative("2026-11-23T13:00:00Z", now) == "hace 2 h"
    assert _relative("2026-11-23T14:55:00Z", now) == "hace 5 min"
    assert _relative(int(datetime(2026, 11, 22, 21, 40, tzinfo=timezone.utc).timestamp() * 1000), now) == "ayer 18:40"
    assert _relative("Thu, 19 Nov 2026 09:15:00 -0300", now) == "jue 09:15"
    assert _relative("2026-11-03T12:00:00Z", now) == "3 nov"
    assert _relative("2025-11-03T12:00:00Z", now) == "3 nov 2025"
    assert _relative("2026-11-24T13:00:00Z", now) == "mañana 10:00"


def test_page_labels_never_invent_totals() -> None:
    assert page_label(count=10, offset=0, total=23, exact=False, has_more=True, noun="no leídos") == "Mostrando 10 de ~23 no leídos"
    assert page_label(count=3, offset=0, total=3, exact=True, has_more=False, noun="correos") == "3 correos"
    assert page_label(count=10, offset=0, total=None, exact=False, has_more=True, noun="eventos") == "Mostrando 10 eventos (hay más)"
    view = summary_for_llm(normalize_display("google.drive.search_files", {"count": 1, "files": [{"name": "a"}], "has_more": True, "total": None}))
    assert view["resumen"]["total"] is None and view["resumen"]["total_texto"] is None and "No afirmes un total" in view["instruccion"]


def test_group_emails_skips_empty_groups() -> None:
    assert group_emails([]) == []


# ------------------------------------------------- calendar / sheets paginados


def test_calendar_and_sheets_pagination_fields(env, monkeypatch) -> None:
    conn = _connect_google(env)
    _enable(env, connector_tools=["google.calendar.list_events"], connections={"gmail": conn})
    _llm(env, monkeypatch, [{"calls": [("google_calendar_list_events", {})]}, {"text": "ok"},
                            {"calls": [("google_calendar_list_events", {"pagina_siguiente": True})]}, {"text": "ok"}])
    first = _chat(env, "mi agenda")["display_blocks"][0]
    assert first["type"] == "event_list" and first["has_more"] and first["total"] is None and first["summary_label"] == "Mostrando 2 eventos (hay más)"
    second = _chat(env, "ver mas")["display_blocks"][0]
    assert second["items"][0]["event_id"] == "e3" and second["summary_label"] == "Mostrando 3 eventos" and not second["has_more"]

    def fake_read(client, token, *, spreadsheet_id, a1):
        return {"rows": [["estado", "nombre"]] + [["activo", f"n{i}"] for i in range(7)] + [["baja", "x"]]}

    monkeypatch.setattr(google_api, "read_range", fake_read)
    page = google_api.find_rows(None, "t", spreadsheet_id="s", a1="A:B", column="estado", value="activo", max_results=3)
    assert page["total"] == 7 and page["count"] == 3 and page["has_more"] and page["next_page_token"] == "3"
    tail = google_api.find_rows(None, "t", spreadsheet_id="s", a1="A:B", column="estado", value="activo", max_results=3, page_token="6")
    assert tail["count"] == 1 and not tail["has_more"] and tail["rows"][0]["nombre"] == "n6"
