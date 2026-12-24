"""
store.py - SQLite Receipt Ledger & Artifact Store for Psyche Computer Runtime
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from computer_runtime.contracts import ActionEffect, ActionReceipt, ActionStatus


def utc_iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class ActionConflictError(Exception):
    """Raised when the same action_id is submitted with different tool or parameters."""
    pass


class ActionStore:
    def __init__(self, data_dir: Union[str, Path]):
        self.data_dir = Path(data_dir).resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.artifacts_dir = self.data_dir / "artifacts"
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "actions.db"
        self._lock = threading.RLock()
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._get_connection() as conn:
            conn.execute("""
            CREATE TABLE IF NOT EXISTS actions (
                action_id TEXT PRIMARY KEY,
                tool TEXT NOT NULL,
                args_json TEXT NOT NULL,
                idempotency_key TEXT,
                status TEXT NOT NULL,
                effect TEXT NOT NULL,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                result_json TEXT NOT NULL DEFAULT '{}',
                evidence_json TEXT NOT NULL DEFAULT '[]',
                error_json TEXT
            );
            """)
            conn.execute("""
            CREATE TABLE IF NOT EXISTS artifacts (
                artifact_id TEXT PRIMARY KEY,
                action_id TEXT,
                filename TEXT NOT NULL,
                mime_type TEXT NOT NULL,
                byte_size INTEGER NOT NULL,
                sha256 TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (action_id) REFERENCES actions(action_id)
            );
            """)
            conn.commit()

            # On service restart, transition any un-finalized 'running' actions to 'unknown'
            conn.execute("""
            UPDATE actions 
            SET status = ?, effect = ?
            WHERE status = ?;
            """, (ActionStatus.UNKNOWN.value, ActionEffect.UNKNOWN.value, ActionStatus.RUNNING.value))
            conn.commit()

    def check_or_create_action(
        self,
        action_id: str,
        tool: str,
        args: Dict[str, Any],
        idempotency_key: Optional[str] = None
    ) -> Tuple[ActionReceipt, bool]:
        """
        Check existing action or register a new one.
        Returns: (receipt, is_new)
        Raises ActionConflictError if action_id exists with differing tool or args.
        """
        args_json_normalized = json.dumps(args, sort_keys=True, ensure_ascii=False)
        with self._lock, self._get_connection() as conn:
            row = conn.execute("SELECT * FROM actions WHERE action_id = ?", (action_id,)).fetchone()
            if row:
                existing_tool = row["tool"]
                existing_args = json.loads(row["args_json"])
                existing_normalized = json.dumps(existing_args, sort_keys=True, ensure_ascii=False)
                if existing_tool != tool or existing_normalized != args_json_normalized:
                    raise ActionConflictError(
                        f"Action ID '{action_id}' already exists with different tool/arguments. "
                        f"Existing: tool={existing_tool}, args={existing_normalized[:200]}; "
                        f"Incoming: tool={tool}, args={args_json_normalized[:200]}"
                    )
                # Return existing receipt
                return self._row_to_receipt(row), False

            # Create new running action
            now_iso = utc_iso_now()
            conn.execute("""
            INSERT INTO actions (
                action_id, tool, args_json, idempotency_key, status, effect, started_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?);
            """, (
                action_id,
                tool,
                args_json_normalized,
                idempotency_key,
                ActionStatus.RUNNING.value,
                ActionEffect.UNKNOWN.value,
                now_iso
            ))
            conn.commit()

            new_receipt = ActionReceipt(
                action_id=action_id,
                tool=tool,
                status=ActionStatus.RUNNING.value,
                effect=ActionEffect.UNKNOWN.value,
                started_at=now_iso,
                finished_at=None,
                result={},
                evidence=[],
                error=None
            )
            return new_receipt, True

    def update_action(
        self,
        action_id: str,
        status: str,
        effect: str,
        result: Optional[Dict[str, Any]] = None,
        evidence: Optional[List[Dict[str, Any]]] = None,
        error: Optional[Dict[str, Any]] = None,
        finished_at: Optional[str] = None
    ) -> ActionReceipt:
        """Update an existing action receipt."""
        fin = finished_at or utc_iso_now()
        res_json = json.dumps(result or {}, ensure_ascii=False)
        evi_json = json.dumps(evidence or [], ensure_ascii=False)
        err_json = json.dumps(error, ensure_ascii=False) if error else None

        with self._lock, self._get_connection() as conn:
            conn.execute("""
            UPDATE actions
            SET status = ?, effect = ?, finished_at = ?, result_json = ?, evidence_json = ?, error_json = ?
            WHERE action_id = ?;
            """, (status, effect, fin, res_json, evi_json, err_json, action_id))
            conn.commit()

            row = conn.execute("SELECT * FROM actions WHERE action_id = ?", (action_id,)).fetchone()
            if not row:
                raise ValueError(f"Action '{action_id}' not found after update")
            return self._row_to_receipt(row)

    def get_action(self, action_id: str) -> Optional[ActionReceipt]:
        """Fetch an action receipt by ID."""
        with self._lock, self._get_connection() as conn:
            row = conn.execute("SELECT * FROM actions WHERE action_id = ?", (action_id,)).fetchone()
            if not row:
                return None
            return self._row_to_receipt(row)

    def list_actions(self, limit: int = 50, offset: int = 0) -> List[ActionReceipt]:
        """List action receipts in reverse chronological order."""
        with self._lock, self._get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM actions ORDER BY started_at DESC LIMIT ? OFFSET ?",
                (limit, offset)
            ).fetchall()
            return [self._row_to_receipt(r) for r in rows]

    def count_actions(self) -> int:
        with self._lock, self._get_connection() as conn:
            row = conn.execute("SELECT COUNT(*) as cnt FROM actions").fetchone()
            return int(row["cnt"]) if row else 0

    def _row_to_receipt(self, row: sqlite3.Row) -> ActionReceipt:
        return ActionReceipt(
            action_id=row["action_id"],
            tool=row["tool"],
            status=row["status"],
            effect=row["effect"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            result=json.loads(row["result_json"] or "{}"),
            evidence=json.loads(row["evidence_json"] or "[]"),
            error=json.loads(row["error_json"]) if row["error_json"] else None
        )

    # -------------------------------------------------------------------------
    # Artifact Management
    # -------------------------------------------------------------------------
    def save_artifact(
        self,
        artifact_id: str,
        content: Union[str, bytes],
        filename: str,
        mime_type: Optional[str] = None,
        action_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Save a binary or text artifact to disk and index in database."""
        if isinstance(content, str):
            data = content.encode("utf-8")
        else:
            data = content

        if not mime_type:
            mime_type, _ = mimetypes.guess_type(filename)
            mime_type = mime_type or "application/octet-stream"

        sha256 = hashlib.sha256(data).hexdigest()
        byte_size = len(data)
        now_iso = utc_iso_now()

        # Write to file
        safe_filename = f"{artifact_id}_{Path(filename).name}"
        art_path = self.artifacts_dir / safe_filename
        with open(art_path, "wb") as f:
            f.write(data)

        with self._lock, self._get_connection() as conn:
            conn.execute("""
            INSERT OR REPLACE INTO artifacts (
                artifact_id, action_id, filename, mime_type, byte_size, sha256, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?);
            """, (artifact_id, action_id, safe_filename, mime_type, byte_size, sha256, now_iso))
            conn.commit()

        return {
            "artifact_id": artifact_id,
            "action_id": action_id,
            "filename": safe_filename,
            "mime_type": mime_type,
            "byte_size": byte_size,
            "sha256": sha256,
            "created_at": now_iso
        }

    def get_artifact(self, artifact_id: str) -> Optional[Tuple[bytes, str, str]]:
        """
        Retrieve an artifact by ID.
        Returns: (data_bytes, mime_type, filename) or None
        """
        with self._lock, self._get_connection() as conn:
            row = conn.execute("SELECT * FROM artifacts WHERE artifact_id = ?", (artifact_id,)).fetchone()
            if not row:
                return None
            filename = row["filename"]
            mime_type = row["mime_type"]
            path = self.artifacts_dir / filename
            if not path.is_file():
                return None
            return path.read_bytes(), mime_type, filename

    def list_artifacts(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock, self._get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM artifacts ORDER BY created_at DESC LIMIT ?",
                (limit,)
            ).fetchall()
            return [dict(r) for r in rows]
