"""Collects the proxied LLM requests of the current run."""

from __future__ import annotations

import json
import threading
from pathlib import Path

from .metrics import request_metrics


class Recorder:
    """Collects records; writes them to the current run folder's conversation.jsonl."""

    def __init__(self, save_raw: bool = False):
        self._lock = threading.Lock()
        self._records: list[dict] = []
        self._log: Path | None = None
        self._raw_dir: Path | None = None
        self._seq = 0
        self.save_raw = save_raw

    def start_run(self, run_dir: Path) -> None:
        with self._lock:
            self._records = []
            self._seq = 0
            self._log = run_dir / "conversation.jsonl"
            self._raw_dir = run_dir / "raw_streams" if self.save_raw else None

    def end_run(self) -> list[dict]:
        with self._lock:
            recs, self._records, self._log = self._records, [], None
            return recs

    def add(self, rec: dict, raw: bytes | None) -> None:
        with self._lock:
            self._seq += 1
            rec["seq"] = self._seq
            rec["metrics"] = request_metrics(rec) if rec["kind"] != "other" else {}
            self._records.append(rec)
            if self._log:
                with self._log.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            if self._raw_dir and raw:
                self._raw_dir.mkdir(exist_ok=True)
                (self._raw_dir / f"{self._seq:04d}.txt").write_bytes(raw)
