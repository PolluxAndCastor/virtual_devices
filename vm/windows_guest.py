#!/usr/bin/env python3
"""A Windows 11 guest that meets the virtual OCTO, run as the user, without root or libvirt.

  vm/windows_guest.py prepare          install Windows unattended into local/win/win.qcow2 (once,
                                       20 to 40 minutes); it powers off when done
  vm/windows_guest.py start [--redir PORT]
                                       boot it; with --redir the guest gets the virtual OCTO from a
                                       usbredir server on 127.0.0.1:PORT
  vm/windows_guest.py ssh -- COMMAND   run a PowerShell command in the guest (an administrator)
  vm/windows_guest.py put SRC DEST     copy a file into the guest
  vm/windows_guest.py get SRC DEST     copy a file out of the guest
  vm/windows_guest.py job SCRIPT.ps1 [--wait S]
                                       run a script in the logged-on desktop session
  vm/windows_guest.py shot FILE.png    save the guest's screen
  vm/windows_guest.py click X Y [--right] [--double]
  vm/windows_guest.py scroll CLICKS [X Y]
                                       turn the mouse wheel, over X Y if given
  vm/windows_guest.py keys KEY...      press keys or combinations: ret, tab, alt-f4, ctrl-a ...
  vm/windows_guest.py type TEXT        type plain ASCII text
  vm/windows_guest.py detach           unplug the virtual OCTO from the guest
  vm/windows_guest.py attach [--port PORT] [--pcap FILE]
                                       plug it in (again), optionally recording its USB traffic
  vm/windows_guest.py snapshot NAME | revert NAME | snapshots
                                       qcow2 snapshots of the stopped guest
  vm/windows_guest.py stop             unplug the OCTO, shut Windows down, stop the TPM

Inputs in local/win/: win11-eval-en-us.iso (Microsoft's evaluation ISO) and payload/ with
OpenSSH-Win64.msi, the .NET desktop runtimes and any installer to carry in. The guest has no USB
device of this computer: only the virtual OCTO, through usbredir.
"""

import argparse
import base64
import contextlib
import json
import os
import secrets
import select
import shutil
import signal
import socket
import string
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL = ROOT / "local" / "win"
ISO = LOCAL / "win11-eval-en-us.iso"
PAYLOAD = LOCAL / "payload"
DISK = LOCAL / "win.qcow2"
VARS = LOCAL / "uefi-vars.qcow2"
TPM_DIR = LOCAL / "tpm"
TPM_SOCK = LOCAL / "swtpm.sock"
TPM_PID = LOCAL / "swtpm.pid"
PIDFILE = LOCAL / "qemu.pid"
QMP = LOCAL / "qmp.sock"
VNC = LOCAL / "vnc.sock"
SERIAL = LOCAL / "serial.log"
KEY = LOCAL / "id_ed25519"
PASSWORD = LOCAL / "password"
SETUP_ISO = LOCAL / "setup.iso"
STATE = LOCAL / "state.json"
SSH_PORT = 2223
SCREEN = None
CPU = ("hv_relaxed,hv_vapic,hv_spinlocks=0x1fff,hv_vpindex,hv_runtime,hv_synic,hv_stimer,hv_time,hv_frequencies,"
          "hv_tlbflush,hv_ipi,model-id=Virtual CPU")
AGENT_PORT = None
USER = "tester"
FIRMWARE = (Path("/etc/qemu/firmware"), Path("/usr/share/qemu/firmware"))
MEMORY_MB = 8192


def use(folder):
    """Keep another guest in its own folder, away from the one in `local/win`."""
    old = LOCAL
    for name, value in list(globals().items()):
        if isinstance(value, Path) and value.is_relative_to(old):
            globals()[name] = folder / value.relative_to(old)


def run(*args, **kw):
    return subprocess.run([str(a) for a in args], check=True, **kw)


def firmware(folders=FIRMWARE):
    """The UEFI images QEMU's own firmware list names, the Secure Boot pair first."""
    found = []
    for path in (p for folder in folders if folder.is_dir() for p in sorted(folder.glob("*.json"))):
        entry = json.loads(path.read_text())
        mapping, features = entry.get("mapping", {}), entry.get("features", [])
        fits = any(t.get("architecture") == "x86_64" and any("q35" in m for m in t.get("machines", []))
                   for t in entry.get("targets", []))
        if fits and mapping.get("device") == "flash" and "nvram-template" in mapping:
            pair = [(Path(mapping[key]["filename"]), mapping[key]["format"]) for key in ("executable", "nvram-template")]
            if all(file.is_file() for file, _ in pair):
                found.append(("enrolled-keys" in features, "requires-smm" in features, *pair))
    if not found:
        sys.exit("no UEFI firmware for QEMU; install your distribution's OVMF package (edk2-ovmf or ovmf)")
    return max(found, key=lambda entry: entry[0])


def password():
    if not PASSWORD.exists():
        alphabet = string.ascii_letters + string.digits
        PASSWORD.write_text("Vo-" + "".join(secrets.choice(alphabet) for _ in range(16)) + "\n")
        PASSWORD.chmod(0o600)
    return PASSWORD.read_text().strip()


def unattend(pw):
    lang = "".join(f"<{tag}>en-US</{tag}>" for tag in ("InputLocale", "SystemLocale", "UILanguage", "UserLocale"))
    arch = 'processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS"'
    checks = "".join(f'''<RunSynchronousCommand wcm:action="add"><Order>{n}</Order>
     <Path>reg add HKLM\\SYSTEM\\Setup\\LabConfig /v Bypass{name}Check /t REG_DWORD /d 1 /f</Path>
    </RunSynchronousCommand>''' for n, name in enumerate(("TPM", "SecureBoot", "RAM", "CPU"), 1))
    first = ("cmd /c for %d in (D E F G H I J K) do if exist %d:\\firstboot.ps1 "
             "powershell -NoProfile -ExecutionPolicy Bypass -File %d:\\firstboot.ps1")
    return f"""<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="urn:schemas-microsoft-com:unattend" xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State">
 <settings pass="windowsPE">
  <component name="Microsoft-Windows-International-Core-WinPE" {arch}>
   <SetupUILanguage><UILanguage>en-US</UILanguage></SetupUILanguage>{lang}
  </component>
  <component name="Microsoft-Windows-Setup" {arch}>
   <RunSynchronous>{checks}</RunSynchronous>
   <DiskConfiguration><Disk wcm:action="add"><DiskID>0</DiskID><WillWipeDisk>true</WillWipeDisk>
    <CreatePartitions>
     <CreatePartition wcm:action="add"><Order>1</Order><Type>EFI</Type><Size>300</Size></CreatePartition>
     <CreatePartition wcm:action="add"><Order>2</Order><Type>MSR</Type><Size>16</Size></CreatePartition>
     <CreatePartition wcm:action="add"><Order>3</Order><Type>Primary</Type><Extend>true</Extend></CreatePartition>
    </CreatePartitions>
    <ModifyPartitions>
     <ModifyPartition wcm:action="add"><Order>1</Order><PartitionID>1</PartitionID><Format>FAT32</Format><Label>System</Label></ModifyPartition>
     <ModifyPartition wcm:action="add"><Order>2</Order><PartitionID>2</PartitionID></ModifyPartition>
     <ModifyPartition wcm:action="add"><Order>3</Order><PartitionID>3</PartitionID><Format>NTFS</Format><Label>Windows</Label><Letter>C</Letter></ModifyPartition>
    </ModifyPartitions>
   </Disk></DiskConfiguration>
   <ImageInstall><OSImage>
    <InstallFrom><MetaData wcm:action="add"><Key>/IMAGE/INDEX</Key><Value>1</Value></MetaData></InstallFrom>
    <InstallTo><DiskID>0</DiskID><PartitionID>3</PartitionID></InstallTo>
   </OSImage></ImageInstall>
   <UserData><AcceptEula>true</AcceptEula><FullName>{USER}</FullName><Organization></Organization></UserData>
  </component>
 </settings>
 <settings pass="specialize">
  <component name="Microsoft-Windows-Shell-Setup" {arch}>
   <ComputerName>OCTO-TEST</ComputerName><TimeZone>UTC</TimeZone>
  </component>
  <component name="Microsoft-Windows-Deployment" {arch}>
   <RunSynchronous>
    <RunSynchronousCommand wcm:action="add"><Order>1</Order>
     <Path>reg add HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\OOBE /v BypassNRO /t REG_DWORD /d 1 /f</Path>
    </RunSynchronousCommand>
   </RunSynchronous>
  </component>
 </settings>
 <settings pass="oobeSystem">
  <component name="Microsoft-Windows-International-Core" {arch}>{lang}</component>
  <component name="Microsoft-Windows-Shell-Setup" {arch}>
   <OOBE><HideEULAPage>true</HideEULAPage><HideOEMRegistrationScreen>true</HideOEMRegistrationScreen>
    <HideOnlineAccountScreens>true</HideOnlineAccountScreens><HideWirelessSetupInOOBE>true</HideWirelessSetupInOOBE>
    <HideLocalAccountScreen>true</HideLocalAccountScreen><ProtectYourPC>3</ProtectYourPC></OOBE>
   <UserAccounts><LocalAccounts><LocalAccount wcm:action="add">
    <Name>{USER}</Name><Group>Administrators</Group>
    <Password><Value>{pw}</Value><PlainText>true</PlainText></Password>
   </LocalAccount></LocalAccounts></UserAccounts>
   <AutoLogon><Enabled>true</Enabled><Username>{USER}</Username><LogonCount>9999999</LogonCount>
    <Password><Value>{pw}</Value><PlainText>true</PlainText></Password></AutoLogon>
   <FirstLogonCommands>
    <SynchronousCommand wcm:action="add"><Order>1</Order><CommandLine>{first}</CommandLine>
     <Description>first boot</Description></SynchronousCommand>
   </FirstLogonCommands>
  </component>
 </settings>
</unattend>
"""


FIRSTBOOT = r"""
$ErrorActionPreference = 'Continue'
$src = Split-Path -Parent $MyInvocation.MyCommand.Path
Start-Transcript -Path C:\firstboot.log
Start-Process msiexec.exe -ArgumentList "/i `"$src\OpenSSH-Win64.msi`" /qn" -Wait
New-Item -Force -ItemType Directory C:\ProgramData\ssh | Out-Null
Copy-Item "$src\authorized_keys" C:\ProgramData\ssh\administrators_authorized_keys -Force
icacls C:\ProgramData\ssh\administrators_authorized_keys /inheritance:r /grant "*S-1-5-32-544:F" /grant "*S-1-5-18:F"
New-Item -Force -Path HKLM:\SOFTWARE\OpenSSH | Out-Null
New-ItemProperty -Force -Path HKLM:\SOFTWARE\OpenSSH -Name DefaultShell -Value "$env:windir\System32\WindowsPowerShell\v1.0\powershell.exe" -PropertyType String | Out-Null
Set-Service sshd -StartupType Automatic
Start-Service sshd
if (-not (Get-NetFirewallRule -Name vocto-sshd -ErrorAction SilentlyContinue)) {
  New-NetFirewallRule -Name vocto-sshd -DisplayName 'OpenSSH (test guest)' -Enabled True -Direction Inbound -Protocol TCP -LocalPort 22 -Action Allow | Out-Null
}
powercfg /change monitor-timeout-ac 0
powercfg /change standby-timeout-ac 0
powercfg /hibernate off
New-Item -Force -Path 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\Personalization' | Out-Null
Set-ItemProperty -Path 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\Personalization' -Name NoLockScreen -Value 1 -Type DWord
New-Item -Force -Path 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU' | Out-Null
Set-ItemProperty -Path 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU' -Name NoAutoUpdate -Value 1 -Type DWord
Set-ItemProperty -Path 'HKCU:\Control Panel\Desktop' -Name ScreenSaveActive -Value 0
foreach ($rt in 'dotnet10-desktop.exe', 'vc_redist.x64.exe', 'dotnet8-desktop.exe', 'dotnet7-desktop.exe') {
  if (Test-Path "$src\$rt") { Start-Process "$src\$rt" -ArgumentList '/install /quiet /norestart' -Wait }
}
New-Item -Force -ItemType Directory C:\vocto | Out-Null
Copy-Item "$src\*" C:\vocto\ -Exclude 'autounattend.xml','*.msi','dotnet*' -Force
Set-Content C:\vocto\firstboot.done 'ok'
Stop-Transcript
shutdown /s /t 5
"""


def setup_iso():
    folder = LOCAL / "setup"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True, mode=0o700)
    for item in PAYLOAD.iterdir():
        shutil.copy2(item, folder / item.name)
    (folder / "autounattend.xml").write_text(unattend(password()), newline="\r\n")
    (folder / "firstboot.ps1").write_text(FIRSTBOOT, newline="\r\n")
    (folder / "authorized_keys").write_text(KEY.with_suffix(".pub").read_text())
    SETUP_ISO.unlink(missing_ok=True)
    tool = next((t for t in (["xorriso", "-as", "mkisofs"], ["genisoimage"], ["mkisofs"]) if shutil.which(t[0])), None)
    if tool is None:
        sys.exit("install xorriso or genisoimage")
    run(*tool, "-quiet", "-o", SETUP_ISO, "-V", "VOCTOSETUP", "-J", "-joliet-long", "-r", "-iso-level", "4", folder)


def start_tpm():
    """Windows runs without a TPM too, so swtpm is optional."""
    if not shutil.which("swtpm"):
        return
    TPM_DIR.mkdir(parents=True, exist_ok=True)
    if running(TPM_PID):
        sys.exit("the TPM is still running")
    TPM_SOCK.unlink(missing_ok=True)
    run("swtpm", "socket", "--tpm2", "--tpmstate", f"dir={TPM_DIR}", "--ctrl",
        f"type=unixio,path={TPM_SOCK}", "--daemon", "--pid", f"file={TPM_PID}", "--terminate")
    for _ in range(50):
        if TPM_SOCK.exists():
            return
        time.sleep(0.1)
    sys.exit("swtpm did not start")


def qemu_args(cdroms, redir=None, online=True):
    _, smm, (code, code_format), _ = firmware()
    args = ["qemu-system-x86_64", "-name", "virtual-octo-windows", "-enable-kvm",
            "-machine", "q35,smm=on" if smm else "q35",
            *(["-global", "driver=cfi.pflash01,property=secure,value=on"] if smm else []),
            "-cpu", "host," + CPU, "-m", str(MEMORY_MB), "-smp", "4,cores=4",
            "-drive", f"if=pflash,format={code_format},unit=0,readonly=on,file={code}",
            "-drive", f"if=pflash,format=qcow2,unit=1,file={VARS}",
            *(["-chardev", f"socket,id=chrtpm,path={TPM_SOCK}",
               "-tpmdev", "emulator,id=tpm0,chardev=chrtpm", "-device", "tpm-crb,tpmdev=tpm0"]
              if shutil.which("swtpm") else []),
            "-drive", f"file={DISK},if=none,id=disk0,format=qcow2,discard=unmap",
            "-device", "ide-hd,drive=disk0,bus=ide.0,bootindex=1",
            "-netdev", f"user,id=n0,restrict={'off' if online else 'on'},hostfwd=tcp:127.0.0.1:{SSH_PORT}-:22"
            + (f",hostfwd=tcp:127.0.0.1:{AGENT_PORT}-:2224" if AGENT_PORT else ""),
            "-device", "e1000e,netdev=n0",
            "-device", "qemu-xhci,id=xhci", "-device", "usb-tablet,bus=xhci.0",
            *(["-vga", "none", "-device", "VGA,edid=on,xres={},yres={}".format(*SCREEN)] if SCREEN else ["-vga", "std"]),
            "-display", "none", "-vnc", f"unix:{VNC}",
            "-rtc", "base=utc", "-serial", f"file:{SERIAL}",
            "-qmp", f"unix:{QMP},server,wait=off",
            "-daemonize", "-pidfile", str(PIDFILE)]
    for n, (path, boot) in enumerate(cdroms):
        args += ["-drive", f"file={path},if=none,id=cd{n},media=cdrom,readonly=on",
                 "-device", f"ide-cd,drive=cd{n},bus=ide.{n + 1}" + (f",bootindex={boot}" if boot is not None else "")]
    if redir:
        args += ["-chardev", f"socket,id=octo,host=127.0.0.1,port={redir},reconnect-ms=1000",
                 "-device", "usb-redir,chardev=octo,id=octo0,bus=xhci.0"]
    return args


@contextlib.contextmanager
def process(path):
    try:
        raw = path.read_text().strip()
    except FileNotFoundError:
        yield None
        return
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 10 or not 1 < int(raw) < 2**31:
        sys.exit(f"invalid pid in {path}")
    pid = int(raw)
    try:
        fd = os.pidfd_open(pid)
    except ProcessLookupError:
        yield None
        return
    try:
        exe, argument = (("swtpm", f"file={path}") if path == TPM_PID
                         else ("qemu-system-x86_64", str(path)))
        root = Path("/proc") / raw
        try:
            argv = (root / "cmdline").read_bytes().split(b"\0")
            matches = (root / "exe").samefile(shutil.which(exe) or exe) and os.fsencode(argument) in argv
        except (FileNotFoundError, ProcessLookupError):
            matches = False
        if exited(fd, 0):
            yield None
        elif not matches:
            sys.exit(f"pid {pid} in {path} does not belong to this guest")
        else:
            yield fd
    finally:
        os.close(fd)


def exited(fd, seconds):
    poll = select.poll()
    poll.register(fd, select.POLLIN)
    return bool(poll.poll(seconds * 1000))


def running(path=None):
    with process(path or PIDFILE) as fd:
        return fd is not None


def require_stopped():
    if running() or running(TPM_PID):
        sys.exit("stop the guest and TPM first")


def terminate(fd):
    try:
        signal.pidfd_send_signal(fd, signal.SIGTERM)
    except ProcessLookupError:
        return
    if not exited(fd, 10):
        sys.exit("process still running after SIGTERM")


def stop_pidfile(path):
    with process(path) as fd:
        if fd is not None:
            terminate(fd)
    path.unlink(missing_ok=True)


class QmpError(RuntimeError):
    def __init__(self, command, error):
        super().__init__(f"{command}: {error['desc']}")
        self.kind = error["class"]


def qmp(command, **arguments):
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(10)
        s.connect(str(QMP))
        with s.makefile("rwb") as f:
            f.readline()
            for message in ({"execute": "qmp_capabilities"}, {"execute": command, "arguments": arguments}):
                f.write(json.dumps(message).encode() + b"\n")
                f.flush()
                while True:
                    line = f.readline()
                    if not line:
                        raise ConnectionError("QEMU closed the monitor")
                    reply = json.loads(line)
                    if "error" in reply:
                        raise QmpError(message["execute"], reply["error"])
                    if "return" in reply:
                        break
            return reply["return"]


def boot(cdroms, redir=None, online=True):
    require_stopped()
    QMP.unlink(missing_ok=True)
    start_tpm()
    try:
        run(*qemu_args(cdroms, redir, online))
    except (OSError, subprocess.CalledProcessError):
        if not running():
            stop_pidfile(TPM_PID)
        raise
    STATE.write_text(json.dumps({"redir": redir}))


def prepare(args):
    require_stopped()
    for path in (ISO, PAYLOAD / "OpenSSH-Win64.msi"):
        if not path.is_file():
            sys.exit(f"missing {path}")
    template, form = firmware()[3]
    if DISK.exists() and not args.force:
        sys.exit(f"{DISK} exists; --force installs again")
    if not KEY.exists():
        run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "virtual-octo-windows", "-f", KEY)
    setup_iso()
    shutil.rmtree(TPM_DIR, ignore_errors=True)
    DISK.unlink(missing_ok=True)
    run("qemu-img", "create", "-q", "-f", "qcow2", DISK, "80G")
    run("qemu-img", "convert", "-f", form, "-O", "qcow2", template, VARS)
    boot([(ISO, 0), (SETUP_ISO, None)])
    print("booting the installer; pressing a key for the CD prompt")
    end = time.time() + 15
    while time.time() < end:
        try:
            qmp("send-key", keys=[{"type": "qcode", "data": "a"}])
        except (OSError, RuntimeError):
            pass
        time.sleep(0.7)
    print("Windows installs unattended now; it powers off when done (20 to 40 minutes)")
    if args.wait:
        while running():
            time.sleep(10)
        stop_pidfile(TPM_PID)
        print("installed; the guest is off")


def ssh_base():
    return ["-i", str(KEY), "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=10"]


def ssh_args():
    return ["ssh", *ssh_base(), "-p", str(SSH_PORT), f"{USER}@127.0.0.1"]


def guest(command, check=True, capture=False):
    encoded = base64.b64encode(("$ProgressPreference = 'SilentlyContinue'\n" + command).encode("utf-16-le")).decode()
    return subprocess.run(ssh_args() + [f"powershell -NoProfile -NonInteractive -EncodedCommand {encoded}"],
                          check=check, capture_output=capture, text=True)


def wait_ssh(timeout):
    end = time.time() + timeout
    while time.time() < end:
        if subprocess.run(ssh_args() + ["exit 0"], capture_output=True).returncode == 0:
            return True
        time.sleep(3)
    return False


def start(args):
    if not DISK.exists():
        sys.exit("run vm/windows_guest.py prepare first")
    boot([], args.redir)
    if not wait_ssh(300):
        sys.exit("the guest did not answer on ssh")
    print(f"guest up; ssh port {SSH_PORT}, screen at {VNC}")


def ssh(args):
    sys.exit(guest(" ".join(args.command), check=False).returncode)


def scp(src, dest):
    run("scp", *ssh_base(), "-P", str(SSH_PORT), "-q", src, dest)


def put(args):
    scp(args.src, f"{USER}@127.0.0.1:{args.dest}")


def get(args):
    scp(f"{USER}@127.0.0.1:{args.src}", args.dest)


def job(args):
    script = Path(args.script)
    remote = f"C:/vocto/jobs/{script.name}"
    guest("New-Item -Force -ItemType Directory C:/vocto/jobs | Out-Null")
    scp(script, f"{USER}@127.0.0.1:{remote}")
    name = "vocto-" + script.stem
    log = remote + ".log"
    guest(f"""$a = New-ScheduledTaskAction -Execute powershell.exe -Argument '-NoProfile -ExecutionPolicy Bypass -Command "& ''{remote}'' *> ''{log}''"'
$p = New-ScheduledTaskPrincipal -UserId {USER} -LogonType Interactive -RunLevel Highest
Register-ScheduledTask -TaskName {name} -Action $a -Principal $p -Force | Out-Null
Start-ScheduledTask -TaskName {name}""")
    if args.wait:
        end = time.time() + args.wait
        while time.time() < end:
            state = guest(f"(Get-ScheduledTask -TaskName {name}).State", check=False, capture=True).stdout.strip()
            if state != "Running":
                break
            time.sleep(2)
        guest(f"Get-Content -ErrorAction SilentlyContinue {log}", check=False)


def shot(args):
    shot_file(args.file)
    print(args.file)


def shot_file(path):
    qmp("screendump", filename=str(Path(path).resolve()), format="png")


def screen_size():
    out = LOCAL / "size.ppm"
    qmp("screendump", filename=str(out))
    with open(out, "rb") as f:
        f.readline()
        width, height = map(int, f.readline().split())
    out.unlink()
    return width, height


def click(args):
    width, height = screen_size()
    x, y = int(args.x * 32767 / (width - 1)), int(args.y * 32767 / (height - 1))
    button = "right" if args.right else "left"
    events = [{"type": "abs", "data": {"axis": "x", "value": x}},
              {"type": "abs", "data": {"axis": "y", "value": y}}]
    qmp("input-send-event", events=events)
    time.sleep(0.05)
    for _ in range(2 if args.double else 1):
        qmp("input-send-event", events=[{"type": "btn", "data": {"down": True, "button": button}}])
        time.sleep(0.05)
        qmp("input-send-event", events=[{"type": "btn", "data": {"down": False, "button": button}}])
        time.sleep(0.08)


KEYMAP = {" ": "spc", "\n": "ret", "\t": "tab", "-": "minus", "=": "equal", "[": "bracket_left",
          "]": "bracket_right", ";": "semicolon", "'": "apostrophe", ",": "comma", ".": "dot",
          "/": "slash", "\\": "backslash", "`": "grave_accent"}
SHIFTED = {"_": "minus", "+": "equal", "{": "bracket_left", "}": "bracket_right", ":": "semicolon",
           '"': "apostrophe", "<": "comma", ">": "dot", "?": "slash", "|": "backslash", "~": "grave_accent",
           "!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6", "&": "7", "*": "8", "(": "9", ")": "0"}


def keys_for(ch):
    if ch.isascii() and ch.isalpha():
        return (["shift"] if ch.isupper() else []) + [ch.lower()]
    if ch.isdigit():
        return [ch]
    if ch in KEYMAP:
        return [KEYMAP[ch]]
    if ch in SHIFTED:
        return ["shift", SHIFTED[ch]]
    raise SystemExit(f"cannot type {ch!r}")


def press(combo):
    qmp("send-key", keys=[{"type": "qcode", "data": k} for k in combo])
    time.sleep(0.06)


def scroll(args):
    if args.x is not None:
        width, height = screen_size()
        qmp("input-send-event", events=[{"type": "abs", "data": {"axis": "x", "value": int(args.x * 32767 / (width - 1))}},
                                        {"type": "abs", "data": {"axis": "y", "value": int(args.y * 32767 / (height - 1))}}])
    button = "wheel-down" if args.clicks > 0 else "wheel-up"
    for _ in range(abs(args.clicks)):
        qmp("input-send-event", events=[{"type": "btn", "data": {"down": True, "button": button}}])
        qmp("input-send-event", events=[{"type": "btn", "data": {"down": False, "button": button}}])
        time.sleep(0.05)


def keys(args):
    for combo in args.keys:
        press(combo.split("-") if combo != "minus" else ["minus"])


def type_text(args):
    for ch in args.text:
        press(keys_for(ch))


def detach(_):
    try:
        qmp("device_del", id="octo0")
    except QmpError as error:
        if error.kind != "DeviceNotFound":
            raise
    if has_backend():
        for attempt in range(50):
            try:
                qmp("chardev-remove", id="octo")
                break
            except QmpError as error:
                if "busy" not in str(error).lower() or attempt == 49:
                    raise
                time.sleep(0.1)
    print("virtual OCTO unplugged")


def has_backend():
    return any(item["label"] == "octo" for item in qmp("query-chardev"))


def attach(args):
    redir = args.port or (json.loads(STATE.read_text()).get("redir") if STATE.exists() else None)
    if not redir:
        sys.exit("give --port: the guest was started without --redir")
    if has_backend():
        sys.exit("an OCTO connection exists; detach it first")
    version = qmp("query-version")["qemu"]
    again = {"reconnect-ms": 1000} if (version["major"], version["minor"]) >= (9, 2) else {"reconnect": 1}
    qmp("chardev-add", id="octo", backend={"type": "socket", "data": {
        "addr": {"type": "inet", "data": {"host": "127.0.0.1", "port": str(redir)}},
        "server": False, **again}})
    extra = {"pcap": str(Path(args.pcap).resolve())} if args.pcap else {}
    try:
        qmp("device_add", driver="usb-redir", chardev="octo", id="octo0", bus="xhci.0", **extra)
    except QmpError:
        qmp("chardev-remove", id="octo")
        raise
    STATE.write_text(json.dumps({"redir": redir}))
    print("virtual OCTO plugged in")


def stop(_):
    with process(PIDFILE) as fd:
        if fd is not None:
            try:
                detach(None)
            except (OSError, RuntimeError):
                pass
            if guest("shutdown /s /t 0", check=False, capture=True).returncode != 0:
                try:
                    qmp("system_powerdown")
                except (OSError, RuntimeError):
                    pass
            if not exited(fd, 180):
                terminate(fd)
    stop_pidfile(TPM_PID)
    for path in (QMP, VNC, TPM_SOCK, PIDFILE):
        path.unlink(missing_ok=True)
    print("guest stopped")


def snapshot_paths(name):
    require_stopped()
    if not name or Path(name).name != name or name in (".", ".."):
        sys.exit("give a snapshot name without a path")
    return LOCAL / f"tpm-{name}", LOCAL / f"uefi-vars-{name}.qcow2"


def snapshot(args):
    tpm, uefi = snapshot_paths(args.name)
    if tpm.exists() or uefi.exists():
        sys.exit("snapshot files already exist")
    if not VARS.is_file() or shutil.which("swtpm") and not TPM_DIR.is_dir():
        sys.exit("missing guest TPM or UEFI state")
    TPM_DIR.mkdir(parents=True, exist_ok=True)
    run("qemu-img", "snapshot", "-c", args.name, DISK)
    shutil.copytree(TPM_DIR, tpm)
    shutil.copy2(VARS, uefi)


def revert(args):
    tpm, uefi = snapshot_paths(args.name)
    if not tpm.is_dir() or not uefi.is_file():
        sys.exit("missing snapshot TPM or UEFI state")
    run("qemu-img", "snapshot", "-a", args.name, DISK)
    if TPM_DIR.exists():
        shutil.rmtree(TPM_DIR)
    shutil.copytree(tpm, TPM_DIR)
    shutil.copy2(uefi, VARS)


def snapshots(_):
    run("qemu-img", "snapshot", "-l", DISK)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--force", action="store_true")
    p.add_argument("--wait", action="store_true", help="wait until the install powers the guest off")
    p.set_defaults(func=prepare)
    p = sub.add_parser("start")
    p.add_argument("--redir", type=int, help="port of the virtual OCTO's usbredir server")
    p.set_defaults(func=start)
    p = sub.add_parser("ssh")
    p.add_argument("command", nargs=argparse.REMAINDER)
    p.set_defaults(func=ssh)
    for name, func in (("put", put), ("get", get)):
        p = sub.add_parser(name)
        p.add_argument("src")
        p.add_argument("dest")
        p.set_defaults(func=func)
    p = sub.add_parser("job")
    p.add_argument("script")
    p.add_argument("--wait", type=int, default=0)
    p.set_defaults(func=job)
    p = sub.add_parser("shot")
    p.add_argument("file")
    p.set_defaults(func=shot)
    p = sub.add_parser("click")
    p.add_argument("x", type=int)
    p.add_argument("y", type=int)
    p.add_argument("--right", action="store_true")
    p.add_argument("--double", action="store_true")
    p.set_defaults(func=click)
    p = sub.add_parser("scroll")
    p.add_argument("clicks", type=int, help="wheel clicks, negative scrolls up")
    p.add_argument("x", type=int, nargs="?")
    p.add_argument("y", type=int, nargs="?")
    p.set_defaults(func=scroll)
    p = sub.add_parser("keys")
    p.add_argument("keys", nargs="+")
    p.set_defaults(func=keys)
    p = sub.add_parser("type")
    p.add_argument("text")
    p.set_defaults(func=type_text)
    p = sub.add_parser("attach")
    p.add_argument("--port", type=int, help="usbredir port, if the guest was started without --redir")
    p.add_argument("--pcap", help="record the guest's USB traffic with the virtual OCTO to this file")
    p.set_defaults(func=attach)
    for name, func in (("detach", detach), ("stop", stop), ("snapshots", snapshots)):
        sub.add_parser(name).set_defaults(func=func)
    for name, func in (("snapshot", snapshot), ("revert", revert)):
        p = sub.add_parser(name)
        p.add_argument("name")
        p.set_defaults(func=func)
    args = parser.parse_args()
    if args.cmd in ("prepare", "start"):
        LOCAL.mkdir(mode=0o700, parents=True, exist_ok=True)
        LOCAL.chmod(0o700)
    if getattr(args, "command", None) and args.command[:1] == ["--"]:
        args.command = args.command[1:]
    args.func(args)


if __name__ == "__main__":
    main()
