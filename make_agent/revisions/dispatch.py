"""Session snapshot of reviewed declarative skills for ToolHandler."""

import base64
import json
import re
from pathlib import Path

from make_agent.builtin_tools import ToolFailure

from .engine import Engine
from .store import Store, registry_path


class ManagedSkills:
    def __init__(self, skills_dir):
        self.directory = Path(skills_dir)
        self.store = Store()
        self.selected = self.store.active()

    def manifest(self, name, engine):
        selection = self.selected[name]
        if (
            self.store.active().get(name) != selection
            or (self.directory / name).exists()
            or (self.directory / name).is_symlink()
        ):
            raise ValueError(
                "Skill selection changed or conflicts with an existing skill"
            )
        manifest = self.store.verified(*selection, engine)
        if manifest["name"] != name:
            raise ValueError("Skill identity mismatch")
        return manifest

    def read(self, name):
        return (
            json.dumps(self.manifest(name, Engine()))
            + "\nUse apply DATA=<base64-encoded UTF-8 numeric CSV>"
        )

    def execute(self, name, command):
        engine = Engine()
        manifest = self.manifest(name, engine)
        match = re.fullmatch(r"apply DATA=([A-Za-z0-9+/=]{0,87384})", command)
        if not match:
            return ToolFailure("invalid_command")
        try:
            text = base64.b64decode(match[1], validate=True).decode()
        except ValueError:
            return ToolFailure("invalid_input")
        result = engine.run(manifest, text)
        return ToolFailure(result) if isinstance(result, str) else str(result)


def discover(skills_dir):
    if not registry_path().exists():
        return None
    return ManagedSkills(skills_dir)
