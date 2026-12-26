from devices import highflow_usb


def build(firmware=None):
    return {**highflow_usb.build(firmware), "name": "mps flow 100"}


def update(status, reports, elapsed_ms):
    highflow_usb.update(status, reports, elapsed_ms)
