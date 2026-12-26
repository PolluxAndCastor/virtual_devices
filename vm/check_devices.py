import argparse
import json
import socket
import subprocess
import tempfile
import time
from pathlib import Path

from devices.octo.device import STATUS_PERIOD_MS
from virtual_devices.lab import lab, parse
from virtual_devices.models import CATALOG, profile
from . import linux_guest


PROBE = """
import fcntl
import json
import os
import select
import sys
import time
from pathlib import Path

expected = json.loads(sys.argv[1])
found = {}
for node in Path('/sys/class/hidraw').glob('hidraw*'):
    for parent in (node / 'device').resolve().parents:
        if not (parent / 'idVendor').exists():
            continue
        if (parent / 'idVendor').read_text().strip() != '0c70':
            break
        serial = (parent / 'serial').read_text().strip()
        if serial in expected:
            interface = next(p for p in (node / 'device').resolve().parents if (p / 'bInterfaceNumber').exists())
            if int((interface / 'bInterfaceNumber').read_text(), 16) != expected[serial][-1]:
                break
        if serial in found:
            raise RuntimeError('duplicate serial ' + serial)
        product = int((parent / 'idProduct').read_text().strip(), 16)
        found[serial] = (node.name, product)
        break
if found.keys() != expected.keys():
    raise RuntimeError(f'unexpected enumeration {found.keys()} expected {expected.keys()}')
for serial, (key, pid, code, length, feature, period, interface) in expected.items():
    node, product = found[serial]
    if product != pid:
        raise RuntimeError(f'{serial} {product} != {pid}')
    if length:
        with open('/dev/' + node, 'rb', buffering=0) as stream:
            if feature:
                data = bytearray(length + 1)
                data[0] = code
                size = fcntl.ioctl(stream, 0xc0004807 | len(data) << 16, data)
                data = data[:size]
            else:
                times = []
                for _ in range(6):
                    if not select.select([stream], [], [], 5)[0]:
                        raise RuntimeError('no interrupt report from ' + key)
                    data = os.read(stream.fileno(), 4096)
                    times.append(time.monotonic())
                pace = (times[-1] - times[0]) * 1000 / (len(times) - 1)
                if abs(pace - period) > period / 20:
                    raise RuntimeError(f'{key} sends every {pace:.0f} ms, expected {period} ms')
            if len(data) != length or data[0] != code:
                raise RuntimeError(f'{key} got {len(data)} bytes, expected {length} with ID {code}')
    print(f'{key} {serial} {node} on interface {interface}: {length} bytes'
          + ('' if feature or not length else f' every {pace:.0f} ms'), flush=True)
"""


def check(keys):
    guest = linux_guest
    with tempfile.TemporaryDirectory(dir=guest.LOCAL) as temp:
        folder = Path(temp)
        disk = folder / "check.qcow2"
        guest.run("qemu-img", "create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", guest.PREPARED, disk)
        with lab(folder, keys) as records:
            extra, expected = [], {}
            for i, (spec, record) in enumerate(zip(keys, records)):
                key, firmware, unit = parse(spec)
                model = profile(key, firmware, unit=unit)
                status = model["status"]
                expected[record["serial"]] = [spec, model["pid"], status[0] if status else 0, len(status),
                                              model.get("status_feature", False), model.get("period_ms", STATUS_PERIOD_MS),
                                              model.get("interface", 1)]
                extra.extend(["-chardev", f"socket,id=v{i},host=127.0.0.1,port={record['usbredir']}",
                              "-device", f"usb-redir,chardev=v{i},bus=xhci.0"])
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            network = f"user,id=n0,restrict=on,hostfwd=tcp:127.0.0.1:{port}-:22"
            cmd = guest.qemu_command(disk, guest.LOCAL / "seed.iso", extra, network=network,
                                     console=folder / "console", monitor=folder / "monitor")
            machine = subprocess.Popen(cmd)
            try:
                ssh = guest.ssh_args(port)
                until = time.monotonic() + 110
                while machine.poll() is None and time.monotonic() < until:
                    if subprocess.run([*ssh, "true"], stderr=subprocess.DEVNULL, timeout=10).returncode == 0:
                        break
                    time.sleep(1)
                else:
                    raise RuntimeError("guest did not start")
                subprocess.run([*ssh, "sudo udevadm settle && sudo python3 - '" + json.dumps(expected) + "'"],
                               input=PROBE, text=True, check=True, timeout=120)
            finally:
                machine.terminate()
                try:
                    machine.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    machine.kill()
                    machine.wait()


def main():
    parser = argparse.ArgumentParser(description="Check USB enumeration and report reads in a disposable Linux VM")
    parser.add_argument("models", nargs="*", metavar="MODEL[:FIRMWARE[:UNIT]]")
    keys = parser.parse_args().models or [*CATALOG[:3], "quadro", *CATALOG[3:]]
    for start in range(0, len(keys), 7):
        check(keys[start:start + 7])


if __name__ == "__main__":
    main()
