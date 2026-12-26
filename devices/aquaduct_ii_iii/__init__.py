from devices._reports import identification


def build(firmware=None):
    return identification("aquaduct mark II / III", 0xF0B8, firmware)


def update(status, reports, elapsed_ms):
    pass
