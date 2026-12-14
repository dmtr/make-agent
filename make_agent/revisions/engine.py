"""Interpret only a fixed declarative grammar; launch the trusted worker from pinned bytes."""

import ctypes
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path


WORKER_DIGEST = "b6acec729a3beb1dc6facc771b24112f21336bce523c7faac58ed8c0c555281b"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def identity(value):
    return digest(canonical(value).encode())


def validate(manifest):
    if not isinstance(manifest, dict) or set(manifest) != {
        "name",
        "operation",
        "header",
    }:
        raise ValueError("Expected exactly name, operation and header")
    if not isinstance(manifest["name"], str) or not re.fullmatch(
        r"csv-[a-z][a-z0-9-]{0,48}", manifest["name"]
    ):
        raise ValueError("Use a csv- prefixed lowercase skill name")
    if (
        manifest["operation"] not in ("count", "sum", "count_positive")
        or type(manifest["header"]) is not bool
    ):
        raise ValueError("Unsupported operation or header setting")


def interpreter_digest(executable):
    """Bind both the launcher and the image supplying the CPython runtime on POSIX."""

    class ImageInfo(ctypes.Structure):
        _fields_ = [
            ("filename", ctypes.c_char_p),
            ("base", ctypes.c_void_p),
            ("symbol", ctypes.c_char_p),
            ("address", ctypes.c_void_p),
        ]

    info = ImageInfo()
    resolver = getattr(ctypes.CDLL(None), "dladdr", None)
    if (
        resolver is None
        or not resolver(
            ctypes.cast(ctypes.pythonapi.Py_GetVersion, ctypes.c_void_p),
            ctypes.byref(info),
        )
        or not info.filename
    ):
        raise ValueError("Cannot identify the loaded Python runtime")
    runtime = Path(info.filename.decode()).resolve()
    images = [digest(executable.read_bytes())]
    if runtime != executable:
        images.append(digest(runtime.read_bytes()))
    return images


class Engine:
    def __init__(self):
        worker = Path(__file__).with_name("worker.py")
        if worker.is_symlink():
            raise ValueError("Unexpected evaluator symlink")
        self.source = worker.read_bytes()
        if digest(self.source) != WORKER_DIGEST:
            raise ValueError("Unexpected evaluator implementation")
        self.executable = Path(sys.executable).resolve()
        self.version = identity(
            [
                digest(Path(__file__).read_bytes()),
                digest(self.source),
                interpreter_digest(self.executable),
                sys.version,
            ]
        )

    def run(self, manifest, text):
        validate(manifest)
        if not isinstance(text, str) or len(text.encode()) > 65536:
            raise ValueError("Input exceeds the 64 KiB limit")
        result = subprocess.run(
            [
                self.executable,
                "-I",
                "-S",
                "-c",
                self.source,
                manifest["operation"],
                "yes" if manifest["header"] else "no",
            ],
            cwd="/",
            env={},
            input=text.encode(),
            capture_output=True,
            timeout=5,
            check=True,
        )
        value = result.stdout.decode().strip()
        if value in ("first_value_invalid", "value_invalid"):
            return value
        return int(value)


def evaluate(engine, manifests, cases):
    if not isinstance(cases, list) or not 2 <= len(cases) <= 64:
        raise ValueError("Provide 2 to 64 cases")
    splits = set()
    inputs = set()
    for case in cases:
        if (
            not isinstance(case, dict)
            or set(case) != {"split", "input", "expected"}
            or case["split"] not in ("development", "held_out")
            or type(case["expected"]) is not int
            or not isinstance(case["input"], str)
        ):
            raise ValueError("Invalid case")
        if tuple(case["input"].splitlines()) in inputs:
            raise ValueError("Cases require distinct inputs")
        inputs.add(tuple(case["input"].splitlines()))
        splits.add(case["split"])
    if len(splits) != 2:
        raise ValueError("Both development and held_out cases are required")
    scores = {}
    for rev, manifest in manifests.items():
        scores[rev] = [
            engine.run(manifest, case["input"]) == case["expected"] for case in cases
        ]
    return dict(
        engine=engine.version,
        fixtures=identity(cases),
        splits=[c["split"] for c in cases],
        scores=scores,
    )
