"""Small, local audit trail for MiLumo commands and operational checks."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List


class AuditLog:
    def __init__(self, config_dir: Path, max_entries: int = 500):
        self.path = config_dir / "audit_log.jsonl"
        self.max_entries = max_entries
        self._lock = threading.Lock()

    def record(self, event: str, **details: Any) -> None:
        entry = {"timestamp": datetime.now(timezone.utc).isoformat(), "event": event, **details}
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
            self._trim()

    def recent(self, limit: int = 100) -> List[Dict[str, Any]]:
        if not self.path.exists():
            return []
        with self._lock:
            lines = self.path.read_text(encoding="utf-8").splitlines()[-max(1, min(limit, self.max_entries)):]
        entries: List[Dict[str, Any]] = []
        for line in lines:
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return list(reversed(entries))

    def _trim(self) -> None:
        lines = self.path.read_text(encoding="utf-8").splitlines()
        if len(lines) > self.max_entries:
            self.path.write_text("\n".join(lines[-self.max_entries:]) + "\n", encoding="utf-8")
