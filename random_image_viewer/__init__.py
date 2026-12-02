"""Ova Viewer's package.

RandomImageViewer is loaded on first use, not on import: a helper process
(services/page_render) imports a module from this package and must not pull
in the whole app and Qt with it.
"""

__all__ = ['RandomImageViewer']


def __getattr__(name):
    if name == 'RandomImageViewer':
        from random_image_viewer.viewer.main_window import RandomImageViewer
        return RandomImageViewer
    raise AttributeError(f"module 'random_image_viewer' has no attribute {name!r}")
