"""Persistent node registry and dispatch orchestration for kittyCluster."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import urlparse
import json
import uuid

from .remote_client import RemoteClient, RemoteClientError, infer_transport


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _clean_url(value: str) -> str:
    value = str(value or "").strip().rstrip("/")
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Node URL must be an absolute http(s) URL.")
    return value


def _clean_tags(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw = value.split(",")
    elif isinstance(value, Iterable):
        raw = value
    else:
        raw = []
    tags: List[str] = []
    for item in raw:
        tag = str(item or "").strip()
        if tag and tag not in tags:
            tags.append(tag[:48])
    return tags[:12]


def _clean_float(value: Any, low: float, high: float) -> Optional[float]:
    if value in (None, ""):
        return None
    number = float(value)
    if number < low or number > high:
        raise ValueError(f"Value must be between {low} and {high}.")
    return number


@dataclass
class ClusterNode:
    id: str
    name: str
    base_url: str
    token: str = ""
    role: str = "slave"
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    tags: List[str] = field(default_factory=list)
    enabled: bool = True
    status: str = "unknown"
    last_seen: Optional[str] = None
    version: Optional[str] = None
    note: str = ""
    last_error: Optional[str] = None
    tls_no_verify: bool = False
    relay_via: str = ""
    downstream_url: str = ""
    sessions_count: int = 0
    sessions: List[Dict[str, Any]] = field(default_factory=list)
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ClusterNode":
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex),
            name=str(data.get("name") or "Unnamed node").strip()[:80],
            base_url=_clean_url(str(data.get("base_url") or data.get("url") or "")),
            token=str(data.get("token") or ""),
            role=str(data.get("role") or "slave").strip()[:40],
            latitude=_clean_float(data.get("latitude"), -90.0, 90.0),
            longitude=_clean_float(data.get("longitude"), -180.0, 180.0),
            tags=_clean_tags(data.get("tags")),
            enabled=bool(data.get("enabled", True)),
            status=str(data.get("status") or "unknown"),
            last_seen=data.get("last_seen"),
            version=data.get("version"),
            note=str(data.get("note") or "")[:240],
            last_error=data.get("last_error"),
            tls_no_verify=bool(data.get("tls_no_verify", False)),
            relay_via=str(data.get("relay_via") or "").strip(),
            downstream_url=str(data.get("downstream_url") or "").strip(),
            sessions_count=int(data.get("sessions_count") or 0),
            sessions=list(data.get("sessions") or []),
            created_at=str(data.get("created_at") or utc_now()),
            updated_at=str(data.get("updated_at") or utc_now()),
        )

    @property
    def transport(self) -> str:
        return infer_transport(self.base_url)

    def to_dict(self, include_secret: bool = False) -> Dict[str, Any]:
        data = {
            "id": self.id,
            "name": self.name,
            "base_url": self.base_url,
            "transport": self.transport,
            "role": self.role,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "tags": list(self.tags),
            "enabled": self.enabled,
            "status": self.status,
            "last_seen": self.last_seen,
            "version": self.version,
            "note": self.note,
            "last_error": self.last_error,
            "tls_no_verify": self.tls_no_verify,
            "relay_via": self.relay_via,
            "downstream_url": self.downstream_url,
            "sessions_count": self.sessions_count,
            "sessions": list(self.sessions),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "has_token": bool(self.token),
        }
        if include_secret:
            data["token"] = self.token
        return data


class ClusterManager:
    """Manage the local registry of remote KittySploit nodes."""

    def __init__(self, state_path: Path, remote_client: Optional[RemoteClient] = None, framework: Any | None = None):
        self.state_path = Path(state_path)
        self.remote_client = remote_client or RemoteClient()
        self.framework = framework
        self._lock = RLock()
        self._nodes: Dict[str, ClusterNode] = {}
        self._history: List[Dict[str, Any]] = []
        self._db = None
        if self.framework is not None and hasattr(self.framework, "db_manager"):
            try:
                workspace_name = "default"
                try:
                    ws = self.framework.workspace_manager.get_current_workspace()
                    workspace_name = getattr(ws, "name", None) or str(ws) or "default"
                except Exception:
                    workspace_name = getattr(self.framework.workspace_manager, "current_workspace", None) or "default"
                from .db_store import DbStore

                self._db = DbStore(self.framework, workspace=str(workspace_name))
            except Exception:
                self._db = None

        self.load()

    def load(self) -> None:
        with self._lock:
            if self._db is not None:
                # DB is the source of truth when available.
                nodes = {}
                for item in self._db.list_nodes(include_secret=True):
                    try:
                        node = ClusterNode.from_dict(item)
                        nodes[node.id] = node
                    except Exception:
                        continue
                self._nodes = nodes
                self._history = list(self._db.history(limit=200))
                # One-time migration from legacy JSON if DB is empty.
                if not self._nodes and self.state_path.exists():
                    try:
                        raw = json.loads(self.state_path.read_text(encoding="utf-8") or "{}")
                        for item in raw.get("nodes", []):
                            try:
                                self.upsert_node(item)
                            except Exception:
                                continue
                        # History migration is optional and can be large; skip by default.
                    except Exception:
                        pass
                return

            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            if not self.state_path.exists():
                self._nodes = {}
                self._history = []
                return
            raw = json.loads(self.state_path.read_text(encoding="utf-8") or "{}")
            nodes = {}
            for item in raw.get("nodes", []):
                try:
                    node = ClusterNode.from_dict(item)
                    nodes[node.id] = node
                except Exception:
                    continue
            self._nodes = nodes
            self._history = list(raw.get("history", []))[-200:]

    def save(self) -> None:
        with self._lock:
            if self._db is not None:
                # DB-backed mode: nodes are written on each operation; keep legacy JSON untouched.
                return
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "nodes": [node.to_dict(include_secret=True) for node in self._nodes.values()],
                "history": self._history[-200:],
            }
            tmp_path = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
            tmp_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
            tmp_path.replace(self.state_path)

    def list_nodes(self, include_secret: bool = False) -> List[Dict[str, Any]]:
        with self._lock:
            if self._db is not None:
                return self._db.list_nodes(include_secret=include_secret)
            return [
                node.to_dict(include_secret=include_secret)
                for node in sorted(self._nodes.values(), key=lambda item: item.name.lower())
            ]

    def get_node(self, node_id: str) -> ClusterNode:
        with self._lock:
            if self._db is not None:
                return ClusterNode.from_dict(self._db.get_node(node_id, include_secret=True))
            if node_id not in self._nodes:
                raise KeyError(f"Unknown node: {node_id}")
            return self._nodes[node_id]

    def upsert_node(self, data: Dict[str, Any], node_id: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            now = utc_now()
            if node_id and node_id not in self._nodes:
                if self._db is None:
                    raise KeyError(f"Unknown node: {node_id}")
            if node_id:
                current = self.get_node(node_id).to_dict(include_secret=True)
                incoming = dict(data)
                if not incoming.get("token"):
                    incoming.pop("token", None)
                current.update({key: value for key, value in incoming.items() if value is not None})
                current["id"] = node_id
                current["created_at"] = self.get_node(node_id).created_at
                current["updated_at"] = now
                node = ClusterNode.from_dict(current)
            else:
                incoming = dict(data)
                incoming["id"] = str(incoming.get("id") or uuid.uuid4().hex)
                incoming["created_at"] = now
                incoming["updated_at"] = now
                node = ClusterNode.from_dict(incoming)
            self._nodes[node.id] = node
            if self._db is not None:
                self._db.upsert_node(node.to_dict(include_secret=True), node_id=node.id)
            self.save()
            return node.to_dict()

    def delete_node(self, node_id: str) -> Dict[str, Any]:
        with self._lock:
            node = self.get_node(node_id)
            removed = node.to_dict()
            del self._nodes[node_id]
            if self._db is not None:
                self._db.delete_node(node_id)
            self.save()
            return removed

    def ping_node(self, node_id: str, timeout_seconds: float = 8.0) -> Dict[str, Any]:
        with self._lock:
            node = self.get_node(node_id)
        try:
            status = self._status_for_node(node, timeout_seconds=timeout_seconds)
            self._mark_node_ok(node_id, status)
            return {"ok": True, "node": self.get_node(node_id).to_dict(), "status": status}
        except RemoteClientError as exc:
            self._mark_node_error(node_id, str(exc))
            return {"ok": False, "node": self.get_node(node_id).to_dict(), "error": str(exc)}

    def ping_all(self, timeout_seconds: float = 8.0) -> List[Dict[str, Any]]:
        return [self.ping_node(node["id"], timeout_seconds=timeout_seconds) for node in self.list_nodes()]

    def dispatch_command(
        self,
        command: str,
        *,
        target: str = "all",
        target_ids: Optional[List[str]] = None,
        include_disabled: bool = False,
        timeout_seconds: float = 30.0,
    ) -> Dict[str, Any]:
        command = str(command or "").strip()
        if not command:
            raise ValueError("Command cannot be empty.")

        nodes = self._select_nodes(target=target, target_ids=target_ids, include_disabled=include_disabled)
        dispatch_id = uuid.uuid4().hex
        started_at = utc_now()
        results: List[Dict[str, Any]] = []

        for node in nodes:
            try:
                result = self._execute_for_node(node, command=command, timeout_seconds=timeout_seconds)
                self._mark_node_ok(node.id, result.get("state") or {})
                results.append(
                    {
                        "node": node.to_dict(),
                        "ok": result.get("status") == "ok",
                        "response": result,
                    }
                )
            except RemoteClientError as exc:
                self._mark_node_error(node.id, str(exc))
                results.append(
                    {
                        "node": node.to_dict(),
                        "ok": False,
                        "error": str(exc),
                    }
                )

        record = {
            "id": dispatch_id,
            "command": command,
            "target": target,
            "target_ids": target_ids or [],
            "started_at": started_at,
            "finished_at": utc_now(),
            "total": len(results),
            "ok": sum(1 for item in results if item.get("ok")),
            "failed": sum(1 for item in results if not item.get("ok") and not item.get("skipped")),
            "skipped": sum(1 for item in results if item.get("skipped")),
            "results": results,
        }
        with self._lock:
            self._history.append(record)
            self._history = self._history[-200:]
            if self._db is not None:
                self._db.append_history(record)
            self.save()
        return record

    def history(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            if self._db is not None:
                return self._db.history(limit=limit)
            return list(reversed(self._history[-max(1, min(limit, 200)) :]))

    def clear_history(self) -> Dict[str, Any]:
        with self._lock:
            if self._db is not None:
                removed = self._db.clear_history()
                self._history = []
                return {"removed": removed}
            removed = len(self._history)
            self._history = []
            self.save()
            return {"removed": removed}

    def topology(self, local_node: Dict[str, Any]) -> Dict[str, Any]:
        remote_nodes = self.list_nodes()
        nodes = [dict(local_node, kind="local"), *[dict(node, kind="remote") for node in remote_nodes]]
        by_id = {node["id"]: node for node in remote_nodes}
        edges: List[Dict[str, Any]] = []
        seen_edges: set[tuple[str, str, str]] = set()
        virtual_nodes: List[Dict[str, Any]] = []

        def add_edge(edge: Dict[str, Any]) -> None:
            key = (str(edge["source"]), str(edge["target"]), str(edge.get("kind") or "cluster"))
            if key in seen_edges:
                return
            seen_edges.add(key)
            edges.append(edge)

        master_id = str(local_node.get("id", "local"))
        for node in remote_nodes:
            relay_id = str(node.get("relay_via") or "")
            role = str(node.get("role") or "").lower()
            if relay_id and relay_id in by_id:
                relay = by_id[relay_id]
                add_edge(
                    {
                        "source": master_id,
                        "target": relay_id,
                        "status": relay.get("status", "unknown"),
                        "transport": relay.get("transport", infer_transport(relay.get("base_url", ""))),
                        "kind": "cluster",
                    }
                )
                add_edge(
                    {
                        "source": relay_id,
                        "target": node["id"],
                        "status": node.get("status", "unknown"),
                        "transport": node.get("transport", infer_transport(node.get("base_url", ""))),
                        "kind": "relay",
                    }
                )
            elif role == "relay":
                add_edge(
                    {
                        "source": master_id,
                        "target": node["id"],
                        "status": node.get("status", "unknown"),
                        "transport": node.get("transport", infer_transport(node.get("base_url", ""))),
                        "kind": "cluster",
                    }
                )
                downstream_url = str(node.get("downstream_url") or "").strip()
                if downstream_url:
                    virtual_id = f"{node['id']}:downstream"
                    host = urlparse(downstream_url).netloc or "slave"
                    virtual_nodes.append(
                        {
                            "id": virtual_id,
                            "name": host,
                            "base_url": downstream_url,
                            "role": "slave",
                            "status": node.get("status", "unknown"),
                            "transport": infer_transport(downstream_url),
                            "kind": "downstream",
                        }
                    )
                    add_edge(
                        {
                            "source": node["id"],
                            "target": virtual_id,
                            "status": node.get("status", "unknown"),
                            "transport": infer_transport(downstream_url),
                            "kind": "relay",
                        }
                    )
            else:
                add_edge(
                    {
                        "source": master_id,
                        "target": node["id"],
                        "status": node.get("status", "unknown"),
                        "transport": node.get("transport", infer_transport(node.get("base_url", ""))),
                        "kind": "cluster",
                    }
                )
        nodes.extend(virtual_nodes)
        return {"nodes": nodes, "edges": edges, "generated_at": utc_now()}

    def _status_for_node(self, node: ClusterNode, *, timeout_seconds: float) -> Dict[str, Any]:
        if str(node.role or "").lower() == "relay":
            relay_health = self.remote_client.status(
                node.base_url,
                token=node.token,
                transport=node.transport,
                tls_no_verify=node.tls_no_verify,
                timeout=timeout_seconds,
            )
            slave_url = str(relay_health.get("slave_url") or "").strip()
            if not slave_url:
                return relay_health
            try:
                downstream = self.remote_client.relay_status(
                    node.base_url,
                    relay_token=node.token,
                    relay_transport=node.transport,
                    relay_tls_no_verify=node.tls_no_verify,
                    timeout=timeout_seconds,
                )
            except RemoteClientError as exc:
                relay_health["downstream_url"] = slave_url
                relay_health["downstream_error"] = str(exc)
                relay_health["status"] = "degraded"
                return relay_health
            merged = {**relay_health, "downstream": downstream, "downstream_url": slave_url}
            merged["status"] = str(
                downstream.get("status") or downstream.get("node_status") or relay_health.get("status") or "online"
            )
            merged["version"] = downstream.get("version") or downstream.get("framework_version") or relay_health.get("version")
            merged["sessions"] = list(downstream.get("sessions") or [])
            merged["sessions_count"] = int(
                downstream.get("sessions_count") or len(merged["sessions"])
            )
            return merged

        relay = self._relay_for(node)
        if relay is None:
            return self.remote_client.status(
                node.base_url,
                token=node.token,
                transport=node.transport,
                tls_no_verify=node.tls_no_verify,
                timeout=timeout_seconds,
            )
        return self.remote_client.relay_status(
            relay.base_url,
            relay_token=relay.token,
            relay_transport=relay.transport,
            relay_tls_no_verify=relay.tls_no_verify,
            target_url=node.base_url,
            target_token=node.token,
            target_tls_no_verify=node.tls_no_verify,
            timeout=timeout_seconds,
        )

    def _execute_for_node(self, node: ClusterNode, *, command: str, timeout_seconds: float) -> Dict[str, Any]:
        relay = self._relay_for(node)
        if relay is None:
            return self.remote_client.execute_command(
                node.base_url,
                token=node.token,
                transport=node.transport,
                command=command,
                tls_no_verify=node.tls_no_verify,
                timeout=timeout_seconds,
            )
        return self.remote_client.relay_command(
            relay.base_url,
            relay_token=relay.token,
            relay_transport=relay.transport,
            relay_tls_no_verify=relay.tls_no_verify,
            target_url=node.base_url,
            target_token=node.token,
            target_tls_no_verify=node.tls_no_verify,
            command=command,
            timeout=timeout_seconds,
        )

    def _relay_for(self, node: ClusterNode) -> Optional[ClusterNode]:
        if str(node.role or "").lower() == "relay" or not node.relay_via:
            return None
        with self._lock:
            relay = self._nodes.get(node.relay_via)
        if relay is None:
            raise RemoteClientError(f"Relay node not found: {node.relay_via}")
        if str(relay.role or "").lower() != "relay":
            raise RemoteClientError(f"Node {relay.name} is not role=relay")
        if not relay.enabled:
            raise RemoteClientError(f"Relay node {relay.name} is disabled")
        return relay

    def _select_nodes(
        self,
        *,
        target: str,
        target_ids: Optional[List[str]],
        include_disabled: bool,
    ) -> List[ClusterNode]:
        with self._lock:
            if target == "selected":
                ids = set(target_ids or [])
                nodes = [self._nodes[node_id] for node_id in ids if node_id in self._nodes]
            elif target and target != "all":
                node = self.get_node(target)
                nodes = [node]
            else:
                nodes = list(self._nodes.values())
        if not include_disabled:
            nodes = [node for node in nodes if node.enabled]
        return sorted(nodes, key=lambda item: item.name.lower())

    def _mark_node_ok(self, node_id: str, status: Dict[str, Any]) -> None:
        with self._lock:
            node = self._nodes[node_id]
            node.status = str(status.get("status") or status.get("node_status") or "online")
            node.last_seen = utc_now()
            node.last_error = None
            node.version = status.get("version") or status.get("framework_version") or node.version
            node.sessions_count = int(status.get("sessions_count") or len(status.get("sessions") or []))
            node.sessions = list(status.get("sessions") or [])
            downstream_url = str(status.get("downstream_url") or status.get("slave_url") or "").strip()
            if downstream_url:
                node.downstream_url = downstream_url
            node.updated_at = utc_now()
            if self._db is not None:
                self._db.mark_node_ok(node_id, status)
            self.save()

    def _mark_node_error(self, node_id: str, error: str) -> None:
        with self._lock:
            node = self._nodes[node_id]
            node.status = "offline"
            node.last_error = error[:500]
            node.updated_at = utc_now()
            if self._db is not None:
                self._db.mark_node_error(node_id, error)
            self.save()
