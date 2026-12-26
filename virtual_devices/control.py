import json
import os
import socket
import stat
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, Sequence

from .clock import Clock
from devices.octo.device import Device

class Transport(Protocol):
    name: str
    port: int
    attached: bool

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def disconnect(self) -> None: ...


@dataclass
class Simulator:
    device: Device
    clock: Clock
    transports: list[Transport] = field(default_factory=list)
    stopping: threading.Event = field(default_factory=threading.Event)


def handle(sim: Simulator, request: dict) -> dict:
    device = sim.device
    cmd = request.get("cmd")
    if cmd == "state":
        state = device.state()
        state["attached"] = any(t.attached for t in sim.transports)
        state["port"] = sim.transports[0].port if sim.transports else None
        state["transports"] = {t.name: {"port": t.port, "attached": t.attached} for t in sim.transports}
        return state
    if cmd == "events":
        with device.lock:
            return {"events": list(device.events)}
    if cmd == "fault":
        if "name" not in request:
            raise ValueError("fault needs a name")
        targets = request.get("targets")
        if isinstance(targets, str):
            targets = [t for t in targets.split(",") if t]
        with device.lock:
            device.faults.set(request["name"], bool(request.get("on", True)), targets,
                              request.get("count"), request.get("value"))
            return {"faults": device.faults.active()}
    if cmd == "clear":
        with device.lock:
            device.faults.clear()
        return {"faults": {}}
    if cmd == "env":
        changes = {key: value for key, value in request.items() if key != "cmd"}
        with device.lock:
            return {"environment": device.set_environment(changes)}
    if cmd == "restart":
        device.restart(int(request.get("off_ms", 0)))
        return {"starts": device.memory.starts()}
    if cmd == "disconnect":
        for transport in sim.transports:
            transport.disconnect()
        return {}
    if cmd == "quit":
        sim.stopping.set()
        return {}
    raise ValueError(f"unknown command {cmd!r}")


class ControlServer:
    def __init__(self, sim: Simulator, path: Path):
        self.sim = sim
        self.path = Path(path)
        self._listener: socket.socket | None = None
        self._bound_path: int | None = None

    def start(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            mode = self.path.lstat().st_mode
        except FileNotFoundError:
            mode = None
        if mode is not None:
            if not stat.S_ISSOCK(mode):
                raise OSError(f"{self.path} exists and is not a socket; not replacing it")
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                try:
                    probe.connect(str(self.path))
                except (ConnectionRefusedError, FileNotFoundError):
                    self.path.unlink(missing_ok=True)
                else:
                    raise OSError(f"another simulator listens on {self.path}")
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            listener.bind(str(self.path))
            listener.listen(4)
            self._bound_path = os.open(self.path, os.O_PATH | os.O_NOFOLLOW)
        except OSError:
            listener.close()
            raise
        self._listener = listener
        threading.Thread(target=self._accept, args=(listener,), name="control", daemon=True).start()

    def stop(self) -> None:
        listener, self._listener = self._listener, None
        if listener is not None:
            try:
                listener.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            listener.close()
            bound, self._bound_path = self._bound_path, None
            try:
                if os.path.samestat(os.fstat(bound), self.path.lstat()):
                    self.path.unlink(missing_ok=True)
            except FileNotFoundError:
                pass
            finally:
                os.close(bound)

    def _accept(self, listener: socket.socket) -> None:
        while True:
            try:
                sock, _ = listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(sock,), name="control client", daemon=True).start()

    def _serve(self, sock: socket.socket) -> None:
        with sock, sock.makefile("rwb") as stream:
            for line in stream:
                try:
                    reply = {"ok": True, **handle(self.sim, json.loads(line))}
                except Exception as error:
                    reply = {"ok": False, "error": str(error)}
                stream.write(json.dumps(reply).encode() + b"\n")
                stream.flush()


def control(path: str | Path, request: dict, timeout: float = 10.0) -> dict:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(str(path))
        sock.sendall(json.dumps(request).encode() + b"\n")
        data = b""
        while not data.endswith(b"\n"):
            chunk = sock.recv(1 << 20)
            if not chunk:
                break
            data += chunk
    return json.loads(data)


def parse_words(words: Sequence[str]) -> dict:
    words = list(words)
    if not words:
        raise ValueError("no command")
    if len(words) == 1 and words[0].startswith("{"):
        return json.loads(words[0])
    request: dict = {"cmd": words[0]}
    rest = words[1:]
    if words[0] == "fault":
        if not rest:
            raise ValueError("fault needs a name")
        request["name"] = rest.pop(0)
        if rest and rest[0] in ("on", "off"):
            request["on"] = rest.pop(0) == "on"
    for word in rest:
        key, _, value = word.partition("=")
        if key.startswith("fan") and key[3:].isdigit():
            request.setdefault("headers", {})[key[3:]] = value
        elif key.startswith("sensor") and key[6:].isdigit():
            request.setdefault("sensors", {})[key[6:]] = value if value == "none" else float(value)
        elif key == "targets":
            request[key] = value.split(",")
        else:
            try:
                request[key] = json.loads(value)
            except ValueError:
                request[key] = value
    return request
