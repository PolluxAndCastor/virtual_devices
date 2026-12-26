from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "octo-1021"
SERIAL = "10000-00001"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def build(firmware=None):
    from .reports import SAVE_REPORT

    return dict(name="OCTO", pid=0xf011, firmware=1021 if firmware is None else firmware,
                status=fixture("input-01.bin"), settings=fixture("feature-03.bin"),
                names=fixture("feature-08.bin"), checksum="crc16_usb", save=SAVE_REPORT,
                save_kind="output", sensor_len=67)
