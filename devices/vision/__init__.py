from devices._reports import identification


def build(firmware=None):
    device = identification("VISION", 0xF00C, firmware)
    device.update(interface=0, auxiliary={1: (9, 4), 2: (3, 2)}, inventory={
        (1, 1): 272, (2, 2): 11, (2, 4): 51, (3, 3): 989, (3, 5): 1028,
        (3, 7): 12, (3, 8): 3091, (3, 9): 141, (3, 10): 71,
    })
    return device


def update(status, reports, elapsed_ms):
    pass
