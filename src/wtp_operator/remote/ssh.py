"""Key-based SSH transport for the shared computer-use fleet registry.

Reads ``computers.json`` in the ``computer-use`` / ``wtpn-cua`` format
(``{"active": ..., "computers": [...]}``) from ``CUA_COMPUTERS_FILE`` or
``$CUA_DATA/computers.json``. Commands use BatchMode key authentication.
Unix clients share one connection with ControlMaster; Windows OpenSSH
falls back to a plain session.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

System = Literal["mac", "windows", "linux", "android"]

SYSTEMS: tuple[System, ...] = ("mac", "windows", "linux", "android")
SYSTEM_ALIASES = {
    "mac": "mac",
    "macos": "mac",
    "darwin": "mac",
    "windows": "windows",
    "win32": "windows",
    "linux": "linux",
    "android": "android",
    "termux": "android",
}
DEFAULT_PORTS = {"mac": 22, "windows": 22, "linux": 22, "android": 8022}
KEEP_OPEN = "15m"
CONNECT_TIMEOUT = 8
MAX_COMMAND = 4000
MAX_WINDOWS = 2900
_MISSING = object()

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}$")
_USER = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9 ._@\\-]{0,63}$")
_ADDRESS = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.:_-]{0,252}$")


class FleetError(RuntimeError):
    """The fleet registry or an SSH session could not be used."""


@dataclass(frozen=True)
class FleetHost:
    """One computer from the shared registry."""

    name: str
    system: System
    address: str
    user: str
    port: int

    def check(self) -> FleetHost:
        if self.system not in SYSTEMS:
            raise FleetError("system must be mac, windows, linux, or android")
        if not _NAME.match(self.name):
            raise FleetError("use letters, numbers and spaces for the computer's name")
        if not _ADDRESS.match(self.address) or not _USER.match(self.user):
            raise FleetError("that address or user name doesn't look right")
        if not 1 <= int(self.port) <= 65535:
            raise FleetError("the port must be between 1 and 65535")
        return self


@dataclass(frozen=True)
class CommandResult:
    """Outcome of one remote command."""

    code: int
    stdout: str
    stderr: str
    seconds: float = 0.0

    @property
    def output(self) -> str:
        text = self.stdout if self.stdout.strip() else self.stderr
        return text.replace("\r\n", "\n").strip()


def data_dir() -> Path:
    """Directory that holds the shared registry. Never created here (read-only mounts)."""
    return Path(os.environ.get("CUA_DATA") or Path.home() / ".cua").expanduser()


def registry_path() -> Path:
    override = os.environ.get("CUA_COMPUTERS_FILE")
    if override:
        return Path(override).expanduser()
    return data_dir() / "computers.json"


def identity_file() -> Path | None:
    """Private key used for fleet SSH, if one is configured or present."""
    for key in ("WTP_SSH_KEY", "CUA_SSH_KEY"):
        raw = os.environ.get(key)
        if raw:
            path = Path(raw).expanduser()
            if not path.is_file():
                raise FleetError(f"SSH key {path} was not found")
            return path
    candidate = data_dir() / "id_ed25519"
    return candidate if candidate.is_file() else None


def known_hosts_file() -> Path | None:
    candidate = data_dir() / "known_hosts"
    return candidate if candidate.is_file() else None


def normalize_system(value: str) -> System:
    system = SYSTEM_ALIASES.get((value or "").strip().lower())
    if system is None:
        raise FleetError("system must be mac, windows, linux, or android")
    return system  # type: ignore[return-value]


def _as_int(value: Any, default: int) -> int:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise FleetError("the port must be between 1 and 65535") from exc


def parse_host(raw: dict[str, Any]) -> FleetHost:
    if not isinstance(raw, dict):
        raise FleetError("each computer in the registry must be an object")
    system = normalize_system(str(raw.get("system") or ""))
    host = FleetHost(
        name=str(raw.get("name") or "").strip(),
        system=system,
        address=str(raw.get("address") or "").strip(),
        user=str(raw.get("user") or "").strip(),
        port=_as_int(raw.get("port"), DEFAULT_PORTS[system]),
    )
    return host.check()


def _read_registry_payload(path: Path | None = None) -> tuple[Path, Any]:
    file = path or registry_path()
    try:
        payload = json.loads(file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return file, _MISSING
    except (OSError, ValueError) as exc:
        raise FleetError(f"could not read the fleet registry at {file}") from exc
    return file, payload


def _hosts_from_payload(payload: Any) -> list[FleetHost]:
    if payload is _MISSING:
        return []
    if payload is None:
        raise FleetError("the fleet registry must be a computers.json object")
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = payload.get("computers") or []
    else:
        raise FleetError("the fleet registry must be a computers.json object")
    if not isinstance(rows, list):
        raise FleetError("the fleet registry computers field must be a list")

    hosts: list[FleetHost] = []
    seen: set[str] = set()
    for row in rows:
        host = parse_host(row)
        key = host.name.lower()
        if key in seen:
            raise FleetError(f"duplicate computer name {host.name}")
        seen.add(key)
        hosts.append(host)
    return hosts


def registry_active_name(path: Path | None = None) -> str | None:
    """Name of the computer marked active in computers.json, if any."""
    _file, payload = _read_registry_payload(path)
    if payload is _MISSING:
        return None
    if isinstance(payload, dict):
        active = payload.get("active")
        if isinstance(active, str) and active.strip():
            return active.strip()
    return None


def load_registry(path: Path | None = None) -> list[FleetHost]:
    """Load fleet hosts from the shared computers.json registry."""
    _file, payload = _read_registry_payload(path)
    return _hosts_from_payload(payload)


def get_host(name: str, hosts: list[FleetHost] | None = None) -> FleetHost | None:
    want = (name or "").strip().lower()
    if not want:
        return None
    for host in hosts if hosts is not None else load_registry():
        if host.name.lower() == want:
            return host
    return None


def encode_powershell(script: str) -> str:
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def wrap_command(command: str, system: str) -> str:
    """Turn an operator command into the text the remote SSH server should run."""
    if not command or not command.strip():
        raise FleetError("a command is required")
    if "\x00" in command:
        raise FleetError("the command contains characters that cannot be sent")
    if len(command) > MAX_COMMAND:
        raise FleetError("that command is too long to send in one go")

    kind = normalize_system(system)
    if kind == "windows":
        script = (
            "$ProgressPreference='SilentlyContinue';"
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
            f"{command}\n"
            "if($LASTEXITCODE){exit $LASTEXITCODE}elseif(-not $?){exit 1}"
        )
        if len(script) > MAX_WINDOWS:
            raise FleetError("that command is too long to send to Windows in one go")
        encoded = encode_powershell(script)
        return (
            "powershell -NoLogo -NoProfile -NonInteractive -OutputFormat Text "
            f"-EncodedCommand {encoded}"
        )

    shell = {"mac": "/bin/zsh", "linux": "/bin/bash", "android": "bash"}[kind]
    return f"exec {shell} -lc {shlex.quote(command)}"


def sharing_supported(platform: str | None = None) -> bool:
    """OpenSSH connection sharing is reliable on Unix clients, not on Windows."""
    name = platform if platform is not None else sys.platform
    return name != "win32"


def _control_dir() -> Path:
    uid = getattr(os, "getuid", lambda: 0)()
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    root = Path(runtime) if runtime else Path(tempfile.gettempdir())
    return root / f"wtp-ssh-{uid}"


def control_path(host: FleetHost) -> Path:
    digest = hashlib.sha256(
        f"{host.name}|{host.user}|{host.address}|{host.port}".encode()
    ).hexdigest()[:20]
    return _control_dir() / digest


def ssh_argv(
    host: FleetHost,
    remote: str | None = None,
    *,
    platform: str | None = None,
    identity: Path | None = None,
    known_hosts: Path | None = None,
) -> list[str]:
    """Build a BatchMode SSH argument list for one fleet host."""
    host.check()
    binary = shutil.which("ssh") or "ssh"
    argv = [
        binary,
        "-T",
        "-o",
        "BatchMode=yes",
        "-o",
        f"ConnectTimeout={CONNECT_TIMEOUT}",
        "-o",
        "ForwardAgent=no",
        "-o",
        "ForwardX11=no",
        "-o",
        "LogLevel=ERROR",
        "-p",
        str(host.port),
        "-l",
        host.user,
    ]
    key = identity if identity is not None else identity_file()
    if key is not None:
        argv += ["-i", str(key), "-o", "IdentitiesOnly=yes"]
    hosts_file = known_hosts if known_hosts is not None else known_hosts_file()
    if hosts_file is not None:
        argv += [
            "-o",
            f"UserKnownHostsFile={hosts_file}",
            "-o",
            "StrictHostKeyChecking=yes",
        ]
    else:
        argv += ["-o", "StrictHostKeyChecking=accept-new"]

    if sharing_supported(platform):
        path = control_path(host)
        argv += [
            "-o",
            "ControlMaster=auto",
            "-o",
            f"ControlPersist={KEEP_OPEN}",
            "-o",
            f"ControlPath={path}",
        ]

    argv.append(host.address)
    if remote is not None:
        argv.append(remote)
    return argv


def _decode_output(data: bytes | str | None) -> str:
    if data is None:
        return ""
    if isinstance(data, str):
        return data
    return data.decode("utf-8", errors="replace")


def _read_limited(stream, limit: int | None) -> bytes:
    kept = bytearray()
    while True:
        chunk = stream.read(8192)
        if not chunk:
            break
        if limit is None:
            kept.extend(chunk)
        elif len(kept) < limit:
            kept.extend(chunk[: limit - len(kept)])
    return bytes(kept)


def run_command(
    host: FleetHost,
    command: str,
    *,
    timeout: float = 60,
    wrap: bool = True,
    max_output: int | None = None,
) -> CommandResult:
    """Run one command on a fleet host over key-based SSH."""
    remote = wrap_command(command, host.system) if wrap else command
    if sharing_supported():
        _control_dir().mkdir(mode=0o700, exist_ok=True)
    argv = ssh_argv(host, remote)
    started = time.monotonic()
    try:
        proc = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError as exc:
        raise FleetError("OpenSSH client (ssh) is not installed") from exc

    stdout_box: list[bytes] = []
    stderr_box: list[bytes] = []

    def take(stream, box: list[bytes]) -> None:
        box.append(_read_limited(stream, max_output))

    readers = [
        threading.Thread(target=take, args=(proc.stdout, stdout_box), daemon=True),
        threading.Thread(target=take, args=(proc.stderr, stderr_box), daemon=True),
    ]
    for reader in readers:
        reader.start()
    try:
        code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        proc.kill()
        proc.wait()
        for reader in readers:
            reader.join(timeout=1)
        raise FleetError(f"{host.name} did not finish the command in time") from exc
    for reader in readers:
        reader.join()
    return CommandResult(
        code=code,
        stdout=_decode_output(stdout_box[0] if stdout_box else b""),
        stderr=_decode_output(stderr_box[0] if stderr_box else b""),
        seconds=time.monotonic() - started,
    )


def probe_command(system: str) -> str:
    return "hostname"


def test_host(
    host: FleetHost,
    *,
    timeout: float = 15,
    max_output: int | None = None,
) -> CommandResult:
    """Sign in and run a harmless hostname check."""
    result = run_command(
        host,
        probe_command(host.system),
        timeout=timeout,
        max_output=max_output,
    )
    if result.code != 0:
        detail = result.output[:200] or "the connection closed"
        raise FleetError(f"could not reach {host.name}: {detail}")
    return result


def ssh_ready() -> bool:
    return bool(shutil.which("ssh"))
