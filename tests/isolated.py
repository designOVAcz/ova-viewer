"""Run the app for a test: own settings / temp / app data, no colour sync port."""
import sys, os, json, time, traceback, shutil
HERE = os.path.dirname(os.path.abspath(__file__))


_HANDS = {'own': False}


class hands:
    """with isolated.hands(): the clicks and keys a check sends with QTest are let through
    (they look like the window system's, which run() drops)."""

    def __enter__(self):
        _HANDS['own'] = True

    def __exit__(self, *exc):
        _HANDS['own'] = False


def run(tag, body):
    home = os.path.join(HERE, 'iso_' + tag)
    os.makedirs(home, exist_ok=True)
    shutil.rmtree(os.path.join(home, 'OvaViewer', 'recovery'), ignore_errors=True)
    os.environ['TEMP'] = os.environ['TMP'] = os.environ['LOCALAPPDATA'] = home
    # (a test's app starts with fresh settings every time: no welcome card over it, unless it asks)
    os.environ.setdefault('OVA_NO_WELCOME', '1')
    sys.path.insert(0, os.path.dirname(HERE))
    import PySide6.QtCore as QtCore
    Native = QtCore.QSettings
    ini = os.path.join(home, 'settings.ini')
    if os.path.exists(ini):
        os.remove(ini)

    class TestSettings(Native):
        def __init__(self, *a, **k):
            super().__init__(ini, Native.IniFormat)

    QtCore.QSettings = TestSettings
    import random_image_viewer.viewer.main_window as mw
    from random_image_viewer import app as appmod
    result = {}
    orig = mw.RandomImageViewer.report_startup_ready

    def go(v):
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()

        def pump(s=0.3):
            t = time.perf_counter()
            while time.perf_counter() - t < s:
                app.processEvents()
                time.sleep(0.005)
        # no dialog may come up on the screen (a test's "save the project?" once did):
        # every question answered No, every file dialog cancelled
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        v._project_may_close = lambda *a, **k: True
        # (the floating panels hide when the app is not the one in front - and a test's app
        # is not, while someone works in another window or another check runs beside it:
        # check_panels and check_welcome failed then, "the panel is up: false")
        v._hide_panels_if_away = lambda: None
        QMessageBox.exec = lambda *a, **k: int(QMessageBox.No)
        QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.No)
        for name in ('warning', 'information', 'critical'):
            setattr(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.Ok))
        for name in ('getOpenFileName', 'getSaveFileName'):
            setattr(QFileDialog, name, staticmethod(lambda *a, **k: ('', '')))
        QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: '')
        # ... and no hand may reach it: the test's window is on the user's screen while they
        # work, and a pen or mouse passing over it landed in the stroke being drawn (strokes cut
        # short, a different check failing each time). What the window system sends is dropped;
        # what a check sends itself goes through (QTest's too, inside `with isolated.hands():`).
        from PySide6.QtCore import QEvent, QObject
        real = {QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick,
                QEvent.MouseMove, QEvent.Wheel, QEvent.TabletPress, QEvent.TabletMove,
                QEvent.TabletRelease, QEvent.TabletEnterProximity, QEvent.TabletLeaveProximity,
                QEvent.KeyPress, QEvent.KeyRelease, QEvent.TouchBegin, QEvent.TouchUpdate,
                QEvent.TouchEnd, QEvent.HoverMove, QEvent.HoverEnter, QEvent.HoverLeave,
                QEvent.NativeGesture, QEvent.ContextMenu,
                # (the real pointer crossing a test's window: a Leave took the eyedropper's
                # swatch away under check_reference, two runs in three while someone worked)
                QEvent.Enter, QEvent.Leave}

        class NoHands(QObject):
            def eventFilter(self, obj, event):
                return bool(not _HANDS['own'] and event.spontaneous() and event.type() in real)

        v._no_hands = NoHands(v)
        app.installEventFilter(v._no_hands)
        try:
            pump(0.8)
            v.showNormal()
            v.resize(1500, 1000)
            pump(0.8)
            if os.environ.get('NO_CANVAS') != '1':
                v.new_draw_canvas()
                pump(1.2)
            body(v, pump, result, home)
        except Exception:
            result['error'] = traceback.format_exc()
        finally:
            sys.__stdout__.write("RESULT " + json.dumps(result, default=str) + "\n")
            sys.__stdout__.flush()
            os._exit(0)

    def patched(self, *a, **k):
        orig(self, *a, **k)
        QtCore.QTimer.singleShot(300, lambda: go(self))

    mw.RandomImageViewer.report_startup_ready = patched
    sys.argv = [sys.argv[0]]
    appmod.main()
