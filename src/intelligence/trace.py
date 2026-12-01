"""Driver step trace: real-time pipeline visibility.

Only prints when something happens. Quiet steps show a timestamp
heartbeat on a single line, nothing else.

Usage:
    from intelligence.trace import StepTracer
    tracer = StepTracer()
"""

import sys
import time
from datetime import datetime


def _now():
    return time.monotonic()


def _elapsed(start):
    secs = int(time.monotonic() - start)
    if secs < 60:
        return "%ds" % secs
    if secs < 3600:
        return "%dm%02ds" % (secs // 60, secs % 60)
    return "%dh%02dm" % (secs // 3600, (secs % 3600) // 60)


class StepTracer:

    def __init__(self, out=None):
        self._out = out or sys.stderr
        self._step = 0
        self._buffer = []
        self._has_activity = False
        self._was_quiet = False
        self._quiet_label = None
        self._mode_start = _now()
        self._quiet_start = None

    def step_begin(self, step_num):
        self._step = step_num
        self._buffer = []
        self._has_activity = False

    def step_end(self, quiet, waiting=True):
        """End a step. A quiet step prints one line when the quiet stretch
        begins, and again if what it waits for changes: ``waiting`` says
        whether a specialist is in flight. With none, the line says so, and
        never "waiting for specialists" (the B26 production run printed that
        for 73 minutes with nothing in flight)."""
        if quiet:
            label = "waiting for specialists…" if waiting \
                else "quiet: nothing in flight"
            if not self._was_quiet:
                self._quiet_start = _now()
            if not self._was_quiet or label != self._quiet_label:
                self._write_now("\x1b[2m%s %s\x1b[0m" % (
                    datetime.utcnow().strftime("%H:%M:%S"), label))
            self._quiet_label = label
            self._was_quiet = True
            self._buffer = []
            return

        if self._was_quiet:
            idle_dur = _elapsed(self._quiet_start) if self._quiet_start else "?"
            self._write_now(
                "\x1b[2m%s idle ended (%s)\x1b[0m"
                % (datetime.utcnow().strftime("%H:%M:%S"), idle_dur))
            self._quiet_start = None
        self._was_quiet = False
        self._flush()
        self._buffer = []

    def phase(self, name, detail=None):
        sym = "\x1b[36m|\x1b[0m"
        self._buf("%s── \x1b[1m%s\x1b[0m" % (sym, name))
        if detail:
            self._buf_detail(detail)

    def sub(self, action, detail=None):
        if self._has_activity:
            self._buf("\x1b[36m│   \x1b[0m %s" % action)
            if detail:
                self._buf_detail(detail)

    def result(self, action, detail=None):
        self._has_activity = True
        self._buf("\x1b[36m│   \x1b[32m⇒ %s\x1b[0m" % action)
        if detail:
            self._buf_detail(detail)

    def warn(self, msg):
        self._has_activity = True
        self._buf("\x1b[36m│   \x1b[33m⚠ %s\x1b[0m" % msg)

    def note(self, text):
        """A line written at once, outside any step's block: what happened
        between two steps (the driver's end state), which a step's buffer
        would drop with the next quiet step."""
        self._write_now("\x1b[33m%s %s\x1b[0m" % (
            datetime.utcnow().strftime("%H:%M:%S"), text))

    def verification(self, text):
        """A line from the verification scan supervisor (``--verify``),
        written at once and outside any step's block: the verification
        status is separate from the run's (scan design 2026-11-29, §8)."""
        self._write_now("\x1b[35m%s verification: %s\x1b[0m" % (
            datetime.utcnow().strftime("%H:%M:%S"), text))

    def _buf_detail(self, detail):
        if isinstance(detail, dict):
            for k, v in detail.items():
                val = str(v)
                if len(val) > 60:
                    val = val[:57] + "..."
                self._buf("\x1b[36m│   \x1b[0m   \x1b[2m%s: %s\x1b[0m"
                          % (k, val))
        elif isinstance(detail, str):
            self._buf("\x1b[36m│   \x1b[0m   \x1b[2m%s\x1b[0m" % detail)

    def _buf(self, text):
        ts = datetime.utcnow().strftime("%H:%M:%S.%f")[:12]
        self._buffer.append("\x1b[2m%s\x1b[0m %s" % (ts, text))

    def _flush(self):
        if not self._has_activity:
            return
        try:
            ts = datetime.utcnow().strftime("%H:%M:%S")
            self._out.write(
                "\n\x1b[1;36mDriver step #%d\x1b[0m  %s\n" % (
                    self._step, ts))
            for line in self._buffer:
                self._out.write(line + "\n")
            self._out.flush()
        except (IOError, UnicodeEncodeError):
            pass

    def _write_now(self, text):
        try:
            self._out.write(text + "\n")
            self._out.flush()
        except (IOError, UnicodeEncodeError):
            pass
