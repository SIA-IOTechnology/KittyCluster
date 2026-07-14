"""Local KittySploit command execution for a controlled kittyCluster node."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict

from interfaces.node_command_service import NodeCommandService, classify_command


@dataclass
class NodeProfile:
    id: str
    name: str
    role: str = "master"
    latitude: float | None = None
    longitude: float | None = None


class LocalCommandExecutor:
    def __init__(self, framework: Any, *, enabled: bool = False):
        self.framework = framework
        self.enabled = bool(enabled)
        self._service = NodeCommandService(framework, enabled=self.enabled)

    def status(self, profile: NodeProfile) -> Dict[str, Any]:
        payload = self._service.status()
        payload.update(
            {
                "id": profile.id,
                "name": profile.name,
                "role": profile.role,
                "latitude": profile.latitude,
                "longitude": profile.longitude,
            }
        )
        return payload

    def execute(self, command_line: str) -> Dict[str, Any]:
        self._service.enabled = self.enabled
        return self._service.execute(command_line)
