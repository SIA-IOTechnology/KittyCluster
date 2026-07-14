"""DB-backed storage for kittyCluster nodes and history (per workspace)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional
import json


def _tags_to_string(tags: Any) -> str:
    if tags is None:
        return ""
    if isinstance(tags, str):
        return tags
    if isinstance(tags, list):
        return ",".join(str(tag).strip() for tag in tags if str(tag).strip())
    return ""


def _tags_from_string(value: str) -> List[str]:
    raw = str(value or "")
    return [item.strip() for item in raw.split(",") if item.strip()]


class DbStore:
    def __init__(self, framework: Any, *, workspace: str = "default"):
        self.framework = framework
        self.workspace = workspace or "default"

        # Ensure models are importable/registered.
        from core.models.kittycluster_models import KittyClusterCommandRun, KittyClusterNode  # noqa: F401
        self._ensure_schema()

    def _session(self):
        return self.framework.db_manager.get_session(self.workspace)

    def _ensure_schema(self) -> None:
        """Best-effort SQLite migrations for newly added columns."""
        try:
            from sqlalchemy import inspect, text

            session = self._session()
            if session is None:
                return
            bind = session.get_bind()
            engine = bind
            if engine is None:
                return
            if getattr(engine.dialect, "name", "") != "sqlite":
                return

            inspector = inspect(engine)
            if "kittycluster_nodes" not in inspector.get_table_names():
                return

            with engine.begin() as conn:
                rows = conn.execute(text("PRAGMA table_info(kittycluster_nodes)")).fetchall()
                columns = {str(row[1]) for row in rows}
                if "relay_via" not in columns:
                    conn.execute(text("ALTER TABLE kittycluster_nodes ADD COLUMN relay_via VARCHAR(64)"))
                if "downstream_url" not in columns:
                    conn.execute(text("ALTER TABLE kittycluster_nodes ADD COLUMN downstream_url TEXT"))
        except Exception:
            # Do not prevent kittyCluster from starting if migrations fail.
            return

    def list_nodes(self, *, include_secret: bool = False) -> List[Dict[str, Any]]:
        from core.models.kittycluster_models import KittyClusterNode

        session = self._session()
        rows = session.query(KittyClusterNode).order_by(KittyClusterNode.name.asc()).all()
        out: List[Dict[str, Any]] = []
        for row in rows:
            payload = {
                "id": row.id,
                "name": row.name,
                "base_url": row.base_url,
                "role": row.role,
                "tags": _tags_from_string(row.tags),
                "enabled": bool(row.enabled),
                "tls_no_verify": bool(row.tls_no_verify),
                "relay_via": getattr(row, "relay_via", None),
                "downstream_url": getattr(row, "downstream_url", None) or "",
                "status": row.status,
                "last_seen": row.last_seen,
                "version": row.version,
                "note": row.note,
                "last_error": row.last_error,
                "created_at": row.created_at.isoformat() if row.created_at else None,
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
                "has_token": bool(row.token),
            }
            if include_secret and row.token:
                payload["token"] = row.token
            out.append(payload)
        return out

    def upsert_node(self, data: Dict[str, Any], *, node_id: Optional[str] = None) -> Dict[str, Any]:
        from core.models.kittycluster_models import KittyClusterNode
        import uuid

        session = self._session()
        now = datetime.utcnow()
        target_id = str(node_id or data.get("id") or uuid.uuid4().hex)
        row = session.query(KittyClusterNode).filter(KittyClusterNode.id == target_id).one_or_none()
        if row is None:
            row = KittyClusterNode(id=target_id, created_at=now)
            session.add(row)

        row.name = str(data.get("name") or row.name or "Unnamed node")[:80]
        row.base_url = str(data.get("base_url") or data.get("url") or row.base_url or "").rstrip("/")
        row.role = str(data.get("role") or row.role or "slave")[:40]
        row.tags = _tags_to_string(data.get("tags") if "tags" in data else row.tags)
        row.note = str(data.get("note") if "note" in data else row.note or "")[:240]
        row.enabled = bool(data.get("enabled", row.enabled if row.enabled is not None else True))
        row.tls_no_verify = bool(data.get("tls_no_verify", row.tls_no_verify if row.tls_no_verify is not None else False))
        if "relay_via" in data:
            row.relay_via = str(data.get("relay_via") or "").strip()[:64] or None
        if "downstream_url" in data:
            row.downstream_url = str(data.get("downstream_url") or "").strip() or None
        row.updated_at = now

        # token: keep existing when not provided
        incoming_token = data.get("token")
        if incoming_token is not None and str(incoming_token).strip():
            row.token = str(incoming_token)

        session.commit()
        return self.list_nodes(include_secret=False)[0] if False else self.get_node(target_id, include_secret=False)

    def get_node(self, node_id: str, *, include_secret: bool = False) -> Dict[str, Any]:
        from core.models.kittycluster_models import KittyClusterNode

        session = self._session()
        row = session.query(KittyClusterNode).filter(KittyClusterNode.id == str(node_id)).one_or_none()
        if row is None:
            raise KeyError(f"Unknown node: {node_id}")
        payload = {
            "id": row.id,
            "name": row.name,
            "base_url": row.base_url,
            "role": row.role,
            "tags": _tags_from_string(row.tags),
            "enabled": bool(row.enabled),
            "tls_no_verify": bool(row.tls_no_verify),
            "relay_via": getattr(row, "relay_via", None),
            "downstream_url": getattr(row, "downstream_url", None) or "",
            "status": row.status,
            "last_seen": row.last_seen,
            "version": row.version,
            "note": row.note,
            "last_error": row.last_error,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            "has_token": bool(row.token),
        }
        if include_secret and row.token:
            payload["token"] = row.token
        return payload

    def delete_node(self, node_id: str) -> Dict[str, Any]:
        from core.models.kittycluster_models import KittyClusterNode

        session = self._session()
        row = session.query(KittyClusterNode).filter(KittyClusterNode.id == str(node_id)).one_or_none()
        if row is None:
            raise KeyError(f"Unknown node: {node_id}")
        removed = self.get_node(node_id, include_secret=False)
        session.delete(row)
        session.commit()
        return removed

    def mark_node_ok(self, node_id: str, status: Dict[str, Any]) -> None:
        from core.models.kittycluster_models import KittyClusterNode

        session = self._session()
        row = session.query(KittyClusterNode).filter(KittyClusterNode.id == str(node_id)).one_or_none()
        if row is None:
            return
        row.status = str(status.get("status") or status.get("node_status") or "online")
        row.last_seen = datetime.utcnow().replace(microsecond=0).isoformat() + "Z"
        row.last_error = None
        row.version = status.get("version") or status.get("framework_version") or row.version
        downstream_url = str(status.get("downstream_url") or status.get("slave_url") or "").strip()
        if downstream_url:
            row.downstream_url = downstream_url
        row.updated_at = datetime.utcnow()
        session.commit()

    def mark_node_error(self, node_id: str, error: str) -> None:
        from core.models.kittycluster_models import KittyClusterNode

        session = self._session()
        row = session.query(KittyClusterNode).filter(KittyClusterNode.id == str(node_id)).one_or_none()
        if row is None:
            return
        row.status = "offline"
        row.last_error = str(error or "")[:500]
        row.updated_at = datetime.utcnow()
        session.commit()

    def append_history(self, record: Dict[str, Any]) -> None:
        from core.models.kittycluster_models import KittyClusterCommandRun

        session = self._session()
        started_at = record.get("started_at")
        finished_at = record.get("finished_at")
        row = KittyClusterCommandRun(
            id=str(record.get("id")),
            command=str(record.get("command") or ""),
            target=str(record.get("target") or "all"),
            target_ids=json.dumps(list(record.get("target_ids") or [])),
            started_at=_parse_dt(started_at) or datetime.utcnow(),
            finished_at=_parse_dt(finished_at),
            total=int(record.get("total") or 0),
            ok=int(record.get("ok") or 0),
            failed=int(record.get("failed") or 0),
            results_json=json.dumps(record.get("results") or [], ensure_ascii=False),
        )
        session.add(row)
        session.commit()

    def history(self, limit: int = 50) -> List[Dict[str, Any]]:
        from core.models.kittycluster_models import KittyClusterCommandRun

        session = self._session()
        rows = (
            session.query(KittyClusterCommandRun)
            .order_by(KittyClusterCommandRun.started_at.desc())
            .limit(max(1, min(int(limit or 50), 200)))
            .all()
        )
        out: List[Dict[str, Any]] = []
        for row in rows:
            try:
                results = json.loads(row.results_json or "[]")
            except Exception:
                results = []
            try:
                target_ids = json.loads(row.target_ids or "[]")
            except Exception:
                target_ids = []
            out.append(
                {
                    "id": row.id,
                    "command": row.command,
                    "target": row.target,
                    "target_ids": target_ids,
                    "started_at": row.started_at.replace(microsecond=0).isoformat() + "Z" if row.started_at else None,
                    "finished_at": row.finished_at.replace(microsecond=0).isoformat() + "Z" if row.finished_at else None,
                    "total": row.total,
                    "ok": row.ok,
                    "failed": row.failed,
                    "results": results,
                }
            )
        return out

    def clear_history(self) -> int:
        from core.models.kittycluster_models import KittyClusterCommandRun

        session = self._session()
        count = session.query(KittyClusterCommandRun).delete(synchronize_session=False)
        session.commit()
        return int(count or 0)


def _parse_dt(value: Any) -> Optional[datetime]:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    text = str(value)
    # Accept ISO 8601 with optional trailing Z
    if text.endswith("Z"):
        text = text[:-1]
    try:
        return datetime.fromisoformat(text)
    except Exception:
        return None

