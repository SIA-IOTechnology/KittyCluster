#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
KittyCluster relay agent — standalone HTTP forwarder (stdlib only).

Run on an intermediate host reachable by your KittyCluster master.
The relay listens for the master on --lhost/--lport and forwards
to a KittySploit slave configured with --slave-url (or --slave-host/--slave-port).

Examples:
  python3 kittycluster_relay.py --lhost 0.0.0.0 --lport 6000 \\
      --api-key "relay-secret" --slave-host 10.0.0.5 --slave-port 5000 --slave-api-key "slave-secret"

  python3 kittycluster_relay.py --lport 6000 --api-key "relay-secret" \\
      --slave-url https://10.0.0.5:5000 --slave-api-key "slave-secret" --slave-tls-no-verify

Register in KittyCluster:
  Add a node with role "relay" → http://<relay-host>:6000 (token = --api-key).
  Commands sent to that relay are forwarded to the slave configured with --slave-host/--slave-port.
  Optionally register the slave separately and set "Relay via" for explicit multi-hop topology.
"""

from __future__ import annotations

import argparse
import json
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional
from urllib import error, request
from urllib.parse import urlparse, urlunparse
import http.client
import xmlrpc.client


VERSION = "1.1.0"
SERVICE = "kittycluster-relay"


@dataclass
class DefaultSlave:
    url: str
    token: str = ""
    tls_no_verify: bool = False


class RelayAgentError(RuntimeError):
    pass


def infer_transport(base_url: str) -> str:
    path = urlparse(str(base_url or "").rstrip("/")).path.lower()
    if path.endswith("/rpc2"):
        return "rpc"
    return "api"


def _clean_target_url(value: str) -> str:
    value = str(value or "").strip().rstrip("/")
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("target_url must be an absolute http(s) URL.")
    return value


class TargetClient:
    """Forward status/commands to an explicit KittySploit slave."""

    def status(
        self,
        base_url: str,
        *,
        token: str = "",
        tls_no_verify: bool = False,
        timeout: float = 8.0,
    ) -> Dict[str, Any]:
        if infer_transport(base_url) == "rpc":
            return self._rpc_status(base_url, token=token, tls_no_verify=tls_no_verify, timeout=timeout)
        return self._json_request(
            "GET",
            f"{base_url.rstrip('/')}/api/node/status",
            token=token,
            tls_no_verify=tls_no_verify,
            timeout=timeout,
        )

    def execute_command(
        self,
        base_url: str,
        *,
        token: str,
        command: str,
        tls_no_verify: bool = False,
        timeout: float = 30.0,
    ) -> Dict[str, Any]:
        if infer_transport(base_url) == "rpc":
            return self._rpc_execute_command(
                base_url,
                token=token,
                command=command,
                tls_no_verify=tls_no_verify,
                timeout=timeout,
            )
        return self._json_request(
            "POST",
            f"{base_url.rstrip('/')}/api/node/command",
            token=token,
            payload={"command": command, "timeout_seconds": timeout},
            tls_no_verify=tls_no_verify,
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
        context = None
        if str(url).lower().startswith("https://") and tls_no_verify:
            context = ssl._create_unverified_context()
        try:
            with request.urlopen(req, timeout=max(1.0, float(timeout)), context=context) as response:
                raw = response.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
                return json.loads(raw) if raw else {}
        except error.HTTPError as exc:
            detail = exc.read(8192).decode("utf-8", errors="replace")
            raise RelayAgentError(f"HTTP {exc.code} from {url}: {detail or exc.reason}") from exc
        except error.URLError as exc:
            raise RelayAgentError(f"Cannot reach {url}: {exc.reason}") from exc
        except TimeoutError as exc:
            raise RelayAgentError(f"Timeout while contacting {url}") from exc
        except json.JSONDecodeError as exc:
            raise RelayAgentError(f"Invalid JSON response from {url}") from exc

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
            raise RelayAgentError(f"RPC health failed for {base_url}: {exc}") from exc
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
        proxy = self._rpc_proxy(base_url, token=token, tls_no_verify=tls_no_verify, timeout=timeout)
        code = self._rpc_command_code(command)
        try:
            response = proxy.execute_interpreter(code, "kittycluster-relay")
        except Exception as exc:
            raise RelayAgentError(f"RPC command failed for {base_url}: {exc}") from exc
        if not isinstance(response, dict):
            raise RelayAgentError(f"Unexpected RPC response from {base_url}")
        output = str(response.get("output") or "")
        matches = re.findall(r"__KITTYCLUSTER_RESULT__=(\{.*\})", output)
        if not matches:
            return {
                "status": "failed",
                "command": command,
                "success": False,
                "stdout": output or None,
                "stderr": response.get("error"),
            }
        try:
            return json.loads(matches[-1])
        except json.JSONDecodeError as exc:
            raise RelayAgentError("Invalid RPC command payload") from exc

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
        transport = transport_cls(token=token, timeout=max(1.0, float(timeout)), tls_no_verify=tls_no_verify)
        return xmlrpc.client.ServerProxy(url, transport=transport, allow_none=True)

    @staticmethod
    def _rpc_endpoint(base_url: str) -> str:
        parsed = urlparse(str(base_url or "").rstrip("/"))
        path = parsed.path if parsed.path and parsed.path != "/" else "/RPC2"
        return urlunparse((parsed.scheme, parsed.netloc, path, "", "", ""))

    @staticmethod
    def _rpc_command_code(command: str) -> str:
        command_literal = repr(str(command or ""))
        return f"""
import contextlib, io, json, time
from interfaces.command_system.command_parser import split_command_line
_command_line = {command_literal}
_stdout, _stderr = io.StringIO(), io.StringIO()
_started = time.monotonic()
try:
    _parts = split_command_line(_command_line)
    if not _parts:
        _payload = {{"status": "error", "success": False, "command": _command_line, "error": "Empty command."}}
    else:
        from core.output_handler import OutputHandler
        from core.session import Session
        from interfaces.command_system.command_registry import CommandRegistry
        _registry = CommandRegistry(framework, Session(), OutputHandler())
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
        "status": "failed", "success": False, "command": _command_line,
        "stdout": _stdout.getvalue() or None,
        "stderr": (_stderr.getvalue() or "") + str(_exc),
        "elapsed_ms": round((time.monotonic() - _started) * 1000.0, 2),
    }}
print("__KITTYCLUSTER_RESULT__=" + json.dumps(_payload, sort_keys=True))
"""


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
        context = ssl._create_unverified_context() if self.tls_no_verify else None
        self._connection = host, http.client.HTTPSConnection(chost, timeout=self.timeout, context=context)
        return self._connection[1]


def _parse_target(
    payload: Dict[str, Any],
    *,
    default_timeout: float,
    default_slave: Optional[DefaultSlave] = None,
) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("relay payload must be an object.")
    try:
        timeout_value = max(1.0, float(payload.get("timeout_seconds", default_timeout)))
    except (TypeError, ValueError) as exc:
        raise ValueError("timeout_seconds must be a number.") from exc

    if default_slave is not None:
        token = default_slave.token or str(payload.get("target_token") or "")
        tls_no_verify = default_slave.tls_no_verify or bool(payload.get("target_tls_no_verify", False))
        return {
            "url": default_slave.url,
            "token": token,
            "tls_no_verify": tls_no_verify,
            "timeout": timeout_value,
        }

    target_url = _clean_target_url(str(payload.get("target_url") or ""))
    return {
        "url": target_url,
        "token": str(payload.get("target_token") or ""),
        "tls_no_verify": bool(payload.get("target_tls_no_verify", False)),
        "timeout": timeout_value,
    }


def resolve_default_slave(args: argparse.Namespace) -> Optional[DefaultSlave]:
    slave_url = str(getattr(args, "slave_url", "") or "").strip()
    if slave_url:
        return DefaultSlave(
            url=_clean_target_url(slave_url),
            token=str(getattr(args, "slave_api_key", "") or ""),
            tls_no_verify=bool(getattr(args, "slave_tls_no_verify", False)),
        )

    slave_host = str(getattr(args, "slave_host", "") or "").strip()
    if not slave_host:
        return None

    scheme = str(getattr(args, "slave_scheme", "") or "http").strip().lower()
    if scheme not in {"http", "https"}:
        raise ValueError("--slave-scheme must be http or https.")
    port = int(getattr(args, "slave_port", 0) or (443 if scheme == "https" else 5000))
    path = str(getattr(args, "slave_path", "") or "").strip()
    if bool(getattr(args, "slave_rpc", False)):
        path = "/RPC2"
    url = _clean_target_url(f"{scheme}://{slave_host}:{port}{path}")
    return DefaultSlave(
        url=url,
        token=str(getattr(args, "slave_api_key", "") or ""),
        tls_no_verify=bool(getattr(args, "slave_tls_no_verify", False)),
    )


def _generate_self_signed_cert(cert_path: str, key_path: str, *, common_name: str) -> None:
    if shutil.which("openssl") is None:
        raise RuntimeError("openssl not found; provide --ssl-cert and --ssl-key manually.")
    subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "rsa:4096",
            "-keyout", key_path, "-out", cert_path,
            "-days", "365", "-nodes", "-subj", f"/CN={common_name}",
        ],
        check=True,
        capture_output=True,
        text=True,
    )


def build_handler(api_key: str, client: TargetClient, default_slave: Optional[DefaultSlave] = None):
    host_name = socket.gethostname()

    class RelayHandler(BaseHTTPRequestHandler):
        server_version = f"{SERVICE}/{VERSION}"

        def log_message(self, fmt: str, *args) -> None:
            sys.stderr.write("[kittycluster-relay] %s - %s\n" % (self.address_string(), fmt % args))

        def _authorized(self) -> bool:
            if not api_key:
                return False
            candidates = []
            for header_name in ("X-API-Key", "x-api-key", "Authorization", "authorization"):
                value = self.headers.get(header_name)
                if not value:
                    continue
                if header_name.lower() == "authorization":
                    if value.lower().startswith("bearer "):
                        candidates.append(value[7:].strip())
                else:
                    candidates.append(str(value).strip())
            return any(secrets.compare_digest(candidate, api_key) for candidate in candidates if candidate)

        def _unauthorized_response(self) -> None:
            self._json_response(
                {
                    "error": "Unauthorized",
                    "hint": "Set the KittyCluster relay node token to the same value as --api-key on kittycluster_relay.py",
                },
                401,
            )

        def _json_response(self, payload: Dict[str, Any], status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8", errors="replace") if length else ""
            if not raw:
                return {}
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("JSON body must be an object.")
            return data

        def do_GET(self) -> None:
            if not self._authorized():
                self._unauthorized_response()
                return
            if self.path.rstrip("/") == "/api/node/status":
                payload = {
                    "status": "online",
                    "node_status": "online",
                    "role": "relay",
                    "service": SERVICE,
                    "version": VERSION,
                    "name": host_name,
                }
                if default_slave is not None:
                    payload["slave_url"] = default_slave.url
                self._json_response(payload)
                return
            if self.path.rstrip("/") == "/api/health":
                self._json_response({"status": "healthy", "service": SERVICE, "version": VERSION})
                return
            self._json_response({"error": "Not found"}, 404)

        def do_POST(self) -> None:
            if not self._authorized():
                self._unauthorized_response()
                return
            path = self.path.rstrip("/")
            try:
                payload = self._read_json()
                if path == "/api/relay/status":
                    target = _parse_target(payload, default_timeout=8.0, default_slave=default_slave)
                    result = client.status(
                        target["url"],
                        token=target["token"],
                        tls_no_verify=target["tls_no_verify"],
                        timeout=target["timeout"],
                    )
                    self._json_response(result)
                    return
                if path in {"/api/relay/command", "/api/node/command"}:
                    target = _parse_target(payload, default_timeout=30.0, default_slave=default_slave)
                    command = str(payload.get("command") or "").strip()
                    if not command:
                        raise ValueError("command is required.")
                    if path == "/api/node/command" and default_slave is None:
                        self._json_response(
                            {
                                "error": "Relay nodes do not execute commands directly.",
                                "hint": "Configure --slave-url or --slave-host/--slave-port, or target the slave node in KittyCluster.",
                            },
                            400,
                        )
                        return
                    result = client.execute_command(
                        target["url"],
                        token=target["token"],
                        command=command,
                        tls_no_verify=target["tls_no_verify"],
                        timeout=target["timeout"],
                    )
                    self._json_response(result)
                    return
                self._json_response({"error": "Not found"}, 404)
            except ValueError as exc:
                self._json_response({"error": str(exc)}, 400)
            except RelayAgentError as exc:
                self._json_response({"error": str(exc)}, 502)
            except json.JSONDecodeError:
                self._json_response({"error": "Invalid JSON body."}, 400)

    return RelayHandler


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="KittyCluster standalone relay agent",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "The relay listens for KittyCluster on --lhost/--lport.\n"
            "Configure the KittySploit slave with --slave-url or --slave-host/--slave-port.\n"
            "Use a different --api-key than --slave-api-key when possible."
        ),
    )
    listen = parser.add_argument_group("Listen (KittyCluster master connects here)")
    listen.add_argument("--lhost", default="0.0.0.0", help="Bind address (default: 0.0.0.0)")
    listen.add_argument("--lport", type=int, default=8777, help="Listen port (default: 8777)")
    listen.add_argument("--api-key", required=True, help="Token KittyCluster uses to talk to this relay")

    slave = parser.add_argument_group("Slave (KittySploit node behind this relay)")
    slave.add_argument("--slave-url", help="Full slave URL, e.g. http://10.0.0.5:5000 or https://host:8888/RPC2")
    slave.add_argument("--slave-host", help="Slave host (alternative to --slave-url)")
    slave.add_argument("--slave-port", type=int, default=5000, help="Slave port when using --slave-host (default: 5000)")
    slave.add_argument("--slave-scheme", choices=("http", "https"), default="http", help="Slave scheme (default: http)")
    slave.add_argument("--slave-path", default="", help="Optional path suffix, e.g. /RPC2")
    slave.add_argument("--slave-rpc", action="store_true", help="Shortcut for --slave-path /RPC2")
    slave.add_argument("--slave-api-key", help="Token the relay uses to talk to the slave (--api-key on kittyconsole)")
    slave.add_argument("--slave-tls-no-verify", action="store_true", help="Disable TLS verification for HTTPS slaves")

    tls = parser.add_argument_group("TLS (listen side)")
    tls.add_argument("--ssl", action="store_true", help="Enable HTTPS on the listen port")
    tls.add_argument("--ssl-generate", action="store_true", help="Generate a self-signed cert (requires openssl)")
    tls.add_argument("--ssl-cert", help="TLS certificate PEM path")
    tls.add_argument("--ssl-key", help="TLS private key PEM path")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    api_key = str(args.api_key or "").strip()
    if not api_key:
        print("error: --api-key is required", file=sys.stderr)
        return 1

    try:
        default_slave = resolve_default_slave(args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    ssl_context = None
    scheme = "http"
    if args.ssl or args.ssl_generate:
        cert_path = args.ssl_cert
        key_path = args.ssl_key
        if args.ssl_generate:
            cert_path = cert_path or "kittycluster_relay.crt"
            key_path = key_path or "kittycluster_relay.key"
            cn = socket.gethostname() or "localhost"
            _generate_self_signed_cert(cert_path, key_path, common_name=cn)
            print(f"[kittycluster-relay] generated cert: {cert_path}", file=sys.stderr)
            print(f"[kittycluster-relay] generated key:  {key_path}", file=sys.stderr)
        if not cert_path or not key_path:
            print("error: --ssl requires --ssl-cert and --ssl-key (or --ssl-generate)", file=sys.stderr)
            return 1
        ssl_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ssl_context.minimum_version = ssl.TLSVersion.TLSv1_2
        ssl_context.load_cert_chain(certfile=cert_path, keyfile=key_path)
        scheme = "https"

    client = TargetClient()
    handler = build_handler(api_key, client, default_slave=default_slave)
    listen_host = str(args.lhost)
    listen_port = int(args.lport)
    httpd = ThreadingHTTPServer((listen_host, listen_port), handler)
    if ssl_context is not None:
        httpd.socket = ssl_context.wrap_socket(httpd.socket, server_side=True)

    display_host = "127.0.0.1" if listen_host in {"0.0.0.0", "::"} else listen_host
    listen_url = f"{scheme}://{display_host}:{listen_port}"

    print(f"[kittycluster-relay] listening for master on {listen_host}:{listen_port} ({scheme})", file=sys.stderr)
    if default_slave is not None:
        print(f"[kittycluster-relay] forwarding to slave {default_slave.url}", file=sys.stderr)
    else:
        print("[kittycluster-relay] no --slave-url configured; expects target_url in each relay request", file=sys.stderr)
    print(f"[kittycluster-relay] register in KittyCluster as role=relay → {listen_url}", file=sys.stderr)
    print("[kittycluster-relay] Ctrl+C to stop", file=sys.stderr)

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[kittycluster-relay] stopped", file=sys.stderr)
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
