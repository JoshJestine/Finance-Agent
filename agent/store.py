"""Tiny JSON / JSONL store with atomic writes and retention.

Layout (data/ is the `data` branch in production):
  latest.json            current outlook + resolved citations + facts + status flags
  snapshot.json          market snapshot for the dashboard
  health.json            recent runs + per-source freshness
  history.json           last 30 days of outlooks (what the website loads)
  accuracy.json          prediction scoring summary
  state.json             agent-internal state (gate fingerprint, cooldown, last slot)
  archive/outlooks.jsonl compact outlook history (retained N days)
  archive/predictions.jsonl  daily official predictions + scores (kept)
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable


class Store:
    def __init__(self, root: Path):
        self.root = Path(root)
        (self.root / "archive").mkdir(parents=True, exist_ok=True)

    def path(self, name: str) -> Path:
        return self.root / name

    # -- json ------------------------------------------------------------------
    def read(self, name: str, default: Any = None) -> Any:
        p = self.path(name)
        if not p.exists():
            return default
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return default

    def write(self, name: str, obj: Any, indent: int | None = None) -> None:
        self._atomic(self.path(name), json.dumps(obj, indent=indent, default=str, ensure_ascii=False))

    # -- jsonl -----------------------------------------------------------------
    def read_lines(self, name: str) -> list[dict]:
        p = self.path(name)
        if not p.exists():
            return []
        out = []
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue  # skip a corrupt line rather than losing the file
        return out

    def write_lines(self, name: str, rows: list[dict]) -> None:
        body = "".join(json.dumps(r, default=str, ensure_ascii=False) + "\n" for r in rows)
        self._atomic(self.path(name), body)

    def append_line(self, name: str, row: dict) -> None:
        rows = self.read_lines(name)
        rows.append(row)
        self.write_lines(name, rows)

    def prune_lines(self, name: str, keep: Callable[[dict], bool]) -> int:
        rows = self.read_lines(name)
        kept = [r for r in rows if keep(r)]
        if len(kept) != len(rows):
            self.write_lines(name, kept)
        return len(rows) - len(kept)

    def write_bytes(self, name: str, data: bytes) -> None:
        self._atomic(self.path(name), data)

    # -- internals ---------------------------------------------------------------
    @staticmethod
    def _atomic(path: Path, text: str | bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            if isinstance(text, bytes):
                with os.fdopen(fd, "wb") as fh:
                    fh.write(text)
            else:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(text)
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise


def older_than(days: int, now: datetime | None = None, field: str = "generated_at") -> Callable[[dict], bool]:
    """Predicate for prune_lines: True (keep) when the row is newer than `days`."""
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)

    def keep(row: dict) -> bool:
        ts = row.get(field)
        if not ts:
            return False
        try:
            return datetime.fromisoformat(str(ts).replace("Z", "+00:00")) >= cutoff
        except ValueError:
            return False
    return keep
