import os
import re
import time

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QPixmap, QPainter, QFont, QIcon, QImageReader, QImage
from PySide6.QtCore import Qt, QSize, QRect, QObject, Signal

from random_image_viewer.colour_profile import to_srgb, pil_to_srgb
from random_image_viewer.constants import (IMAGE_EXTENSIONS, VIDEO_EXTENSIONS, MEDIA_EXTENSIONS,
                                           PLAYLIST_EXTENSIONS, ANIMATED_EXTENSIONS,
                                           AUDIO_EXTENSIONS, SNIFFED_EXTENSIONS)

# JPEG XL through Pillow (see jxl_plugin): every Pillow fallback reads .jxl
try:
    from random_image_viewer import jxl_plugin as _jxl
    _jxl.register()
except Exception as _e:         # (no Pillow: the fallbacks say so themselves)
    print(f"JPEG XL support off: {_e}")


def is_animated_image(file_path):
    """Check if a file is an animation (a GIF or WebP with several frames)."""
    if not file_path:
        return False
    if os.path.splitext(file_path)[1].lower() not in ANIMATED_EXTENSIONS:
        return False
    try:
        reader = QImageReader(file_path)
        return reader.imageCount() > 1
    except Exception:
        return False


# The old name, kept so nothing that imports it breaks. It covers animated
# WebP as well now, which is why the general name exists.
is_animated_gif = is_animated_image


def is_video_file(file_path):
    """True for a file the media player plays: a video, or music (see
    is_audio_file) - music goes through the same player, timeline and
    controls, with a "now playing" card for a picture."""
    if not file_path:
        return False
    ext = os.path.splitext(file_path)[1].lower()
    return ext in VIDEO_EXTENSIONS or ext in AUDIO_EXTENSIONS


def is_audio_file(file_path):
    """True for music (mp3, flac, wav ...): played with no picture of its own."""
    return bool(file_path) and os.path.splitext(file_path)[1].lower() in AUDIO_EXTENSIONS


def drop_dub_tracks(paths):
    """*paths* without the audio files that are a video's own soundtrack
    (``clip.mp3`` beside ``clip.mp4``, see find_dub_audio_file): they belong
    to the video, not in the list as songs of their own."""
    videos = {os.path.normcase(os.path.splitext(p)[0]) for p in paths
              if os.path.splitext(p)[1].lower() in VIDEO_EXTENSIONS}
    if not videos:
        return list(paths)
    return [p for p in paths if not (os.path.splitext(p)[1].lower() in AUDIO_EXTENSIONS
                                     and os.path.normcase(os.path.splitext(p)[0]) in videos)]


# SRT "01:02:03,456 --> ..." and WebVTT "01:02:03.456" / "02:03.456 --> ..."
# (VTT may leave the hours out; cue settings such as "align:start" may follow).
_SRT_TIME_RE = re.compile(
    r'(?:(\d+):)?(\d{1,2}):(\d{1,2})[,.](\d{1,3})\s*-->\s*'
    r'(?:(\d+):)?(\d{1,2}):(\d{1,2})[,.](\d{1,3})'
)
_SRT_TAG_RE = re.compile(r'<[^>]+>')

SUBTITLE_EXTENSIONS = ('.srt', '.vtt', '.idx')     # (.idx: VobSub, its pictures in the .sub beside it - see vobsub.py)

# What may follow the video's name in a subtitle's: a language or a note -
# "clip.en.vtt", "clip_eng.srt", "clip English.vtt", "clip [English SDH].srt",
# "clip.pt-BR.vtt". Starts with a separator and a letter, so "Part 1" never
# takes "Part 11 English.vtt".
_SUB_SUFFIX_RE = re.compile(r'^[\s._\-\[(]+[a-z][a-z\s._\-()\[\]]{0,30}$')
_SUB_PREFERRED_RE = re.compile(r'(^|[^a-z])(en|eng|english)([^a-z]|$)')


def find_subtitle_file(video_path):
    """Return a subtitle file (``.srt`` or WebVTT ``.vtt``) beside
    *video_path*, or None.

    Best first: the same name exactly (``.srt`` before ``.vtt``), then the
    name followed by a language - English first (``clip English.vtt``,
    ``clip.en.srt``), then any other. Extensions match case-insensitively.
    """
    if not video_path:
        return None
    base = os.path.splitext(video_path)[0]
    for ext in SUBTITLE_EXTENSIONS:
        if os.path.isfile(base + ext):
            return base + ext
    try:
        folder = os.path.dirname(video_path) or '.'
        stem = os.path.basename(base).lower()
        best = None
        for name in sorted(os.listdir(folder)):
            root, ext = os.path.splitext(name.lower())
            if ext not in SUBTITLE_EXTENSIONS or not root.startswith(stem):
                continue
            rest = root[len(stem):]
            if rest == '':
                rank = 0                        # (case differs from the video's)
            elif _SUB_SUFFIX_RE.match(rest):
                rank = 1 if _SUB_PREFERRED_RE.search(rest) else 2
            else:
                continue
            key = (rank, SUBTITLE_EXTENSIONS.index(ext))
            if best is None or key < best[0]:
                best = (key, os.path.join(folder, name))
        return best[1] if best else None
    except OSError:
        pass
    return None


# Sibling soundtrack formats, most likely first. A dub is normally an .mp3,
# but matching the other common containers costs one stat call each.
DUB_AUDIO_EXTENSIONS = ('.mp3', '.m4a', '.aac', '.wav', '.flac', '.ogg', '.opus')


def find_dub_audio_file(video_path):
    """Return a sibling audio file with the same stem as *video_path*, or None.

    ``clip.mp4`` picks up ``clip.mp3`` — the VLC-style external audio track.
    Windows filesystems are case-insensitive, so :func:`os.path.isfile` already
    matches any spelling there; elsewhere fall back to a single directory scan.
    Kept deliberately cheap: this runs for every video that opens while the
    feature is on.
    """
    if not video_path:
        return None
    base = os.path.splitext(video_path)[0]
    for ext in DUB_AUDIO_EXTENSIONS:
        if os.path.isfile(base + ext):
            return base + ext
    if os.name == 'nt':
        return None
    try:
        folder = os.path.dirname(video_path) or '.'
        stem = os.path.basename(base).lower()
        for name in sorted(os.listdir(folder)):
            root, ext = os.path.splitext(name.lower())
            if root == stem and ext in DUB_AUDIO_EXTENSIONS:
                return os.path.join(folder, name)
    except OSError:
        pass
    return None


def _srt_to_ms(h, m, s, frac):
    frac = (frac + '000')[:3]
    return ((int(h or 0) * 60 + int(m)) * 60 + int(s)) * 1000 + int(frac)


def parse_srt(path):
    """Parse an SRT or WebVTT file into a sorted list of
    ``(start_ms, end_ms, text)``.

    Robust to common encodings, stray index / cue-id lines and simple
    ``<tag>`` markup (VTT's ``<c.x>``, ``<v Name>``, ``<00:01.000>`` too).
    VTT's ``WEBVTT`` header, ``NOTE``, ``STYLE`` and ``REGION`` blocks have no
    time line, so they are skipped; ``&amp;`` and the like are decoded.
    Returns an empty list if the file cannot be read or has no cues.
    """
    import html
    try:
        with open(path, 'rb') as f:
            raw = f.read()
    except OSError:
        return []

    text = None
    for enc in ('utf-8-sig', 'utf-8', 'cp1252', 'latin-1'):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode('utf-8', errors='replace')

    text = text.replace('\r\n', '\n').replace('\r', '\n')

    cues = []
    for block in re.split(r'\n{2,}', text.strip()):
        lines = block.split('\n')
        match = None
        t_idx = -1
        for i, line in enumerate(lines):
            match = _SRT_TIME_RE.search(line)
            if match:
                t_idx = i
                break
        if match is None or t_idx < 0:
            continue
        start = _srt_to_ms(match.group(1), match.group(2), match.group(3), match.group(4))
        end = _srt_to_ms(match.group(5), match.group(6), match.group(7), match.group(8))
        content = '\n'.join(lines[t_idx + 1:]).strip()
        content = html.unescape(_SRT_TAG_RE.sub('', content)).strip()
        if content and end >= start:
            cues.append((start, end, content))

    cues.sort(key=lambda c: c[0])
    return cues


def get_image_file_size(file_path):
    """Get file size in MB for display purposes"""
    try:
        size_bytes = os.path.getsize(file_path)
        size_mb = size_bytes / (1024 * 1024)
        return size_mb
    except OSError:
        return 0


def _load_pixmap_via_pillow(file_path, max_dimension=None):
    """Fallback loader for image formats QImageReader can't decode (e.g.
    JPEG 2000 / .jp2, .j2k), using Pillow's openjpeg codec instead."""
    try:
        from PIL import Image
    except ImportError:
        return None, "Cannot read image format"
    try:
        with Image.open(file_path) as pil_img:
            pil_img = pil_to_srgb(pil_img).convert('RGBA')
            if max_dimension:
                w, h = pil_img.size
                if w > max_dimension or h > max_dimension:
                    scale = max_dimension / max(w, h)
                    pil_img = pil_img.resize(
                        (max(1, round(w * scale)), max(1, round(h * scale))),
                        Image.LANCZOS)
            data = pil_img.tobytes('raw', 'RGBA')
            qimage = QImage(data, pil_img.width, pil_img.height, QImage.Format_RGBA8888).copy()
        if qimage.isNull():
            return None, "Failed to load image"
        return QPixmap.fromImage(qimage), None
    except Exception as e:
        return None, f"Error loading image: {str(e)}"


def read_qimage(file_path):
    """The whole picture as a QImage: Qt's reader, or Pillow for what Qt has
    no plugin for (AVIF, JPEG XL, JPEG 2000). Null when neither can."""
    image = QImageReader(file_path).read()
    if not image.isNull():
        return to_srgb(image)
    pixmap, _ = _load_pixmap_via_pillow(file_path)
    return pixmap.toImage() if pixmap is not None else QImage()


def load_thumbnail_pixmap(file_path, size=40):
    """Load a small square-fit thumbnail pixmap, with a Pillow fallback for
    formats QImageReader can't decode (e.g. .jp2). Returns None on failure."""
    try:
        reader = QImageReader(file_path)
        if reader.canRead():
            reader.setScaledSize(QSize(size, size))
            thumb_image = reader.read()
            if not thumb_image.isNull():
                return QPixmap.fromImage(to_srgb(thumb_image))
    except Exception:
        pass
    pixmap, _ = _load_pixmap_via_pillow(file_path, size)
    return pixmap


def smart_load_pixmap(file_path, max_dimension=2048):
    """Load pixmap with smart downscaling for better performance"""
    try:
        # Check file size first
        file_size_mb = get_image_file_size(file_path)

        # Use QImageReader for better control over loading
        reader = QImageReader(file_path)
        if not reader.canRead():
            # Qt has no plugin for this format (e.g. JPEG 2000) — try Pillow.
            return _load_pixmap_via_pillow(file_path, max_dimension)

        # Get original size without loading the full image
        original_size = reader.size()
        if not original_size.isValid():
            return None, f"Invalid image dimensions"

        # Calculate if we need to scale down for performance
        scale_factor = 1.0
        if original_size.width() > max_dimension or original_size.height() > max_dimension:
            scale_factor = max_dimension / max(original_size.width(), original_size.height())
            scaled_size = QSize(
                int(original_size.width() * scale_factor),
                int(original_size.height() * scale_factor)
            )
            reader.setScaledSize(scaled_size)

        # Load the image (potentially scaled)
        image = reader.read()
        if image.isNull():
            return None, f"Failed to load image"

        # Convert to pixmap (a picture with a colour profile of its own: as sRGB)
        pixmap = QPixmap.fromImage(to_srgb(image))

        # For very large files, warn but continue
        if file_size_mb > 100:
            print(f"Large image loaded with scaling ({file_size_mb:.1f} MB): {os.path.basename(file_path)}")

        return pixmap, None

    except Exception as e:
        error_msg = f"Error loading image: {str(e)}"
        print(f"Exception loading {os.path.basename(file_path)}: {error_msg}")
        return None, error_msg


def safe_load_pixmap(file_path):
    """Safely load a pixmap with error handling for large images"""
    # Use the smart loader for better performance
    return smart_load_pixmap(file_path)


def read_image_region(file_path, left, top, right, bottom):
    """Decode part of a picture at its real resolution, unlike the viewer's
    loaders, which cap the long edge. The edges are 0..1 fractions of the
    file's size. Returns a QImage, null if the file cannot be read."""
    def pixel_box(width, height):
        x0, y0 = int(left * width), int(top * height)
        x1, y1 = min(width, round(right * width)), min(height, round(bottom * height))
        return x0, y0, max(x0 + 1, x1), max(y0 + 1, y1)

    reader = QImageReader(file_path)
    size = reader.size()
    if reader.canRead() and size.isValid():
        x0, y0, x1, y1 = pixel_box(size.width(), size.height())
        # Formats that support it decode only this region.
        reader.setClipRect(QRect(x0, y0, x1 - x0, y1 - y0))
        image = reader.read()
        if not image.isNull():
            return to_srgb(image)
    try:
        from PIL import Image
        with Image.open(file_path) as pil_img:
            region = pil_to_srgb(pil_img.crop(pixel_box(*pil_img.size))).convert('RGBA')
            data = region.tobytes('raw', 'RGBA')
            return QImage(data, region.width, region.height, QImage.Format_RGBA8888).copy()
    except Exception:
        return QImage()


def natural_sort_key(text):
    """
    Generate a key for natural sorting that handles numbers properly.
    This makes '1.jpg' come before '10.jpg' instead of after it.
    """
    def convert(text_part):
        return int(text_part) if text_part.isdigit() else text_part.lower()
    return [convert(c) for c in re.split(r'(\d+)', text)]


def is_transport_stream(path):
    """True when *path* holds an MPEG transport stream: its packets start
    with the byte 0x47, 188 bytes apart (192 with a timestamp in front, as
    camcorders and Blu-ray write them). A .ts file can as well be TypeScript."""
    try:
        with open(path, 'rb') as f:
            head = f.read(4 + 192 * 3)
    except OSError:
        return False
    for start, step in ((0, 188), (4, 192)):
        marks = head[start::step][:3]
        if len(marks) >= 2 and all(b == 0x47 for b in marks):
            return True
    return False


def listed(root, name, extensions):
    """Whether the file *name* in *root* belongs in a folder's list."""
    ext = os.path.splitext(name)[1].lower()
    if ext not in extensions:
        return False
    return ext not in SNIFFED_EXTENSIONS or is_transport_stream(os.path.join(root, name))


def get_images_in_folder(folder):
    image_paths = []
    for root, _, files in os.walk(folder):
        # Sort files in each directory using natural sorting for proper number ordering
        for f in sorted(files, key=natural_sort_key):
            if listed(root, f, MEDIA_EXTENSIONS):
                image_paths.append(os.path.join(root, f))
    # Final global sort using natural sorting so overall list is in proper order
    image_paths.sort(key=lambda p: natural_sort_key(os.path.basename(p)))
    return drop_dub_tracks(image_paths)


def get_playlist_items_in_folder(folder):
    """Recursively collect playlist-eligible files (images, videos, GIFs, and
    documents — PDF/EPUB/CBR/CBZ) under *folder*.

    Mirrors :func:`get_images_in_folder` but with the wider extension set so
    a single mixed folder drop can produce a unified playlist.
    """
    items = []
    for root, _, files in os.walk(folder):
        for f in sorted(files, key=natural_sort_key):
            if listed(root, f, PLAYLIST_EXTENSIONS):
                items.append(os.path.join(root, f))
    items.sort(key=lambda p: natural_sort_key(os.path.basename(p)))
    return drop_dub_tracks(items)


def emoji_icon(emoji="🎲", size=128):
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    f = QFont()
    f.setPointSize(int(size * 0.7))
    p.setFont(f)
    p.drawText(pix.rect(), Qt.AlignCenter, emoji)
    p.end()
    return QIcon(pix)


class PlaylistScanner(QObject):
    """Background worker that walks one or more paths and emits the resulting
    media list. Designed to be moved onto a ``QThread`` so the GUI thread stays
    responsive while scanning huge folder trees (10k+ files).

    Signals
    -------
    progress(int found, str current_dir)
        Emitted at most ~10 times per second with the running count of matched
        files and the directory currently being walked.
    finished(list items)
        Emitted once with the deduplicated, naturally sorted final list of
        absolute file paths.
    cancelled()
        Emitted if :meth:`cancel` was called before the walk completed.
    """

    progress = Signal(int, str)
    finished = Signal(list)
    cancelled = Signal()

    # Minimum interval between two progress emissions (seconds).
    _PROGRESS_INTERVAL = 0.1

    def __init__(self, paths, mode="playlist", parent=None):
        super().__init__(parent)
        self._paths = list(paths)
        self._mode = mode  # "playlist" or "images"
        self._cancel = False

    def cancel(self):
        """Request cooperative cancellation. The next directory boundary will
        stop the walk and emit :attr:`cancelled`."""
        self._cancel = True

    def run(self):
        """Entry point. Wire ``QThread.started`` to this slot."""
        if self._mode == "images":
            extensions = MEDIA_EXTENSIONS
        else:
            extensions = PLAYLIST_EXTENSIONS

        items = []
        last_emit = 0.0
        # Emit an initial 0-found progress so the UI updates immediately.
        self.progress.emit(0, "")

        for top in self._paths:
            if self._cancel:
                self.cancelled.emit()
                return
            if not top:
                continue
            if os.path.isdir(top):
                for root, _dirs, files in os.walk(top):
                    if self._cancel:
                        self.cancelled.emit()
                        return
                    for f in sorted(files, key=natural_sort_key):
                        if listed(root, f, extensions):
                            items.append(os.path.join(root, f))
                    now = time.monotonic()
                    if now - last_emit >= self._PROGRESS_INTERVAL:
                        last_emit = now
                        self.progress.emit(len(items), root)
            elif os.path.isfile(top):
                if os.path.splitext(top)[1].lower() in extensions:
                    items.append(top)

        # Deduplicate while preserving order, then natural-sort by basename.
        seen = set()
        deduped = []
        for it in items:
            if it not in seen:
                seen.add(it)
                deduped.append(it)
        deduped.sort(key=lambda p: natural_sort_key(os.path.basename(p)))
        deduped = drop_dub_tracks(deduped)      # a video's own soundtrack is not a song

        if self._cancel:
            self.cancelled.emit()
            return

        self.finished.emit(deduped)
