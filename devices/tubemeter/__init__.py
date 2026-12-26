from devices._reports import identification


def build(firmware=None):
    return identification("tubemeter", 0xF0B1, firmware)


def update(status, reports, elapsed_ms):
    pass
