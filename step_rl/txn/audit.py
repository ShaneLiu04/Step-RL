"""Append-only, hash-chained audit log for transactions (AR036)."""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

GENESIS = "0" * 16


def _hash(prev: str, body: Dict[str, Any]) -> str:
    payload = prev + json.dumps(body, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


class AuditLog:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def _last_hash(self) -> str:
        if not self.path.exists():
            return GENESIS
        last = GENESIS
        with self.path.open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    last = json.loads(line)["hash"]
        return last

    def append(self, body: Dict[str, Any]) -> str:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            prev = self._last_hash()
            entry = {"prev": prev, "hash": _hash(prev, body), "body": body}
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
            return entry["hash"]

    def entries(self) -> List[Dict[str, Any]]:
        if not self.path.exists():
            return []
        with self.path.open(encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]

    def verify_chain(self) -> Tuple[bool, Optional[int]]:
        """Return ``(ok, index of the first broken entry)``."""

        prev = GENESIS
        for index, entry in enumerate(self.entries()):
            if entry.get("prev") != prev or entry.get("hash") != _hash(prev, entry.get("body", {})):
                return False, index
            prev = entry["hash"]
        return True, None
