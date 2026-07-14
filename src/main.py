#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""kittyCluster marketplace entry point."""

from __future__ import annotations

import argparse
import os
import socket
import sys
import uuid
from pathlib import Path


def _extension_base() -> Path:
    base = globals().get("__extension_base__")
    if base:
        return Path(base)
    return Path(__file__).resolve().parent.parent


def find_framework_root(start: Path | None = None) -> Path:
    env_home = os.environ.get("KITTYSPLOIT_HOME")
    if env_home:
        candidate = Path(env_home).resolve()
        if (candidate / "core").is_dir():
            return candidate

    search_from = (start or _extension_base()).resolve()
    for directory in (search_from, *search_from.parents):
        if (directory / "core").is_dir() and (directory / "core" / "framework").is_dir():
            return directory

    raise FileNotFoundError(
        "KittySploit framework root not found. Set KITTYSPLOIT_HOME or install KittySploit."
    )


def setup_paths() -> tuple[Path, Path]:
    ext_base = _extension_base()
    framework_root = find_framework_root(ext_base)
    for path in (framework_root, ext_base, ext_base / "src"):
        path_str = str(path)
        if path.exists() and path_str not in sys.path:
            sys.path.insert(0, path_str)
    return ext_base, framework_root


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="kittyCluster control plane")
    parser.add_argument("--framework-path", type=str, default=None, help="Framework root directory")
    parser.add_argument("--api-port", type=int, default=8668, help="UI/API port (default: 8668)")
    parser.add_argument("--api-host", type=str, default="127.0.0.1", help="UI/API bind address")
    parser.add_argument("--state-dir", type=str, default=None, help="State directory for nodes and history")
    parser.add_argument("--node-id", type=str, default=os.environ.get("KITTYCLUSTER_NODE_ID", ""))
    parser.add_argument("--node-name", type=str, default=os.environ.get("KITTYCLUSTER_NODE_NAME", socket.gethostname()))
    parser.add_argument("--node-role", type=str, default=os.environ.get("KITTYCLUSTER_NODE_ROLE", "master"))
    parser.add_argument("--node-lat", type=float, default=None)
    parser.add_argument("--node-lng", type=float, default=None)
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose mode")
    return parser.parse_args()


def _state_file(framework_root: Path, args: argparse.Namespace) -> Path:
    state_dir = args.state_dir or os.environ.get("KITTYCLUSTER_STATE_DIR")
    if state_dir:
        base = Path(state_dir).expanduser().resolve()
    else:
        base = framework_root / "data" / "kittycluster"
    return base / "cluster_state.json"


def _run() -> int:
    args = _parse_args()
    ext_base, framework_root = setup_paths()

    if args.framework_path:
        framework_root = Path(args.framework_path).expanduser().resolve()
        path_str = str(framework_root)
        if path_str not in sys.path:
            sys.path.insert(0, path_str)

    from core.output_handler import print_error, print_info, print_success, print_warning
    from core.utils.venv_helper import ensure_venv

    ensure_venv(str(framework_root))

    try:
        import uvicorn
    except ImportError:
        print_error("uvicorn is not installed!")
        print_info("Install it with: pip install uvicorn")
        return 1

    try:
        from fastapi import FastAPI  # noqa: F401
    except ImportError:
        print_error("fastapi is not installed!")
        print_info("Install it with: pip install fastapi")
        return 1

    from core.framework.framework import Framework
    from kittycluster.api import app, configure_runtime
    from kittycluster.cluster_manager import ClusterManager
    from kittycluster.command_executor import LocalCommandExecutor, NodeProfile

    print_success("=" * 60)
    print_success("kittyCluster")
    print_success("=" * 60)

    try:
        if args.verbose:
            print_info("Initializing framework...")
        framework = Framework(clean_sessions=False)
        if not framework.check_charter_acceptance():
            print_info("First startup of KittySploit")
            if not framework.prompt_charter_acceptance():
                print_error("Charter not accepted. Stopping.")
                return 1
        if not framework.is_encryption_initialized():
            print_info("Setting up encryption...")
            if not framework.initialize_encryption():
                print_error("Failed to initialize encryption.")
                return 1
        elif not framework.load_encryption():
            print_error("Failed to load encryption. Database remains locked.")
            return 1

        state_path = _state_file(framework_root, args)
        manager = ClusterManager(state_path, framework=framework)
        executor = LocalCommandExecutor(framework, enabled=False)
        profile = NodeProfile(
            id=args.node_id or uuid.uuid5(uuid.NAMESPACE_DNS, f"kittycluster:{socket.gethostname()}").hex,
            name=args.node_name,
            role=args.node_role,
            latitude=args.node_lat,
            longitude=args.node_lng,
        )
        configure_runtime(
            manager=manager,
            executor=executor,
            profile=profile,
        )

        print_success(f"State: {state_path}")
        print_info(f"Web interface: http://{args.api_host}:{args.api_port}")
        print_info("Press Ctrl+C to stop")
        print_success("=" * 60)

        uvicorn.run(
            app,
            host=args.api_host,
            port=args.api_port,
            log_level="info" if args.verbose else "warning",
        )
    except KeyboardInterrupt:
        print_info("\nStopping server...")
    except Exception as exc:
        print_error(f"Error: {exc}")
        if args.verbose:
            import traceback

            traceback.print_exc()
        return 1

    print_success("kittyCluster stopped.")
    return 0


def main() -> int:
    setup_paths()
    return _run()


if __name__ == "__main__":
    sys.exit(main())
