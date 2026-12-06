import os

IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.bmp', '.gif', '.webp',
                    '.jp2', '.j2k', '.jpf', '.jpx',
                    '.jxl'}     # JPEG XL: decoded by imagecodecs (see jxl_plugin)

# Image formats that can hold an animation; Qt's QMovie plays both of these.
# (Note .webp is a picture, .webm a video - they are different files.)
ANIMATED_EXTENSIONS = {'.gif', '.webp'}
VIDEO_EXTENSIONS = {'.mp4', '.avi', '.mkv', '.mov', '.webm', '.flv', '.wmv'}
# Music: played by the same media player as videos (timeline, volume, loop,
# autoplay next), shown as a "now playing" card, listed by title in the grid.
AUDIO_EXTENSIONS = {'.mp3', '.wav', '.flac', '.m4a', '.m4b', '.aac', '.ogg', '.opus', '.wma'}
# (.m4b: an audiobook - AAC in an MP4 box like .m4a, often with chapters)
MEDIA_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS | AUDIO_EXTENSIONS

# Document-style files supported as single playlist items (each opens in its
# own dedicated viewer mode: PDF, EPUB, or CBR/CBZ comic archive).
DOCUMENT_EXTENSIONS = {'.pdf', '.epub', '.cbr', '.cbz'}

# 💼 Ova projects: listed with the pictures (their saved thumbnail in the
# grid), opened as the painting they hold.
PROJECT_EXTENSIONS = {'.ova'}

# Anything that can appear in a mixed folder/multi-drop playlist.
PLAYLIST_EXTENSIONS = MEDIA_EXTENSIONS | DOCUMENT_EXTENSIONS | PROJECT_EXTENSIONS

# GPU state - lazy initialized
cl = None
GPU_AVAILABLE = None  # None = not yet checked


def _check_gpu_available():
    """Lazy check for GPU availability - called only when GPU is first needed"""
    try:
        import pyopencl as _cl
        return _cl, True
    except ImportError:
        return None, False
