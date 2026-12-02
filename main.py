"""Ova Viewer - thin launcher.
Package code lives in random_image_viewer/

The app is imported inside main(), not here: a helper process (PDF pages
are rendered in one, see services/page_render) starts this exe / script
again, and must reach freeze_support() - which runs the helper's job and
exits - without loading the whole app first.
"""


def main():
    import multiprocessing
    multiprocessing.freeze_support()
    from random_image_viewer.app import main as _app_main
    _app_main()


if __name__ == "__main__":
    main()

