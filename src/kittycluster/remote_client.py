"""Remote clients used by the kittyCluster hub to contact nodes."""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from urllib import error, request
from urllib.parse import urlparse, urlunparse
import http.client
import json
import re
import ssl
import xmlrpc.client

from .command_executor import classify_command


class RemoteClientError(RuntimeError):
    """Raised when a remote KittySploit node cannot be reached or parsed."""


def infer_transport(base_url: str) -> str:
    """Pick API or XML-RPC from the node URL (e.g. /RPC2 -> rpc)."""
    path = urlparse(str(base_url or "").rstrip("/")).path.lower()
    if path.endswith("/rpc2"):
        return "rpc"
    return "api"


class RemoteClient:
    def __init__(self, *, tls_no_verify: bool = False):
        # Per-call TLS flags are preferred; this default keeps direct calls simple.
        self.tls_no_verify = bool(tls_no_verify)

    def _tls_no_verify(self, override: Optional[bool]) -> bool:
        return self.tls_no_verify if override is None else bool(override)

    def status(
        self,
        base_url: str,
        *,
        token: str = "",
        transport: Optional[str] = None,
        tls_no_verify: Optional[bool] = None,
        timeout: float = 8.0,
    ) -> Dict[str, Any]:
        verify_disabled = self._tls_no_verify(tls_no_verify)
        mode = transport or infer_transport(base_url)
        if mode == "rpc":
            return self._rpc_status(base_url, token=token, tls_no_verify=verify_disabled, timeout=timeout)
        return self._json_request(
            "GET",
            f"{base_url.rstrip('/')}/api/node/status",
            token=token,
            tls_no_verify=verify_disabled,
            timeout=timeout,
        )

    def execute_command(
        self,
        base_url: str,
        *,
        token: str,
        transport: Optional[str] = None,
        command: str,
        tls_no_verify: Optional[bool] = None,
        timeout: float = 30.0,
    ) -> Dict[str, Any]:
        verify_disabled = self._tls_no_verify(tls_no_verify)
        mode = transport or infer_transport(base_url)
        if mode == "rpc":
            return self._rpc_execute_command(
                base_url,
                token=token,
                command=command,
                tls_no_verify=verify_disabled,
                timeout=timeout,
            )
        payload = {
            "command": command,
            "timeout_seconds": timeout,
        }
        return self._json_request(
            "POST",
            f"{base_url.rstrip('/')}/api/node/command",
            token=token,
            payload=payload,
            tls_no_verify=verify_disabled,
            timeout=timeout,
        )

    def relay_status(
        self,
        relay_url: str,
        *,
        relay_token: str = "",
        relay_transport: Optional[str] = None,
        relay_tls_no_verify: bool = False,
        target_url: str = "",
        target_token: str = "",
        target_tls_no_verify: bool = False,
        timeout: float = 8.0,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "timeout_seconds": timeout,
        }
        if target_url:
            payload["target_url"] = target_url
            payload["target_token"] = target_token
            payload["target_tls_no_verify"] = bool(target_tls_no_verify)
        mode = relay_transport or infer_transport(relay_url)
        if mode == "rpc":
            proxy = self._rpc_proxy(
                relay_url,
                token=relay_token,
                tls_no_verify=relay_tls_no_verify,
                timeout=timeout,
            )
            try:
                response = proxy.relay_status(payload)
            except Exception as exc:
                raise RemoteClientError(f"RPC relay status failed for {relay_url}: {exc}") from exc
            if not isinstance(response, dict):
                raise RemoteClientError(f"Unexpected RPC relay status response from {relay_url}")
            return response
        return self._json_request(
            "POST",
            f"{relay_url.rstrip('/')}/api/relay/status",
            token=relay_token,
            payload=payload,
            tls_no_verify=relay_tls_no_verify,
            timeout=timeout,
        )

    def relay_command(
        self,
        relay_url: str,
        *,
        relay_token: str = "",
        relay_transport: Optional[str] = None,
        relay_tls_no_verify: bool = False,
        target_url: str = "",
        target_token: str = "",
        target_tls_no_verify: bool = False,
        command: str,
        timeout: float = 30.0,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "timeout_seconds": timeout,
            "command": command,
        }
        if target_url:
            payload["target_url"] = target_url
            payload["target_token"] = target_token
            payload["target_tls_no_verify"] = bool(target_tls_no_verify)
        mode = relay_transport or infer_transport(relay_url)
        if mode == "rpc":
            proxy = self._rpc_proxy(
                relay_url,
                token=relay_token,
                tls_no_verify=relay_tls_no_verify,
                timeout=timeout,
            )
            try:
                response = proxy.relay_command(payload)
            except Exception as exc:
                raise RemoteClientError(f"RPC relay command failed for {relay_url}: {exc}") from exc
            if not isinstance(response, dict):
                raise RemoteClientError(f"Unexpected RPC relay command response from {relay_url}")
            return response
        return self._json_request(
            "POST",
            f"{relay_url.rstrip('/')}/api/relay/command",
            token=relay_token,
            payload=payload,
            tls_no_verify=relay_tls_no_verify,
            timeout=timeout,
        )

    def _json_request(
        self,
        method: str,
        url: str,
        *,
        token: str = "",
        payload: Optional[Dict[str, Any]] = None,
        tls_no_verify: bool = False,
        timeout: float = 8.0,
    ) -> Dict[str, Any]:
        body = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = f"Bearer {token}"
            headers["X-API-Key"] = token

        req = request.Request(url, data=body, headers=headers, method=method.upper())
        ctx = None
        if str(url).lower().startswith("https://") and tls_no_verify:
            ctx = ssl._create_unverified_context()
        try:
            with request.urlopen(req, timeout=max(1.0, float(timeout)), context=ctx) as response:
                raw = response.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
                if not raw:
                    return {}
                return json.loads(raw)
        except error.HTTPError as exc:
            detail = exc.read(8192).decode("utf-8", errors="replace")
            raise RemoteClientError(f"HTTP {exc.code} from {url}: {detail or exc.reason}") from exc
        except error.URLError as exc:
            raise RemoteClientError(f"Cannot reach {url}: {exc.reason}") from exc
        except TimeoutError as exc:
            raise RemoteClientError(f"Timeout while contacting {url}") from exc
        except json.JSONDecodeError as exc:
            raise RemoteClientError(f"Invalid JSON response from {url}") from exc
        except Exception as exc:
            raise RemoteClientError(f"Remote request failed for {url}: {exc}") from exc

    def _rpc_status(
        self,
        base_url: str,
        *,
        token: str = "",
        tls_no_verify: bool = False,
        timeout: float = 8.0,
    ) -> Dict[str, Any]:
        proxy = self._rpc_proxy(base_url, token=token, tls_no_verify=tls_no_verify, timeout=timeout)
        try:
            health = proxy.health(True)
        except Exception as exc:
            raise RemoteClientError(f"RPC health failed for {base_url}: {exc}") from exc
        status = str(health.get("status") or "").lower()
        sessions: List[Dict[str, Any]] = []
        try:
            raw_sessions = proxy.get_sessions()
            if isinstance(raw_sessions, list):
                sessions = [item for item in raw_sessions if isinstance(item, dict)]
        except Exception:
            sessions = []
        return {
            "status": "online" if status in {"healthy", "ok", "online"} else status or "unknown",
            "version": health.get("version"),
            "service": health.get("service", "kittysploit-rpc"),
            "runtime_kernel": health.get("runtime_kernel"),
            "interpreter": health.get("interpreter"),
            "sessions_count": len(sessions),
            "sessions": sessions,
            "raw": health,
        }

    def _rpc_execute_command(
        self,
        base_url: str,
        *,
        token: str,
        command: str,
        tls_no_verify: bool = False,
        timeout: float = 30.0,
    ) -> Dict[str, Any]:
        safety = classify_command(command)
        if safety["safety"] == "blocked":
            return {"status": "blocked", "command": command, "success": False, "safety": safety}

        proxy = self._rpc_proxy(base_url, token=token, tls_no_verify=tls_no_verify, timeout=timeout)
        code = self._rpc_command_code(command)
        try:
            response = proxy.execute_interpreter(code, "kittycluster")
        except Exception as exc:
            raise RemoteClientError(f"RPC command failed for {base_url}: {exc}") from exc
        if not isinstance(response, dict):
            raise RemoteClientError(f"Unexpected RPC response from {base_url}")
        if response.get("error") and not response.get("output"):
            return {
                "status": "failed",
                "command": command,
                "success": False,
                "stderr": response.get("error"),
                "safety": safety,
            }
        return self._parse_rpc_command_response(command, response, safety)

    def _rpc_proxy(
        self,
        base_url: str,
        *,
        token: str = "",
        tls_no_verify: bool = False,
        timeout: float = 8.0,
    ) -> xmlrpc.client.ServerProxy:
        url = self._rpc_endpoint(base_url)
        parsed = urlparse(url)
        transport_cls = _HttpsAuthTransport if parsed.scheme == "https" else _HttpAuthTransport
        transport = transport_cls(
            token=token,
            timeout=max(1.0, float(timeout)),
            tls_no_verify=bool(tls_no_verify),
        )
        return xmlrpc.client.ServerProxy(url, transport=transport, allow_none=True)

    @staticmethod
    def _rpc_endpoint(base_url: str) -> str:
        parsed = urlparse(str(base_url or "").rstrip("/"))
        path = parsed.path
        if not path or path == "/":
            path = "/RPC2"
        return urlunparse((parsed.scheme, parsed.netloc, path, "", "", ""))

    @staticmethod
    def _rpc_command_code(command: str) -> str:
        command_literal = repr(str(command or ""))
        return f"""
import contextlib
import io
import json
import time
from interfaces.command_system.command_parser import split_command_line

_command_line = {command_literal}
_stdout = io.StringIO()
_stderr = io.StringIO()
_started = time.monotonic()
try:
    _parts = split_command_line(_command_line)
    if not _parts:
        _payload = {{"status": "error", "success": False, "command": _command_line, "error": "Empty command."}}
    else:
        _registry = globals().get("_kittycluster_command_registry")
        if _registry is None:
            from core.output_handler import OutputHandler
            from core.session import Session
            from interfaces.command_system.command_registry import CommandRegistry
            _registry = CommandRegistry(framework, Session(), OutputHandler())
            globals()["_kittycluster_command_registry"] = _registry
        with contextlib.redirect_stdout(_stdout), contextlib.redirect_stderr(_stderr):
            _success = bool(_registry.execute_command(_parts[0], _parts[1:], framework=framework))
        _payload = {{
            "status": "ok" if _success else "failed",
            "success": _success,
            "command": _command_line,
            "stdout": _stdout.getvalue() or None,
            "stderr": _stderr.getvalue() or None,
            "elapsed_ms": round((time.monotonic() - _started) * 1000.0, 2),
        }}
except Exception as _exc:
    _payload = {{
        "status": "failed",
        "success": False,
        "command": _command_line,
        "stdout": _stdout.getvalue() or None,
        "stderr": (_stderr.getvalue() or "") + str(_exc),
        "elapsed_ms": round((time.monotonic() - _started) * 1000.0, 2),
    }}
print("__KITTYCLUSTER_RESULT__=" + json.dumps(_payload, sort_keys=True))
"""

    @staticmethod
    def _parse_rpc_command_response(command: str, response: Dict[str, Any], safety: Dict[str, Any]) -> Dict[str, Any]:
        output = str(response.get("output") or "")
        matches = re.findall(r"__KITTYCLUSTER_RESULT__=(\{.*\})", output)
        if not matches:
            return {
                "status": "failed",
                "command": command,
                "success": False,
                "stdout": output or None,
                "stderr": response.get("error"),
                "safety": safety,
            }
        try:
            payload = json.loads(matches[-1])
        except json.JSONDecodeError as exc:
            raise RemoteClientError("Invalid RPC command payload") from exc
        payload["safety"] = safety
        return payload


class _HttpAuthTransport(xmlrpc.client.Transport):
    def __init__(self, *, token: str = "", timeout: float = 8.0, tls_no_verify: bool = False):
        super().__init__()
        self.token = token
        self.timeout = timeout
        self.tls_no_verify = bool(tls_no_verify)

    def make_connection(self, host):
        if self._connection and host == self._connection[0]:
            return self._connection[1]
        chost, self._extra_headers, _x509 = self.get_host_info(host)
        self._connection = host, http.client.HTTPConnection(chost, timeout=self.timeout)
        return self._connection[1]

    def send_headers(self, connection, headers):
        headers = list(headers)
        if self.token:
            headers.append(("Authorization", f"Bearer {self.token}"))
            headers.append(("X-API-Key", self.token))
        super().send_headers(connection, headers)


class _HttpsAuthTransport(_HttpAuthTransport, xmlrpc.client.SafeTransport):
    def make_connection(self, host):
        if self._connection and host == self._connection[0]:
            return self._connection[1]
        chost, self._extra_headers, _x509 = self.get_host_info(host)
        ctx = None
        if self.tls_no_verify:
            ctx = ssl._create_unverified_context()
        self._connection = host, http.client.HTTPSConnection(chost, timeout=self.timeout, context=ctx)
        return self._connection[1]
