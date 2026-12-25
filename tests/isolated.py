"""Run the app for a test: own settings / temp / app data, no colour sync port."""
import sys, os, json, time, traceback, shutil
HERE = os.path.dirname(os.path.abspath(__file__))


def run(tag, body):
    home = os.path.join(HERE, 'iso_' + tag)
    os.makedirs(home, exist_ok=True)
    shutil.rmtree(os.path.join(home, 'OvaViewer', 'recovery'), ignore_errors=True)
    os.environ['TEMP'] = os.environ['TMP'] = os.environ['LOCALAPPDATA'] = home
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
        QMessageBox.exec = lambda *a, **k: int(QMessageBox.No)
        QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.No)
        for name in ('warning', 'information', 'critical'):
            setattr(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.Ok))
        for name in ('getOpenFileName', 'getSaveFileName'):
            setattr(QFileDialog, name, staticmethod(lambda *a, **k: ('', '')))
        QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: '')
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
