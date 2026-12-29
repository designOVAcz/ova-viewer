import os

# JPEG under its other names: .jfif (what browsers often save a JPEG as),
# .jpe, and .pjpeg / .pjp (progressive JPEG). The same files - decoded by
# their content, not their name, as every picture is (Qt sniffs the bytes).
JPEG_EXTENSIONS = {'.jpg', '.jpeg', '.jfif', '.jpe', '.pjpeg', '.pjp'}
IMAGE_EXTENSIONS = JPEG_EXTENSIONS | {
    '.png', '.apng',            # (.apng: animated PNG - shown as its first frame)
    '.bmp', '.gif', '.webp',
    '.avif', '.avifs',          # AVIF: Qt has no reader, Pillow does (see image_utils)
    '.tif', '.tiff',
    '.jp2', '.j2k', '.jpf', '.jpx',
    '.jxl'}                     # JPEG XL: decoded by imagecodecs (see jxl_plugin)

# Image formats that can hold an animation; Qt's QMovie plays both of these.
# (Note .webp is a picture, .webm a video - they are different files.)
ANIMATED_EXTENSIONS = {'.gif', '.webp'}
VIDEO_EXTENSIONS = {'.mp4', '.avi', '.mkv', '.mov', '.webm', '.flv', '.wmv',
                    '.m4v', '.mpg', '.mpeg',
                    '.ts', '.m2ts', '.mts'}     # MPEG transport stream (TV recordings, camcorders)
# The names a transport stream shares with TypeScript source: in a folder
# these are listed only when their bytes are a stream (image_utils.listed).
SNIFFED_EXTENSIONS = {'.ts', '.mts'}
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
