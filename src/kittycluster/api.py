"""FastAPI routes for kittyCluster."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
import json
import secrets

from .cluster_manager import ClusterManager
from .command_executor import LocalCommandExecutor, NodeProfile, classify_command


app = FastAPI(title="kittyCluster")
router = APIRouter()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_manager: ClusterManager | None = None
_executor: LocalCommandExecutor | None = None
_profile: NodeProfile | None = None


def configure_runtime(
    *,
    manager: ClusterManager,
    executor: LocalCommandExecutor,
    profile: NodeProfile,
) -> None:
    global _manager, _executor, _profile
    _manager = manager
    _executor = executor
    _profile = profile


def _require_manager() -> ClusterManager:
    if _manager is None:
        raise HTTPException(status_code=503, detail="kittyCluster manager is not ready.")
    return _manager


def _require_executor() -> LocalCommandExecutor:
    if _executor is None:
        raise HTTPException(status_code=503, detail="kittyCluster executor is not ready.")
    return _executor


def _require_profile() -> NodeProfile:
    if _profile is None:
        raise HTTPException(status_code=503, detail="kittyCluster node profile is not ready.")
    return _profile


@router.get("/api/config")
def get_config(request: Request) -> Dict[str, Any]:
    profile = _require_profile()
    executor = _require_executor()
    return {
        "api_base": str(request.base_url).rstrip("/") + "/api",
        "node": executor.status(profile),
    }


@router.get("/api/nodes")
def list_nodes() -> Dict[str, Any]:
    return {"nodes": _require_manager().list_nodes()}


@router.post("/api/nodes")
async def create_node(request: Request) -> Dict[str, Any]:
    data = await request.json()
    try:
        node = _require_manager().upsert_node(data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"node": node}


@router.patch("/api/nodes/{node_id}")
async def update_node(node_id: str, request: Request) -> Dict[str, Any]:
    data = await request.json()
    try:
        node = _require_manager().upsert_node(data, node_id=node_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"node": node}


@router.delete("/api/nodes/{node_id}")
def delete_node(node_id: str) -> Dict[str, Any]:
    try:
        return {"node": _require_manager().delete_node(node_id)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/nodes/{node_id}/ping")
async def ping_node(node_id: str, request: Request) -> Dict[str, Any]:
    data = await _optional_json(request)
    timeout = float(data.get("timeout_seconds") or 8.0)
    try:
        return _require_manager().ping_node(node_id, timeout_seconds=timeout)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/nodes/ping-all")
async def ping_all(request: Request) -> Dict[str, Any]:
    data = await _optional_json(request)
    timeout = float(data.get("timeout_seconds") or 8.0)
    return {"results": _require_manager().ping_all(timeout_seconds=timeout)}


@router.get("/api/topology")
def topology() -> Dict[str, Any]:
    profile = _require_profile()
    executor = _require_executor()
    return _require_manager().topology(executor.status(profile))


@router.post("/api/commands/classify")
async def classify(request: Request) -> Dict[str, Any]:
    data = await request.json()
    return classify_command(str(data.get("command") or ""))


@router.post("/api/commands")
async def dispatch_command(request: Request) -> Dict[str, Any]:
    data = await request.json()
    try:
        record = _require_manager().dispatch_command(
            str(data.get("command") or ""),
            target=str(data.get("target") or "all"),
            target_ids=list(data.get("target_ids") or []),
            include_disabled=bool(data.get("include_disabled", False)),
            timeout_seconds=float(data.get("timeout_seconds") or 30.0),
        )
        return record
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/history")
def command_history(limit: int = 50) -> Dict[str, Any]:
    return {"history": _require_manager().history(limit=limit)}


@router.delete("/api/history")
def clear_command_history() -> Dict[str, Any]:
    return _require_manager().clear_history()


@router.get("/kittycluster-config.js")
def client_config(request: Request) -> Response:
    base = str(request.base_url).rstrip("/")
    body = f"window.__KITTYCLUSTER_API_BASE__={json.dumps(base + '/api')};"
    return Response(
        content=body,
        media_type="application/javascript",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/logo.png")
def get_logo() -> FileResponse:
    logo_path = _shared_img_dir() / "logo.png"
    if logo_path.exists():
        return FileResponse(logo_path, media_type="image/png")
    raise HTTPException(status_code=404, detail="Logo not found")


@router.get("/favicon.ico")
def get_favicon() -> FileResponse:
    favicon_path = _shared_img_dir() / "favicon.ico"
    if favicon_path.exists():
        return FileResponse(favicon_path, media_type="image/x-icon")
    raise HTTPException(status_code=404, detail="Favicon not found")


@router.get("/api/relay/agent")
def download_relay_agent() -> FileResponse:
    """Download the standalone KittyCluster relay script (stdlib only)."""
    agent_path = Path(__file__).resolve().parent / "standalone_relay.py"
    if not agent_path.is_file():
        raise HTTPException(status_code=404, detail="Relay agent script not found.")
    return FileResponse(
        agent_path,
        media_type="text/x-python",
        filename="kittycluster_relay.py",
        headers={"Cache-Control": "no-store"},
    )


async def _optional_json(request: Request) -> Dict[str, Any]:
    try:
        return await request.json()
    except Exception:
        return {}


def _shared_img_dir() -> Path:
    try:
        from ._paths import shared_static_img_dir

        return shared_static_img_dir()
    except Exception:
        return Path(__file__).resolve().parent / "static"


app.include_router(router)

static_dir = Path(__file__).resolve().parent / "static"
if static_dir.exists():
    static_app = StaticFiles(directory=str(static_dir), html=True)

    @app.middleware("http")
    async def _kittycluster_static_cache(request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        if path.endswith((".js", ".css", ".html")) or path in {"/", "/index.html"}:
            response.headers["Cache-Control"] = "no-store"
        return response

    app.mount("/", static_app, name="static")
