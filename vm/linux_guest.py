#!/usr/bin/env python3
"""A throwaway Fedora guest that meets the virtual OCTO, run as the user, without root or libvirt.

  vm/linux_guest.py prepare            build local/vm/guest.qcow2 from the Fedora Cloud image (once)
  vm/linux_guest.py start [--redir PORT] [--usbip]
                                       boot a fresh overlay; with --redir the guest gets the virtual
                                       OCTO from a usbredir server on 127.0.0.1:PORT
  vm/linux_guest.py ssh -- COMMAND...  run a command in the guest as root
  vm/linux_guest.py stop               power the guest off and drop its overlay

The guest reaches this computer as 10.0.2.2, so `usbip attach -r 10.0.2.2 -b BUSID` inside it takes
the virtual OCTO from a USB/IP server here. The guest never gets the real OCTO: no USB device of this
computer is passed to it. coldplatectl from local/vm/coldplate (an extracted AppImage) is at
/opt/coldplate/coldplatectl inside.
"""

import argparse
import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL = ROOT / "local" / "vm"
BASE = LOCAL / "Fedora-Cloud-Base-Generic-45-1.4.x86_64.qcow2"
PREPARED = LOCAL / "guest.qcow2"
OVERLAY = LOCAL / "run.qcow2"
KEY = LOCAL / "id_ed25519"
PIDFILE = LOCAL / "qemu.pid"
MONITOR = LOCAL / "monitor.sock"
CONSOLE = LOCAL / "console.log"
SSH_PORT = 2222
COLDPLATE = LOCAL / "coldplate" / "squashfs-root" / "usr" / "bin"
PACKAGES = ["usbutils", "usbip", "lm_sensors", "kernel-modules", "kernel-modules-extra", "python3", "hidapi"]


def run(*args, **kw):
    return subprocess.run([str(a) for a in args], check=True, **kw)


def ssh_args(port=None):
    return ["ssh", "-i", str(KEY), "-p", str(port or SSH_PORT), "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=5",
            "tester@127.0.0.1"]


def seed_iso(path, first_boot, folder=None):
    if folder is None:
        folder = LOCAL / "seed"
        shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    pub = KEY.with_suffix(".pub").read_text().strip()
    user = ["#cloud-config", "users:", "  - name: tester", "    sudo: ALL=(ALL) NOPASSWD:ALL",
            "    shell: /bin/bash", "    ssh_authorized_keys:", f"      - {pub}"]
    if first_boot:
        user += ["package_upgrade: false", "runcmd:",
                 "  - [dnf, -y, upgrade, --refresh, 'kernel*']",
                 "  - [dnf, -y, install, " + ", ".join(PACKAGES) + "]",
                 "  - [cloud-init, clean, --logs]",
                 "  - [poweroff]"]
    (folder / "user-data").write_text("\n".join(user) + "\n")
    (folder / "meta-data").write_text("instance-id: virtual-octo-guest\nlocal-hostname: octo-guest\n")
    run("xorriso", "-as", "mkisofs", "-quiet", "-o", path, "-V", "cidata", "-J", "-r", folder)


def files_iso(path):
    folder = LOCAL / "files"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    for name in ("coldplatectl",):
        shutil.copy2(COLDPLATE / name, folder / name)
    run("xorriso", "-as", "mkisofs", "-quiet", "-o", path, "-V", "octofiles", "-J", "-r", folder)


def qemu_command(disk, seed, extra, *, network, console, monitor):
    args = ["qemu-system-x86_64", "-enable-kvm", "-cpu", "host", "-m", "2048", "-smp", "2",
            "-drive", f"file={disk},if=virtio,format=qcow2",
            "-drive", f"file={seed},media=cdrom,readonly=on",
            "-netdev", network,
            "-device", "virtio-net-pci,netdev=n0",
            "-device", "qemu-xhci,id=xhci",
            "-display", "none", "-serial", f"file:{console}",
            "-monitor", f"unix:{monitor},server,nowait"] + extra
    return args


def qemu(disk, seed, extra, daemon=True):
    args = qemu_command(disk, seed, extra, console=CONSOLE, monitor=MONITOR,
                        network=f"user,id=n0,hostfwd=tcp:127.0.0.1:{SSH_PORT}-:22")
    if daemon:
        args += ["-daemonize", "-pidfile", str(PIDFILE)]
    return run(*args)


def prepare(_):
    if not BASE.exists():
        sys.exit(f"missing {BASE}; download the Fedora 45 Cloud Base Generic image there first")
    if not KEY.exists():
        run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "virtual-octo-guest", "-f", KEY)
    PREPARED.unlink(missing_ok=True)
    run("qemu-img", "create", "-q", "-f", "qcow2", "-b", BASE, "-F", "qcow2", PREPARED, "12G")
    seed = LOCAL / "seed-first.iso"
    seed_iso(seed, first_boot=True)
    print("first boot: upgrading the kernel and installing", ", ".join(PACKAGES), "(several minutes)")
    qemu(PREPARED, seed, [], daemon=False)
    print("prepared", PREPARED)


def wait_ssh(timeout):
    end = time.time() + timeout
    while time.time() < end:
        probe = subprocess.run(ssh_args() + ["true"], capture_output=True)
        if probe.returncode == 0:
            return True
        time.sleep(2)
    return False


def start(args):
    if PIDFILE.exists():
        sys.exit("a guest runs already; vm/linux_guest.py stop first")
    if not PREPARED.exists():
        sys.exit("run vm/linux_guest.py prepare first")
    OVERLAY.unlink(missing_ok=True)
    run("qemu-img", "create", "-q", "-f", "qcow2", "-b", PREPARED, "-F", "qcow2", OVERLAY)
    seed = LOCAL / "seed.iso"
    seed_iso(seed, first_boot=False)
    files = LOCAL / "files.iso"
    files_iso(files)
    extra = ["-drive", f"file={files},media=cdrom,readonly=on"]
    if args.redir:
        extra += ["-chardev", f"socket,id=octo,host=127.0.0.1,port={args.redir},reconnect-ms=1000",
                  "-device", "usb-redir,chardev=octo,id=octo0,bus=xhci.0"]
    CONSOLE.unlink(missing_ok=True)
    qemu(OVERLAY, seed, extra)
    if not wait_ssh(240):
        sys.exit(f"the guest did not answer on ssh; see {CONSOLE}")
    guest("mkdir -p /opt/coldplate /mnt/files && (mount -o ro LABEL=octofiles /mnt/files || "
          "mount -o ro /dev/disk/by-label/octofiles /mnt/files) && cp /mnt/files/* /opt/coldplate/ "
          "&& chmod +x /opt/coldplate/*")
    if args.usbip:
        guest("modprobe vhci-hcd")
    print("guest up; ssh port", SSH_PORT)


def guest(command, check=True):
    return subprocess.run(ssh_args() + ["sudo bash -c " + shlex.quote(command)], check=check)


def ssh(args):
    command = " ".join(args.command)
    sys.exit(guest(command, check=False).returncode)


def stop(_):
    if MONITOR.exists():
        try:
            with socket.socket(socket.AF_UNIX) as s:
                s.connect(str(MONITOR))
                s.sendall(b"system_powerdown\n")
        except OSError:
            pass
    if PIDFILE.exists():
        pid = int(PIDFILE.read_text().strip())
        for _ in range(60):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(1)
        else:
            os.kill(pid, signal.SIGTERM)
        PIDFILE.unlink(missing_ok=True)
    MONITOR.unlink(missing_ok=True)
    OVERLAY.unlink(missing_ok=True)
    print("guest stopped")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("prepare").set_defaults(func=prepare)
    p = sub.add_parser("start")
    p.add_argument("--redir", type=int, help="port of the virtual OCTO's usbredir server")
    p.add_argument("--usbip", action="store_true", help="load vhci-hcd so the guest can usbip attach")
    p.set_defaults(func=start)
    p = sub.add_parser("ssh")
    p.add_argument("command", nargs=argparse.REMAINDER)
    p.set_defaults(func=ssh)
    sub.add_parser("stop").set_defaults(func=stop)
    args = parser.parse_args()
    if getattr(args, "command", None) and args.command[:1] == ["--"]:
        args.command = args.command[1:]
    args.func(args)


if __name__ == "__main__":
    main()
