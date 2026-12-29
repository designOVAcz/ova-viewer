"""Colour profiles: a picture that says it is Adobe RGB, Display P3 ... is shown as what it
means, and what the app saves says it is sRGB.

The app works in sRGB (the screen's numbers) and took every file's numbers for sRGB: a
phone's Display P3 photo came out duller than in a browser, an Adobe RGB one too. Now a
picture with a profile of its own is converted to sRGB as it is read - once, where it is
decoded, so everything after it (effects, painting, saving) is as before. A picture
without a profile, or with the sRGB one, is not touched.

What is saved is sRGB; the PNGs now say so (an iCCP chunk with the sRGB profile - other
programs go by that one, not by the short "sRGB" chunk).
"""
import io
import struct
import zlib

from PySide6.QtGui import QColorSpace, QImage

_SRGB = None
_ICC = None


def srgb_space():
    global _SRGB
    if _SRGB is None:
        _SRGB = QColorSpace(QColorSpace.SRgb)
    return _SRGB


def srgb_icc():
    """The sRGB profile's bytes (as Qt writes it)."""
    global _ICC
    if _ICC is None:
        _ICC = bytes(srgb_space().iccProfile())
    return _ICC


def to_srgb(image):
    """*image* (a QImage as read from a file) in sRGB: converted when the file carries
    another profile, itself otherwise."""
    try:
        if image is None or image.isNull():
            return image
        space = image.colorSpace()
        if not space.isValid() or space == srgb_space():
            return image
        if image.format() in (QImage.Format_Indexed8, QImage.Format_Mono, QImage.Format_MonoLSB):
            image = image.convertToFormat(QImage.Format_ARGB32)
        out = image.convertedToColorSpace(srgb_space())
        return out if not out.isNull() else image
    except Exception as e:
        print(f"colour profile not applied: {e!r}")
        return image


def pil_to_srgb(im):
    """The same for a Pillow image (the formats Qt does not read): RGB or RGBA in sRGB
    when the file carries a profile, *im* itself otherwise."""
    try:
        icc = im.info.get('icc_profile')
        if not icc:
            return im
        from PIL import ImageCms
        source = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        target = ImageCms.createProfile('sRGB')
        if im.mode in ('RGBA', 'LA', 'PA') or (im.mode == 'P' and 'transparency' in im.info):
            rgba = im.convert('RGBA')
            alpha = rgba.getchannel('A')
            out = ImageCms.profileToProfile(rgba.convert('RGB'), source, target, outputMode='RGB')
            out.putalpha(alpha)
            return out
        if im.mode not in ('RGB', 'CMYK', 'L'):
            im = im.convert('RGB')
        return ImageCms.profileToProfile(im, source, target, outputMode='RGB')
    except Exception as e:
        print(f"colour profile not applied: {e!r}")
        return im


def tagged(image):
    """*image* (a QImage about to be saved by Qt) marked as sRGB: Qt writes the profile."""
    try:
        if not image.colorSpace().isValid():
            image.setColorSpace(srgb_space())
    except Exception:
        pass
    return image


def png_with_srgb(data):
    """PNG bytes with the sRGB profile put in (an iCCP chunk after the header), for a
    PNG made by an encoder that writes none. *data* itself when it is not a PNG or has one."""
    try:
        if data[:8] != b'\x89PNG\r\n\x1a\n' or data[12:16] != b'IHDR' or b'iCCP' in data[:4096]:
            return data
        body = b'sRGB\x00\x00' + zlib.compress(srgb_icc(), 9)
        chunk = struct.pack('>I', len(body)) + b'iCCP' + body + struct.pack('>I', zlib.crc32(b'iCCP' + body) & 0xffffffff)
        return data[:33] + chunk + data[33:]
    except Exception as e:
        print(f"sRGB profile not written: {e!r}")
        return data
