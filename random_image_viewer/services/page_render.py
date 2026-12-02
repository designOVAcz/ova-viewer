"""PDF / EPUB pages rendered in helper processes.

PyMuPDF keeps Python's lock (the GIL) for the whole of a render. A scanned
PDF of JPEG 2000 pages takes 0.4-0.9 s a page, so ten thumbnail threads
rendering one after another left the window without the lock for minutes:
no repaint, no input, not even the ⏳ stall line (seen: an 82 s freeze on
opening the grid of a 28-page PDF). In a process of its own a render holds
only that process's lock; the thread here waits on a pipe, which lets go of
it.

Two pools, so the page being looked at never queues behind thumbnails:
  'view'   one process: the page shown, its neighbours, zoomed renders;
  'thumbs' two processes: the grid's thumbnails.
A helper keeps a few documents open between jobs (opening one each time
costs a parse); 'view' is told to close one when the viewer closes it, and
'thumbs' is shut down when the grid lets its documents go - an open file
could not be moved or deleted on Windows.

If a helper cannot be started (or dies: a PDF that crashes MuPDF takes only
the helper down, not the app), the job comes back empty / is done in this
process, as before.

The helper's side (``_job`` and below) imports PyMuPDF only - never Qt nor
the app (see random_image_viewer/__init__.py, main.py).
"""

import os
import threading
from collections import OrderedDict

_POOL_SIZES = {'view': 1, 'thumbs': 2}
_JOB_TIMEOUT_S = 180.0

# ── the helper's side ────────────────────────────────────────────

_DOCS = OrderedDict()           # (path, mtime) -> open document, in this helper
_DOCS_MAX = 4


def _doc(path):
    import pymupdf
    key = (path, os.path.getmtime(path))
    doc = _DOCS.get(key)
    if doc is None:
        for k in [k for k in _DOCS if k[0] == path]:
            _DOCS.pop(k).close()        # (the file changed since)
        doc = _DOCS[key] = pymupdf.open(path)
        while len(_DOCS) > _DOCS_MAX:
            _DOCS.popitem(last=False)[1].close()
    else:
        _DOCS.move_to_end(key)
    return doc


def _zoom_for(rect, mode, value, cap):
    """The render scale for page *rect*: *mode* 'long' (its long edge to
    *value* px), 'height' (its height to *value* px) or 'zoom' (*value*),
    then never past *cap* px on the long edge (None: no cap)."""
    long_edge = max(rect.width, rect.height)
    if long_edge <= 0 or rect.height <= 0:
        return None
    if mode == 'long':
        zoom = value / long_edge
    elif mode == 'height':
        zoom = value / rect.height
    else:
        zoom = float(value)
    if cap:
        zoom = min(zoom, cap / long_edge)
    return zoom


def _job(path, n, mode, value, cap=None, out_path=None, quality=85):
    """Page *n* of *path* rendered (see _zoom_for): saved as a JPEG at
    *out_path* (returns its path), or (width, height, stride, RGB bytes).
    None for no such page."""
    import pymupdf
    doc = _doc(path)
    if not 0 <= n < doc.page_count:
        return None
    page = doc.load_page(n)
    zoom = _zoom_for(page.rect, mode, value, cap)
    if zoom is None:
        return None
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    if out_path:
        pix.save(out_path, jpg_quality=quality)
        return out_path
    return pix.width, pix.height, pix.stride, bytes(pix.samples)


def _watch_app(app_pid):
    """(A helper's start.) Ends this helper the moment the app ends - also
    when it crashed or was killed: a helper waits on a pipe it holds both
    ends of, so it never notices on its own (seen: helpers left running)."""
    def wait():
        if os.name == 'nt':
            import ctypes
            kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
            SYNCHRONIZE = 0x00100000
            handle = kernel32.OpenProcess(SYNCHRONIZE, False, app_pid)
            if handle:
                kernel32.WaitForSingleObject(handle, 0xFFFFFFFF)     # (until it ends)
        else:
            import time
            while os.getppid() == app_pid:
                time.sleep(1.0)
        os._exit(0)
    threading.Thread(target=wait, daemon=True, name="watch-app").start()


def _forget(path):
    """Close *path* in this helper (the viewer closed it)."""
    for k in [k for k in _DOCS if k[0] == path]:
        _DOCS.pop(k).close()
    return True


# ── the app's side ───────────────────────────────────────────────

_POOLS = {}
_POOLS_LOCK = threading.Lock()
_FAILED = set()                 # pools that could not start: done in this process
_LOCAL_LOCK = threading.Lock()  # PyMuPDF is not thread-safe: one render here at a time


def _pool(kind):
    with _POOLS_LOCK:
        if kind in _FAILED:
            return None
        pool = _POOLS.get(kind)
        if pool is None:
            try:
                import multiprocessing
                # (from its own module: on Python 3.15 concurrent.futures hands
                # out a lazy-import stand-in that cannot be called)
                from concurrent.futures.process import ProcessPoolExecutor
                # (a helper is this exe started again: without this the
                # launcher's splash would flash up for each one)
                os.environ['PYINSTALLER_SUPPRESS_SPLASH_SCREEN'] = '1'
                pool = _POOLS[kind] = ProcessPoolExecutor(
                    max_workers=_POOL_SIZES[kind],
                    mp_context=multiprocessing.get_context('spawn'),
                    initializer=_watch_app, initargs=(os.getpid(),))
            except Exception as e:
                print(f"Page renderer ({kind}): no helper process ({e}) - rendering in the app")
                _FAILED.add(kind)
                return None
        return pool


def _run(kind, fn, *args):
    """*fn(*args)* in a *kind* helper; in this process when there is none.
    A helper that died is replaced on the next job."""
    pool = _pool(kind)
    if pool is None:
        with _LOCAL_LOCK:
            return fn(*args)
    from concurrent.futures.process import BrokenProcessPool
    try:
        return pool.submit(fn, *args).result(timeout=_JOB_TIMEOUT_S)
    except BrokenProcessPool:
        print(f"Page renderer ({kind}): the helper stopped - starting another")
        with _POOLS_LOCK:
            if _POOLS.get(kind) is pool:
                _POOLS.pop(kind, None)
        try:
            pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        return None


def render_qimage(path, n, mode, value, cap=None, kind='view'):
    """Page *n* of *path* as a QImage (RGB888, its own copy), or a null one."""
    from PySide6.QtGui import QImage
    try:
        out = _run(kind, _job, path, n, mode, value, cap)
    except Exception as e:
        print(f"Page render failed ({os.path.basename(path)} p{n + 1}): {e}")
        return QImage()
    if not out:
        return QImage()
    w, h, stride, data = out
    return QImage(data, w, h, stride, QImage.Format_RGB888).copy()


def render_jpeg(path, n, mode, value, cap, out_path, kind='view', quality=85):
    """Page *n* of *path* saved as a JPEG at *out_path*: that path, or None."""
    try:
        return _run(kind, _job, path, n, mode, value, cap, out_path, quality)
    except Exception as e:
        print(f"Page render failed ({os.path.basename(path)} p{n + 1}): {e}")
        return None


def forget(path):
    """The viewer closed *path*: the 'view' helper lets go of the file."""
    with _LOCAL_LOCK:
        _forget(path)           # (rendered here, if a helper could not start)
    pool = _POOLS.get('view')
    if pool is not None:
        try:
            pool.submit(_forget, path)
        except Exception:
            pass


def release(kind='thumbs'):
    """*kind*'s helpers stopped, so they let go of every file they had open
    (the next job starts new ones); documents opened here close too."""
    with _POOLS_LOCK:
        pool = _POOLS.pop(kind, None)
    if pool is not None:
        try:
            pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
    with _LOCAL_LOCK:
        while _DOCS:
            try:
                _DOCS.popitem()[1].close()
            except Exception:
                pass


def shutdown():
    """The app quits: every helper stops (not waited for)."""
    for kind in list(_POOLS):
        release(kind)
