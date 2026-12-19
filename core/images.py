"""Turns whatever picture someone uploads into one every browser can display.

JPEG, PNG, GIF, WebP and AVIF are stored byte-for-byte. Formats browsers can't
reliably show (iPhone HEIC, TIFF, BMP, ...) are converted to JPEG, or to PNG
when they have transparency. The format is always detected from the file's
contents, never its name, and the stored extension is corrected to match.

SVG is deliberately not accepted: it can carry JavaScript, which would run on
our own domain when the file is opened.
"""
import mimetypes
import tempfile
from io import BytesIO
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.files import locks
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

register_heif_opener()

# Not all known to Python 3.12 / the slim Docker image. Without these the files
# are served as application/octet-stream, alongside `nosniff`.
mimetypes.add_type('image/webp', '.webp')
mimetypes.add_type('image/avif', '.avif')
mimetypes.add_type('image/jpeg', '.jfif')  # uploads from before names were corrected

# Pillow format -> extensions it may be stored under (first one is the default).
WEB_FORMATS = {
    'JPEG': ('.jpg', '.jpeg'),
    'MPO': ('.jpg', '.jpeg'),  # JPEG variant some phones produce; opened by the JPEG decoder
    'PNG': ('.png',),
    'GIF': ('.gif',),
    'WEBP': ('.webp',),
    'AVIF': ('.avif',),
}
CONVERTED_FORMATS = ('HEIF', 'TIFF', 'BMP', 'DIB', 'JPEG2000', 'PPM')
# An explicit list, so Pillow's riskier decoders (EPS/Ghostscript, PSD, ...) never see uploads.
DECODERS = (*(f for f in WEB_FORMATS if f != 'MPO'), *CONVERTED_FORMATS)

# "image/*" alone hides HEIC and friends in some desktop file pickers.
ACCEPT_ATTRIBUTE = 'image/*,.jfif,.heic,.heif,.avif,.tif,.tiff,.bmp,.jp2'

MAX_PIXELS = 64_000_000
# Converting means decoding the whole picture into memory (about 8 MB per megapixel),
# which the 1 GB server can only do thanks to its swap file. Fits 24 MP phone photos.
MAX_CONVERTED_PIXELS = 25_000_000
MAX_CONVERTED_SIDE = 2560

UNSUPPORTED_MESSAGE = (
    "This file isn't a supported image, or it is damaged. Use a photo or picture "
    "such as JPG, PNG, WEBP, GIF, HEIC, AVIF, TIFF or BMP."
)


def normalize_image(upload):
    """Return `upload` ready to store: validated, browser-friendly and correctly named."""
    try:
        upload.seek(0)
        with Image.open(upload, formats=DECODERS) as image:
            image_format = image.format
            max_pixels = MAX_PIXELS if image_format in WEB_FORMATS else MAX_CONVERTED_PIXELS
            too_large = image.width * image.height > max_pixels
            if not too_large:
                if image_format in WEB_FORMATS:
                    image.verify()
                else:
                    content, extension = _convert(image)
    except Image.DecompressionBombError:
        max_pixels, too_large = MAX_PIXELS, True
    except Exception as exc:  # Pillow raises many different types on bad input
        raise ValidationError(UNSUPPORTED_MESSAGE, code='invalid_image') from exc

    if too_large:
        raise ValidationError(
            f"This image is too large. The maximum for this format is {max_pixels // 1_000_000} "
            "megapixels. Make it smaller, or save it as JPG, and try again.",
            code='image_too_large',
        )

    path = Path(upload.name)
    if image_format in WEB_FORMATS:
        upload.seek(0)
        extensions = WEB_FORMATS[image_format]
        if path.suffix.lower() not in extensions:
            upload.name = f'{path.stem}{extensions[0]}'
        upload.content_type = mimetypes.guess_type(upload.name)[0]
        return upload

    name = f'{path.stem}{extension}'
    return SimpleUploadedFile(name, content, content_type=mimetypes.guess_type(name)[0])


def _convert(image):
    # One conversion at a time across all worker processes, to bound memory use.
    with open(Path(tempfile.gettempdir()) / 'acc-image-convert.lock', 'wb') as lock:
        locks.lock(lock, locks.LOCK_EX)
        return _convert_locked(image)


def _convert_locked(image):
    icc_profile = image.info.get('icc_profile')
    transparent = image.has_transparency_data
    if image.mode in ('RGB', 'RGBA', 'L'):  # shrink before anything that copies the full-size picture
        image.thumbnail((MAX_CONVERTED_SIDE, MAX_CONVERTED_SIDE))
    image = ImageOps.exif_transpose(image)
    image = image.convert('RGBA' if transparent else 'RGB')
    image.thumbnail((MAX_CONVERTED_SIDE, MAX_CONVERTED_SIDE))
    output = BytesIO()
    if transparent:
        image.save(output, 'PNG', icc_profile=icc_profile)
        return output.getvalue(), '.png'
    image.save(output, 'JPEG', quality=88, icc_profile=icc_profile)
    return output.getvalue(), '.jpg'
