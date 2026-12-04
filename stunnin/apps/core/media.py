"""Upload handling: storage helpers, random file names, content validation (ffprobe/Pillow), image processing."""

import contextlib
import io
import json
import logging
import os
import secrets
import shutil
import subprocess
import tempfile

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.utils.deconstruct import deconstructible

from .models import config
from PIL import Image, ImageOps, UnidentifiedImageError

logger = logging.getLogger(__name__)


def protected_storage():
    """Callable storage for FileFields that must never be web-accessible."""
    return storages["protected"]


@deconstructible
class RandomPath:
    """upload_to that keeps only the (lower-cased) extension and randomises the name."""

    def __init__(self, prefix):
        self.prefix = prefix.strip("/")

    def __call__(self, instance, filename):
        ext = os.path.splitext(filename)[1].lower()[:6]
        return f"{self.prefix}/{secrets.token_hex(2)}/{secrets.token_urlsafe(12)}{ext}"

    def __eq__(self, other):
        return isinstance(other, RandomPath) and other.prefix == self.prefix


def _ext(upload):
    return os.path.splitext(upload.name or "")[1].lower().lstrip(".")


@contextlib.contextmanager
def local_path(upload):
    """Yield a filesystem path for an uploaded file or a stored FieldFile."""
    if hasattr(upload, "temporary_file_path"):
        yield upload.temporary_file_path()
        return
    try:
        path = upload.path  # FieldFile on local storage
        if os.path.exists(path):
            yield path
            return
    except (AttributeError, NotImplementedError, ValueError):
        pass
    suffix = os.path.splitext(upload.name or "")[1]
    fd, tmp = tempfile.mkstemp(suffix=suffix)
    try:
        with os.fdopen(fd, "wb") as out:
            if hasattr(upload, "chunks"):
                upload.seek(0) if hasattr(upload, "seek") else None
                for chunk in upload.chunks():
                    out.write(chunk)
            else:
                with upload.open("rb") as src:
                    shutil.copyfileobj(src, out)
        if hasattr(upload, "seek"):
            upload.seek(0)
        yield tmp
    finally:
        with contextlib.suppress(OSError):
            os.remove(tmp)


def ffmpeg_available():
    return shutil.which(settings.FFPROBE_BINARY) is not None and shutil.which(settings.FFMPEG_BINARY) is not None


def ffprobe(path):
    """Return ffprobe JSON (format + streams) or raise ValueError."""
    cmd = [settings.FFPROBE_BINARY, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"ffprobe could not run: {exc}") from exc
    if result.returncode != 0:
        raise ValueError(result.stderr.decode(errors="replace")[:300] or "ffprobe failed")
    return json.loads(result.stdout or b"{}")


def probe_duration(path):
    info = ffprobe(path)
    try:
        return int(round(float(info.get("format", {}).get("duration", 0))))
    except (TypeError, ValueError):
        return 0


def _check_size(upload, max_mb, label):
    if upload.size > max_mb * 1024 * 1024:
        raise ValidationError(f"That {label} is too big. The limit is {max_mb} MB.")


def _check_media(upload, kind, extensions, max_mb):
    ext = _ext(upload)
    if ext not in extensions:
        raise ValidationError(f"Upload a {kind} file ({', '.join(extensions)}).")
    _check_size(upload, max_mb, f"{kind} file")
    if not ffmpeg_available():
        logger.warning("ffprobe not found: %s upload checked by extension only", kind)
        return
    with local_path(upload) as path:
        try:
            info = ffprobe(path)
        except ValueError:
            raise ValidationError(f"We couldn't read that {kind} file. Try exporting it again as {extensions[0]}.")
    streams = info.get("streams", [])
    wanted = "audio" if kind == "audio" else "video"
    if not any(s.get("codec_type") == wanted for s in streams):
        raise ValidationError(f"That file has no {wanted} in it. Choose a {kind} file.")


def validate_audio_upload(upload):
    _check_media(upload, "audio", settings.AUDIO_EXTENSIONS, config().max_audio_upload_mb)


def validate_video_upload(upload):
    _check_media(upload, "video", settings.VIDEO_EXTENSIONS, config().max_video_upload_mb)


def validate_image_upload(upload):
    if _ext(upload) not in settings.IMAGE_EXTENSIONS:
        raise ValidationError("Upload a JPG, PNG or WebP image.")
    _check_size(upload, config().max_image_upload_mb, "image")
    try:
        upload.seek(0)
        with Image.open(upload) as img:
            img.verify()
            if img.format not in {"JPEG", "PNG", "WEBP"}:
                raise ValidationError("Upload a JPG, PNG or WebP image.")
    except (UnidentifiedImageError, OSError, SyntaxError):
        raise ValidationError("We couldn't read that image. Try a JPG or PNG.")
    finally:
        upload.seek(0)


def _open_clean(upload):
    upload.seek(0)
    img = Image.open(upload)
    img = ImageOps.exif_transpose(img)  # apply rotation, then EXIF is dropped on save
    if img.mode not in ("RGB",):
        background = Image.new("RGB", img.size, (255, 255, 255))
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            background.paste(img, mask=img.split()[-1])
            img = background
        else:
            img = img.convert("RGB")
    return img


def _to_jpeg(img, quality=85):
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True, progressive=True)
    return ContentFile(buf.getvalue(), name="image.jpg")


def square_jpeg(upload, size):
    img = _open_clean(upload)
    img = ImageOps.fit(img, (size, size), Image.Resampling.LANCZOS)
    return _to_jpeg(img)


def fit_width_jpeg(upload, max_width):
    img = _open_clean(upload)
    if img.width > max_width:
        height = round(img.height * max_width / img.width)
        img = img.resize((max_width, height), Image.Resampling.LANCZOS)
    return _to_jpeg(img)


# Specs: field name -> list of (target field, mode, size). Mode "square" crops, "width" scales down.
def apply_image_specs(instance, cleaned_data, changed_fields, specs):
    for source, targets in specs.items():
        upload = cleaned_data.get(source)
        if source not in changed_fields or not upload or not hasattr(upload, "seek"):
            continue
        for target, mode, size in targets:
            content = square_jpeg(upload, size) if mode == "square" else fit_width_jpeg(upload, size)
            getattr(instance, target).save("image.jpg", content, save=False)


class ImageSpecFormMixin:
    """ModelForm mixin: validate image fields by content and replace them with clean, resized JPEGs."""

    image_specs = {}

    def clean(self):
        cleaned = super().clean()
        for source in self.image_specs:
            upload = cleaned.get(source)
            if upload and source in self.changed_data and hasattr(upload, "content_type"):
                try:
                    validate_image_upload(upload)
                except ValidationError as exc:
                    self.add_error(source, exc)
        return cleaned

    def _save_m2m_and_images(self, instance):
        apply_image_specs(instance, self.cleaned_data, self.changed_data, self.image_specs)

    def save(self, commit=True):
        instance = super().save(commit=False)
        self._save_m2m_and_images(instance)
        if commit:
            instance.save()
            self.save_m2m()
        return instance
