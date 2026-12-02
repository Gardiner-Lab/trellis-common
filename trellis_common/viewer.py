"""
Opening a file in the browser without downloading it.

Word, PowerPoint and Excel files (old and new formats, OpenDocument, RTF and
CSV too) are turned into a PDF by the suite's converter, a LibreOffice service
inside the suite with no way out to the internet, and shown in the browser's
PDF viewer. A file is converted once: the PDF is kept beside it, by the file's
checksum. Text files (notes, FASTA, GenBank) are shown as plain text.

Without a converter (CONVERTER_URL unset, as outside the suite) office files
download as before.

This was three byte-identical copies, in the notebook, stocks and the seed bank. The one
thing that tied it to a module was where the converted PDF is kept, so that is now a seam:
`as_pdf` takes a small cache with `get(sha256)` and `put(sha256, pdf)`. Each module passes
an adapter over its own `file_views` table - five lines - and the hundred lines of
converter handling are shared.
"""

import mimetypes
import os
import secrets
import urllib.error
import urllib.request
from typing import Optional, Protocol


TIMEOUT = 120
CONVERTED_KINDS = ('word', 'powerpoint', 'excel')
TEXT_KINDS = ('text', 'sequence')


class ViewerError(Exception):
    """The file could not be shown here; it can still be downloaded."""


def converter() -> str:
    return os.environ.get('CONVERTER_URL', '').rstrip('/')


def converted(kind: str) -> bool:
    return kind in CONVERTED_KINDS and bool(converter())


def as_text(kind: str, data: bytes) -> Optional[str]:
    """A text file's contents, or None: binary files (a SnapGene .dna, say) are not text."""
    if kind not in TEXT_KINDS:
        return None
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return None


class Cache(Protocol):
    """Where a module keeps the PDFs it has already made (its `file_views` table)."""

    def get(self, sha256: str) -> Optional[bytes]:
        ...

    def put(self, sha256: str, pdf: bytes) -> None:
        ...


def as_pdf(sha256: str, filename: str, mime: str, data: bytes,
           cache: Optional[Cache] = None) -> bytes:
    """
    The file as a PDF: the one kept from before, or converted now and kept.

    A file is converted once and kept by its checksum. Without a cache it is
    converted every time, which is correct but slow.
    """
    if cache is not None:
        kept = cache.get(sha256)
        if kept is not None:
            return bytes(kept)
    pdf = _convert(filename, mime, data)
    if cache is not None:
        cache.put(sha256, pdf)
    return pdf


def sqlite_cache(connect) -> Cache:
    """
    The adapter every module used before this was shared: the `file_views` table in
    its own database. `connect` is the module's own context manager.
    """

    class _SqliteCache:
        def get(self, sha256: str) -> Optional[bytes]:
            with connect() as conn:
                row = conn.execute('SELECT pdf FROM file_views WHERE sha256 = ?', (sha256,)).fetchone()
            return bytes(row['pdf']) if row is not None else None

        def put(self, sha256: str, pdf: bytes) -> None:
            with connect() as conn:
                conn.execute('INSERT OR REPLACE INTO file_views (sha256, pdf) VALUES (?, ?)',
                             (sha256, pdf))

    return _SqliteCache()


def _convert(filename: str, mime: str, data: bytes) -> bytes:
    url = converter()
    if not url:
        raise ViewerError('No converter in this installation')
    # LibreOffice reads the format from the name's ending, so it must have one.
    if '.' not in filename:
        filename += mimetypes.guess_extension(mime) or ''
    name = filename.replace('"', '_').replace('\r', '_').replace('\n', '_')
    boundary = secrets.token_hex(16)
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\n'
            f'Content-Type: application/octet-stream\r\n\r\n').encode() + data + f'\r\n--{boundary}--\r\n'.encode()
    request = urllib.request.Request(f'{url}/forms/libreoffice/convert', data=body, method='POST',
                                     headers={'Content-Type': f'multipart/form-data; boundary={boundary}'})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            pdf = response.read()
    except (urllib.error.URLError, OSError) as exc:
        raise ViewerError(f'The converter could not read it ({exc})') from exc
    if not pdf.startswith(b'%PDF-'):
        raise ViewerError('The converter did not make a PDF of it')
    return pdf
