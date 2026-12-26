"""Plays a recorded unit: what it said, at the pace it said it, and how it answered the writes of a test."""

from devices.octo.device import BULK_TARGETS, Device, delay_of
from devices.octo.reports import crc16_usb, is_query
from .descriptors import HANG, OK, STALL, Reply
from .families import FEATURE, MISSING, OUTPUT
from .models import ReportDevice
from .outputs import LAYOUTS, OVERRIDES, Modelled
from .reactions import in_force

ANSWERS = {"ok": OK, "refused": STALL, "none": HANG}


class RecordedDevice(ReportDevice):
    """The recorded status reports follow each other at the recorded pace and start again at the end. Counters count on.

    A write that was recorded gets its recorded answer and is followed by its recorded status reports, the last of
    which stays. With the settings of the recording back in force the recorded stream goes on. Any other write to
    settings or names can be read back, and the status does not react to it. With the numbers of `fit.json` the outputs
    in the status do react: the measured OCTO runs them, on the sensors of the recorded stream."""

    def __init__(self, clock, options, model, path=None):
        options.status_period_ms = model["period_ms"]
        super().__init__(clock, options, model, path)

    def _descriptors(self):
        found = super()._descriptors()
        self.status_endpoint = found.endpoint(3, True)
        self.answer_endpoint, self.packet_endpoint = found.endpoint(2, True), found.endpoint(2, False)
        return found

    def power_on(self):
        with self.lock:
            if self.powered or self.closed:
                return
            self.fed = {}
            self.number, self.counted_ms = 0 if self.model["status_feature"] else -1, 0
            self.held = self.step = self.playing = self.modelled = self.shown = None
            super().power_on()
            self.done_ms = self.reported_ms = self.memory.since
            self._show_checksum()
            self.forced = {}
            for data in (self.memory.settings, self.memory.names):
                if data:
                    self.forced = self._after("feature", data)
            self._run_outputs()

    def _read(self, report):
        stream = self.model["stream"]
        if not stream:
            return
        report[:] = self.held or stream[max(0, self.number) % len(stream)]
        for counter in self.model["counters"]:
            offset, size = counter["offset"], counter["size"]
            first = int.from_bytes(stream[0][offset:offset + size], self.model["byteorder"])
            value = first + int(self.counted_ms // counter["step_ms"])
            report[offset:offset + size] = (value % (1 << 8 * size)).to_bytes(size, self.model["byteorder"])
        for offset, (data, until) in self.fed.items():
            if self.now_ms < until:
                report[offset:offset + len(data)] = data
        if self.shown:
            report[self.model["saved"]:self.model["saved"] + 2] = self.shown
        if self.modelled:
            self.modelled.sense(self.modelled.layout.reading(report))
            self.modelled.advance(self.now_ms)
            report[:] = self.modelled.patched(report)

    def _show_checksum(self):
        """The status carries the checksum of the settings in force at a save, or before the write that replaced them. For the
        folder's own the recording has it. Firmware that shows a zero there keeps it, as nobody saw it after a save."""
        settings, at = self.memory.settings, self.model["saved"]
        known = at is not None and self.model["stream"] and any(self.model["stream"][0][at:at + 2])
        self.shown = settings[-2:] if known and settings != self.model.get("settings") else None

    def _count(self, now):
        """Counters show the time from the first status report to this one."""
        first = self.memory.since + (0 if self.model["status_feature"] else self.options.status_period_ms)
        self.counted_ms, self.reported_ms = max(0, now - first), now

    def _send_status(self):
        """One period has passed. Without a reaction in force the recorded stream has its next report."""
        if self.held and self.memory.settings == self.model.get("settings"):
            self.held, self.number = None, -1
        if not self.held:
            self.number += 1
        self._count(self._next_report_ms - self.options.status_period_ms)
        super()._send_status()
        if self.model["stream"] and not self.held:
            generation = self._generation
            for late, report in self.model["others"].get(self.number % len(self.model["stream"]), ()):
                self.clock.call_later(late, lambda data=report: self._send_other(data, generation))

    def _send_other(self, report, generation):
        with self.lock:
            if self.powered and generation == self._generation:
                self._offer(report)

    def _after(self, kind, data):
        return in_force(self.forced, kind, data, self.model["own"], self.model["save"])

    def _recorded(self, kind, data, target):
        """The answer to a write that was recorded, else None. Of several the one that follows on the present state.
        Changed settings bring their recorded reports from any state, all else only from the settings it was recorded with."""
        steps, befores, own = self.model["reactions"], self.model["befores"], self.model.get("settings")
        settings = "feature", own[0] if own else None
        found = [n for n, step in enumerate(steps) if (step.kind, step.data) == (kind, data)]
        if not found:
            return None
        n = max(found, key=lambda n: (n - 1 == self.step, befores[n] == self.forced,
                                      befores[n].get(settings) == self.forced.get(settings)))
        step, left = steps[n], self._after(kind, steps[n].stored())
        if (left != self.forced and befores[n].get(settings) != self.forced.get(settings)
                and ((kind, data[0]) != settings or data == own)):
            return None
        fault = self._write_fault(target)
        if fault is not None:
            return fault
        late = delay_of(self.faults.take("slow", target)) + delay_of(self.faults.take("latency", target))
        if self.faults.take("reject", target):
            return Reply(OK, actual=len(data), delay_ms=step.took + late)
        follows = n - 1 == self.step or befores[n] == self.forced
        if data == self.model["save"] and step.answer == "ok":
            self.memory.save(data, self.clock.now_ms())
            self._show_checksum()
        if left != self.forced or follows and self.clock.now_ms() >= self.done_ms:
            self._play(n, left)
        self.record(target, f"as recorded in {step.test} {step.step}: {step.answer}")
        return Reply(ANSWERS[step.answer], actual=len(data), delay_ms=step.took + late)

    def _play(self, n, left):
        """Keep what the device kept and let its status reports follow at their times."""
        step, now, playing = self.model["reactions"][n], self.clock.now_ms(), object()
        self.step, self.forced, self.fed, self.modelled, stored = n, left, {}, None, step.stored()
        if step.kind == "feature" and stored and step.data != self.model["save"]:
            role = {self.model[name][0]: name for name in ("settings", "names") if self.model.get(name)}.get(stored[0])
            if role:
                if role == "settings" and step.status:
                    self.shown = None
                elif role == "settings" and self.shown:
                    self._show_checksum()
                setattr(self.memory, role, stored)
            else:
                self.model["features"][stored[0]] = stored
        self.playing, self.done_ms = playing, now + step.status[-1][0] if step.status else self.reported_ms
        self._next_report_ms = self.done_ms + self.options.status_period_ms
        for ms, report in step.status:
            self.clock.call_at(now + ms, lambda report=report: self._react(report, playing))

    def _react(self, report, playing):
        with self.lock:
            if self.powered and self.playing is playing:
                self.held = report
                self._count(self.clock.now_ms())
                super()._send_status()

    def _unrecorded(self, kind, data):
        left = self._after(kind, data)
        if left == self.forced:
            return
        self.forced, self.step = left, None
        self._run_outputs(kind, data)
        if self.playing and (self.modelled or kind == "feature" and self.memory.settings == self.model.get("settings")):
            self.playing = None
            self._next_report_ms = self.reported_ms + self.options.status_period_ms

    def _run_outputs(self, kind=None, data=None):
        """With a fit, writes nobody recorded move the outputs from the speeds shown last."""
        if not self.model["fit"] or not {place for place in self.forced if place != ("feature", (self.memory.names or b" ")[0])}:
            self.modelled = None
        elif self.modelled:
            self.modelled.advance(self.now_ms)
            self.modelled.write(kind, data)
        else:
            fit = self.model["fit"]
            report, self.held = self.status_report(), None
            self.modelled = Modelled(LAYOUTS[self.model["key"]], fit["parts"], fit["reading_share"], self.memory.settings, report,
                                     self.now_ms)
            for (kind, id_), packet in self.forced.items():
                if id_ == OVERRIDES or packet == data:
                    self.modelled.write(kind, packet)

    def _apply_write(self, target, data):
        done = super()._apply_write(target, data)
        if done:
            self._unrecorded("feature", data)
            if data == self.model["save"]:
                self._show_checksum()
        return done

    def bulk_out(self, endpoint, data):
        with self.lock:
            if is_query(data):
                return Device.bulk_out(self, endpoint, data)
            refusal, data = self._endpoint_refusal(endpoint, self.packet_endpoint), bytes(data)
            return refusal or self._recorded("bulk", data, self._target(data)) or self._take_packet("bulk", data)

    def _set_report(self, request, data, report_type, target):
        kind = {OUTPUT: "output", FEATURE: "feature"}.get(report_type)
        answer = self._recorded(kind, data, target or self._target(data))
        if answer is None and target is None and (kind, request.value & 0xFF) in self.model["packets"]:
            return self._take_packet(kind, data)
        return answer or super()._set_report(request, data, report_type, target)

    def _target(self, data):
        return BULK_TARGETS.get(data[0] if data else -1, "unknown")

    def _take_packet(self, kind, data):
        if not data or self.model["packets"].get((kind, data[0])) != len(data):
            self.record("refused", f"{kind} packet {data[:8].hex()} of {len(data)} bytes")
            return Reply(STALL)
        target = self._target(data)
        fault = self._write_fault(target)
        if fault is not None:
            return fault
        if not self.faults.take("reject", target):
            self.record(target, f"{kind} packet of {len(data)} bytes")
            self._unrecorded(kind, data)
            self._feed(data)
        return self._latency(Reply(OK, actual=len(data)), target)

    def _feed(self, data):
        """Software sensor values show in the status where the model's fields are known, until they expire."""
        feed = self.model["feeds"].get(data[0])
        covered = 0 if self.model["key"] == "leakshield" else 1
        if not feed or crc16_usb(data[covered:-2]) != int.from_bytes(data[-2:], "big"):
            return
        until, units = self.now_ms + feed.kept_ms, 1 + 2 * len(feed.status)
        for n, offset in enumerate(feed.status):
            value = data[1 + 2 * n:3 + 2 * n]
            if value != MISSING:
                self.fed[offset] = value, until
                if feed.units is not None:
                    self.fed[feed.units + n] = data[units + n:units + n + 1], until
