from devices._reports import identification


def build(firmware=None):
    return identification("aquaduct mark IV / V", 0xF002, firmware)


def update(status, reports, elapsed_ms):
    pass
