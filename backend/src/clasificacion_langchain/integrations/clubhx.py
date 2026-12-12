"""Compatibilidad (fase 22): movido a clasificacion_langchain.commerce.providers.clubhx.client (alias del mismo modulo)."""

from __future__ import annotations

import sys

from clasificacion_langchain.commerce.providers.clubhx import client as _client

sys.modules[__name__] = _client
