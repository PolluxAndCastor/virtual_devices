# usbredir: the device side

This page says how virtual_OCTO acts as the usb-host side of QEMU's usbredir
protocol. It is for anyone who works on the simulator's usbredir transport
or connects it to a QEMU or libvirt guest.

QEMU's `usb-redir` device is the usb-guest side. The simulator needs no
root: it is a plain TCP (or Unix socket) peer of QEMU. Nothing here touches
the host's USB. Which requests a guest sends, and what they need, is in
[hosts.md](hosts.md).

Contents:

- [How well each fact is known](#how-well-each-fact-is-known)
- [Sources](#sources)
- [Test runs](#test-runs)
- [Licence](#licence)
- [Transport](#transport)
- [Connection order](#connection-order)
- [Header](#header)
- [Packet types](#packet-types)
- [Status codes](#status-codes)
- [Capabilities](#capabilities)
- [Packet layouts](#packet-layouts)
- [Behaviour by packet](#behaviour-by-packet)
- [Full-speed device on qemu-xhci](#full-speed-device-on-qemu-xhci)
- [Observed enumeration by Linux 7.3.6 (run 2)](#observed-enumeration-by-linux-736-run-2)
- [Byte-level handshake (64-bit ids)](#byte-level-handshake-64-bit-ids)
- [QEMU command line](#qemu-command-line)
- [libvirt XML](#libvirt-xml)
- [Implementation notes for Python (stdlib only)](#implementation-notes-for-python-stdlib-only)
- [Open points](#open-points)
- [Contradictions and errata](#contradictions-and-errata)

## How well each fact is known

The marks are those of [behaviour.md](behaviour.md#evidence-and-sources).
On this page they mean:

| Mark | Meaning |
|---|---|
| seen | In a capture of our own test harness talking to a real QEMU (see "Test runs") |
| measured | Behaviour measured on that QEMU and guest |
| reported | Written in the protocol document or another project's docs |
| decoded | Read from source code: struct layouts, byte positions, code paths |
| assumed | Our choice, not backed by a source |
| open | Not known |

## Sources

| Short name | What | URL | Version |
|---|---|---|---|
| proto.md | usbredir protocol document, version 0.7 (19 May 2014) | https://gitlab.freedesktop.org/spice/usbredir/-/blob/main/docs/usb-redirection-protocol.md | commit f4406c50 (2026-03-06) = usbredir-0.15.0 + 1 |
| proto.h | `usbredirparser/usbredirproto.h` | same repository | same commit |
| compat.h | `usbredirparser/usbredirproto-compat.h` | same repository | same commit |
| parser.c | `usbredirparser/usbredirparser.c` | same repository | same commit |
| host.c | `usbredirhost/usbredirhost.c` (the real usb-host side) | same repository | same commit |
| redirect.c | QEMU `hw/usb/redirect.c` (the usb-guest side) | https://gitlab.com/qemu-project/qemu/-/blob/master/hw/usb/redirect.c | master 7223ad1c (2026-12-08, VERSION 11.1.93); file last changed 75cad51e. Same logic as tag v11.1.3: the diff is one `CHR_EVENT_RESIZE` case and a `.secure` flag |
| xhci.c | QEMU `hw/usb/hcd-xhci.c` | same repository | same commit |
| bus.c, core.c | QEMU `hw/usb/bus.c`, `hw/usb/core.c` | same repository | same commit |
| quirks | QEMU `hw/usb/quirks.c`, `quirks.h`, `quirks-ftdi-ids.h`, `quirks-pl2303-ids.h` | same repository | same commit |
| char-socket.c | QEMU `chardev/char-socket.c` | same repository | same commit |
| char.json | QEMU `qapi/char.json` | same repository | same commit |
| removed.rst | QEMU `docs/about/removed-features.rst` | same repository | same commit |
| libvirt docs | `docs/formatdomain.rst`, "Redirected devices" and "TCP client/server" | https://gitlab.com/libvirt/libvirt/-/blob/master/docs/formatdomain.rst | master bac195b1 (2026-12-07) |
| libvirt code | `src/qemu/qemu_chardev.c` lines 264-312, `src/conf/schemas/domaincommon.rng` lines 5327-5363 | https://gitlab.com/libvirt/libvirt | same commit |
| fixtures | `fixtures/octo-1021/lsusb-v.txt`, `usb-descriptors.bin` | this repository | serial already replaced |

Line numbers below refer to these versions.

## Test runs

All "seen" and "measured" facts come from these runs on 2026-12-09. Each run
used a throwaway Python server (`redir_probe.py`, kept out of the repository)
that served the fixture descriptors and logged every byte.

| Run | Guest | Result |
|---|---|---|
| 1 | SeaBIOS only, no disk | Handshake accepted; SeaBIOS read the device and configuration descriptors |
| 2 | Linux 7.3.6 (`-kernel`, `root=/dev/sda rootwait`, `usbhid.quirks=0x0c70:0xf011:0x400`) | Full enumeration; `hid-generic` bound interface 1; interrupt IN report of 327 bytes delivered as 6 fragments |
| 3 | Linux, server killed and restarted after 10 s | Guest saw a USB disconnect; QEMU reconnected after `reconnect-ms`; guest enumerated the device again |
| 4 | Linux, server sent `device_disconnect`, then the device again | QEMU sent `device_disconnect_ack`; guest saw unplug and replug |

Host: QEMU 11.1.3 (`qemu-11.1.3-1.fc45`), libvirt 12.6.0, `qemu-xhci`,
`-accel kvm` (runs 2-4) or `tcg` (run 1). QEMU's own log came from the
`usb-redir` property `debug=4`.

## Licence

| Item | Licence | Source |
|---|---|---|
| usbredirparser, usbredirhost | LGPL-2.1-or-later | headers of parser.c, host.c, proto.h; `meson.build` line 3 |
| `usbredirect` tool | GPL-2.0-or-later | `tools/usbredirect.1` |
| Protocol document | No licence notice in the file | proto.md (seen: no header) |
| QEMU `hw/usb/redirect.c` | MIT | file header |

We implement the protocol from proto.md and the struct layouts. We copy no
code. Struct layouts and numbers are the interface. (assumed: this is fine;
not legal advice.)

## Transport

- A reliable ordered byte stream: TCP or a Unix stream socket. (reported:
  proto.md lines 108-111)
- Either side may listen. QEMU's chardev decides. `usbredirect` offers both
  `--as` (server) and `--to` (client). (decoded: `tools/usbredirect.c` lines
  128-129)
- No framing beyond the usbredir header. Packets may arrive split or joined
  in any way. Read the header, then exactly `length` more bytes. (decoded:
  parser.c `usbredirparser_do_read`, lines 1013-1142)
- All integers are little-endian. All structs are packed. (reported: proto.md
  lines 109-111; decoded: proto.h `ATTR_PACKED`)
- Set `TCP_NODELAY`. (assumed: small packets, latency matters. QEMU's own
  side does not set it unless `nodelay=on`.)

## Connection order

1. Both sides send `hello` as soon as the connection is up. Neither waits for
   the other. Sources:
   - reported: proto.md lines 254-256;
   - decoded: redirect.c `usbredir_create_parser` lines 1286-1288 sends on
     chardev open; host.c lines 760-761 and 780 send at open;
   - seen: run 2, our hello went out first, QEMU's came 25 ms later.
2. The `hello` header always uses a 32-bit id (12-byte header), because caps
   are not known yet. (reported: proto.md lines 262-263; decoded: parser.c
   lines 314-318 use 32-bit ids until peer caps are in)
3. After both `hello`s, the header is 16 bytes if both sides set
   `cap_64bits_ids`, else 12. (decoded: parser.c lines 314-318, 357-363,
   1137-1138; seen: run 2)
4. The usb-host sends `device_connect` only after it has the peer's `hello`.
   The size of `device_connect` and `ep_info` depends on the peer's caps.
   (decoded: host.c lines 409-413 `connect_pending`, 1648-1654)
5. Before `device_connect`, send `interface_info`, then `ep_info`. (decoded:
   host.c `usbredirhost_send_device_connect` lines 435-436 and
   `usbredirhost_send_interface_n_ep_info` lines 386, 395; seen: run 2)
6. QEMU attaches the device to the guest's USB port after `device_connect`.
   (decoded: redirect.c lines 1643-1705, 1311-1335)

QEMU only writes and reads while the VM runs. A VM started paused (`-S`,
which libvirt uses) sends its `hello` when it starts running. (decoded:
redirect.c `usbredir_write` lines 293-296, `usbredir_chardev_can_read` lines
1350-1353, `usbredir_vm_state_change` lines 1403-1410) The simulator must
just wait.

## Header

| Offset | Size | Field | Notes |
|---|---|---|---|
| 0 | 4 | `type` | Packet type number |
| 4 | 4 | `length` | Bytes after the header: type header + data. May be 0 |
| 8 | 4 or 8 | `id` | 8 bytes only when both sides have `cap_64bits_ids` |

(reported: proto.md lines 133-157; decoded: proto.h lines 137-141, compat.h
lines 66-70)

- The guest picks the id of a request. The reply carries the same id.
  (reported: proto.md lines 155-157)
- Unsolicited packets use id 0: `hello`, `device_connect`, `device_disconnect`,
  `interface_info`, `ep_info`, `filter_*`, `device_disconnect_ack`.
  (reported: proto.md)
- QEMU's ids for control and bulk packets are its `USBPacket` ids. On
  `qemu-xhci` they looked like TRB addresses (`0x1ffdf800`, `0x02c90000`).
  Echo them as given; never parse them. (seen: run 2)
- QEMU sends `start_interrupt_receiving`, `stop_interrupt_receiving`,
  `start_bulk_receiving` and `stop_bulk_receiving` with id 0 and matches the
  reply by endpoint. (decoded: redirect.c lines 847, 951, 750, 778; seen:
  run 2)

## Packet types

Direction: H = usb-host (simulator) sends, G = usb-guest (QEMU) sends.
"Type header" is the size after the usbredir header. Sizes are in bytes.

| Type | Name | Dir | Type header | Extra data |
|---|---|---|---|---|
| 0 | `hello` | both | 64 | caps array, 4 bytes per 32 caps |
| 1 | `device_connect` | H | 10 with `cap_connect_device_version` on both sides, else 8 | none |
| 2 | `device_disconnect` | H | 0 | none |
| 3 | `reset` | G | 0 | none |
| 4 | `interface_info` | H | 132 | none |
| 5 | `ep_info` | H | 96, 160 with `cap_ep_info_max_packet_size`, 288 with `cap_bulk_streams` (both sides each) | none |
| 6 | `set_configuration` | G | 1 | none |
| 7 | `get_configuration` | G | 0 | none |
| 8 | `configuration_status` | H | 2 | none |
| 9 | `set_alt_setting` | G | 2 | none |
| 10 | `get_alt_setting` | G | 1 | none |
| 11 | `alt_setting_status` | H | 3 | none |
| 12 | `start_iso_stream` | G | 3 | none |
| 13 | `stop_iso_stream` | G | 1 | none |
| 14 | `iso_stream_status` | H | 2 | none |
| 15 | `start_interrupt_receiving` | G | 1 | none |
| 16 | `stop_interrupt_receiving` | G | 1 | none |
| 17 | `interrupt_receiving_status` | H | 2 | none |
| 18 | `alloc_bulk_streams` | G | 8 | none |
| 19 | `free_bulk_streams` | G | 4 | none |
| 20 | `bulk_streams_status` | H | 9 | none |
| 21 | `cancel_data_packet` | G | 0 | none |
| 22 | `filter_reject` | G | 0 | none |
| 23 | `filter_filter` | both | 0 | 0-terminated filter string |
| 24 | `device_disconnect_ack` | G | 0 | none |
| 25 | `start_bulk_receiving` | G | 10 | none |
| 26 | `stop_bulk_receiving` | G | 5 | none |
| 27 | `bulk_receiving_status` | H | 6 | none |
| 100 | `control_packet` | both | 10 | OUT data from G, IN data from H |
| 101 | `bulk_packet` | both | 10 with `cap_32bits_bulk_length` on both sides, else 8 | OUT data from G, IN data from H |
| 102 | `iso_packet` | both | 4 | iso data |
| 103 | `interrupt_packet` | both | 4 | IN data from H, OUT data from G |
| 104 | `buffered_bulk_packet` | H | 10 | bulk IN data |

(decoded: proto.h lines 77-114; sizes and directions from parser.c
`usbredirparser_get_type_header_len` lines 365-583 and compat.h; reported:
proto.md lines 176-213)

Types 0-27 are "control packets": the usb-host handles them one at a time.
Types 100-104 are "data packets": they complete later. (reported: proto.md
lines 159-173)

What the parser rejects (decoded: parser.c lines 1057-1110, 620-838):

- An unknown type, or a type sent in the wrong direction: skip `length`
  bytes, report a parse error.
- `length` below the type header size.
- `length` above the type header size for a type that has no extra data.
- `length` above 1024 + 128 MiB.
- For data packets: extra data present in the wrong direction, or its size
  not equal to the header's `length` field.
- `interface_count` above 32.
- `start/stop_interrupt_receiving` or `*_bulk_receiving` on an OUT endpoint.
- `filter_*`, `device_disconnect_ack`, `*_bulk_receiving` without the cap.

Our parser should do the same checks. On a bad packet it should log and
skip `length` bytes, as parser.c does. (assumed)

## Status codes

| Value | Name | QEMU maps it to (decoded: redirect.c lines 1599-1628) |
|---|---|---|
| 0 | `usb_redir_success` | success |
| 1 | `usb_redir_cancelled` | I/O error |
| 2 | `usb_redir_inval` | I/O error, with a warning |
| 3 | `usb_redir_ioerror` | I/O error |
| 4 | `usb_redir_stall` | STALL |
| 5 | `usb_redir_timeout` | I/O error |
| 6 | `usb_redir_babble` | BABBLE |

(reported: proto.md lines 220-234; decoded: proto.h lines 50-58) An unknown
value is an error. (reported: proto.md lines 232-234)

How usbredirhost turns libusb results into these (decoded: host.c lines
295-325):

| libusb result | Status |
|---|---|
| completed | 0 |
| error | 3 |
| timed out | 5 |
| cancelled | 1 |
| stall | 4 |
| no device | 3, and a `device_disconnect` |
| overflow | 6 |
| invalid parameter | 2 |
| anything else | 3 |

## Capabilities

Bit numbers in the first caps word (decoded: proto.h lines 116-135;
reported: proto.md lines 271-289):

| Bit | Name | Effect |
|---|---|---|
| 0 | `cap_bulk_streams` | USB 3 bulk streams; `ep_info` gains `max_streams` |
| 1 | `cap_connect_device_version` | `device_connect` gains `device_version_bcd` |
| 2 | `cap_filter` | `filter_reject` and `filter_filter` allowed |
| 3 | `cap_device_disconnect_ack` | guest acks `device_disconnect` |
| 4 | `cap_ep_info_max_packet_size` | `ep_info` gains `max_packet_size` |
| 5 | `cap_64bits_ids` | 64-bit id in the header |
| 6 | `cap_32bits_bulk_length` | `bulk_packet` gains `length_high` |
| 7 | `cap_bulk_receiving` | buffered bulk input |

A field or packet tied to a cap exists only when both sides set the cap.
(reported: proto.md throughout; decoded: parser.c lines 382-430, 561-569)

Rules:

- `cap_bulk_streams` without `cap_ep_info_max_packet_size` is not allowed;
  the parser clears it. (reported: proto.md lines 435-438; decoded: parser.c
  lines 190-201)
- The guest-side parser sets `cap_device_disconnect_ack` itself and sends the
  ack itself. That is why QEMU announces bit 3 though redirect.c never sets
  it. (decoded: parser.c lines 221-224, 862-868)
- usbredirparser sends exactly one caps word (`hello` length 68) and reads at
  most one. (decoded: parser.c lines 226-229, 339-345; proto.h line 135)

What each side announces:

| Side | Caps word | Source |
|---|---|---|
| QEMU 11.1.3, `streams=on` (default) | `0xff` | seen: run 2 |
| QEMU with `streams=off` | `0xfe` | decoded: redirect.c lines 1271-1281 |
| usbredirhost, libusb ≥ 1.0.19 | `0xff` | decoded: host.c lines 749-758 |
| **virtual_OCTO** | **`0xfe`** | assumed: bits 1-7. A full-speed device has no streams, and without bit 0 `ep_info` stays 160 bytes. Seen working in runs 1-4 |

QEMU on `qemu-xhci` rejects the device unless the peer has
`cap_ep_info_max_packet_size`, `cap_32bits_bulk_length` and
`cap_64bits_ids`. Every xHCI port has a SuperSpeed side, so this check
always applies there. QEMU logs "usb-redir-host lacks capabilities needed for
use with XHCI" and sends `filter_reject`. (decoded: redirect.c lines
1316-1327; xhci.c `usb_xhci_init` lines 3423-3448 give each port the
LOW|FULL|HIGH|SUPER mask)

## Packet layouts

All offsets are from the start of the type header. All multi-byte fields are
little-endian.

### hello (0)

| Offset | Size | Field |
|---|---|---|
| 0 | 64 | `version`: free text, 0-terminated, not to be parsed |
| 64 | 4·n | `capabilities[n]` |

(reported: proto.md lines 237-267; decoded: proto.h lines 143-146) A second
`hello` is logged and ignored. (decoded: parser.c lines 329-332)

### device_connect (1)

| Offset | Size | Field | virtual_OCTO |
|---|---|---|---|
| 0 | 1 | `speed`: 0 low, 1 full, 2 high, 3 super, 255 unknown | 1 |
| 1 | 1 | `device_class` (bDeviceClass) | 0xef |
| 2 | 1 | `device_subclass` | 0x02 |
| 3 | 1 | `device_protocol` | 0x01 |
| 4 | 2 | `vendor_id` | 0x0c70 |
| 6 | 2 | `product_id` | 0xf011 |
| 8 | 2 | `device_version_bcd` (bcdDevice), only with `cap_connect_device_version` | 0x0100 |

(reported: proto.md lines 292-334; decoded: proto.h lines 148-156, host.c
lines 415-433; device values: fixtures `lsusb-v.txt`, seen: run 2)

### interface_info (4)

| Offset | Size | Field | virtual_OCTO |
|---|---|---|---|
| 0 | 4 | `interface_count` (≤ 32) | 2 |
| 4 | 32 | `interface[32]`: bInterfaceNumber | 0, 1 |
| 36 | 32 | `interface_class[32]` | 0xff, 0x03 |
| 68 | 32 | `interface_subclass[32]` | 0, 0 |
| 100 | 32 | `interface_protocol[32]` | 0, 0 |

Unused slots are 0. Values come from the current alt setting of each
interface. (reported: proto.md lines 368-391; decoded: proto.h lines
158-164, host.c lines 367-386; seen: run 2)

### ep_info (5)

Index i runs over 32 endpoints: 0-15 are OUT endpoints 0-15, 16-31 are IN
endpoints 0-15. Index = `((addr & 0x80) >> 3) | (addr & 0x0f)`. (reported:
proto.md lines 422-425; decoded: host.c line 50, redirect.c line 56)

| Offset | Size | Field |
|---|---|---|
| 0 | 32 | `type[32]`: 0 control, 1 iso, 2 bulk, 3 interrupt, 255 invalid |
| 32 | 32 | `interval[32]`: bInterval as in the descriptor |
| 64 | 32 | `interface[32]`: bInterfaceNumber |
| 96 | 64 | `max_packet_size[32]` (u16), only with `cap_ep_info_max_packet_size` |
| 160 | 128 | `max_streams[32]` (u32), only with `cap_bulk_streams` |

(reported: proto.md lines 393-438; decoded: proto.h lines 166-172, compat.h
lines 53-64)

How usbredirhost fills it (decoded: host.c lines 327-344, 444-487):

- Index 0 and 16 (endpoint 0): type 0. Others start as 255.
- For each endpoint of each interface's current alt setting:
  - type = `bmAttributes & 3`;
  - interval = `bInterval`;
  - interface = `bInterfaceNumber`;
  - max_packet_size = `wMaxPacketSize & 0x7ff`, times 2 or 3 for
    high-speed iso only.
- Endpoint 0 gets max_packet_size 0. It has no endpoint descriptor.

virtual_OCTO values (fixtures `lsusb-v.txt`):

| Index | Endpoint | type | interval | interface | max_packet_size |
|---|---|---|---|---|---|
| 0 | 0x00 | 0 | 0 | 0 | 0 |
| 2 | 0x02 bulk OUT | 2 | 0 | 0 | 64 |
| 16 | 0x80 | 0 | 0 | 0 | 0 |
| 17 | 0x81 bulk IN | 2 | 0 | 0 | 64 |
| 19 | 0x83 interrupt IN | 3 | 5 | 1 | 64 |
| all others | | 255 | 0 | 0 | 0 |

Endpoint 0 carries 0, as usbredirhost sends it (decoded). QEMU copies the
value into its endpoint-0 record (decoded: redirect.c lines 1774-1787);
nothing in its xHCI model reads it. Runs 1-4 sent 64 and enumerated (seen);
0 enumerated in the guest check of 2026-12-09 (seen).

QEMU checks on `ep_info` (decoded: redirect.c lines 1789-1866):

- Interrupt or iso endpoint with interval 0: device rejected.
- Interrupt endpoint with max_packet_size > 64: not full-speed compatible.
  Over 1024: not high-speed compatible.
- Any iso endpoint: marks the device incompatible with full and high speed
  ports in QEMU's mask.
- Type not 0-3 and not 255: device rejected.
- Bulk OUT endpoints get pipelining. Bulk IN endpoints get pipelining when
  max_packet_size ≠ 0 and the peer has `cap_32bits_bulk_length` (lines
  1759-1772). See "Bulk transfers".

### set_configuration (6), get_configuration (7), configuration_status (8)

| Packet | Offset | Size | Field |
|---|---|---|---|
| set_configuration | 0 | 1 | `configuration` |
| configuration_status | 0 | 1 | `status` |
| | 1 | 1 | `configuration` (active value) |

get_configuration has no type header. (reported: proto.md lines 441-497;
decoded: proto.h lines 174-181)

QEMU turns the guest's SET_CONFIGURATION and GET_CONFIGURATION requests into
these packets. It does not forward them as control packets. Before
`set_configuration` it stops every endpoint stream (see "Interrupt IN").
(decoded: redirect.c lines 1037-1062, 1115-1120; seen: run 2, id
`0x02c90270`)

usbredirhost behaviour (decoded: host.c lines 1682-1741):

| Case | Reply |
|---|---|
| Device disconnected | status 3, configuration = current |
| Same value as current | status 0, current value, no info packets |
| Other value, works | `interface_info`, `ep_info`, then status 0 and the new value |
| Other value, fails | status 3 |
| get_configuration | status 0 (3 if disconnected), current value (0 if none) |

The protocol requires the info packets before `configuration_status` after a
successful change. (reported: proto.md lines 493-497)

For virtual_OCTO (assumed): only value 1 exists. Value 1: status 0, value 1.
Value 0: status 0, value 0, then `interface_info` with count 0 and `ep_info`
with only endpoint 0 before the status. Any other value: status 3, current
value. Initial current value: 1, as usbredirhost reports the host's active
configuration (decoded: host.c lines 1729-1741).

QEMU's reply handling: for GET_CONFIGURATION it puts the returned byte in the
guest's data stage. It takes the status from `status`. (decoded: redirect.c
lines 1868-1886)

### set_alt_setting (9), get_alt_setting (10), alt_setting_status (11)

| Packet | Offset | Size | Field |
|---|---|---|---|
| set_alt_setting | 0 | 1 | `interface` |
| | 1 | 1 | `alt` |
| get_alt_setting | 0 | 1 | `interface` |
| alt_setting_status | 0 | 1 | `status` |
| | 1 | 1 | `interface` |
| | 2 | 1 | `alt` |

(reported: proto.md lines 500-562; decoded: proto.h lines 183-196)

usbredirhost behaviour (decoded: host.c lines 1743-1836):

| Case | status | alt |
|---|---|---|
| Disconnected | 3 | 0xff |
| Unknown interface number | 2 | 0xff |
| set works | 0, after `interface_info` and `ep_info` | new alt |
| set fails | libusb error mapped (usually 3) | old alt |
| get, known interface | 0 | current alt |

For virtual_OCTO (assumed): interfaces 0 and 1 each have only alt 0. Set
to 0: send the info packets, then status 0. Set to another alt: status 3,
alt 0, no info packets. QEMU sends these for the guest's SET_INTERFACE and
GET_INTERFACE requests and stops the interface's endpoints first. (decoded:
redirect.c lines 1064-1096, 1121-1126)

### start_interrupt_receiving (15), stop_interrupt_receiving (16), interrupt_receiving_status (17)

| Packet | Offset | Size | Field |
|---|---|---|---|
| start / stop | 0 | 1 | `endpoint` (must have bit 7 set) |
| status | 0 | 1 | `status` |
| | 1 | 1 | `endpoint` |

(reported: proto.md lines 642-715; decoded: proto.h lines 213-224, parser.c
lines 647-676)

### interrupt_packet (103)

| Offset | Size | Field |
|---|---|---|
| 0 | 1 | `endpoint` |
| 1 | 1 | `status` |
| 2 | 2 | `length` |

Data follows from the host for IN endpoints, from the guest for OUT
endpoints. (reported: proto.md lines 1084-1136; decoded: proto.h lines
283-287)

### control_packet (100)

| Offset | Size | Field |
|---|---|---|
| 0 | 1 | `endpoint`: 0x00 or 0x80, the direction bit of `requesttype` |
| 1 | 1 | `request` (bRequest) |
| 2 | 1 | `requesttype` (bmRequestType) |
| 3 | 1 | `status` (0 from the guest) |
| 4 | 2 | `value` (wValue) |
| 6 | 2 | `index` (wIndex) |
| 8 | 2 | `length` (wLength from the guest; actual length in the reply) |

Note the order: `request` comes before `requesttype`. (decoded: proto.h
lines 259-267; seen: run 2)

- Guest to host, IN request: no data. OUT request: `length` bytes of data.
- Host to guest, IN reply: `length` = bytes returned, followed by exactly
  that many bytes. OUT reply: no data; `length` = bytes written.
- All other fields are echoed unchanged.

(reported: proto.md lines 971-1005; decoded: host.c lines 2082-2129; seen:
run 2)

### bulk_packet (101)

| Offset | Size | Field |
|---|---|---|
| 0 | 1 | `endpoint` |
| 1 | 1 | `status` |
| 2 | 2 | `length` (low 16 bits) |
| 4 | 4 | `stream_id` (0 for us) |
| 8 | 2 | `length_high`, only with `cap_32bits_bulk_length` |

Data: from the guest for OUT endpoints, from the host for IN endpoints.
Total length = `length_high << 16 | length`. (reported: proto.md lines
1008-1045; decoded: proto.h lines 269-275, compat.h lines 72-77)

### cancel_data_packet (21)

No type header. The header's `id` is the id of the data packet to cancel.
(reported: proto.md lines 875-894)

### device_disconnect (2), device_disconnect_ack (24), reset (3)

No type header, no data. (reported: proto.md lines 336-366, 947-968)

### filter_filter (23), filter_reject (22)

`filter_filter` data is a 0-terminated string of rules
`class,vendor,product,version,allow`, joined by `|`. Values are decimal or
`0x` hex; -1 matches anything. A device that matches no rule is denied.
`filter_reject` has no type header. (reported: proto.md lines 896-945;
decoded: parser.c lines 686-702, 948-960)

### Packets virtual_OCTO never sends or never gets

| Types | Why |
|---|---|
| 12-14, 102 (iso) | No iso endpoint |
| 18-20 (bulk streams) | No `cap_bulk_streams` |
| 25-27, 104 (buffered bulk) | QEMU enables bulk receiving only for serial adapters in its quirk lists; 0c70:f011 is not there (decoded: redirect.c lines 1544-1593, quirks.c lines 38-54; grep of the id lists found no 0c70) |

Reply to any of them anyway, so a confused guest does not hang (assumed):

| Request | Reply |
|---|---|
| start/stop iso | `iso_stream_status` status 4 |
| alloc/free streams | `bulk_streams_status` status 2. QEMU then rejects the device (decoded: redirect.c lines 1951-1968) |
| start/stop bulk receiving | `bulk_receiving_status` status 4 |

This is what usbredirhost sends when the endpoint type does not match
(decoded: host.c lines 1215-1219, 1302-1303).

## Behaviour by packet

### hello received

- Store the peer caps. Choose header size. (decoded: parser.c lines 320-355)
- If a device is "plugged in", send `interface_info`, `ep_info`,
  `device_connect`. (decoded: host.c lines 1648-1654, 399-441)
- If the peer has `cap_filter` and QEMU has a `filter=` property, QEMU sends
  `filter_filter` right after our `hello`. Store it; usbredirhost only keeps
  the rules. (decoded: redirect.c lines 1630-1641; host.c lines 1957-1965)

### reset received

QEMU sends `reset` whenever the guest resets the port. It does not wait for
a reply, and there is none. (decoded: redirect.c lines 518-525; core.c lines
75-94; seen: run 2, 2 resets from SeaBIOS and 4 from Linux before
SET_ADDRESS)

usbredirhost (decoded: host.c lines 1656-1680, 1342-1366, 803-820):

1. If disconnected, or no transfer was made since the last reset: do
   nothing.
2. Send `interrupt_receiving_status` (id 0, status 4 = stall) for each
   endpoint with an active stream.
3. Cancel every pending transfer. Each one completes with status 1
   (cancelled) and goes back to the guest.
4. Reset the device. On failure: `device_disconnect`.

The reset in step 4 is `libusb_reset_device` only; `host->config` stays
(decoded: host.c lines 803-818). On Linux that is `USBDEVFS_RESET`, whose
`usb_reset_and_verify_device` puts back the active configuration and the
alt settings, and libusb claims the interfaces again (decoded). So after a
reset:

- `get_configuration` answers 1 (decoded: host.c lines 1729-1740).
- `set_configuration` to 1 answers success at once and sends no
  `interface_info` or `ep_info` (decoded: host.c lines 1693-1696).
- Interrupt receiving on 0x83 and requests to interface 1 work.

virtual_OCTO does the same, minus the real reset. It keeps the
configuration and alt settings. It clears halts, the HID idle rate and
protocol, the interrupt buffer and pending bulk answers (assumed for the
device's own state). QEMU keeps the address itself (see below).

### Requests QEMU handles itself

| Guest request | What QEMU does | Source |
|---|---|---|
| SET_ADDRESS | Stores the address; nothing reaches us | decoded: redirect.c lines 1111-1114; seen: run 2 |
| SET_CONFIGURATION | Sends `set_configuration` (6) | redirect.c lines 1115-1117 |
| GET_CONFIGURATION | Sends `get_configuration` (7) | lines 1118-1120 |
| SET_INTERFACE | Sends `set_alt_setting` (9) | lines 1121-1123 |
| GET_INTERFACE | Sends `get_alt_setting` (10) | lines 1124-1126 |
| Any other control request | Sends `control_packet` (100) | lines 1129-1150 |

Everything else reaches us as a control packet (decoded; seen: run 2 for
GET_DESCRIPTOR and SET_IDLE):

- GET_DESCRIPTOR: device, configuration, string, BOS, device qualifier,
  HID report;
- GET_STATUS;
- CLEAR_FEATURE;
- HID class requests: GET_REPORT, SET_REPORT, SET_IDLE;
- vendor requests.

QEMU limits a control transfer's data stage to 4096 bytes. A larger wLength
is stalled by QEMU before it reaches us. (decoded: core.c lines 143-150;
`include/hw/usb/usb.h` line 250 `data_buf[4096]`) The OCTO's largest
feature report, 0x03, is 1631 bytes (fixtures `feature-03.bin`), so it fits.

### control_packet received

usbredirhost (decoded: host.c lines 2131-2221):

| Case | Reply |
|---|---|
| Disconnected | status 3, length 0 |
| `endpoint` not a control endpoint in `ep_info` | status 2, length 0 |
| CLEAR_FEATURE(ENDPOINT_HALT) (`requesttype` 0x02, `request` 1, `value` 0, no data) | Clears the halt on endpoint `index`; status from that |
| Anything else | Sent to the device; reply when it completes (5 s timeout → status 5) |

The device model answers. A STALL answer is status 4, length 0. An IN answer
must not be longer than the guest's `length`. (assumed; QEMU would accept a
longer one but the guest sees more than it asked for: redirect.c lines
2011-2024)

QEMU's extra handling (decoded: redirect.c lines 1989-2045):

- With `suppress-remote-wake=on` (default), QEMU clears bit 5 (remote wakeup)
  of `bmAttributes` in a returned configuration descriptor. The OCTO's
  `bmAttributes` is 0x01, so nothing changes. (fixtures `lsusb-v.txt`)
- A SuperSpeed device on a non-SuperSpeed controller gets bMaxPacketSize0
  patched. Not our case.

### Interrupt IN (endpoint 0x83)

QEMU flow (decoded: redirect.c lines 834-916, 2109-2147, 1929-1949):

1. On the guest's first IN token, QEMU sends `start_interrupt_receiving`
   (id 0, endpoint 0x83). It sends it once, until stopped.
2. We reply `interrupt_receiving_status`, id = the request id (0), status 0,
   endpoint 0x83.
3. From then on we send `interrupt_packet`s unasked. QEMU queues them.
4. QEMU builds one guest transfer from queued fragments. A transfer ends at
   the first fragment shorter than `max_packet_size`, or when the guest's
   buffer is full. Extra bytes give a BABBLE.
5. With no queued data, QEMU answers the guest's IN token with NAK.

Our side (usbredirhost: decoded: host.c lines 1857-1867, 1204-1304,
1156-1179, 1599-1644):

- Each `interrupt_packet` carries at most `max_packet_size` (64) bytes:
  usbredirhost submits transfers of exactly 1 × max_packet_size.
- Split each input report into 64-byte fragments. The last fragment is
  shorter. A 327-byte report 0x01 becomes 64, 64, 64, 64, 64, 7. (seen: run
  2; QEMU logged "summary status 0 len 327")
- If a report is an exact multiple of 64, a real device would end the
  transfer with a zero-length packet or the guest buffer size. (open: not
  measured on the OCTO; no OCTO input report is a multiple of 64)
- Header id: starts at 0, +1 per `interrupt_packet` sent. It restarts at 0
  after a stall recovery. (reported: proto.md lines 1114-1119; decoded: host.c
  lines 1168-1169, 1639 with 5 transfers round robin; seen: ids 0-5 in run 2)
  QEMU ignores this id. (decoded: redirect.c lines 2109-2147)
- `status` 0, `endpoint` 0x83, `length` = fragment size, then the data.
- Fragments go out in order. When the `latency` fault delays a report,
  every fragment of it waits the same time. Later fragments wait behind it.
  (decoded from step 4 of QEMU's flow: a fragment out of order would split
  a guest transfer)
- Send at the rate the device produces reports. The interval (5 ms) is the
  polling rate, not the report rate. The report rate belongs to the device
  model. (assumed)
- Error on an already started endpoint: `interrupt_receiving_status` status
  2. Wrong endpoint type or zero max_packet_size: status 4. (decoded: host.c
  lines 1215-1235, 1302-1303)

Stopping: QEMU sends `stop_interrupt_receiving` (id 0) when the xHCI endpoint
is stopped, reset or disabled, and before set_configuration and
set_alt_setting. (decoded: redirect.c lines 944-958, 1007-1035; xhci.c lines
1264-1302) We stop sending fragments and reply `interrupt_receiving_status`
status 0. If disconnected, usbredirhost sends no reply. (decoded: host.c
lines 1181-1191) QEMU drops fragments that arrive after the stop. (decoded:
redirect.c lines 2125-2130)

An unsolicited `interrupt_receiving_status` with status 4 tells QEMU the
stream died. QEMU then sends `start_interrupt_receiving` again on the next IN
token. (decoded: redirect.c lines 1943-1948, 841-856)

usbredirhost handles a stall on a buffered interrupt stream itself: it
cancels the stream, runs `libusb_clear_halt` and starts it again. It sends
`interrupt_receiving_status` stall only when the clear fails (decoded:
host.c lines 1316-1337, 1621-1623).

virtual_OCTO's `halt` fault on status does not follow that. It sends
status 4 and keeps 0x83 halted until the guest's CLEAR_FEATURE. That is
how QEMU usb-host passthrough of a real stall would show it. No halt of 0x83 was ever seen on the device. (simulator choice)

QEMU buffer limit: QEMU aims to hold 1000 fragments per endpoint. Above 2000
it drops fragments until it is back to 1000. (decoded: redirect.c lines
854, 463-494) usbredirhost drops stream data when more than 800 packets wait
in its own write queue. (decoded: host.c lines 1077-1088) virtual_OCTO should
also drop rather than block when the socket backs up. (assumed)

Linux's `usbhid` submits interrupt IN only while the HID device is open,
unless the `ALWAYS_POLL` quirk is set. Run 2 used the quirk
(`usbhid.quirks=0x0c70:0xf011:0x400`) to start the stream without user
space. (measured: run 2)

### Bulk transfers (endpoints 0x02 OUT, 0x81 IN)

Bulk OUT (decoded: redirect.c lines 785-832, 2047-2081; host.c lines
2223-2352):

- QEMU sends `bulk_packet` with `endpoint` 0x02, `length`/`length_high` = data
  size, `stream_id` 0, then the data.
- We reply with the same id: `endpoint` 0x02, `status`, `length` and
  `length_high` = bytes accepted, `stream_id` 0, no data.

Bulk IN:

- QEMU sends `bulk_packet` with `endpoint` 0x81 and the wanted length, no
  data.
- We reply when the device has data: same id, `endpoint` 0x81, `status` 0,
  the returned length, then the data. Never more than asked: QEMU then
  reports BABBLE and truncates. (decoded: redirect.c lines 2063-2071)
- usbredirhost uses no timeout for bulk. A bulk IN with nothing to return
  stays pending until data comes, it is cancelled, or a reset. (decoded:
  host.c line 36 `BULK_TIMEOUT 0`)
- Pipelining: QEMU may join several queued guest IN transfers into one
  request. So the asked length can be a multiple of 64 bigger than one
  guest transfer (decoded: redirect.c lines 1000-1005, 1759-1772,
  2074-2078).
  Model USB packet rules: a transfer ends at a short packet (< 64 bytes) or
  when the asked length is filled. A reply that is an exact multiple of 64
  and shorter than asked needs the device's ZLP behaviour. (assumed: libusb
  on a real host completes a bulk IN that way)
- Several bulk IN requests may be pending at once. Answer them in order.
  (assumed: USB serves an endpoint's transfers in order)
- The answer to `C8 64` comes from the bulk OUT that carried it. Its bulk IN
  reply goes out after that OUT's reply, also when the OUT is late. A
  device cannot answer before it has taken the request. usbredirhost sends
  completions in the order libusb gives them. (assumed)

Errors (decoded: host.c lines 2284-2298): disconnected → status 3, length 0.
Endpoint not bulk in `ep_info` → status 2, length 0.

What the OCTO does on these endpoints is open. The kernel driver and
Coldplate use the HID interface; the fixtures hold no bulk traffic. (open)

### Interrupt OUT

The OCTO has no interrupt OUT endpoint. For completeness: QEMU sends
`interrupt_packet` with data and reports success to the guest at once. It
only logs a warning if our later reply has an error status. (decoded:
redirect.c lines 918-942, 2137-2146) usbredirhost rejects data larger than
max_packet_size with status 2. (decoded: host.c lines 2516-2523)

### cancel_data_packet received

(reported: proto.md lines 875-894; decoded: host.c lines 2002-2080;
redirect.c lines 377-396, 398-404, 445-461)

- QEMU sends it when the guest gives up on a pending control or bulk
  transfer, for example on an xHCI stop endpoint.
- If a transfer with that id is still pending: reply at once with the same
  packet type and id, `status` 1, `length` 0, no data. Drop the transfer.
- If none is pending (already answered): send nothing.
- QEMU puts the id on a "cancelled" list and drops our reply when it comes.

### device_disconnect and device_disconnect_ack

- To unplug the simulated device while keeping the connection, send
  `device_disconnect` (type 2, id 0). (reported: proto.md lines 336-350)
- QEMU detaches the device from the guest and clears its state. (decoded:
  redirect.c lines 1707-1731)
- If both sides have `cap_device_disconnect_ack`, QEMU answers with
  `device_disconnect_ack` (type 24). Do not send a new `device_connect` before
  it. (reported: proto.md lines 947-968; decoded: host.c lines 1967-1980,
  409-413; seen: run 4, ack came within 1 ms)
- Then send `interface_info`, `ep_info`, `device_connect` again. QEMU
  re-attaches 200 ms (virtual clock) after the detach. (decoded: redirect.c
  lines 1716-1722, 1704; measured: run 4, guest saw the new device 0.4 s
  after the disconnect)
- After `device_disconnect`, answer data packets with status 3 and control
  requests as usbredirhost does when disconnected. (decoded: host.c lines
  2144-2150, 2284-2290, 2499-2505)
- Closing the socket also detaches the device. QEMU treats a closed chardev
  as a disconnect. (decoded: redirect.c lines 1220-1233, 1386-1388; measured:
  run 3)

### filter_reject received

QEMU sends it when its `filter=` rules, the XHCI cap check, a speed
mismatch or a bad `ep_info` reject the device. (decoded: redirect.c lines
1291-1298, 1311-1335, 1504-1542) usbredirhost then stops serving the device.
(decoded: host.c lines 1946-1955) virtual_OCTO should log it and stay idle on
the connection. (assumed)

## Full-speed device on qemu-xhci

- Each `qemu-xhci` root port pairs a USB 2 port (low, full, high speed) with
  a USB 3 port. Defaults: 4 + 4 ports (`p2`, `p3`). (decoded: xhci.c lines
  3423-3448, 3699-3700)
- A full-speed device lands on the USB 2 side. (decoded: xhci.c lines
  555-571; measured: run 2, Linux logged "new full-speed USB device number 2
  using xhci_hcd")
- QEMU's speed mask for a `speed` 1 device is full speed only. (decoded:
  redirect.c lines 1661-1665, 1694)
- The USB 3 side makes QEMU require caps 4, 5 and 6 (see "Capabilities").
- Firmware enumerates too. SeaBIOS read the device descriptor (8 bytes) and
  the configuration descriptor (9, then 65 bytes) before the OS. (seen:
  runs 1 and 2) OVMF behaviour: open.

## Observed enumeration by Linux 7.3.6 (run 2)

All seen. After SeaBIOS, in this order:

| # | Packet from QEMU | Request | Our reply in run 2 |
|---|---|---|---|
| 1-2 | `reset` ×2 | port reset | none |
| 3 | control | GET_DESCRIPTOR device, 64 | 18 bytes |
| 4-5 | `reset` ×2 | port reset | none |
| 6 | control | GET_DESCRIPTOR device, 18 | 18 bytes |
| 7 | control | GET_DESCRIPTOR BOS, 5 | 5 bytes |
| 8 | control | GET_DESCRIPTOR BOS, 33 | 33 bytes |
| 9-11 | control ×3 | GET_DESCRIPTOR device qualifier, 10 | status 4 (stall) |
| 12 | control | GET_DESCRIPTOR configuration, 9 | 9 bytes |
| 13 | control | GET_DESCRIPTOR configuration, 65 | 65 bytes |
| 14 | control | GET_DESCRIPTOR string 0, 255 | 4 bytes |
| 15-17 | control | strings 2, 1, 3 (langid 0x0409), 255 | strings |
| 18 | `set_configuration` 1 | SET_CONFIGURATION | status 0, config 1 |
| 19-22 | control | strings 4, 2, 5, 3 | strings |
| 23 | control | SET_IDLE (`requesttype` 0x21, `request` 0x0a, value 0, index 1) | status 0 |
| 24 | control | GET_DESCRIPTOR HID report (`requesttype` 0x81, value 0x2200, index 1, 60) | 60 bytes |
| 25 | `start_interrupt_receiving` 0x83 | | status 0 |

SET_ADDRESS never reached us. What the real OCTO answers to the device
qualifier request and to SET_IDLE is a device question. (open)

## Byte-level handshake (64-bit ids)

Hex, little-endian. "hdr" is the usbredir header. Rows 1-11 are seen bytes
from run 2. Rows 12-15 are built from the layouts above (decoded).

1. Simulator → QEMU, `hello` (12-byte header, 68 bytes after it):

```text
hdr  00 00 00 00  44 00 00 00  00 00 00 00
0000 76 69 72 74 75 61 6c 5f 4f 43 54 4f 20 70 72 6f   "virtual_OCTO pro"
0010 62 65 00 00 00 00 00 00 00 00 00 00 00 00 00 00   "be", zero padded to 64
0020 00 .. (zeros up to offset 0x3f)
0040 fe 00 00 00                                       caps 0x000000fe
```

2. QEMU → simulator, `hello`:

```text
hdr  00 00 00 00  44 00 00 00  00 00 00 00
0000 "qemu usb-redir guest 11.1.3", zero padded to 64
0040 ff 00 00 00                                       caps 0x000000ff
```

The version text is `"qemu usb-redir guest " QEMU_VERSION` (decoded:
redirect.c line 192). Both have bit 5, so all later headers are 16 bytes.

3. Simulator → QEMU, `interface_info` (type 4, length 0x84 = 132):

```text
hdr  04 00 00 00  84 00 00 00  00 00 00 00 00 00 00 00
0000 02 00 00 00                                       interface_count 2
0004 00 01 00 .. (30 zeros)                            interface[] 0, 1
0024 ff 03 00 .. (30 zeros)                            class[] 0xff, 0x03
0044 00 x32                                            subclass[]
0064 00 x32                                            protocol[]
```

4. Simulator → QEMU, `ep_info` (type 5, length 0xa0 = 160):

```text
hdr  05 00 00 00  a0 00 00 00  00 00 00 00 00 00 00 00
0000 00 ff 02 ff ff ff ff ff ff ff ff ff ff ff ff ff   type[0..15]   ep0, 0x02 bulk
0010 00 02 ff 03 ff ff ff ff ff ff ff ff ff ff ff ff   type[16..31]  ep0, 0x81 bulk, 0x83 int
0020 00 x16                                            interval[0..15]
0030 00 00 00 05 00 x12                                interval[16..31]: 0x83 = 5
0040 00 x16                                            interface[0..15]
0050 00 00 00 01 00 x12                                interface[16..31]: 0x83 = 1
0060 40 00 00 00 40 00 00 00 .. zeros                  mps[0]=64, mps[2]=64
0080 40 00 40 00 00 00 40 00 .. zeros                  mps[16]=64, mps[17]=64, mps[19]=64
```

5. Simulator → QEMU, `device_connect` (type 1, length 10):

```text
hdr  01 00 00 00  0a 00 00 00  00 00 00 00 00 00 00 00
0000 01 ef 02 01 70 0c 11 f0 00 01
     |  |  |  |  vid    pid   bcdDevice 0x0100
     |  class 0xef, sub 0x02, proto 0x01
     speed 1 (full)
```

6. QEMU → simulator, `reset` (no reply):

```text
hdr  03 00 00 00  00 00 00 00  00 00 00 00 00 00 00 00
```

7. QEMU → simulator, `control_packet` GET_DESCRIPTOR device, 18 bytes, id
   0x02c90030:

```text
hdr  64 00 00 00  0a 00 00 00  30 00 c9 02 00 00 00 00
0000 80 06 80 00 00 01 00 00 12 00
     ep req rt st value index length
```

8. Simulator → QEMU, the reply (length 10 + 18):

```text
hdr  64 00 00 00  1c 00 00 00  30 00 c9 02 00 00 00 00
0000 80 06 80 00 00 01 00 00 12 00
000a 12 01 10 02 ef 02 01 40 70 0c 11 f0 00 01 01 02 03 01
```

   A stalled request (device qualifier) comes back with status 4 and length
   0: `80 06 80 04 00 06 00 00 00 00`.

9. QEMU → simulator, `set_configuration` 1, id 0x02c90270; reply
   `configuration_status`:

```text
hdr  06 00 00 00  01 00 00 00  70 02 c9 02 00 00 00 00
0000 01
hdr  08 00 00 00  02 00 00 00  70 02 c9 02 00 00 00 00
0000 00 01                                             status 0, config 1
```

10. QEMU → simulator, `start_interrupt_receiving` 0x83; reply status:

```text
hdr  0f 00 00 00  01 00 00 00  00 00 00 00 00 00 00 00
0000 83
hdr  11 00 00 00  02 00 00 00  00 00 00 00 00 00 00 00
0000 00 83                                             status 0, ep 0x83
```

11. Simulator → QEMU, one 327-byte report as six `interrupt_packet`s:

```text
hdr  67 00 00 00  44 00 00 00  00 00 00 00 00 00 00 00   id 0, length 4+64
0000 83 00 40 00  <64 bytes: 01 ...>
hdr  67 00 00 00  44 00 00 00  01 00 00 00 00 00 00 00   id 1
...                                                      ids 2, 3, 4 alike
hdr  67 00 00 00  0b 00 00 00  05 00 00 00 00 00 00 00   id 5, length 4+7
0000 83 00 07 00  <7 bytes>
```

12. QEMU → simulator, bulk OUT of 11 bytes to 0x02, id X:

```text
hdr  65 00 00 00  15 00 00 00  <X, 8 bytes>
0000 02 00 0b 00 00 00 00 00 00 00  <11 data bytes>
     ep st len   stream_id   len_high
```

   Reply: `hdr 65 00 00 00 0a 00 00 00 <X>` then
   `02 00 0b 00 00 00 00 00 00 00`.

13. QEMU → simulator, bulk IN of up to 64 bytes from 0x81, id Y:

```text
hdr  65 00 00 00  0a 00 00 00  <Y>
0000 81 00 40 00 00 00 00 00 00 00
```

   Reply with N bytes (N ≤ 64 here):
   - header `65 00 00 00`, length 10 + N as u32, id Y;
   - then `81 00`, N as u16, `00 00 00 00` (stream_id), `00 00`
     (length_high);
   - then the N data bytes.

14. QEMU → simulator, `cancel_data_packet` for id Y; reply if still pending:

```text
hdr  15 00 00 00  00 00 00 00  <Y>
hdr  65 00 00 00  0a 00 00 00  <Y>
0000 81 01 00 00 00 00 00 00 00 00                     status 1 (cancelled), length 0
```

15. Unplug and replug (seen: run 4):

```text
hdr  02 00 00 00  00 00 00 00  00 00 00 00 00 00 00 00   device_disconnect (us)
hdr  18 00 00 00  00 00 00 00  00 00 00 00 00 00 00 00   device_disconnect_ack (QEMU)
then interface_info, ep_info, device_connect as in 3-5
```

## QEMU command line

Simulator listens; QEMU connects and reconnects (measured: runs 2-4):

```sh
qemu-system-x86_64 ... \
  -device qemu-xhci,id=xhci \
  -chardev socket,id=octo0,host=127.0.0.1,port=47011,reconnect-ms=1000 \
  -device usb-redir,chardev=octo0,id=octo-redir,bus=xhci.0
```

- `reconnect-ms` (since QEMU 9.2) makes the client chardev connect in the
  background and retry after a drop. (reported: char.json lines 265-268;
  decoded: char-socket.c lines 1251-1260, 465-475)
- The old `reconnect=<seconds>` option was removed in QEMU 10.2. (reported:
  removed.rst lines 1553-1557)
- Without `reconnect-ms`, QEMU connects once at start. If nothing listens it
  exits: "Failed to connect to '127.0.0.1:47019': Connection refused".
  (measured) After a drop it does not retry. (decoded: char-socket.c lines
  1251-1260, 465-475: the timer only exists with `reconnect-ms`)
- Restart behaviour with `reconnect-ms=1000`: the guest sees a USB
  disconnect when the socket closes. QEMU retries every second. After the
  next `hello`/`device_connect` the guest enumerates a new device. (measured:
  run 3, disconnect at 9.66 s, new device at 14.88 s guest time, server
  back after about 4 s)
- A Unix socket works the same way: `-chardev
  socket,id=octo0,path=$XDG_RUNTIME_DIR/virtual_octo.sock,reconnect-ms=1000`.
  (decoded: char-socket.c; not tested)

Other way round, QEMU listens and the simulator connects (decoded, not
tested):

```sh
  -chardev socket,id=octo0,host=127.0.0.1,port=47011,server=on,wait=off \
  -device usb-redir,chardev=octo0,bus=xhci.0
```

After a drop the listener accepts again. (decoded: char-socket.c lines
468-472) The simulator then owns the retry.

Useful `usb-redir` properties (measured: `-device usb-redir,help` on QEMU
11.1.3):

| Property | Use |
|---|---|
| `chardev` | The chardev id |
| `bus`, `port` | Pick the controller and port, e.g. `bus=xhci.0,port=1` |
| `debug` | 0-5; 4 logs each packet, 5 also the data (decoded: usbredirparser.h lines 35-36) |
| `filter` | QEMU-side filter; `:` separates fields, `\|` rules (decoded: redirect.c lines 1434-1443) |
| `streams` | `off` drops cap bit 0 from QEMU's `hello` |
| `suppress-remote-wake` | default on; see "control_packet received" |
| `pcap` | File to record the device's USB traffic in pcap format |

## libvirt XML

```xml
<controller type='usb' index='0' model='qemu-xhci'/>
<redirdev bus='usb' type='tcp'>
  <source mode='connect' host='127.0.0.1' service='47011'>
    <reconnect enabled='yes' timeout='1'/>
  </source>
</redirdev>
```

- `mode='connect'`: QEMU is the client. `mode='bind'`: QEMU listens.
  (reported: libvirt docs, "TCP client/server")
- The schema and the QEMU driver both have `<reconnect>` on a chardev
  `<source>`. Its `timeout` is in seconds. libvirt passes `reconnect-ms =
  timeout × 1000` when QEMU has it. `timeout='0'` with `enabled='yes'` is refused.
  (decoded: libvirt code `qemu_chardev.c` lines 288-296,
  `qemu_validate.c` lines 2169-2176, `domaincommon.rng` line 5363)
- libvirt 12.6.0 turned the XML above into (measured: `virsh -c
  qemu:///session domxml-to-native qemu-argv`; `virt-xml-validate` passed):

```text
-chardev socket,id=charredir0,host=127.0.0.1,port=47011,reconnect-ms=1000
-device {"driver":"usb-redir","chardev":"charredir0","id":"redir0","bus":"usb.0","port":"1"}
```

- `<redirfilter>` maps to QEMU's `filter=`. (reported: libvirt docs,
  "Redirected devices")
- A session VM (`qemu:///session`) runs as the user. No root anywhere.
  (measured: domxml-to-native in session mode; a full session VM: not run)

## Implementation notes for Python (stdlib only)

All assumed unless marked.

- Use `asyncio` streams, or `selectors` with non-blocking sockets. One task
  reads and parses; the device model queues outgoing packets; one writer
  drains the queue.
- Parser state: `ids64` (bool), `peer_caps` (int), `our_caps = 0xfe`. Header
  is `struct.Struct('<III')` before the peer `hello` and when either side
  lacks bit 5, else `struct.Struct('<IIQ')`.
- Build each reply size from the caps in force:
  - `device_connect`: `'<BBBBHHH'` (10) or `'<BBBBHH'` (8).
  - `ep_info`: `type`, `interval`, `interface` as `bytes(32)` each, then
    `'<32H'` if cap 4, then `'<32I'` if cap 0.
  - `bulk_packet`: `'<BBHIH'` (10) or `'<BBHI'` (8).
  - `control_packet`: `'<BBBBHHH'` (10). `interrupt_packet`: `'<BBH'` (4).
- Keep a dict of pending data packets by id: control and bulk IN can wait on
  the device model. `cancel_data_packet` looks the id up there.
- Interrupt IN: a per-endpoint flag `receiving`, a counter `next_id`. The
  device model pushes reports; the transport splits them into ≤ 64-byte
  fragments while `receiving` is set, and drops them otherwise.
- Never block the device model on the socket. If the write queue holds more
  than about 800 packets, drop interrupt fragments, as usbredirhost does
  with stream data. (decoded: host.c lines 1077-1088)
- On EOF or a socket error: forget all usbredir state (caps, pending ids,
  streams) and wait for or make the next connection. The device model keeps
  running; the next connection starts with `hello`.
- Log every packet with type name, id and length. `debug=4` on QEMU gives
  the other side's view.

## Open points

- What the OCTO does on bulk endpoints 0x81 and 0x02 beyond the known
  packets ([wire.md](wire.md) 9). No capture.
- Whether the OCTO sends a zero-length packet after an interrupt or bulk
  transfer that is an exact multiple of 64 bytes.
- The OCTO's answers to SET_IDLE and a USB reset. Its device qualifier
  stall and device GET_STATUS are in [wire.md](wire.md) 1.
- The MS OS 2.0 descriptor set that a Windows guest asks for is in
  [wire.md](wire.md) 1.5.
- OVMF enumeration order over usbredir: not run. Windows 11's order is in
  [hosts.md](hosts.md) 5.2.
- System libvirt with SELinux: whether `svirt_t` may connect to the
  simulator's TCP port or Unix socket. Not tested.
- Whether QEMU or the guest cares that endpoint 0 has max_packet_size 64 or
  0 in `ep_info` beyond enumeration.

## Contradictions and errata

| Where | What | Resolution |
|---|---|---|
| proto.md lines 333-334, 493-495, 558-560 vs host.c lines 386, 395 | The document says `ep_info` then `interface_info`; usbredirhost sends `interface_info` then `ep_info` | Follow usbredirhost. QEMU accepts both: it re-checks bulk receiving on `device_connect` (decoded: redirect.c lines 1703, 1557-1559) |
| proto.md lines 1141-1144 | `buffered_bulk_packet` section says type `usb_redir_bulk_packet` and `sizeof(usb_redir_bulk_packet_header)` | Typo. Type is 104 with a 10-byte `buffered_bulk_packet_header` (proto.h lines 113, 289-294; parser.c lines 574-579) |
| proto.md lines 867-869 | `bulk_receiving_status` mentions `stop_interrupt_receiving` | Typo for `stop_bulk_receiving` |
| proto.md lines 595, 674 | `stop_iso_stream` and `stop_interrupt_receiving` lengths given as the start header size | Wrong for iso (3 vs 1); the parser uses the 1-byte stop header (parser.c lines 473-496) |
| proto.md lines 1123-1130 | Interrupt OUT is asynchronous; the guest waits for the reply | QEMU completes it at once and only warns on a failed reply (redirect.c lines 918-942, 2137-2146) |
| proto.md lines 155-157 | Replies use the request's id | True, but QEMU sends stream start/stop with id 0 and matches by endpoint (redirect.c lines 847, 951) |
| proto.md lines 260, 265-267 | Caps array of any length | usbredirparser sends and reads one word only (parser.c lines 226-229, 339-345) |
| proto.md lines 967-968 | Ack only if both sides have the cap | QEMU's caps word has bit 3 although redirect.c never sets it: the parser adds it (parser.c lines 221-224) |
| host.c lines 468-487 vs device descriptor | usbredirhost reports endpoint 0 max_packet_size 0 though bMaxPacketSize0 is 64 | Both accepted by QEMU (64 measured, 0 decoded) |
| libvirt docs vs libvirt code | The docs mention `<reconnect>` only for vhost-user and disks; the schema and QEMU driver accept it on TCP chardev sources, including `redirdev` | Code wins: measured with libvirt 12.6.0 |
