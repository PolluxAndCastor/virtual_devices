# Descriptors read from the real OCTO

This folder holds the endpoint 0 answers the simulator serves, as read from a real OCTO.
The table lists each file with the request that read it.

They were read on 9 December 2026 from an OCTO with firmware 1021, through usbfs.
The reads used standard read-only control requests on endpoint 0 while the device was in use (**seen**).

| File | Request (bmRequestType bRequest wValue wIndex wLength) | Answer |
|---|---|---|
| `bos.bin` | `80 06 0F00 0000 00FF` | 33 bytes, one capability: the MS OS 2.0 platform capability, vendor code 7, set length 178 |
| `string0.bin` | `80 06 0300 0000 00FF` | LANGID 0x0409 only |
| `string1.bin` … `string5.bin` | `80 06 03nn 0409 00FF` | manufacturer, product, serial, configuration, interface. `string3.bin` is made up: the serial `10000-00001` in the real string's length |
| `string0xEE.bin` | `80 06 03EE 0000 00FF` | `MSFT100`, vendor code 7 |
| `msos20.bin` | `C0 07 0000 0007 00B2` | 178 bytes: WinUSB on function 0 (interface 0), DeviceInterfaceGUIDs `{99c4bbb0-e925-4397-afee-981cd0702166}` |
| `msos10-compat-hdr.bin` | `C0 07 0000 0004 0010` | 16 zero bytes |
| `msos10-compat.bin` | `C0 07 0000 0004 00FF` | 40 zero bytes |
| `msos10-props-if0.bin` | `C1 07 0000 0005 00FF` | 146 zero bytes |
| `msos10-props-dev.bin` | `C0 07 0000 0005 00FF` | 146 zero bytes |
| `status-device.bin` | `80 00 0000 0000 0002` | `00 00` |
| `configuration.bin` | `80 08 0000 0000 0001` | `01` |

Stalled (EPIPE): the device qualifier (`80 06 0600 0000 000A`) and the
other-speed configuration (`80 06 0700 0000 00FF`).

Not read, as the kernel and the Coldplate service held the interfaces:
interface and endpoint status, GET_INTERFACE, and the report descriptor by
interface request. The report descriptor is in
[`../hid-report-descriptor-hidraw5.bin`](../hid-report-descriptor-hidraw5.bin).
