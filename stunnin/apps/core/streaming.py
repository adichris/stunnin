"""Serve protected files: X-Accel-Redirect in production, Range-aware responses in development."""

import mimetypes
import os
import re

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse, StreamingHttpResponse

RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
CHUNK = 64 * 1024


def _content_type(name, default):
    guessed, _ = mimetypes.guess_type(name)
    if name.endswith(".m4a"):
        return "audio/mp4"
    return guessed or default


def _iter_file(path, start, length):
    with open(path, "rb") as fh:
        fh.seek(start)
        remaining = length
        while remaining > 0:
            data = fh.read(min(CHUNK, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data


def serve_protected(request, field_file, default_type="application/octet-stream"):
    if not field_file:
        raise Http404("No file")
    name = field_file.name
    content_type = _content_type(name, default_type)

    if settings.MEDIA_X_ACCEL:
        response = HttpResponse(content_type=content_type)
        response["X-Accel-Redirect"] = settings.MEDIA_X_ACCEL_PREFIX + name.lstrip("/")
        response["Cache-Control"] = "private, max-age=3600"
        return response

    try:
        path = field_file.path
    except NotImplementedError:  # remote storage: hand out the storage URL instead
        response = HttpResponse(status=302)
        response["Location"] = field_file.url
        return response
    if not os.path.exists(path):
        raise Http404("Missing file")
    size = os.path.getsize(path)
    range_header = request.META.get("HTTP_RANGE", "").strip()

    if range_header:
        match = RANGE_RE.match(range_header)
        start = end = None
        if match:
            first, last = match.groups()
            if first == "" and last != "":
                suffix = int(last)
                start, end = max(size - suffix, 0), size - 1
            elif first != "":
                start = int(first)
                end = int(last) if last else size - 1
                end = min(end, size - 1)
        if start is None or start >= size or start > end:
            response = HttpResponse(status=416)
            response["Content-Range"] = f"bytes */{size}"
            response["Accept-Ranges"] = "bytes"
            return response
        length = end - start + 1
        response = StreamingHttpResponse(_iter_file(path, start, length), status=206, content_type=content_type)
        response["Content-Length"] = str(length)
        response["Content-Range"] = f"bytes {start}-{end}/{size}"
    else:
        response = FileResponse(open(path, "rb"), content_type=content_type)
        response["Content-Length"] = str(size)
    response["Accept-Ranges"] = "bytes"
    response["Cache-Control"] = "private, max-age=3600"
    return response
