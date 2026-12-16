"""
Prueba el canal de alertas: publica un aviso en ALERT_WEBHOOK_URL (Slack, Google Chat o Discord con /slack).

    docker compose --env-file .env.docker exec worker python -m clasificacion_langchain.cli.send_test_alert
    PYTHONPATH=backend/src ALERT_WEBHOOK_URL=https://hooks.slack.com/... python -m clasificacion_langchain.cli.send_test_alert
"""

from __future__ import annotations

import argparse
import os
import socket
import sys

from clasificacion_langchain.operations.alerts import _post_json


def main() -> int:
    parser = argparse.ArgumentParser(description="Envia una alerta de prueba a ALERT_WEBHOOK_URL")
    parser.add_argument("--url", default=os.getenv("ALERT_WEBHOOK_URL", ""), help="webhook (por defecto ALERT_WEBHOOK_URL)")
    args = parser.parse_args()
    url = (args.url or "").strip()
    if not url:
        print("ALERT_WEBHOOK_URL esta vacia: las alertas solo quedan en el log (ops_alert ...).", file=sys.stderr)
        return 1
    try:
        _post_json(url, {"text": f":white_check_mark: Agentes IA — alerta de prueba desde {socket.gethostname()}. Si ves esto, las alertas llegan."})
    except Exception as exc:  # noqa: BLE001
        print(f"No se pudo publicar en el webhook: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print("Alerta de prueba enviada.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
