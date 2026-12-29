"""A painting as a Photoshop file (.psd) with its layers: the one file other paint programs
open with the layers apart - their names, opacity, blend mode and whether they show.

Written from the format's description (Adobe's "Photoshop File Formats" document); no
other program's code. 8 bits a channel, RGB, the pixels uncompressed: every reader takes
that, and a layer is cut to the box its paint lies in, so the file stays small where the
layers are mostly empty. The whole picture is in it once more, flattened - what a
program that knows nothing of layers shows.

    write_psd(path, width, height, composite, layers, icc=None)

*composite*: (height, width, 3) uint8. *layers*, bottom first: dicts with 'name', 'rgba'
((height, width, 4) uint8, colour not multiplied by alpha), and optionally 'opacity'
(0..100), 'blend' (the app's name: 'Multiply' ...), 'visible'.

16 bits a channel: the same with uint16 arrays (all of them). The file then says depth 16,
its planes are big-endian words, and - as the format has it for that depth - the layers
are not in the layer part itself (left empty) but in a tagged block after it, 'Lr16'.
"""
import struct

import numpy as np

# the app's blend modes (drawing/layers.py BLEND_MODES) -> the file's four letters
BLEND_KEYS = {
    'Normal': b'norm', 'Multiply': b'mul ', 'Screen': b'scrn', 'Overlay': b'over',
    'Soft Light': b'sLit', 'Hard Light': b'hLit', 'Darken': b'dark', 'Lighten': b'lite',
    'Color Dodge': b'div ', 'Color Burn': b'idiv', 'Difference': b'diff',
}
MAX_SIDE = 30000                # the format's
MAX_BYTES = 2_000_000_000       # ... and its lengths are 32 bits


def _box(alpha):
    """(top, left, bottom, right) of the pixels that are not clear; four zeros with none."""
    rows = np.flatnonzero(alpha.any(axis=1))
    if rows.size == 0:
        return 0, 0, 0, 0
    cols = np.flatnonzero(alpha.any(axis=0))
    return int(rows[0]), int(cols[0]), int(rows[-1]) + 1, int(cols[-1]) + 1


def _pascal(name, pad):
    raw = name.encode('latin-1', 'replace')[:255]
    out = bytes([len(raw)]) + raw
    return out + b'\0' * (-len(out) % pad)


def _plane(a):
    """One channel's pixels as the file holds them: bytes, or big-endian words."""
    a = np.ascontiguousarray(a)
    return a.astype('>u2').tobytes() if a.dtype == np.uint16 else a.tobytes()


def _record(layer, box):
    top, left, bottom, right = box
    wide = 2 if layer['rgba'].dtype == np.uint16 else 1
    plane = (bottom - top) * (right - left) * wide + 2  # (+ the two bytes that say "not compressed")
    name = str(layer.get('name') or 'Layer')
    uni = name.encode('utf-16-be')
    luni = struct.pack('>I', len(uni) // 2) + uni
    luni += b'\0' * (-len(luni) % 4)
    extra = (struct.pack('>I', 0)                       # no mask
             + struct.pack('>I', 0)                     # no blending ranges
             + _pascal(name, 4)
             + b'8BIMluni' + struct.pack('>I', len(luni)) + luni)
    opacity = int(round(255 * max(0.0, min(100.0, float(layer.get('opacity', 100)))) / 100.0))
    flags = 8 | (0 if layer.get('visible', True) else 2)
    return (struct.pack('>4i', top, left, bottom, right)
            + struct.pack('>H', 4)
            + b''.join(struct.pack('>hI', channel, plane) for channel in (0, 1, 2, -1))
            + b'8BIM' + BLEND_KEYS.get(layer.get('blend') or 'Normal', b'norm')
            + bytes([opacity, 0, flags, 0])
            + struct.pack('>I', len(extra)) + extra), plane


def size_of(width, height, layers):
    """About how many bytes the file will have (to refuse one the format cannot hold)."""
    wide = 2 if (layers and layers[0]['rgba'].dtype == np.uint16) else 1
    total = width * height * 3 * wide + 4096
    for layer in layers:
        top, left, bottom, right = _box(layer['rgba'][..., 3])
        total += (bottom - top) * (right - left) * 4 * wide + 512
    return total


def write_psd(path, width, height, composite, layers, icc=None, progress=None):
    """See the module's text. Raises ValueError for a picture the format cannot hold."""
    if max(width, height) > MAX_SIDE:
        raise ValueError(f"a PSD is at most {MAX_SIDE} px a side")
    if composite.shape[:2] != (height, width):
        raise ValueError("the flattened picture is not the file's size")
    boxes = []
    for layer in layers:
        if layer['rgba'].shape[:2] != (height, width):
            raise ValueError(f"layer {layer.get('name')!r} is not the file's size")
        boxes.append(_box(layer['rgba'][..., 3]))
    deep = composite.dtype == np.uint16
    if any((layer['rgba'].dtype == np.uint16) != deep for layer in layers):
        raise ValueError("the layers and the flattened picture are not the same depth")
    records = [_record(layer, box) for layer, box in zip(layers, boxes)]
    info = struct.pack('>h', len(layers)) + b''.join(r for r, _ in records)
    pixels = sum(4 * plane for _, plane in records)
    info_len = len(info) + pixels
    # (8 bit: to an even length. 16 bit: the block's length a multiple of 4 - readers differ
    # on whether its padding counts, so there is none to count)
    pad = (-info_len) % 4 if deep else info_len % 2
    if info_len + width * height * 3 * (2 if deep else 1) > MAX_BYTES:
        raise ValueError("too big for a PSD (2 GB): save it smaller, or with fewer layers")
    resources = b''
    if icc:
        resources += b'8BIM' + struct.pack('>H', 0x040F) + b'\0\0' + struct.pack('>I', len(icc)) + icc
        resources += b'\0' * (len(icc) % 2)
    steps = max(1, len(layers) + 1)
    with open(path, 'wb') as f:
        f.write(b'8BPS' + struct.pack('>H', 1) + b'\0' * 6
                + struct.pack('>HIIHH', 3, height, width, 16 if deep else 8, 3))
        f.write(struct.pack('>I', 0))                               # no colour table
        f.write(struct.pack('>I', len(resources)) + resources)
        if deep:
            # the layers' part: no layers of its own, no mask for all - then the block with them
            f.write(struct.pack('>I', 4 + 4 + 12 + info_len + pad))
            f.write(struct.pack('>I', 0))
            f.write(struct.pack('>I', 0))
            f.write(b'8BIMLr16' + struct.pack('>I', info_len + pad))
        else:
            f.write(struct.pack('>I', 4 + info_len + pad + 4))      # the layers' part, in all
            f.write(struct.pack('>I', info_len + pad))
        f.write(info)
        for n, (layer, (top, left, bottom, right)) in enumerate(zip(layers, boxes)):
            cut = layer['rgba'][top:bottom, left:right]
            for channel in (0, 1, 2, 3):                            # red, green, blue, alpha (as the record lists them)
                f.write(b'\0\0')
                f.write(_plane(cut[..., channel]))
            if progress is not None:
                progress((n + 1) / steps)
        f.write(b'\0' * pad)
        if not deep:
            f.write(struct.pack('>I', 0))                           # no mask for all of them
        f.write(b'\0\0')                                            # the flattened picture, not compressed
        for channel in range(3):
            f.write(_plane(composite[..., channel]))
    if progress is not None:
        progress(1.0)
    return path


def read_layers(path):
    """What a written file says of its layers, read back (for the checks): a list of dicts
    with name, box (top, left, bottom, right), opacity (0..255), blend (four letters),
    visible, alpha (the most opaque its paint is, 0..255) - bottom first."""
    with open(path, 'rb') as f:
        data = f.read()
    if data[:4] != b'8BPS':
        raise ValueError("not a PSD")
    deep = struct.unpack('>H', data[22:24])[0] == 16
    at = 26
    at += 4 + struct.unpack('>I', data[at:at + 4])[0]               # colour table
    at += 4 + struct.unpack('>I', data[at:at + 4])[0]               # resources
    at += 8                                                         # the two lengths
    if deep:
        at += 4                                                     # (no mask for all)
        if data[at:at + 8] != b'8BIMLr16':
            raise ValueError("a 16-bit PSD without its layers' block")
        at += 12
    count = abs(struct.unpack('>h', data[at:at + 2])[0])
    at += 2
    out = []
    for _ in range(count):
        box = struct.unpack('>4i', data[at:at + 16])
        channels = struct.unpack('>H', data[at + 16:at + 18])[0]
        at += 18 + 6 * channels
        blend = data[at + 4:at + 8]
        opacity, _clip, flags = data[at + 8], data[at + 9], data[at + 10]
        extra = struct.unpack('>I', data[at + 12:at + 16])[0]
        block = data[at + 16:at + 16 + extra]
        at += 16 + extra
        name = None
        mark = block.find(b'8BIMluni')
        if mark >= 0:
            n = struct.unpack('>I', block[mark + 12:mark + 16])[0]
            name = block[mark + 16:mark + 16 + 2 * n].decode('utf-16-be')
        out.append({'name': name, 'box': box, 'opacity': opacity, 'blend': blend, 'visible': not flags & 2})
    for layer in out:                   # the pixels: red, green, blue, alpha - two bytes, then the plane
        top, left, bottom, right = layer['box']
        plane = (bottom - top) * (right - left) * (2 if deep else 1)
        at += 3 * (2 + plane) + 2
        # (16 bit: the words' high bytes - the same 0..255)
        layer['alpha'] = max(data[at:at + plane:2 if deep else 1]) if plane else 0
        at += plane
    for layer in out:
        layer['depth'] = 16 if deep else 8
    return out
