"""The recorder's Windows guest: downloads, one unattended install, and a fresh copy per device."""

import json
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace

from virtual_devices.clock import RealClock
from virtual_devices.usbredir import UsbredirServer
from vm import windows_guest as vm
from . import LOCAL, Stop
from .screen import Screen, free_port

vm.use(LOCAL / "windows")
EVALUATION = "https://go.microsoft.com/fwlink/?LinkId=2382600&clcid=0x409&culture=en-us&country=us"
DOWNLOADS = {
    vm.ISO: EVALUATION,
    vm.PAYLOAD / "OpenSSH-Win64.msi":
        "https://github.com/PowerShell/Win32-OpenSSH/releases/download/10.4.0.0p1-Preview/OpenSSH-Win64-v10.4.0.0.msi",
    vm.PAYLOAD / "dotnet10-desktop.exe": "https://aka.ms/dotnet/10.0/windowsdesktop-runtime-win-x64.exe",
    vm.PAYLOAD / "vc_redist.x64.exe": "https://aka.ms/vs/17/release/vc_redist.x64.exe",
    vm.PAYLOAD / "setup.exe":
        "https://aquacomputer.de/software.html?file=tl_files/aquacomputer/downloads/aquasuite/aquasuite_setup.exe",
}
# Older versions of the device software need an older .NET. The setup only asks for it.
RUNTIMES = {vm.PAYLOAD / f"dotnet{n}-desktop.exe": f"https://aka.ms/dotnet/{n}.0/windowsdesktop-runtime-win-x64.exe"
            for n in (8, 7)}
MEMORY_MB, DISK_GB = 5120, 45
vm.SCREEN = 1920, 1080


def free_mb():
    found = re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text())
    return int(found[1]) // 1024


def missing():
    """What this computer still needs, in words."""
    needs = []
    if not shutil.which("qemu-system-x86_64") or not shutil.which("qemu-img"):
        needs.append("QEMU for x86-64 with qemu-img")
    else:
        listed = subprocess.run(["qemu-system-x86_64", "-device", "help"], capture_output=True, text=True).stdout
        if "usb-redir" not in listed:
            needs.append("QEMU's usb-redir device (Fedora: qemu-device-usb-redirect, Arch: qemu-hw-usb-redirect)")
    if not any(shutil.which(t) for t in ("xorriso", "genisoimage", "mkisofs")):
        needs.append("xorriso")
    if not shutil.which("ssh"):
        needs.append("the ssh client")
    try:
        vm.firmware()
    except SystemExit:
        needs.append("UEFI firmware for QEMU (edk2-ovmf or ovmf)")
    try:
        with open("/dev/kvm", "r+b", buffering=0):
            pass
    except OSError:
        needs.append("access to /dev/kvm (turn on virtualization in the BIOS, and join the kvm group)")
    if len(str(vm.LOCAL)) > 88:
        needs.append("a shorter folder path for this repository")
    if not vm.DISK.exists() and shutil.disk_usage(vm.ROOT).free < DISK_GB * 1024**3:
        needs.append(f"{DISK_GB} GB of free disk space here")
    return needs


def fetch(say, files=DOWNLOADS):
    vm.PAYLOAD.mkdir(parents=True, exist_ok=True)
    vm.LOCAL.chmod(0o700)
    for path, url in files.items():
        if path.is_file():
            continue
        part = path.with_name(path.name + ".part")
        for attempt in range(20):
            have = part.stat().st_size if part.exists() else 0
            request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Range": f"bytes={have}-"})
            try:
                with urllib.request.urlopen(request, timeout=60) as reply:
                    total = int(reply.headers.get("Content-Length") or 0) + (have if reply.status == 206 else 0)
                    say(f"download {path.name}: {have // 2**20} of {total // 2**20} MB")
                    with part.open("ab" if reply.status == 206 else "wb") as out:
                        shutil.copyfileobj(reply, out, 2**20)
                if not total or part.stat().st_size == total:
                    part.rename(path)
                    break
            except OSError as error:
                if getattr(error, "code", None) == 416 and have:
                    part.unlink()
                say(f"download {path.name}: {error}; trying again")
                time.sleep(5)
        else:
            raise Stop(f"The download of {path.name} failed. Save it from {url} as {path}, then run this again.")


def ports():
    """Free ports for the next guest. They are kept, so that a later command stops this guest and no other one."""
    vm.SSH_PORT, vm.AGENT_PORT, vm.MEMORY_MB = free_port(), free_port(), MEMORY_MB
    vm.LOCAL.mkdir(parents=True, exist_ok=True)
    (vm.LOCAL / "ssh-port").write_text(str(vm.SSH_PORT))


def left_over():
    """The guest of a recorder that ended without stopping it, or None."""
    if not vm.running():
        return None
    vm.SSH_PORT = int((vm.LOCAL / "ssh-port").read_text())
    return vm


def done(name):
    return vm.DISK.exists() and name in snapshots()


def snapshots():
    if not vm.DISK.exists():
        return []
    listed = subprocess.run(["qemu-img", "snapshot", "-l", "-U", str(vm.DISK)], capture_output=True, text=True).stdout
    return [line.split()[1] for line in listed.splitlines()[2:] if len(line.split()) > 1]


def install(say):
    """Windows itself, about 10 minutes. Leaves the snapshot `clean`."""
    ports()
    if vm.running():
        raise Stop("The recorder's Windows guest is still running. Stop it with: python3 -m recorder stop")
    say("installing Windows, about 10 to 40 minutes")
    vm.prepare(SimpleNamespace(force=vm.DISK.exists(), wait=True))
    vm.snapshot(SimpleNamespace(name="clean"))


class Guest:
    """A running guest. `online` lets it reach the internet, else only this program."""

    def __init__(self, folder, say, online=False):
        self.folder, self.say, self.online = Path(folder), say, online
        self.screen = self.server = self.clock = self.bridge = None

    def __enter__(self):
        ports()
        if vm.running():
            raise Stop("The recorder's Windows guest is still running. Stop it with: python3 -m recorder stop")
        vm.boot([], online=self.online)
        if not vm.wait_ssh(300):
            vm.stop(None)
            raise Stop("Windows did not start. Run this again; if it fails twice, report it.")
        self.screen = Screen(vm, self.folder)
        return self

    def __exit__(self, *_):
        try:
            if self.screen:
                self.screen.close()
            self.detach()
        finally:
            vm.stop(None)

    def add_runtimes(self):
        """Install the older .NET versions here and not with Windows, so that a guest from an earlier run gets them too.
        Windows' SSH server sometimes needs a second try. The newest device software does without them, so go on if one fails."""
        self.say("adding older .NET versions to Windows, a few minutes")
        for path in RUNTIMES:
            for attempt in range(3):
                try:
                    vm.scp(path, f"{vm.USER}@127.0.0.1:C:/vocto/{path.name}")
                    vm.guest(f"$p = Start-Process C:\\vocto\\{path.name} -ArgumentList '/install /quiet /norestart' -Wait -PassThru\n"
                             "if ($p.ExitCode -notin 0, 3010) { exit 1 }")
                    break
                except subprocess.CalledProcessError:
                    time.sleep(5)
            else:
                self.say(f"{path.name} did not install; going on without it")

    def attach(self, bridge):
        self.bridge, self.clock = bridge, RealClock()
        self.clock.start()
        self.server = UsbredirServer(bridge, self.clock, 0)
        self.server.start()
        vm.attach(SimpleNamespace(port=self.server.port, pcap=None))

    def detach(self):
        if self.server:
            try:
                vm.detach(None)
            except (OSError, RuntimeError):
                pass
            self.server.stop()
            self.clock.stop()
            self.server = None

    def replug(self):
        """Unplug and plug the device in the guest. The real device does not notice."""
        bridge = self.bridge
        self.detach()
        time.sleep(3)
        self.attach(bridge)
