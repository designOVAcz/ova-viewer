"""VobSub subtitles (.idx + .sub): the DVD's picture subtitles, ripped.

The .idx is text: the frame size, a 16-colour palette, and per language
(``id: en, index: 0``) a list of ``timestamp: hh:mm:ss:mmm, filepos: <hex>``.
The .sub is an MPEG-2 program stream; at each filepos a subpicture (SPU)
starts in private-stream-1 packets (substream 0x20 + index), possibly split
over several packets. An SPU is a run-length bitmap (2 bits a pixel: four
colours picked from the palette, each with its own transparency) and a
control block saying where it goes and how long it stays.

:func:`load` reads the .idx, the .sub into memory, and every SPU's control
block (where, how long) at once - cheap; the bitmaps are decoded only when a
cue is shown (:class:`SubPicture.image`), so a film's 1500 cues open at once.
"""

import os
import re

_TS_RE = re.compile(r'timestamp:\s*(-?)(\d+):(\d+):(\d+):(\d+),\s*filepos:\s*([0-9a-fA-F]+)')
_ID_RE = re.compile(r'id:\s*([A-Za-z-]*)\s*,\s*index:\s*(\d+)')
_DELAY_RE = re.compile(r'delay:\s*(-?)(\d+):(\d+):(\d+):(\d+)')

_LANGS = {'en': 'English', 'cs': 'Czech', 'sk': 'Slovak', 'de': 'German', 'fr': 'French', 'es': 'Spanish',
          'it': 'Italian', 'pl': 'Polish', 'hu': 'Hungarian', 'ru': 'Russian', 'pt': 'Portuguese',
          'nl': 'Dutch', 'sv': 'Swedish', 'da': 'Danish', 'no': 'Norwegian', 'fi': 'Finnish',
          'ja': 'Japanese', 'zh': 'Chinese', 'ko': 'Korean', 'el': 'Greek', 'tr': 'Turkish',
          'he': 'Hebrew', 'ar': 'Arabic'}


class SubPicture:
    """One picture subtitle: decoded to a QImage (ARGB32) on first use.
    ``frame`` is the video size the .idx gives (the picture's coordinates
    are in it); ``x``, ``y`` where its top-left goes there."""

    def __init__(self, spu, frame, palette):
        self._spu = spu             # the SPU's bytes (control block and bitmap)
        self.frame = frame
        self._palette = palette
        self._image = None
        self.x = self.y = 0

    def __bool__(self):
        return True

    # (cues are compared to see whether the subtitle changed: by identity)
    __eq__ = object.__eq__
    __hash__ = object.__hash__

    @property
    def image(self):
        if self._image is None:
            try:
                self._image = _decode(self)
            except Exception as e:
                print(f"VobSub picture not decoded: {e!r}")
                from PySide6.QtGui import QImage
                self._image = QImage()
        return self._image


def _read_spu(data, pos, stream):
    """The SPU starting at byte *pos* of the program stream *data*, for
    substream *stream* (0x20 + index): its bytes, or None."""
    out = bytearray()
    want = None
    n = len(data)
    while pos + 4 <= n:
        if data[pos:pos + 3] != b'\x00\x00\x01':
            # (resync: the next start code)
            nxt = data.find(b'\x00\x00\x01', pos + 1)
            if nxt < 0:
                break
            pos = nxt
            continue
        code = data[pos + 3]
        if code == 0xBA:                            # pack header
            if pos + 14 > n:
                break
            if (data[pos + 4] & 0xC0) == 0x40:      # MPEG-2
                pos += 14 + (data[pos + 13] & 7)
            else:                                   # MPEG-1
                pos += 12
            continue
        if pos + 6 > n:
            break
        length = (data[pos + 4] << 8) | data[pos + 5]
        body = pos + 6
        end = body + length
        if code == 0xBD:                            # private stream 1: subpictures
            if (data[body] & 0xC0) == 0x80:         # MPEG-2 PES header
                hdr = body + 3 + data[body + 2]
            else:                                   # MPEG-1: stuffing, STD, PTS ...
                hdr = body
                while hdr < end and data[hdr] == 0xFF:
                    hdr += 1
                if hdr < end and (data[hdr] & 0xC0) == 0x40:
                    hdr += 2
                if hdr < end:
                    hdr += {0x20: 5, 0x30: 10}.get(data[hdr] & 0xF0, 1)
            if hdr < end and data[hdr] == stream:
                out += data[hdr + 1:end]
                if want is None and len(out) >= 2:
                    want = (out[0] << 8) | out[1]
                if want is not None and len(out) >= want:
                    return bytes(out[:want])
        elif code == 0xB9:                          # program end
            break
        pos = end
    return bytes(out) if want and len(out) >= 4 else None


def _control(spu):
    """The SPU's control block: dict start / end (ms after its timestamp),
    colours, alphas, rect (x1, y1, x2, y2), fields (top, bottom offsets)."""
    size = (spu[0] << 8) | spu[1]
    at = (spu[2] << 8) | spu[3]
    info = {'start': 0, 'end': None, 'colours': (0, 1, 2, 3), 'alphas': (0, 15, 15, 15),
            'rect': None, 'fields': None}
    seen = set()
    while at + 4 <= min(size, len(spu)) and at not in seen:
        seen.add(at)
        delay = ((spu[at] << 8) | spu[at + 1]) * 1024 / 90.0      # ms (90 kHz / 1024 ticks)
        nxt = (spu[at + 2] << 8) | spu[at + 3]
        i = at + 4
        while i < len(spu):
            cmd = spu[i]
            i += 1
            if cmd == 0xFF:
                break
            if cmd in (0x00, 0x01):
                info['start'] = delay
            elif cmd == 0x02:
                info['end'] = delay
            elif cmd == 0x03:
                b0, b1 = spu[i], spu[i + 1]
                info['colours'] = (b1 & 15, b1 >> 4, b0 & 15, b0 >> 4)
                i += 2
            elif cmd == 0x04:
                b0, b1 = spu[i], spu[i + 1]
                info['alphas'] = (b1 & 15, b1 >> 4, b0 & 15, b0 >> 4)
                i += 2
            elif cmd == 0x05:
                b = spu[i:i + 6]
                info['rect'] = ((b[0] << 4) | (b[1] >> 4), (b[3] << 4) | (b[4] >> 4),
                                ((b[1] & 15) << 8) | b[2], ((b[4] & 15) << 8) | b[5])
                i += 6
            elif cmd == 0x06:
                info['fields'] = ((spu[i] << 8) | spu[i + 1], (spu[i + 2] << 8) | spu[i + 3])
                i += 4
            else:
                break                               # unknown: the rest cannot be read
        if nxt == at:
            break
        at = nxt
    return info


def _rle_line(spu, pos, width, row):
    """One line of 2-bit run-length pixels from nibble *pos* into *row*
    (a bytearray of *width*); the nibble position after it (byte aligned)."""
    x = 0
    n = len(spu) * 2

    def nib(p):
        b = spu[p >> 1]
        return (b >> 4) if (p & 1) == 0 else (b & 15)

    while x < width and pos < n:
        v = nib(pos); pos += 1
        if v < 0x4:
            v = (v << 4) | nib(pos); pos += 1
            if v < 0x10:
                v = (v << 4) | nib(pos); pos += 1
                if v < 0x40:
                    v = (v << 4) | nib(pos); pos += 1
        colour, run = v & 3, v >> 2
        if run == 0:
            run = width - x                         # to the end of the line
        run = min(run, width - x)
        row[x:x + run] = bytes((colour,)) * run
        x += run
    if pos & 1:
        pos += 1
    return pos


def _decode(pic):
    from PySide6.QtGui import QImage
    spu = pic._spu
    info = _control(spu)
    if not info['rect'] or not info['fields']:
        return QImage()
    x1, y1, x2, y2 = info['rect']
    w, h = x2 - x1 + 1, y2 - y1 + 1
    if w <= 0 or h <= 0 or w > 4096 or h > 4096:
        return QImage()
    pic.x, pic.y = x1, y1
    rows = []
    pos = [info['fields'][0] * 2, info['fields'][1] * 2]         # nibbles, top / bottom field
    for y in range(h):
        row = bytearray(w)
        f = y & 1
        pos[f] = _rle_line(spu, pos[f], w, row)
        rows.append(row)
    # the four colours: from the palette, each with its own transparency
    lut = []
    for k in range(4):
        rgb = pic._palette[info['colours'][k] & 15]
        a = info['alphas'][k] * 17
        # premultiplied ARGB, as Format_ARGB32_Premultiplied takes it
        r, g, b = (rgb >> 16) & 255, (rgb >> 8) & 255, rgb & 255
        lut.append(((a << 24) | ((r * a // 255) << 16) | ((g * a // 255) << 8) | (b * a // 255)))
    import numpy as np
    idx = np.frombuffer(b''.join(rows), np.uint8).reshape(h, w)
    argb = np.array(lut, np.uint32)[idx]
    img = QImage(argb.tobytes(), w, h, w * 4, QImage.Format_ARGB32_Premultiplied).copy()
    pic._spu = None                                 # (decoded: its bytes not needed any more)
    return img


def _parse_idx(path):
    """(frame (w, h), palette [16 RGB ints], tracks [(lang, index, [(ms, filepos)])])."""
    with open(path, 'rb') as f:
        text = f.read().decode('latin-1')
    frame = (720, 576)
    palette = [0x000000, 0xFFFFFF, 0x808080, 0x000000] * 4
    tracks = []
    current = None
    delay = 0
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        low = line.lower()
        if low.startswith('size:'):
            m = re.match(r'size:\s*(\d+)\s*x\s*(\d+)', low)
            if m:
                frame = (int(m.group(1)), int(m.group(2)))
        elif low.startswith('palette:'):
            cols = [c.strip() for c in line.split(':', 1)[1].split(',')]
            vals = []
            for c in cols:
                try:
                    vals.append(int(c, 16))
                except ValueError:
                    pass
            if vals:
                palette = (vals + palette)[:16] if len(vals) < 16 else vals[:16]
        elif low.startswith('id:'):
            m = _ID_RE.match(line)
            if m:
                current = (m.group(1).lower() or 'und', int(m.group(2)), [])
                tracks.append(current)
                delay = 0
        elif low.startswith('delay:'):
            m = _DELAY_RE.match(line)
            if m:
                sign = -1 if m.group(1) else 1
                h, mi, s, ms = (int(m.group(k)) for k in range(2, 6))
                delay += sign * (((h * 60 + mi) * 60 + s) * 1000 + ms)
        elif low.startswith('timestamp:'):
            m = _TS_RE.search(line)
            if m:
                if current is None:
                    current = ('und', 0, [])
                    tracks.append(current)
                sign = -1 if m.group(1) else 1
                h, mi, s, ms = (int(m.group(k)) for k in range(2, 6))
                t = sign * (((h * 60 + mi) * 60 + s) * 1000 + ms) + delay
                current[2].append((max(0, t), int(m.group(6), 16)))
    return frame, palette, [t for t in tracks if t[2]]


def track_name(lang):
    return _LANGS.get((lang or '')[:2].lower(), lang or 'Subtitles')


def tracks(idx_path):
    """The .idx's languages: [(lang code, name)] in its order."""
    try:
        return [(lang, track_name(lang)) for lang, _i, _e in _parse_idx(idx_path)[2]]
    except Exception:
        return []


def load(idx_path, prefer=''):
    """The cues of *idx_path* (its .sub beside it): [(start_ms, end_ms,
    SubPicture)] sorted, for the track whose language starts with *prefer*
    (a name or a code; else English, else the first). [] when it cannot be
    read. Also returns the chosen track's name: (cues, name)."""
    sub_path = os.path.splitext(idx_path)[0] + '.sub'
    if not os.path.isfile(sub_path):
        for ext in ('.SUB', '.Sub'):
            if os.path.isfile(os.path.splitext(idx_path)[0] + ext):
                sub_path = os.path.splitext(idx_path)[0] + ext
                break
        else:
            return [], ''
    frame, palette, all_tracks = _parse_idx(idx_path)
    if not all_tracks:
        return [], ''
    want = (prefer or '').lower()
    track = next((t for t in all_tracks if want and (t[0].startswith(want[:2])
                                                      or track_name(t[0]).lower().startswith(want))), None)
    track = track or next((t for t in all_tracks if t[0].startswith('en')), None) or all_tracks[0]
    lang, index, entries = track
    with open(sub_path, 'rb') as f:
        data = f.read()
    stream = 0x20 + (index & 0x1F)
    cues = []
    entries = sorted(entries)
    for k, (t, filepos) in enumerate(entries):
        spu = _read_spu(data, filepos, stream)
        if not spu:
            continue
        info = _control(spu)
        start = t + int(info['start'])
        if info['end'] is not None and info['end'] > info['start']:
            end = t + int(info['end'])
        else:
            nxt = entries[k + 1][0] if k + 1 < len(entries) else start + 5000
            end = min(nxt, start + 8000)
        pic = SubPicture(spu, frame, palette)
        cues.append((start, max(start + 1, end), pic))
    cues.sort(key=lambda c: c[0])
    return cues, track_name(lang)
