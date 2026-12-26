from devices._reports import identification


def build(firmware=None):
    return identification("aquaero 4", 0xF0B0, firmware)


def update(status, reports, elapsed_ms):
    pass
