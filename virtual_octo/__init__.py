import sys

from devices.octo import FIXTURES, SERIAL, device, firmware, fixture, memory, plant, reports
from virtual_devices import clock, control, descriptors, usbip, usbredir

for module in (device, firmware, memory, plant, reports, clock, control, descriptors, usbip, usbredir):
    sys.modules[f"{__name__}.{module.__name__.split('.')[-1]}"] = module
