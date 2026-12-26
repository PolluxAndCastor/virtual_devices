"""Talks to agent.ps1 on the guest's desktop over a local port."""

import json
import secrets
import socket
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

KEYS = {"enter": 13, "esc": 27, "tab": 9, "left": 37, "up": 38, "right": 39, "down": 40, "home": 36, "end": 35,
        "delete": 46, "ctrl": 17, "shift": 16, "alt": 18, "a": 65, "f4": 115, "back": 8, "space": 32}
OPEN = """$s = @(Get-ChildItem "$env:PUBLIC\\Desktop", "$env:USERPROFILE\\Desktop" -Filter *.lnk | Where-Object BaseName -like 'aqua*')
if ($s.Count -eq 0) { throw 'the Windows software is not installed' }
Start-Process $s[0].FullName
"""


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Screen:
    def __init__(self, guest, folder):
        self.guest, self.folder = guest, Path(folder)
        self.sock = self.file = None

    def job(self, script):
        """Start a script on the desktop. Windows' SSH server sometimes needs a second try."""
        for attempt in range(4):
            try:
                return self.guest.job(SimpleNamespace(script=str(script), wait=0))
            except subprocess.CalledProcessError:
                if attempt == 3:
                    raise
                time.sleep(5)

    def open(self):
        """Start the helper and connect, in place of an older one. After a restart Windows needs a moment to log on, so try again."""
        token = secrets.token_hex(16)
        note = self.folder / "agent.token"
        note.write_text(token)
        self.guest.guest("New-Item -Force -ItemType Directory C:/vocto/jobs | Out-Null\n"
                         "Get-CimInstance Win32_Process -Filter \"Name = 'powershell.exe'\" | "
                         "Where-Object CommandLine -match 'agent[.]ps1' | ForEach-Object { Stop-Process -Force $_.ProcessId }")
        self.guest.scp(note, f"{self.guest.USER}@127.0.0.1:C:/vocto/jobs/agent.token")
        note.unlink()
        for _ in range(6):
            self.job(Path(__file__).with_name("agent.ps1"))
            end = time.monotonic() + 40
            while time.monotonic() < end:
                try:
                    self.sock = socket.create_connection(("127.0.0.1", self.guest.AGENT_PORT), 2)
                    self.sock.settimeout(60)
                    self.file = self.sock.makefile("rwb")
                    self.file.write(token.encode() + b"\n")
                    self.ask("front")
                    return self
                except (OSError, ValueError):
                    self.close()
                    time.sleep(1)
        raise RuntimeError("the desktop helper did not start in the guest")

    def close(self):
        if self.sock:
            self.sock.close()
        self.sock = self.file = None

    def ask(self, op, **values):
        try:
            self.file.write(json.dumps({"op": op, **values}).encode() + b"\n")
            self.file.flush()
            line = self.file.readline()
        except (AttributeError, OSError):
            line = b""
        if not line:
            self.close()
            raise ConnectionError("the desktop helper closed the connection")
        answer = json.loads(line)
        if "error" in answer:
            raise RuntimeError(answer["error"])
        return answer["ok"]

    def dump(self, any_window=False):
        """The controls of the device software's windows, or of every window on the desktop."""
        return self.ask("dump", any=True) if any_window else self.ask("dump")

    def click(self, x, y, times=1):
        self.ask("click", x=int(x), y=int(y), times=times)

    def drag(self, x, y, dx, dy):
        self.ask("drag", x=int(x), y=int(y), dx=int(dx), dy=int(dy))

    def press(self, *names):
        for name in names:
            self.ask("keys", codes=[KEYS[k] for k in name.split("-")])

    def type(self, text):
        self.ask("type", text=text)

    def picture(self, name):
        path = self.folder / f"{name}.png"
        self.guest.shot_file(path)
        return path

    def launch(self):
        script = self.folder / "launch.ps1"
        script.write_text(OPEN)
        self.job(script)
