"""Puerto de notificacion por canal (recordatorios proactivos)."""

from __future__ import annotations

from typing import Protocol


class ChannelNotifier(Protocol):
    def send(self, *, tenant_id: str, channel: str, to: str, message: str) -> bool: ...
