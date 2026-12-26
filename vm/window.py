"""Exercise the real window over a private socket to a disposable guest."""

import argparse
import hashlib
import os
import select
import shlex
import socket
import subprocess
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

from virtual_octo import fixture
from virtual_octo.clock import RealClock
from virtual_octo.descriptors import OK, STALL
from virtual_octo.device import Device
from virtual_octo.reports import SAVE_REPORT, sealed
from virtual_octo.usbredir import UsbredirServer
from vm import linux_guest as guest
from vm.usbpcap import transfers


def wait(check, label, timeout=15):
    end = time.monotonic() + timeout
    while not check():
        if time.monotonic() >= end:
            raise RuntimeError("timeout waiting for " + label)
        time.sleep(0.1)


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


ACCESS = """
set -eu
umask 077
test "$(id -un)" = tester
set -- /sys/bus/hid/devices/0003:0C70:F011.*/hidraw/hidraw*
test "$#" = 1 && test -d "$1" || exit 1
hid=/dev/${1##*/}
found=0
for d in /sys/bus/usb/devices/*; do
    test -f "$d/idVendor" || continue
    test "$(cat "$d/idVendor")" = 0c70 || continue
    test "$(cat "$d/idProduct")/$(cat "$d/serial")" = f011/10000-00001
    node=$(printf "/dev/bus/usb/%03d/%03d" "$(cat "$d/busnum")" "$(cat "$d/devnum")")
    found=$((found+1))
done
test "$found" = 1
sudo -n chown tester "$node" "$hid"
"""

SETUP = ACCESS + """
export HOME=/home/tester/window
export XDG_RUNTIME_DIR=$HOME/run
unset DBUS_SESSION_BUS_ADDRESS DISPLAY WAYLAND_DISPLAY
mkdir -p "$XDG_RUNTIME_DIR"
chmod +x ./coldplated
nohup ./coldplated run >"$HOME/log" 2>&1 </dev/null &
"""


RELAY = """
import os, select, socket
s = socket.socket(socket.AF_UNIX)
s.connect("/home/tester/window/run/coldplate/engine.sock")
while True:
    for source in select.select([0, s], [], [])[0]:
        data = os.read(0, 65536) if source == 0 else s.recv(65536)
        if not data:
            raise SystemExit()
        if source == 0:
            s.sendall(data)
        else:
            view = memoryview(data)
            while view:
                view = view[os.write(1, view):]
"""


@contextmanager
def forward(path, ssh, log):
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(path))
        listener.listen(4)
        listener.settimeout(0.25)
        done = threading.Event()

        def serve():
            with ExitStack() as stack:
                while not done.is_set():
                    try:
                        conn, _ = listener.accept()
                    except TimeoutError:
                        continue
                    with conn:
                        proc = subprocess.Popen([*ssh, "python3 -c " + shlex.quote(RELAY)],
                                                stdin=conn, stdout=conn, stderr=log)
                        stack.callback(stop, proc)

        worker = threading.Thread(target=serve)
        worker.start()
        try:
            yield
        finally:
            done.set()
            worker.join()


class Window:
    def __init__(self, process, folder):
        self.process = process
        self.folder = folder

    def run(self, line):
        self.process.stdin.write(line + "\necho ok\n")
        self.process.stdin.flush()
        if not select.select([self.process.stdout], [], [], 25)[0]:
            raise RuntimeError("window timed out")
        if self.process.stdout.readline().strip() != 'ok':
            raise RuntimeError("window interaction failed: " + line)

    def enter(self, x, y, value):
        self.click(x, y)
        self.run(f"xdotool key ctrl+a; xdotool type --delay 60 -- {shlex.quote(value)}; xdotool key Return")

    def power(self, percent):
        self.enter(490, 747, str(percent))

    def shot(self, name):
        self.run(f'sleep .5; import -window "$win" /out/{name}.png')

    def click(self, x, y):
        self.run(f'xdotool mousemove --window "$win" {x} {y} click 1; sleep .25')


def desktop(binary, bridge, output):
    command = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv"]
    for key, value in dict(PATH="/usr/bin", HOME="/tmp/home", DISPLAY=":11",
                           XDG_RUNTIME_DIR="/tmp/run", COLDPLATE_SOCKET="/bridge/engine.sock",
                           SLINT_BACKEND="winit", LIBGL_ALWAYS_SOFTWARE="1", LANG="C.UTF-8", TZ="UTC").items():
        command += ["--setenv", key, value]
    return command + [
        "--dev", "/dev", "--proc", "/proc", "--ro-bind", "/usr", "/usr",
        "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
        "--symlink", "usr/lib64", "/lib64", "--ro-bind", "/etc/fonts", "/etc/fonts",
        "--tmpfs", "/tmp", "--ro-bind", binary, "/coldplate",
        "--ro-bind", bridge, "/bridge", "--bind", output, "/out",
        "--chdir", "/tmp", "/usr/bin/bash", "-es",
    ]


@contextmanager
def session(binaries, folder, design):
    with ExitStack() as stack:
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory(dir="/tmp")))
        bridge = tmp / "bridge"
        bridge.mkdir()
        output = folder / "screens"
        output.mkdir()
        log = stack.enter_context((folder / "run.log").open("w"))

        def launch(cmd, **kw):
            process = subprocess.Popen(cmd, stderr=log, **kw)
            stack.callback(stop, process)
            return process

        clock = RealClock()
        device = Recorded(clock)
        stack.callback(device.close)
        clock.start()
        stack.callback(clock.stop)
        server = UsbredirServer(device, clock, 0)
        server.start()
        stack.callback(server.stop)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        disk = tmp / "run.qcow2"
        subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", "-F", "qcow2",
                        "-b", guest.PREPARED, disk], check=True)
        seed = tmp / "seed.iso"
        guest.seed_iso(seed, False, tmp / "seed")
        machine = launch(guest.qemu_command(disk, seed, [
            "-chardev", f"socket,id=octo,host=127.0.0.1,port={server.port}",
            "-device", f"usb-redir,chardev=octo,bus=xhci.0,pcap={folder}/guest.pcap",
        ], console=folder / "console.log", monitor=tmp / "monitor",
            network=f"user,id=n0,restrict=on,hostfwd=tcp:127.0.0.1:{port}-:22"), stdout=log)
        ssh = guest.ssh_args(port)
        ssh[1:1] = ["-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes"]

        def ready():
            if machine.poll() is not None:
                raise RuntimeError("guest exited")
            return subprocess.run([*ssh, "true"], stdout=log, stderr=log).returncode == 0

        wait(ready, "guest startup", 120)
        with (binaries / "coldplated").open("rb") as source:
            subprocess.run([*ssh, "cat > coldplated"], stdin=source, check=True, timeout=50)
        subprocess.run([*ssh, SETUP], check=True, timeout=30)
        sock = bridge / "engine.sock"
        stack.enter_context(forward(sock, ssh, log))
        wait(lambda: device.counters.get("query"), "guest service", 45)
        window = Window(launch(desktop(binaries / "coldplate", bridge, output),
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True), output)
        window.run("mkdir -m 700 /tmp/home /tmp/run /tmp/.X11-unix")
        window.run("Xvfb :11 -nolisten tcp -ac -screen 0 1600x1050x24 -extension GLX >&2 & sleep .5")
        window.run(f"/coldplate --page fans --fan 8 --design {design} >&2 & sleep 6")
        window.run('win=$(xdotool search --sync --onlyvisible --name Coldplate | head -1); test -n "$win"')
        window.run('xdotool windowfocus "$win" windowsize "$win" 1400 960; sleep .5')
        window.click(1362, 69)
        def reattach():
            return subprocess.run([*ssh, ACCESS], stdout=log, stderr=log, timeout=10).returncode == 0

        yield window, device, reattach
        if machine.poll() is not None:
            raise RuntimeError("connection lost")


class Recorded(Device):
    def __init__(self, clock):
        super().__init__(clock)
        self.traffic = []

    def control(self, setup, data=b""):
        with self.lock:
            reply = super().control(setup, data)
            if setup[:2] in (b"\x21\x09", b"\xa1\x01"):
                self.traffic.append((bytes(setup), bytes(data) or reply.data, reply.kind))
            return reply


def patched(source, offset, data):
    result = bytearray(source)
    result[offset:offset + len(data)] = data
    return sealed(result)


# Independent edits in the Windows software X.96, each from the OCTO 1021 fixture.
REFERENCES = {
    "rename": ("windows-a.pcap", "8d7ada7651ccf535bfd1df340d615c4ff92ec3171aabcf354f02af78c8a21658"),
    "power": ("roundtrip/edit0.pcap", "8a5981233ee97e3708cbc51d57fde91d8da87bda8968d8af93632939eb53fae9"),
    "flow": ("correction/edit0.pcap", "f356d57a8f048c8b4dac351d526faff69cf9c956c0b762010501e5482af94eac"),
    "offset": ("offset/edit0.pcap", "a2aa966eaa6a54c85e36c0bcde23e920c1356696092c2141ccaeb5c71c844d85"),
}


REREADS = {
    "power": "4a7fae0e794de3c1e85e4285d2b3aa8cf522b85d78bb2e023f59a4b5c86c738f",
    "flow": "f6ee2ed79d3f1645639e1708d5ae6fd8d37c399bd8e33765264809565316aede",
    "offset": "f2b2bd60a6d5148fc52d31aa86271a73eca7341e146dcd095e662f397b3397ab",
}


def controls(path, digest):
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("unreviewed capture " + path.name)
    for packet in transfers(path):
        setup = packet["setup"] or b""
        if setup[:2] not in (b"\xa1\x01", b"\x21\x09"):
            continue
        data = packet["data"]
        if packet["error"] or packet["status"] or not data or data[0] != setup[2]:
            raise ValueError("incomplete control transfer")
        yield packet["in"], data


def windows_edit(folder, label):
    filename, digest = REFERENCES[label]
    path = folder / filename
    baseline = {key: fixture(f"feature-{key:02}.bin") for key in (3, 8)}
    seen = set()
    packets = controls(path, digest)
    for reading, data in packets:
        if reading:
            if baseline.get(data[0]) != data:
                raise ValueError("different starting state")
            seen.add(data[0])
            continue
        if seen != baseline.keys() or data != sealed(data):
            raise ValueError("unverified Windows edit")
        if label == "rename":
            # The names recording continues with other edits. Only the first edit is paired.
            return data
        if list(packets) != [(False, SAVE_REPORT)]:
            raise ValueError("missing save or extra Windows writes")
        reread = controls(path.with_name("reread0.pcap"), REREADS[label])
        if set(reread) != {(True, data), (True, baseline[8])}:
            raise ValueError("Windows did not read back the saved reports")
        return data
    raise ValueError("no Windows edit")


def compare_windows(label, actual, recorded):
    # Windows synchronises five follower chart scales and rounds two unrelated curve points.
    expected = actual
    if label == "flow":
        # Both correction captures also switched from 169 to 167 pulses per litre.
        if actual[6:8] != b"\x00\xa9":
            raise ValueError("flow correction changed the calibration")
        expected = patched(expected, 6, b"\x00\xa7")
    if label in ("power", "offset", "flow"):
        for offset, value in [(25, 1400), (34, 1400), (52, 1400), (61, 1400),
                              (70, 1400), (335, 3822), (341, 8073)]:
            expected = patched(expected, offset, value.to_bytes(2, "big"))
    if actual != sealed(actual) or expected != recorded:
        raise ValueError("edit differs from the reviewed Windows recording: " + label)


def verified_transfer(events, expected):
    sent = [(i, data, result) for i, (setup, data, result) in enumerate(events)
            if setup[:2] == b"\x21\x09"]
    if [(data, result) for _, data, result in sent] != [(expected, OK), (SAVE_REPORT, OK)]:
        raise ValueError("unexpected write or save")
    start, end = sent[0][0], sent[1][0]
    if not any(setup[:3] == b"\xa1\x01" + expected[:1] and data == expected and result == OK
               for setup, data, result in events[start + 1:end]):
        raise ValueError("missing read-back before save")


def workflow(w, d, reattach, references):
    settings, names = fixture("feature-03.bin"), fixture("feature-08.bin")
    verified = []

    def step(label, action, target=settings, labels=names):
        old = d.memory.settings, d.memory.names
        writes = []
        if target != old[0]:
            writes.append(target)
        if labels != old[1]:
            writes.append(labels)
        if len(writes) != 1:
            raise ValueError("each action must change one report")
        before = len(d.traffic)
        action()
        wait(lambda: (d.memory.settings, d.memory.names) == (target, labels), label)
        w.shot(label)
        wait(lambda: (d.memory.flash.settings, d.memory.flash.names) == (target, labels),
             "save " + label)
        with d.lock:
            verified_transfer(d.traffic[before:], writes[0])
        if label in references:
            compare_windows(label, writes[0], references[label])
            print("Windows comparison passed", label, flush=True)
        verified.append(label)
        print("verified", label, flush=True)

    if any(setup[:2] == b"\x21\x09" for setup, _, _ in d.traffic):
        raise ValueError("unexpected startup writes")
    w.shot("initial")
    step("rename", lambda: w.enter(540, 948, "Air 8"),
         labels=patched(names, 171, b"Air 8".ljust(24, b"\0")))
    step("name-back", lambda: w.enter(540, 948, "Fan 8"))
    with d.lock:
        d.plant.set_environment({"headers": {8: "spare"}})
    # Windows X.96 on output 8 changed only the mode byte and checksum.
    step("target", lambda: w.click(582, 645), patched(settings, 685, b"\x01"))
    step("curve", lambda: w.click(727, 645), patched(settings, 685, b"\x02"))
    step("preset", lambda: w.click(435, 645))
    step("power", lambda: w.power(37), patched(settings, 686, b"\x0e\x74"))
    w.shot("running")
    before = len(d.traffic)
    saved = d.memory.settings
    d.power_cut()
    time.sleep(3)
    w.shot("disconnected")
    d.power_on()
    wait(reattach, "new guest device nodes")
    wait(lambda: {saved, names} <= {data for setup, data, status in d.traffic[before:]
                                   if setup[:2] == b"\xa1\x01" and status == OK},
         "service to reload the saved reports", 35)
    time.sleep(2)
    w.shot("reconnected")
    if any(setup[:2] == b"\x21\x09" for setup, _, _ in d.traffic[before:]):
        raise ValueError("unexpected write on reconnection")
    print("verified restart with saved preset", flush=True)
    w.click(99, 546)
    time.sleep(1)
    step("profile", lambda: w.click(552, 120), patched(settings, 1628, b"\x02"))
    step("profile-back", lambda: w.click(420, 120), saved)
    w.click(105, 415)
    time.sleep(1)
    w.shot("retained")
    step("off", lambda: w.power(0))
    w.click(110, 369)
    time.sleep(1)
    step("offset", lambda: w.enter(552, 524, "-0.50"), patched(settings, 10, b"\xff\xce"))
    step("offset-back", lambda: w.enter(552, 524, "0"))
    w.click(1142, 80)
    step("flow", lambda: w.enter(559, 606, "-0.50"), patched(settings, 8, b"\xff\xce"))
    step("flow-back", lambda: w.enter(559, 606, "0"))
    w.click(101, 457)
    time.sleep(1)
    step("brightness", lambda: w.click(950, 116), patched(settings, 772, b"\x7f"))
    step("brightness-back", lambda: w.click(1363, 116))
    w.click(101, 503)
    time.sleep(1)
    w.shot("alarms")
    step("limit", lambda: w.enter(670, 594, "62.5"), patched(settings, 0x654, b"\x18\x6a"))
    step("limit-back", lambda: w.enter(670, 594, "50"))
    w.click(105, 415)
    time.sleep(1)
    d.faults.set("stall", targets=["write-settings"])
    before = len(d.traffic)
    w.power(37)
    target = patched(settings, 686, b"\x0e\x74")
    wait(lambda: sum(setup[:3] == b"\x21\x09\x03" and data == target and status == STALL
                     for setup, data, status in d.traffic[before:]) >= 2, "write stall")
    time.sleep(1)
    w.shot("stalled")
    d.faults.clear()
    if d.memory.settings != settings or d.memory.names != names:
        raise ValueError("refused edit changed the device")
    w.click(1321, 922)
    d.faults.set("checksum", targets=["settings"], count=1)
    before = len(d.traffic)
    w.power(37)
    wait(lambda: any(setup[:3] == b"\xa1\x01\x03" and data != sealed(data)
                     for setup, data, _ in d.traffic[before:]), "corrupt read-back")
    time.sleep(1)
    w.shot("unconfirmed")
    time.sleep(4)
    if any(setup[:3] == b"\x21\x09\x02" for setup, _, _ in d.traffic[before:]):
        raise ValueError("save attempted after failed verification")
    if d.memory.settings != target or d.memory.flash.settings != settings:
        raise ValueError("an unconfirmed edit should be in RAM only")
    if d.memory.names != names or d.memory.flash.names != names:
        raise ValueError("names changed during a settings edit")
    print(len(verified), "verified edits, a refused write and a corrupt read-back", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binaries", type=Path)
    parser.add_argument("--design", choices=("light", "dark"), default="light")
    parser.add_argument("--windows", type=Path, help="folder containing the four reviewed captures")
    args = parser.parse_args()
    references = ({k: windows_edit(args.windows, k) for k in REFERENCES} if args.windows else {})
    os.umask(0o077)
    binaries = args.binaries.resolve()
    for name in ("coldplate", "coldplated"):
        if not os.access(binaries / name, os.X_OK):
            parser.error("missing executable " + name)
    folder = Path(tempfile.mkdtemp(prefix="window-", dir=guest.LOCAL))
    print(folder, flush=True)
    with session(binaries, folder, args.design) as (w, d, reattach):
        try:
            workflow(w, d, reattach, references)
        except Exception as error:
            try:
                w.shot("failure")
            except (OSError, RuntimeError) as capture:
                error.add_note(f"Could not capture the failed window: {capture}")
            raise


if __name__ == "__main__":
    main()
