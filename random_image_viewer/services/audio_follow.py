"""🔊 Sound follows the Windows output device.

A QAudioOutput is bound to the device that was the default when it was
made: switch Windows to Bluetooth headphones (or back to the speakers)
while a video or song plays, and Qt keeps sending the sound to the old
device - silence, or the wrong speakers. Every audio output the app makes
is registered here; when the system's default output changes, each live
one is moved to the new default at once.

Two signs of a change: QMediaDevices.audioOutputsChanged (a device came or
went - a Bluetooth headset connecting, and on Windows also a new default),
and, as a fallback, a look at the default every 1.5 s while anything is
registered (cheap; it stops when the outputs are gone)."""
import weakref

from PySide6.QtCore import QObject, QTimer
from PySide6.QtMultimedia import QMediaDevices

_CHECK_MS = 1500


class _Follower(QObject):
    def __init__(self):
        super().__init__()
        self._outputs = weakref.WeakSet()
        self._devices = QMediaDevices(self)
        self._devices.audioOutputsChanged.connect(self.sync)
        self._last = self._default_id()
        self._timer = QTimer(self)
        self._timer.setInterval(_CHECK_MS)
        self._timer.timeout.connect(self._check)

    @staticmethod
    def _default_id():
        try:
            return bytes(QMediaDevices.defaultAudioOutput().id())
        except Exception:
            return None

    def add(self, output):
        self._outputs.add(output)
        try:
            output.destroyed.connect(self._gone)
        except Exception:
            pass
        self._apply(output, QMediaDevices.defaultAudioOutput())
        if not self._timer.isActive():
            self._timer.start()

    def _gone(self, *_a):
        QTimer.singleShot(0, self._maybe_stop)

    def _maybe_stop(self):
        if not self._live():
            self._timer.stop()

    def _live(self):
        live = []
        for out in list(self._outputs):
            try:
                out.device()            # (a deleted C++ object raises)
                live.append(out)
            except RuntimeError:
                self._outputs.discard(out)
        return live

    def _check(self):
        now = self._default_id()
        if now != self._last:
            self.sync()
        if not self._live():
            self._timer.stop()

    def sync(self):
        """Every live output onto the system's default device now."""
        self._last = self._default_id()
        device = QMediaDevices.defaultAudioOutput()
        if device.isNull():
            return
        moved = 0
        for out in self._live():
            moved += self._apply(out, device)
        if moved:
            print(f"🔊 Sound moved to {device.description()}")

    @staticmethod
    def _apply(out, device):
        try:
            if device.isNull() or out.device().id() == device.id():
                return 0
            out.setDevice(device)
            return 1
        except RuntimeError:
            return 0


_follower = None


def follow_default(output):
    """Keep QAudioOutput *output* on the system's default output device
    (see the module). Returns *output*."""
    global _follower
    if _follower is None:
        _follower = _Follower()
    _follower.add(output)
    return output
