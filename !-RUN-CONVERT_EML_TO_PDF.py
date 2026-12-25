# Copyright (c) 2026 emuvi
# SPDX-License-Identifier: MIT

"""
!-RUN-CONVERT_EML_TO_PDF.py - Comprehensive RFC 5322 Email (.eml) to PDF Converter & Extractor

Overview:
    Scans the target directory (non-recursively) for `.eml` email files, parses the
    complete MIME hierarchy, renders each email into a richly formatted PDF via
    headless Chromium (`playwright`), and optionally extracts attachments to disk.
    Generated PDFs can include summary headers, SPF/DKIM/DMARC/ARC authentication
    verdicts, chronological `Received` delivery traces, isolated HTML and plain-text
    bodies (with inline `cid:` and `Content-Location` data URIs and JavaScript
    disabled), calendar/vCard/DSN special parts, recursively nested `message/rfc822`
    emails, attachment metadata and previews (images, text, ZIP directory listings,
    PDF page counts via `pypdf`, X.509/PKCS#7 S/MIME certificates via
    `cryptography`), complete RFC 5322 headers, full MIME structure, and file
    SHA-256 metadata. Naming collisions for PDFs and extracted attachments are
    avoided with ` (2)`, ` (3)`, etc.

Parameters:
    Command-Line Arguments:
        --ask-dir: Optional flag. Prompts interactively on stdin for the target
            directory to scan instead of using the current working directory.
    Interactive Prompts:
        - Target directory path (only when `--ask-dir` is passed).
        - Confirmation (`Y/N`) to delete source `.eml` files (only when
          `DELETE_ORIGIN_FILES` is set to `None`).
    Callable Entry-Point Parameters:
        main(force_overwrite: bool = False): When `True`, writes directly to
            `<stem>.pdf` (skipping conflicting multi-source collisions) instead of
            generating suffixed ` (2).pdf` paths.
    Configuration Constants:
        DELETE_ORIGIN_FILES (Optional[bool]): `True` deletes converted `.eml` files
            automatically, `False` keeps them, `None` prompts (`default: True`).
        EXTRACT_ATTACHMENTS (bool): Extract file attachments alongside the source
            `.eml` (`default: True`).
        EXTRACT_EMBEDDED_EMAIL_ATTACHMENTS (bool): Also extract attachments from
            nested `message/rfc822` emails (`default: True`).
        EXTRACT_INLINE_RESOURCES (bool): Also extract inline `cid:` resources to
            disk (`default: False`).
        PDF_FORMAT (str): Output paper format (`default: "A4"`).
        PDF_MARGIN (Dict[str, str]): Top/right/bottom/left PDF margins
            (`default: {"top": "12mm", "right": "12mm", "bottom": "15mm", "left": "12mm"}`).
        PDF_PRINT_BACKGROUND (bool): Render CSS backgrounds (`default: True`).
        PDF_DISPLAY_FOOTER (bool): Show filename and page numbers in PDF footer
            (`default: True`).
        PAGE_LOAD_TIMEOUT_MS (int): Playwright HTML load timeout in milliseconds
            (`default: 20000`).
        INCLUDE_PLAIN_TEXT_ALTERNATIVE, INCLUDE_SPECIAL_PARTS,
        INCLUDE_EMBEDDED_MESSAGES, INCLUDE_ATTACHMENTS_DETAILS,
        INCLUDE_ATTACHMENT_PREVIEWS, INCLUDE_DELIVERY_TRACE,
        INCLUDE_MIME_STRUCTURE, INCLUDE_ALL_HEADERS, INCLUDE_FILE_METADATA (bool):
            Toggle individual diagnostic/forensic sections in the rendered PDF
            (all `default: True`).
        MAX_EMBEDDED_EMAIL_DEPTH (int): Maximum recursion depth for nested emails
            (`default: 5`).
        MAX_TEXT_PREVIEW_CHARS (int): Character cap for inline text attachment
            previews (`default: 200_000`).
        MAX_IMAGE_PREVIEW_BYTES (int): Byte size cap for inline image previews
            (`default: 15 * 1024 * 1024`).
        MAX_ZIP_ENTRIES_DISPLAY (int): Maximum archive entries listed per ZIP
            preview (`default: 500`).

Environment Variables:
    None directly read by the script. Standard OS environment variables referenced
    inside a path entered at the `--ask-dir` prompt are expanded via
    `os.path.expandvars()`. Standard Playwright variables (e.g.,
    `PLAYWRIGHT_BROWSERS_PATH`) are honored by Playwright if set.
"""

import asyncio
import base64
import email
import email.message
import email.policy
import email.utils
import hashlib
import html
import io
import logging
import mimetypes
import os
import re
import sys
import time
import urllib.parse
import warnings
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.header import decode_header
from email.parser import BytesParser
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

warnings.filterwarnings("ignore", category=UserWarning)
warnings.filterwarnings("ignore", category=DeprecationWarning)
logging.getLogger("playwright").setLevel(logging.ERROR)

try:
    from playwright.async_api import (
        TimeoutError as PlaywrightTimeoutError,
        async_playwright,
    )
except ImportError as e:
    print(
        f"[-] Required library 'playwright' is not installed: {e}. "
        "Install with: pip install playwright",
        file=sys.stderr,
    )
    sys.exit(1)

try:
    from PIL import Image as _PIL_IMAGE
except ImportError:
    _PIL_IMAGE = None

try:
    import pypdf as _PYPDF
except ImportError:
    _PYPDF = None

try:
    from cryptography import x509 as _X509
    from cryptography.hazmat.primitives import hashes as _CRYPTO_HASHES
    from cryptography.hazmat.primitives.serialization import pkcs7 as _PKCS7

    _CRYPTO_AVAILABLE = True
except ImportError:
    _X509 = None
    _CRYPTO_HASHES = None
    _PKCS7 = None
    _CRYPTO_AVAILABLE = False

# ==============================================================================
# GLOBAL CONFIGURATION
# ==============================================================================
# True deletes converted EML files automatically.
# False keeps them. None prompts after conversion.
DELETE_ORIGIN_FILES = True
EXTRACT_ATTACHMENTS = True
EXTRACT_EMBEDDED_EMAIL_ATTACHMENTS = True
EXTRACT_INLINE_RESOURCES = False
PDF_FORMAT = "A4"
PDF_MARGIN = {"top": "12mm", "right": "12mm", "bottom": "15mm", "left": "12mm"}
PDF_PRINT_BACKGROUND = True
PDF_DISPLAY_FOOTER = True
PAGE_LOAD_TIMEOUT_MS = 20000

# Detail sections included in the output PDF
INCLUDE_PLAIN_TEXT_ALTERNATIVE = True
INCLUDE_SPECIAL_PARTS = True
INCLUDE_EMBEDDED_MESSAGES = True
INCLUDE_ATTACHMENTS_DETAILS = True
INCLUDE_ATTACHMENT_PREVIEWS = True
INCLUDE_DELIVERY_TRACE = True
INCLUDE_MIME_STRUCTURE = True
INCLUDE_ALL_HEADERS = True
INCLUDE_FILE_METADATA = True

# Safety and readability limits
MAX_EMBEDDED_EMAIL_DEPTH = 5
MAX_TEXT_PREVIEW_CHARS = 200_000
MAX_IMAGE_PREVIEW_BYTES = 15 * 1024 * 1024
MAX_ZIP_ENTRIES_DISPLAY = 500
# ==============================================================================

_CID_PATTERN = re.compile(r'cid:([^\s"\'<>)]+)', re.IGNORECASE)
_ATTR_URL_PATTERN = re.compile(
    r'((?:src|background|poster)\s*=\s*)(["\'])([^"\']+)\2',
    re.IGNORECASE,
)
_CSS_URL_PATTERN = re.compile(
    r'(url\(\s*["\']?)([^"\')\s]+)(["\']?\s*\))',
    re.IGNORECASE,
)
_SCRIPT_TAG_PATTERN = re.compile(
    r"<script\b[^>]*>.*?</script>|<script\b[^>]*>",
    re.IGNORECASE | re.DOTALL,
)
_META_REFRESH_PATTERN = re.compile(
    r'<meta\b[^>]*http-equiv\s*=\s*["\']?refresh["\']?[^>]*>',
    re.IGNORECASE,
)
_HEAD_BLOCK_PATTERN = re.compile(
    r"<head\b[^>]*>(.*?)</head>",
    re.IGNORECASE | re.DOTALL,
)
_STYLE_TAG_PATTERN = re.compile(
    r"<style\b[^>]*>(.*?)</style>",
    re.IGNORECASE | re.DOTALL,
)
_LINK_STYLESHEET_PATTERN = re.compile(
    r'<link\b[^>]*rel\s*=\s*["\']?stylesheet["\']?[^>]*>',
    re.IGNORECASE,
)
_BODY_OPEN_TAG_PATTERN = re.compile(r"<body\b([^>]*)>", re.IGNORECASE)
_BODY_CLOSE_TAG_PATTERN = re.compile(r"</body>", re.IGNORECASE)
_HTML_TAG_STRIP_PATTERN = re.compile(
    r"<!DOCTYPE\b[^>]*>|</?html\b[^>]*>|</?head\b[^>]*>",
    re.IGNORECASE,
)
_TEMPLATE_TAG_PATTERN = re.compile(r"<(/?)template\b[^>]*>", re.IGNORECASE)
_HTML_ATTR_PATTERN = re.compile(
    r'([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*(?:=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s"\'=<>`]+)))?'
)
_CSS_SELECTOR_ROOT_TOKEN = re.compile(
    r"(?<![.#:\w-])(?:html|body)(?![\w-])",
    re.IGNORECASE,
)
_CSS_REDUNDANT_ROOT_PATTERN = re.compile(
    r"\.noterun-eml-body-root(?:\s*(?:>\s*)?\.noterun-eml-body-root)+"
)

_BROWSER_NATIVE_IMAGE_MIMES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/jpg",
        "image/gif",
        "image/webp",
        "image/bmp",
        "image/x-icon",
        "image/vnd.microsoft.icon",
        "image/svg+xml",
        "image/avif",
    }
)
_TEXT_PREVIEW_MIMES = frozenset(
    {
        "application/json",
        "application/ld+json",
        "application/xml",
        "application/xhtml+xml",
        "application/javascript",
        "application/x-javascript",
        "application/x-yaml",
        "application/yaml",
        "application/csv",
        "application/sql",
        "application/pgp-signature",
        "application/pgp-keys",
        "application/pgp-encrypted",
        "application/x-sh",
        "application/x-python",
    }
)
_TEXT_PREVIEW_EXTENSIONS = frozenset(
    {
        ".txt",
        ".csv",
        ".tsv",
        ".json",
        ".xml",
        ".log",
        ".md",
        ".markdown",
        ".ini",
        ".cfg",
        ".conf",
        ".yaml",
        ".yml",
        ".sql",
        ".py",
        ".js",
        ".ts",
        ".css",
        ".htm",
        ".html",
        ".asc",
        ".pem",
        ".bat",
        ".ps1",
        ".sh",
    }
)
_IMAGE_EXTENSIONS = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".bmp",
        ".ico",
        ".svg",
        ".tif",
        ".tiff",
        ".avif",
    }
)
_SECURITY_HEADER_EXACT = frozenset(
    {
        "x-forefront-antispam-report",
        "x-microsoft-antispam",
        "x-microsoft-antispam-prvs",
        "x-microsoft-antispam-message-info",
        "x-exchange-antispam-report-cfa-test",
        "x-ms-exchange-antispam-messagedata",
        "x-ms-exchange-crosstenant-authsource",
        "x-ms-exchange-crosstenant-authas",
        "x-mailer-security",
    }
)
_SECURITY_HEADER_PREFIXES = (
    "x-spam-",
    "x-virus-",
    "x-ironport-",
    "x-proofpoint-",
    "x-mimecast-",
    "x-barracuda-",
    "x-ms-exchange-organization-auth",
    "x-ms-exchange-organization-scl",
    "x-ms-exchange-organization-pcl",
    "x-ms-exchange-organization-antispam",
)
_VERDICT_GREEN = frozenset({"pass", "bestguesspass"})
_VERDICT_RED = frozenset({"fail", "hardfail", "permerror"})
_VERDICT_AMBER = frozenset({"softfail", "neutral", "temperror", "none", "policy"})
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
_MIME_FALLBACK_EXTENSIONS = {
    "text/plain": ".txt",
    "text/html": ".html",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/bmp": ".bmp",
    "image/svg+xml": ".svg",
    "application/pdf": ".pdf",
    "application/zip": ".zip",
    "application/x-zip-compressed": ".zip",
    "message/rfc822": ".eml",
    "message/global": ".eml",
    "text/calendar": ".ics",
    "application/ics": ".ics",
    "text/vcard": ".vcf",
    "text/x-vcard": ".vcf",
    "application/pkcs7-signature": ".p7s",
    "application/x-pkcs7-signature": ".p7s",
    "application/pkcs7-mime": ".p7m",
    "application/json": ".json",
    "application/xml": ".xml",
    "text/csv": ".csv",
}


@dataclass
class MimeNode:
    path: str
    depth: int
    content_type: str
    content_type_params: List[Tuple[str, str]] = field(default_factory=list)
    disposition: str = ""
    disposition_params: List[Tuple[str, str]] = field(default_factory=list)
    filename: str = ""
    transfer_encoding: str = ""
    content_id: str = ""
    content_location: str = ""
    content_description: str = ""
    content_language: str = ""
    headers: List[Tuple[str, str]] = field(default_factory=list)
    is_multipart: bool = False
    size_bytes: int = 0
    sha256: str = ""
    preamble: str = ""
    epilogue: str = ""
    defects: List[str] = field(default_factory=list)
    role: str = ""


@dataclass
class BodyPart:
    node: MimeNode
    content_type: str
    text: str


@dataclass
class SpecialPart:
    node: MimeNode
    kind: str
    title: str
    raw_text: str
    blocks: List[List[Tuple[str, str]]] = field(default_factory=list)


@dataclass
class AttachmentPart:
    node: MimeNode
    payload: bytes
    is_inline: bool
    referenced_in_html: bool = False
    mime_type: str = "application/octet-stream"
    image_dimensions: Optional[Tuple[int, int]] = None
    data_uri: Optional[str] = None
    extra_info: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsedEmail:
    headers: List[Tuple[str, str]]
    unixfrom: str
    defects: List[str]
    summary_meta: Dict[str, Any]
    auth_info: Dict[str, Any]
    received_hops: List[Dict[str, Any]]
    mime_nodes: List[MimeNode]
    html_parts: List[BodyPart]
    plain_parts: List[BodyPart]
    special_parts: List[SpecialPart]
    attachments: List[AttachmentPart]
    inline_resources: List[AttachmentPart]
    embedded_emails: List[Tuple[MimeNode, "ParsedEmail"]]
    embedded_depth_truncated: List[MimeNode]
    file_meta: Optional[Dict[str, Any]] = None
    raw_bytes: bytes = b""


def print_error(message: str) -> None:
    """Prints an error message to stderr."""
    print(message, file=sys.stderr)


def read_input(prompt: str = "") -> str:
    """
    Prints the prompt to stdout and reads a line from stdin without writing to stderr.
    Avoids CPython's interactive input(prompt) writing prompts to stderr on Windows consoles.
    """
    if prompt:
        print(prompt, end="", flush=True)
    line = sys.stdin.readline()
    if line == "":
        raise EOFError
    return line.rstrip("\r\n")


def resolve_working_directory() -> tuple:
    """
    Resolves the target working directory. If '--ask-dir' is passed via command line,
    prompts the user for the directory to execute actions on and switches to it.

    Returns:
        tuple: (target_directory_path or None if aborted, exit_code)
    """
    if "--ask-dir" not in sys.argv[1:]:
        return os.getcwd(), 0

    had_invalid_attempt = False
    while True:
        try:
            raw_path = read_input(
                "Enter the target directory path (or press Enter to cancel): "
            ).strip()
        except KeyboardInterrupt:
            print("\n[*] Operation canceled by user.")
            return None, 0
        except EOFError:
            if had_invalid_attempt:
                print("[-] Invalid target directory specified.", file=sys.stderr)
                return None, 1
            print("\n[*] Operation canceled by user.")
            return None, 0

        if len(raw_path) >= 2 and raw_path[0] == raw_path[-1] and raw_path[0] in ('"', "'"):
            raw_path = raw_path[1:-1].strip()
        else:
            raw_path = raw_path.strip('"').strip()

        if not raw_path:
            print("[*] Operation canceled by user.")
            return None, 0

        expanded = os.path.expanduser(os.path.expandvars(raw_path))
        target_dir = os.path.abspath(os.path.normpath(expanded))

        if not os.path.exists(target_dir):
            had_invalid_attempt = True
            print(f"[!] Directory does not exist: '{target_dir}'")
            continue

        if not os.path.isdir(target_dir):
            had_invalid_attempt = True
            print(f"[!] Path is not a directory: '{target_dir}'")
            continue

        try:
            os.chdir(target_dir)
        except OSError as e:
            had_invalid_attempt = True
            print(f"[!] Cannot access directory '{target_dir}': {e}")
            continue

        resolved_dir = os.getcwd()
        print(f"[*] Target Directory: {resolved_dir}")
        return resolved_dir, 0


def get_safe_output_path(
    base_path: Path, reserved_paths: Optional[Set[Path]] = None
) -> Path:
    """Returns a non-colliding output path by appending (2), (3), etc. if needed."""
    if not base_path.exists() and (
        reserved_paths is None or base_path not in reserved_paths
    ):
        return base_path

    counter = 2
    while True:
        candidate = base_path.with_name(
            f"{base_path.stem} ({counter}){base_path.suffix}"
        )
        if not candidate.exists() and (
            reserved_paths is None or candidate not in reserved_paths
        ):
            return candidate
        counter += 1


def find_eml_files(current_dir: Path) -> Optional[List[Path]]:
    """Scans the directory non-recursively for .eml files sorted case-insensitively."""
    files_to_convert = []
    try:
        for file_path in current_dir.iterdir():
            try:
                if file_path.is_file() and file_path.suffix.lower() == ".eml":
                    files_to_convert.append(file_path)
            except OSError:
                continue
    except OSError as e:
        print_error(f"[-] File System Error while scanning directory: {e}")
        return None
    except Exception as e:
        print_error(f"[-] Unexpected error while scanning directory: {e}")
        return None

    return sorted(files_to_convert, key=lambda path: path.name.lower())


def format_int_ptbr(value: int) -> str:
    """Formats an integer using dot thousands separators."""
    return f"{value:,}".replace(",", ".")


def format_bytes(num_bytes: int) -> str:
    """Formats a byte count in human-readable units plus exact bytes."""
    if num_bytes < 0:
        return "0 bytes"
    if num_bytes < 1024:
        unit = "byte" if num_bytes == 1 else "bytes"
        return f"{num_bytes} {unit}"

    size = float(num_bytes)
    for unit in ("KB", "MB", "GB", "TB"):
        size /= 1024.0
        if size < 1024.0 or unit == "TB":
            decimals = 1 if unit == "KB" else 2
            human = f"{size:.{decimals}f}".replace(".", ",")
            return f"{human} {unit} ({format_int_ptbr(num_bytes)} bytes)"
    return f"{format_int_ptbr(num_bytes)} bytes"


def compute_sha256(data: bytes) -> str:
    """Computes the lowercase SHA-256 hex digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def format_duration(seconds: float) -> str:
    """Formats a duration in seconds for delivery hop delay display."""
    negative = seconds < 0
    total = int(round(abs(seconds)))
    if total == 0:
        return "0s"

    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)

    if days > 0:
        text = f"{days}d {hours:02d}h {minutes:02d}m"
    elif hours > 0:
        text = f"{hours}h {minutes:02d}m {secs:02d}s"
    elif minutes > 0:
        text = f"{minutes}m {secs:02d}s"
    else:
        text = f"{secs}s"

    if negative:
        return f"-{text} (dessincronia de relógio)"
    return text


def _parse_email_datetime(raw_date: str) -> Optional[datetime]:
    """Parses an RFC-2822/5322 date string into a datetime object when possible."""
    if not raw_date:
        return None
    candidate = raw_date.strip()
    try:
        dt = email.utils.parsedate_to_datetime(candidate)
        if dt is not None:
            return dt
    except (TypeError, ValueError, IndexError):
        pass

    cleaned = re.sub(r"\s*\([^)]*\)\s*$", "", candidate).strip()
    if cleaned and cleaned != candidate:
        try:
            return email.utils.parsedate_to_datetime(cleaned)
        except (TypeError, ValueError, IndexError):
            pass
    return None


def _format_utc_offset(dt: datetime) -> str:
    """Formats the UTC offset suffix for an aware datetime."""
    if dt.tzinfo is None:
        return ""
    offset = dt.utcoffset()
    if offset is None:
        return ""
    total_minutes = int(offset.total_seconds() // 60)
    if total_minutes == 0:
        return " (UTC)"
    sign = "+" if total_minutes > 0 else "-"
    abs_minutes = abs(total_minutes)
    hours, minutes = divmod(abs_minutes, 60)
    return f" (UTC{sign}{hours:02d}:{minutes:02d})"


def format_email_date(raw_date: str, include_raw: bool = True) -> str:
    """Formats an RFC-2822 email date string as DD/MM/YYYY HH:MM:SS (UTC±HH:MM)."""
    if not raw_date:
        return ""
    dt = _parse_email_datetime(raw_date)
    if dt is None:
        return raw_date

    formatted = dt.strftime("%d/%m/%Y %H:%M:%S") + _format_utc_offset(dt)
    if include_raw:
        formatted += f" [original: {raw_date}]"
    return formatted


def _decode_bytes_with_fallbacks(
    payload: bytes, declared_charset: Optional[str] = None
) -> str:
    """Decodes bytes using declared charset before common text fallbacks."""
    candidates: List[str] = []
    if declared_charset:
        candidates.append(declared_charset)
    for fallback in ("utf-8", "cp1252", "latin-1"):
        if fallback.lower() not in {c.lower() for c in candidates}:
            candidates.append(fallback)

    for encoding in candidates:
        try:
            return payload.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return payload.decode("utf-8", errors="replace")


def decode_rfc2047_raw(raw_value: str) -> str:
    """Safely decodes an RFC-2047 header value without raising charset exceptions."""
    if not raw_value:
        return ""
    try:
        chunks = decode_header(raw_value)
    except Exception:
        return re.sub(r"\r?\n[ \t]+", " ", str(raw_value)).strip()

    parts: List[str] = []
    for chunk, charset in chunks:
        if isinstance(chunk, bytes):
            parts.append(_decode_bytes_with_fallbacks(chunk, charset))
        else:
            parts.append(str(chunk))
    return re.sub(r"\r?\n[ \t]+", " ", "".join(parts)).strip()


def get_all_headers(msg: email.message.Message) -> List[Tuple[str, str]]:
    """
    Safely extracts all headers in original order without throwing on malformed header syntax.
    """
    headers: List[Tuple[str, str]] = []
    try:
        raw_items = list(msg.raw_items())
    except Exception:
        raw_items = []
        try:
            for name in msg.keys():
                raw_items.append((name, ""))
        except Exception:
            return headers

    for name, raw_val in raw_items:
        decoded = ""
        try:
            parsed = msg.policy.header_fetch_parse(name, raw_val)
            decoded = str(parsed).strip()
            if "\ufffd" in decoded:
                fallback = decode_rfc2047_raw(raw_val)
                if fallback.count("\ufffd") < decoded.count("\ufffd"):
                    decoded = fallback
        except Exception:
            decoded = decode_rfc2047_raw(raw_val)
        headers.append((str(name), decoded))
    return headers


def get_header_values(
    headers: List[Tuple[str, str]], name: str
) -> List[str]:
    """Returns all non-empty header values matching name case-insensitively."""
    target = name.lower()
    return [val for key, val in headers if key.lower() == target and val]


def get_header_text(
    headers_or_msg: Any, name: str, separator: str = ", "
) -> str:
    """Safely extracts one or joined header values from a header list or EmailMessage."""
    if isinstance(headers_or_msg, list):
        values = get_header_values(headers_or_msg, name)
        return separator.join(values).strip()

    try:
        value = headers_or_msg.get(name)
        if value is not None:
            return str(value).strip()
    except Exception:
        pass
    headers = get_all_headers(headers_or_msg)
    return separator.join(get_header_values(headers, name)).strip()


def _safe_get_params(
    part: email.message.Message, header: str
) -> List[Tuple[str, str]]:
    """Safely extracts MIME header parameters as decoded (key, value) tuples."""
    try:
        raw_params = part.get_params(header=header, failobj=[])
    except Exception:
        return []
    if not raw_params:
        return []

    cleaned: List[Tuple[str, str]] = []
    for item in raw_params:
        if not isinstance(item, tuple) or len(item) != 2:
            continue
        key, val = item
        key_str = str(key).strip()
        if isinstance(val, tuple):
            try:
                val_str = email.utils.collapse_rfc2231_value(val)
            except Exception:
                val_str = str(val[-1])
        else:
            val_str = str(val)
        val_str = decode_rfc2047_raw(val_str) if "=?" in val_str else val_str.strip()
        if key_str and val_str:
            cleaned.append((key_str, val_str))
    return cleaned


def _safe_get_filename(part: email.message.Message) -> str:
    """Safely extracts and decodes the filename from a MIME part."""
    try:
        filename = part.get_filename()
        if filename:
            text = str(filename).strip()
            return decode_rfc2047_raw(text) if "=?" in text else text
    except Exception:
        pass

    for header_name in ("content-disposition", "content-type"):
        for key, val in _safe_get_params(part, header_name):
            if key.lower() in ("filename", "name"):
                return val
    return ""


def _get_part_bytes(part: email.message.Message) -> bytes:
    """Safely extracts raw decoded bytes from a leaf MIME part."""
    try:
        payload = part.get_payload(decode=True)
        if isinstance(payload, bytes):
            return payload
        if isinstance(payload, str):
            return payload.encode("utf-8", errors="replace")
    except Exception:
        pass

    try:
        raw = part.get_payload()
        if isinstance(raw, bytes):
            return raw
        if isinstance(raw, str):
            return raw.encode("utf-8", errors="replace")
    except Exception:
        pass
    return b""


def decode_text_part(part: email.message.Message) -> str:
    """Decodes a text email part cleanly, falling back across common encodings."""
    try:
        content = part.get_content()
        if isinstance(content, str):
            return content
    except Exception:
        pass

    payload = part.get_payload(decode=True)
    if payload is None:
        raw = part.get_payload()
        return raw if isinstance(raw, str) else ""
    if isinstance(payload, str):
        return payload

    return _decode_bytes_with_fallbacks(payload, part.get_content_charset())


def parse_received_hops(headers: List[Tuple[str, str]]) -> List[Dict[str, Any]]:
    """
    Parses Received headers into chronological delivery hops (Hop 1 = origin).
    Computes hop-to-hop delays safely only when datetime awareness matches.
    """
    received_entries: List[Tuple[int, str]] = [
        (idx, val)
        for idx, (name, val) in enumerate(headers, start=1)
        if name.lower() == "received" and val.strip()
    ]
    if not received_entries:
        return []

    hops: List[Dict[str, Any]] = []
    for hop_num, (header_idx, raw_val) in enumerate(
        reversed(received_entries), start=1
    ):
        normalized = re.sub(r"\s+", " ", raw_val).strip()
        raw_ts = ""
        body_part = normalized
        if ";" in normalized:
            candidate_body, candidate_ts = normalized.rsplit(";", 1)
            candidate_ts = candidate_ts.strip()
            if candidate_ts:
                raw_ts = candidate_ts
                body_part = candidate_body.strip()

        from_match = re.search(
            r"\bfrom\s+(.+?)(?=\s+(?:by|via|with|id|for)\b|$)",
            body_part,
            re.IGNORECASE,
        )
        by_match = re.search(
            r"\bby\s+(.+?)(?=\s+(?:via|with|id|for)\b|$)",
            body_part,
            re.IGNORECASE,
        )
        with_match = re.search(
            r"\bwith\s+(.+?)(?=\s+(?:via|id|for)\b|$)",
            body_part,
            re.IGNORECASE,
        )
        for_match = re.search(
            r"\bfor\s+(.+?)(?=\s+(?:via|id)\b|$)",
            body_part,
            re.IGNORECASE,
        )

        dt = _parse_email_datetime(raw_ts)
        formatted_time = (
            format_email_date(raw_ts, include_raw=False) if raw_ts else ""
        )

        hops.append(
            {
                "hop": hop_num,
                "header_index": header_idx,
                "from_host": from_match.group(1).strip() if from_match else "",
                "by_host": by_match.group(1).strip() if by_match else "",
                "protocol": with_match.group(1).strip() if with_match else "",
                "for_addr": for_match.group(1).strip() if for_match else "",
                "raw_timestamp": raw_ts,
                "formatted_time": formatted_time,
                "dt": dt,
                "delay_str": "Origem" if hop_num == 1 else "—",
                "raw_value": normalized,
            }
        )

    for i in range(1, len(hops)):
        prev_dt = hops[i - 1]["dt"]
        curr_dt = hops[i]["dt"]
        if prev_dt is None or curr_dt is None:
            continue
        if (prev_dt.tzinfo is not None) != (curr_dt.tzinfo is not None):
            continue
        try:
            if prev_dt.tzinfo is not None:
                delta = (
                    curr_dt.astimezone(timezone.utc)
                    - prev_dt.astimezone(timezone.utc)
                ).total_seconds()
            else:
                delta = (curr_dt - prev_dt).total_seconds()
            hops[i]["delay_str"] = format_duration(delta)
        except Exception:
            continue

    return hops


def _split_semicolon_outside_quotes(text: str) -> List[str]:
    """Splits a header value on semicolons outside quotes and parentheses."""
    parts: List[str] = []
    current: List[str] = []
    in_quotes = False
    paren_depth = 0
    for ch in text:
        if ch == '"':
            in_quotes = not in_quotes
        elif not in_quotes:
            if ch == "(":
                paren_depth += 1
            elif ch == ")" and paren_depth > 0:
                paren_depth -= 1
            elif ch == ";" and paren_depth == 0:
                segment = "".join(current).strip()
                if segment:
                    parts.append(segment)
                current = []
                continue
        current.append(ch)
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return parts


def _parse_tag_value_pairs(raw_val: str) -> Dict[str, str]:
    """Parses semicolon-delimited tag=value pairs (DKIM-Signature / ARC-*)."""
    tags: Dict[str, str] = {}
    for item in _split_semicolon_outside_quotes(raw_val):
        if "=" not in item:
            continue
        k, v = item.split("=", 1)
        tags[k.strip().lower()] = re.sub(r"\s+", " ", v).strip()
    return tags


def parse_authentication_info(headers: List[Tuple[str, str]]) -> Dict[str, Any]:
    """Extracts SPF, DKIM, DMARC, ARC, and anti-spam/security headers."""
    auth_results: List[Dict[str, str]] = []
    received_spf: List[Dict[str, str]] = []
    dkim_signatures: List[Dict[str, str]] = []
    arc_items: List[Dict[str, str]] = []
    security_headers: List[Tuple[str, str]] = []

    method_re = re.compile(
        r"\b(spf|dkim|dmarc|arc|compauth|bimi)\s*=\s*([a-zA-Z0-9_-]+)(.*)$",
        re.IGNORECASE,
    )

    for name, val in headers:
        low = name.lower()
        if low in ("authentication-results", "arc-authentication-results"):
            source_label = (
                "ARC-Authentication-Results"
                if low == "arc-authentication-results"
                else "Authentication-Results"
            )
            for seg in _split_semicolon_outside_quotes(val):
                m = method_re.search(seg)
                if m:
                    auth_results.append(
                        {
                            "source": source_label,
                            "method": m.group(1).upper(),
                            "verdict": m.group(2).lower(),
                            "details": m.group(3).strip(),
                        }
                    )
        elif low == "received-spf":
            verdict_match = re.match(r"^\s*([a-zA-Z0-9_-]+)\b", val)
            received_spf.append(
                {
                    "verdict": verdict_match.group(1).lower() if verdict_match else "info",
                    "raw": val,
                }
            )
        elif low == "dkim-signature":
            tags = _parse_tag_value_pairs(val)
            ts_str = tags.get("t", "")
            if ts_str.isdigit():
                try:
                    ts_dt = datetime.fromtimestamp(int(ts_str), tz=timezone.utc)
                    ts_str = ts_dt.strftime("%d/%m/%Y %H:%M:%S (UTC)")
                except (OSError, OverflowError, ValueError):
                    pass
            dkim_signatures.append(
                {
                    "domain": tags.get("d", ""),
                    "selector": tags.get("s", ""),
                    "algorithm": tags.get("a", ""),
                    "canonicalization": tags.get("c", ""),
                    "timestamp": ts_str,
                    "signed_headers": tags.get("h", ""),
                }
            )
        elif low in ("arc-seal", "arc-message-signature"):
            tags = _parse_tag_value_pairs(val)
            arc_items.append(
                {
                    "header": name,
                    "instance": tags.get("i", ""),
                    "cv": tags.get("cv", ""),
                    "domain": tags.get("d", ""),
                    "selector": tags.get("s", ""),
                }
            )
        elif low in _SECURITY_HEADER_EXACT or low.startswith(_SECURITY_HEADER_PREFIXES):
            security_headers.append((name, val))

    summary_badges: List[Tuple[str, str, str]] = []
    seen_methods: Set[str] = set()
    for item in auth_results:
        method = item["method"]
        if method in seen_methods:
            continue
        seen_methods.add(method)
        summary_badges.append((method, item["verdict"], item["details"]))

    if "SPF" not in seen_methods and received_spf:
        summary_badges.append(("SPF", received_spf[0]["verdict"], received_spf[0]["raw"]))
        seen_methods.add("SPF")

    if "DKIM" not in seen_methods and dkim_signatures:
        domains = ", ".join(s["domain"] for s in dkim_signatures if s["domain"])
        summary_badges.append(("DKIM", "assinado", domains))

    return {
        "auth_results": auth_results,
        "received_spf": received_spf,
        "dkim_signatures": dkim_signatures,
        "arc_items": arc_items,
        "security_headers": security_headers,
        "summary_badges": summary_badges,
    }


def _unfold_folded_lines(text: str) -> List[str]:
    """Unfolds RFC-5545 / vCard wrapped lines."""
    unfolded = re.sub(r"\r?\n[ \t]", "", text)
    return [line for line in re.split(r"\r?\n", unfolded) if line.strip()]


def _unescape_ics_text(value: str) -> str:
    """Unescapes iCalendar escape sequences."""
    return (
        value.replace("\\n", "\n")
        .replace("\\N", "\n")
        .replace("\\,", ",")
        .replace("\\;", ";")
        .replace("\\\\", "\\")
    )


def _format_ics_datetime(raw_val: str, params_str: str = "") -> str:
    """Formats common iCalendar timestamps (YYYYMMDDTHHMMSS[Z] or YYYYMMDD)."""
    val = raw_val.strip()
    tz_note = ""
    tz_match = re.search(r"TZID=([^;:]+)", params_str, re.IGNORECASE)
    if tz_match:
        tz_note = f" ({tz_match.group(1)})"

    m_dt = re.match(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})(Z?)$", val)
    if m_dt:
        y, mo, d, h, mi, s, z = m_dt.groups()
        suffix = " (UTC)" if z else tz_note
        return f"{d}/{mo}/{y} {h}:{mi}:{s}{suffix}"

    m_d = re.match(r"^(\d{4})(\d{2})(\d{2})$", val)
    if m_d:
        y, mo, d = m_d.groups()
        return f"{d}/{mo}/{y}{tz_note}"
    return f"{val}{tz_note}"


def _parse_ics_properties(text: str) -> List[List[Tuple[str, str]]]:
    """Parses key meeting/calendar fields from an iCalendar payload."""
    label_map = {
        "METHOD": "Método",
        "SUMMARY": "Título / Evento",
        "DTSTART": "Início",
        "DTEND": "Término",
        "DURATION": "Duração",
        "LOCATION": "Local",
        "STATUS": "Status",
        "ORGANIZER": "Organizador",
        "ATTENDEE": "Participante",
        "RRULE": "Recorrência",
        "UID": "UID",
        "SEQUENCE": "Sequência",
        "DESCRIPTION": "Descrição",
    }
    ordered_keys = (
        "METHOD",
        "SUMMARY",
        "DTSTART",
        "DTEND",
        "DURATION",
        "LOCATION",
        "STATUS",
        "ORGANIZER",
        "ATTENDEE",
        "RRULE",
        "UID",
        "SEQUENCE",
        "DESCRIPTION",
    )
    collected: Dict[str, List[str]] = {k: [] for k in ordered_keys}

    for line in _unfold_folded_lines(text):
        if ":" not in line:
            continue
        left, value = line.split(":", 1)
        prop_parts = left.split(";", 1)
        prop_name = prop_parts[0].strip().upper()
        params_str = prop_parts[1] if len(prop_parts) > 1 else ""
        if prop_name not in collected:
            continue

        val_clean = _unescape_ics_text(value.strip())
        if prop_name in ("DTSTART", "DTEND"):
            val_clean = _format_ics_datetime(val_clean, params_str)
        elif prop_name in ("ORGANIZER", "ATTENDEE"):
            cn_match = re.search(r'CN="?([^";]+)"?', params_str, re.IGNORECASE)
            partstat_match = re.search(r"PARTSTAT=([^;]+)", params_str, re.IGNORECASE)
            addr = re.sub(r"^mailto:", "", val_clean, flags=re.IGNORECASE)
            extras = []
            if cn_match:
                extras.append(cn_match.group(1).strip())
            if partstat_match:
                extras.append(f"resposta: {partstat_match.group(1).strip()}")
            val_clean = f"{' / '.join(extras)} <{addr}>" if extras else addr

        if val_clean:
            collected[prop_name].append(val_clean)

    rows: List[Tuple[str, str]] = []
    for key in ordered_keys:
        for val in collected[key]:
            rows.append((f"{label_map[key]} ({key})", val))
    return [rows] if rows else []


def _parse_vcard_properties(text: str) -> List[List[Tuple[str, str]]]:
    """Parses primary contact properties from a vCard payload."""
    interesting = ("FN", "N", "ORG", "TITLE", "TEL", "EMAIL", "ADR", "URL", "NOTE", "UID")
    rows: List[Tuple[str, str]] = []
    for line in _unfold_folded_lines(text):
        if ":" not in line:
            continue
        left, value = line.split(":", 1)
        prop_parts = left.split(";", 1)
        prop_name = prop_parts[0].strip().upper()
        if "." in prop_name:
            prop_name = prop_name.split(".", 1)[1]
        if prop_name in interesting and value.strip():
            rows.append((left.strip(), _unescape_ics_text(value.strip())))
    return [rows] if rows else []


def _inspect_pkcs7_certificates(payload: bytes) -> List[Dict[str, str]]:
    """Extracts X.509 certificate details from DER/PEM PKCS#7 S/MIME signatures."""
    if not _CRYPTO_AVAILABLE or not payload:
        return []

    certs = None
    for loader in (_PKCS7.load_der_pkcs7_certificates, _PKCS7.load_pem_pkcs7_certificates):
        try:
            certs = loader(payload)
            if certs:
                break
        except Exception:
            continue

    if not certs:
        try:
            decoded_b64 = base64.b64decode(payload, validate=True)
            certs = _PKCS7.load_der_pkcs7_certificates(decoded_b64)
        except Exception:
            certs = None

    if not certs:
        return []

    results: List[Dict[str, str]] = []
    for cert in certs:
        try:
            sans: List[str] = []
            try:
                san_ext = cert.extensions.get_extension_for_class(_X509.SubjectAlternativeName)
                sans = [str(name.value) for name in san_ext.value]
            except Exception:
                pass
            results.append(
                {
                    "subject": cert.subject.rfc4514_string(),
                    "issuer": cert.issuer.rfc4514_string(),
                    "serial": format(cert.serial_number, "X"),
                    "not_before": cert.not_valid_before_utc.strftime("%d/%m/%Y %H:%M:%S (UTC)"),
                    "not_after": cert.not_valid_after_utc.strftime("%d/%m/%Y %H:%M:%S (UTC)"),
                    "sha256": cert.fingerprint(_CRYPTO_HASHES.SHA256()).hex(),
                    "sans": ", ".join(sans),
                }
            )
        except Exception:
            continue
    return results


def _inspect_zip_payload(payload: bytes) -> Optional[Dict[str, Any]]:
    """Reads member list metadata from a ZIP attachment in memory."""
    if not payload:
        return None
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as zf:
            infos = zf.infolist()
            entries = []
            for info in infos[:MAX_ZIP_ENTRIES_DISPLAY]:
                dt_tuple = info.date_time
                modified = (
                    f"{dt_tuple[2]:02d}/{dt_tuple[1]:02d}/{dt_tuple[0]:04d} "
                    f"{dt_tuple[3]:02d}:{dt_tuple[4]:02d}:{dt_tuple[5]:02d}"
                )
                entries.append(
                    {
                        "filename": info.filename,
                        "file_size": info.file_size,
                        "compress_size": info.compress_size,
                        "modified": modified,
                        "is_encrypted": bool(info.flag_bits & 0x1),
                        "is_dir": info.is_dir(),
                    }
                )
            return {
                "total_entries": len(infos),
                "truncated": len(infos) > MAX_ZIP_ENTRIES_DISPLAY,
                "entries": entries,
            }
    except Exception:
        return None


def _inspect_pdf_payload(payload: bytes) -> Optional[Dict[str, Any]]:
    """Extracts page count, encryption flag, and metadata from a PDF attachment."""
    if _PYPDF is None or not payload:
        return None
    try:
        reader = _PYPDF.PdfReader(io.BytesIO(payload))
        is_encrypted = bool(getattr(reader, "is_encrypted", False))
        page_count: Optional[int] = None
        if not is_encrypted:
            try:
                page_count = len(reader.pages)
            except Exception:
                page_count = None

        metadata_items: List[Tuple[str, str]] = []
        try:
            raw_meta = reader.metadata or {}
            for key in ("/Title", "/Author", "/Subject", "/Creator", "/Producer", "/CreationDate"):
                val = raw_meta.get(key)
                if val:
                    metadata_items.append((key.lstrip("/"), str(val)))
        except Exception:
            pass

        return {
            "is_encrypted": is_encrypted,
            "page_count": page_count,
            "metadata": metadata_items,
        }
    except Exception:
        return None


def _guess_mime_type(part: email.message.Message, hint: str = "") -> str:
    """Determines a reliable MIME type for a part or resource."""
    content_type = (part.get_content_type() or "").lower()
    if content_type and content_type != "application/octet-stream":
        return content_type

    for candidate in (_safe_get_filename(part), hint):
        if candidate:
            guessed, _ = mimetypes.guess_type(candidate)
            if guessed:
                return guessed.lower()
    return content_type or "application/octet-stream"


def _inspect_image_payload(
    payload: bytes, mime_type: str, filename: str
) -> Tuple[Optional[Tuple[int, int]], Optional[str]]:
    """Reads image dimensions and produces a browser-renderable Base64 data URI."""
    is_image = mime_type.startswith("image/") or Path(filename).suffix.lower() in _IMAGE_EXTENSIONS
    if not is_image or not payload:
        return None, None

    dimensions: Optional[Tuple[int, int]] = None
    if _PIL_IMAGE is not None and mime_type != "image/svg+xml":
        try:
            with _PIL_IMAGE.open(io.BytesIO(payload)) as img:
                dimensions = (int(img.width), int(img.height))
                if (
                    mime_type not in _BROWSER_NATIVE_IMAGE_MIMES
                    and len(payload) <= MAX_IMAGE_PREVIEW_BYTES
                ):
                    converted = img.convert("RGBA" if "A" in img.getbands() else "RGB")
                    buf = io.BytesIO()
                    converted.save(buf, format="PNG")
                    encoded_png = base64.b64encode(buf.getvalue()).decode("ascii")
                    return dimensions, f"data:image/png;base64,{encoded_png}"
        except Exception:
            pass

    if mime_type in _BROWSER_NATIVE_IMAGE_MIMES and len(payload) <= MAX_IMAGE_PREVIEW_BYTES:
        encoded = base64.b64encode(payload).decode("ascii")
        return dimensions, f"data:{mime_type};base64,{encoded}"

    return dimensions, None


def _is_text_previewable(mime_type: str, filename: str) -> bool:
    """Determines whether an attachment should include a decoded text preview."""
    if mime_type in ("text/calendar", "text/vcard", "text/x-vcard", "text/directory"):
        return False
    ext = Path(filename).suffix.lower() if filename else ""
    if ext in (".ics", ".vcf", ".eml"):
        return False
    if mime_type.startswith("text/") or mime_type in _TEXT_PREVIEW_MIMES:
        return True
    return ext in _TEXT_PREVIEW_EXTENSIONS


def _inspect_attachment_extra(
    part: email.message.Message,
    payload: bytes,
    mime_type: str,
    filename: str,
    is_crypto_part: bool,
) -> Tuple[Optional[Tuple[int, int]], Optional[str], Dict[str, Any]]:
    """Extracts deep preview/metadata details for an attachment or inline resource."""
    extra: Dict[str, Any] = {}
    dimensions, data_uri = _inspect_image_payload(payload, mime_type, filename)
    ext = Path(filename).suffix.lower() if filename else ""

    if is_crypto_part:
        certs = _inspect_pkcs7_certificates(payload)
        if certs:
            extra["smime_certs"] = certs

    if mime_type in ("application/zip", "application/x-zip-compressed") or ext == ".zip":
        zip_info = _inspect_zip_payload(payload)
        if zip_info:
            extra["zip_info"] = zip_info

    if mime_type == "application/pdf" or ext == ".pdf":
        pdf_info = _inspect_pdf_payload(payload)
        if pdf_info:
            extra["pdf_info"] = pdf_info

    if _is_text_previewable(mime_type, filename) and payload:
        declared_charset = part.get_content_charset()
        decoded_text = _decode_bytes_with_fallbacks(payload, declared_charset)
        total_chars = len(decoded_text)
        truncated = total_chars > MAX_TEXT_PREVIEW_CHARS
        extra["text_preview"] = {
            "text": decoded_text[:MAX_TEXT_PREVIEW_CHARS] if truncated else decoded_text,
            "truncated": truncated,
            "total_chars": total_chars,
        }

    return dimensions, data_uri, extra


def _parse_dsn_or_mdn_blocks(part: email.message.Message) -> Tuple[List[List[Tuple[str, str]]], str]:
    """Extracts structured fields and raw text from DSN/MDN/feedback-report parts."""
    blocks: List[List[Tuple[str, str]]] = []
    raw_chunks: List[str] = []
    try:
        payload = part.get_payload()
    except Exception:
        payload = None

    if isinstance(payload, list):
        for sub in payload:
            if isinstance(sub, email.message.Message):
                hdrs = get_all_headers(sub)
                if hdrs:
                    blocks.append(hdrs)
                    raw_chunks.append("\n".join(f"{k}: {v}" for k, v in hdrs))
        if not raw_chunks:
            raw_chunks.append(str(part))
    else:
        raw_text = decode_text_part(part)
        if raw_text.strip():
            raw_chunks.append(raw_text)
            for paragraph in re.split(r"\r?\n\r?\n", raw_text.strip()):
                items: List[Tuple[str, str]] = []
                for line in paragraph.splitlines():
                    if ":" in line and not line[0].isspace():
                        k, v = line.split(":", 1)
                        items.append((k.strip(), v.strip()))
                    elif items:
                        prev_k, prev_v = items[-1]
                        items[-1] = (prev_k, f"{prev_v} {line.strip()}".strip())
                if items:
                    blocks.append(items)

    return blocks, "\n\n".join(raw_chunks)


def _try_parse_attached_eml(payload: bytes) -> Optional[email.message.Message]:
    """Attempts to parse an attached .eml payload if it contains real email headers."""
    if not payload:
        return None
    data = payload[3:] if payload.startswith(b"\xef\xbb\xbf") else payload
    try:
        inner = BytesParser(policy=email.policy.default).parsebytes(data)
    except Exception:
        return None

    probe_headers = ("from", "subject", "date", "to", "message-id")
    if any(get_header_text(inner, h) for h in probe_headers):
        return inner
    return None


def _build_summary_meta(
    headers: List[Tuple[str, str]],
    auth_info: Dict[str, Any],
    attachments: List[AttachmentPart],
    inline_resources: List[AttachmentPart],
    embedded_emails: List[Tuple[MimeNode, "ParsedEmail"]],
    file_meta: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Builds summary metadata for the top printed header card."""
    subjects = get_header_values(headers, "Subject")
    primary_subject = subjects[0] if subjects else "(Sem assunto)"
    extra_subjects = subjects[1:] if len(subjects) > 1 else []

    from_val = get_header_text(headers, "From")
    sender_val = get_header_text(headers, "Sender")
    if sender_val and sender_val == from_val:
        sender_val = ""

    priority_parts = []
    for hdr_name in ("Importance", "Priority", "X-Priority", "X-MSMail-Priority"):
        val = get_header_text(headers, hdr_name)
        if val:
            priority_parts.append(f"{hdr_name}: {val}")

    resent_parts = []
    for name, val in headers:
        if name.lower().startswith("resent-") and val:
            resent_parts.append(f"{name}: {val}")

    list_parts = []
    for hdr_name in ("List-Id", "List-Unsubscribe", "List-Post"):
        val = get_header_text(headers, hdr_name)
        if val:
            list_parts.append(f"{hdr_name}: {val}")

    mailer = get_header_text(headers, "User-Agent") or get_header_text(headers, "X-Mailer")

    return {
        "subject": primary_subject,
        "extra_subjects": extra_subjects,
        "from": from_val,
        "sender": sender_val,
        "reply_to": get_header_text(headers, "Reply-To"),
        "to": get_header_text(headers, "To"),
        "cc": get_header_text(headers, "Cc"),
        "bcc": get_header_text(headers, "Bcc"),
        "delivered_to": get_header_text(headers, "Delivered-To"),
        "return_path": get_header_text(headers, "Return-Path"),
        "date": format_email_date(get_header_text(headers, "Date"), include_raw=True),
        "message_id": get_header_text(headers, "Message-ID"),
        "in_reply_to": get_header_text(headers, "In-Reply-To"),
        "references": get_header_text(headers, "References"),
        "thread_topic": get_header_text(headers, "Thread-Topic"),
        "thread_index": get_header_text(headers, "Thread-Index"),
        "priority": " | ".join(priority_parts),
        "resent": " | ".join(resent_parts),
        "list_info": " | ".join(list_parts),
        "mailer": mailer,
        "auth_badges": auth_info.get("summary_badges", []),
        "attachments_summary": [
            f"{att.node.filename or f'anexo ({att.mime_type})'} ({att.mime_type}, {format_bytes(att.node.size_bytes)})"
            for att in attachments
        ],
        "inline_count": len(inline_resources),
        "inline_total_bytes": sum(item.node.size_bytes for item in inline_resources),
        "embedded_subjects": [
            child.summary_meta.get("subject", "(Sem assunto)")
            for _, child in embedded_emails
        ],
        "file_meta": file_meta,
    }


def _serialize_email_message(msg_obj: email.message.Message) -> bytes:
    """Safely serializes an EmailMessage back into raw RFC-5322 bytes."""
    try:
        return msg_obj.as_bytes()
    except Exception:
        try:
            return msg_obj.as_bytes(policy=email.policy.compat32)
        except Exception:
            return str(msg_obj).encode("utf-8", errors="replace")


def parse_email_message(
    msg: email.message.Message,
    file_meta: Optional[Dict[str, Any]] = None,
    depth: int = 0,
    raw_bytes: bytes = b"",
) -> ParsedEmail:
    """Recursively parses an EmailMessage without merging nested RFC 822 sub-emails."""
    headers = get_all_headers(msg)
    unixfrom = ""
    try:
        unixfrom = str(msg.get_unixfrom() or "").strip()
    except Exception:
        unixfrom = ""
    defects = [str(d) for d in getattr(msg, "defects", [])]

    mime_nodes: List[MimeNode] = []
    html_parts: List[BodyPart] = []
    plain_parts: List[BodyPart] = []
    special_parts: List[SpecialPart] = []
    attachments: List[AttachmentPart] = []
    inline_resources: List[AttachmentPart] = []
    embedded_emails: List[Tuple[MimeNode, ParsedEmail]] = []
    embedded_depth_truncated: List[MimeNode] = []

    def _walk_node(part: email.message.Message, path: str, node_depth: int) -> None:
        part_headers = get_all_headers(part)
        content_type = (part.get_content_type() or "application/octet-stream").lower()
        ct_params = _safe_get_params(part, "content-type")
        disposition = (part.get_content_disposition() or "").lower()
        disp_params = _safe_get_params(part, "content-disposition")
        filename = _safe_get_filename(part)
        transfer_encoding = get_header_text(part_headers, "Content-Transfer-Encoding")
        content_id = get_header_text(part_headers, "Content-ID")
        content_location = get_header_text(part_headers, "Content-Location")
        content_description = get_header_text(part_headers, "Content-Description")
        content_language = get_header_text(part_headers, "Content-Language")
        part_defects = [str(d) for d in getattr(part, "defects", [])]

        node = MimeNode(
            path=path,
            depth=node_depth,
            content_type=content_type,
            content_type_params=ct_params,
            disposition=disposition,
            disposition_params=disp_params,
            filename=filename,
            transfer_encoding=transfer_encoding,
            content_id=content_id,
            content_location=content_location,
            content_description=content_description,
            content_language=content_language,
            headers=part_headers,
            is_multipart=part.is_multipart(),
            defects=part_defects,
        )
        mime_nodes.append(node)

        # 1. Embedded RFC 822 / Global messages
        if content_type in ("message/rfc822", "message/global"):
            node.role = "E-mail Anexado (RFC 822)"
            inner_entries: List[Tuple[email.message.Message, bytes]] = []
            try:
                raw_payload = part.get_payload()
            except Exception:
                raw_payload = None

            if isinstance(raw_payload, list):
                total_inner_bytes = 0
                for inner_item in raw_payload:
                    if isinstance(inner_item, email.message.Message):
                        item_bytes = _serialize_email_message(inner_item)
                        total_inner_bytes += len(item_bytes)
                        inner_entries.append((inner_item, item_bytes))
                if inner_entries:
                    node.size_bytes = total_inner_bytes
                    if len(inner_entries) == 1:
                        node.sha256 = compute_sha256(inner_entries[0][1])
            elif isinstance(raw_payload, email.message.Message):
                item_bytes = _serialize_email_message(raw_payload)
                node.size_bytes = len(item_bytes)
                node.sha256 = compute_sha256(item_bytes) if item_bytes else ""
                inner_entries.append((raw_payload, item_bytes))
            else:
                inner_part_bytes = _get_part_bytes(part)
                node.size_bytes = len(inner_part_bytes)
                node.sha256 = compute_sha256(inner_part_bytes) if inner_part_bytes else ""
                if inner_part_bytes:
                    try:
                        parsed_inner = BytesParser(policy=email.policy.default).parsebytes(
                            inner_part_bytes
                        )
                        inner_entries.append((parsed_inner, inner_part_bytes))
                    except Exception:
                        pass

            for inner_msg, inner_bytes in inner_entries:
                if depth < MAX_EMBEDDED_EMAIL_DEPTH:
                    child_parsed = parse_email_message(
                        inner_msg,
                        file_meta=None,
                        depth=depth + 1,
                        raw_bytes=inner_bytes,
                    )
                    embedded_emails.append((node, child_parsed))
                else:
                    embedded_depth_truncated.append(node)
            return

        # 2. DSN / MDN / Feedback reports (note: is_multipart() is True for these)
        if content_type in (
            "message/delivery-status",
            "message/disposition-notification",
            "message/feedback-report",
        ):
            node.role = "Relatório de Entrega / Notificação"
            blocks, raw_text = _parse_dsn_or_mdn_blocks(part)
            title_map = {
                "message/delivery-status": "Relatório de Status de Entrega (DSN)",
                "message/disposition-notification": "Notificação de Leitura / Disposição (MDN)",
                "message/feedback-report": "Relatório de Feedback (ARF)",
            }
            special_parts.append(
                SpecialPart(
                    node=node,
                    kind=content_type,
                    title=title_map.get(content_type, content_type),
                    raw_text=raw_text,
                    blocks=blocks,
                )
            )
            return

        # 3. Generic multipart container
        if part.is_multipart():
            node.role = "Container MIME"
            preamble = getattr(part, "preamble", None)
            epilogue = getattr(part, "epilogue", None)
            node.preamble = preamble.strip() if isinstance(preamble, str) and preamble.strip() else ""
            node.epilogue = epilogue.strip() if isinstance(epilogue, str) and epilogue.strip() else ""
            try:
                children = part.get_payload() or []
            except Exception:
                children = []
            if isinstance(children, list):
                for idx, child in enumerate(children, start=1):
                    if isinstance(child, email.message.Message):
                        _walk_node(child, f"{path}.{idx}", node_depth + 1)
            return

        # 4. Leaf MIME part
        payload = _get_part_bytes(part)
        node.size_bytes = len(payload)
        node.sha256 = compute_sha256(payload) if payload else ""
        ext = Path(filename).suffix.lower() if filename else ""

        # Bonus: attached .eml file stored as octet-stream/attachment
        if ext == ".eml" and payload:
            maybe_eml = _try_parse_attached_eml(payload)
            if maybe_eml is not None:
                if depth < MAX_EMBEDDED_EMAIL_DEPTH:
                    embedded_emails.append(
                        (node, parse_email_message(maybe_eml, file_meta=None, depth=depth + 1))
                    )
                else:
                    embedded_depth_truncated.append(node)

        # Special leaf types: calendar, vCard, rfc822-headers
        if content_type in ("text/calendar", "application/ics") or ext == ".ics":
            node.role = "Convite / Calendário (iCalendar)"
            raw_text = decode_text_part(part)
            special_parts.append(
                SpecialPart(
                    node=node,
                    kind="calendar",
                    title="Convite de Calendário (iCalendar / .ics)",
                    raw_text=raw_text,
                    blocks=_parse_ics_properties(raw_text),
                )
            )
            if disposition == "attachment" or filename:
                attachments.append(
                    AttachmentPart(
                        node=node,
                        payload=payload,
                        is_inline=False,
                        mime_type=_guess_mime_type(part, content_type),
                    )
                )
            return

        if content_type in ("text/vcard", "text/x-vcard", "text/directory") or ext == ".vcf":
            node.role = "Cartão de Contato (vCard)"
            raw_text = decode_text_part(part)
            special_parts.append(
                SpecialPart(
                    node=node,
                    kind="vcard",
                    title="Cartão de Contato (vCard / .vcf)",
                    raw_text=raw_text,
                    blocks=_parse_vcard_properties(raw_text),
                )
            )
            if disposition == "attachment" or filename:
                attachments.append(
                    AttachmentPart(
                        node=node,
                        payload=payload,
                        is_inline=False,
                        mime_type=_guess_mime_type(part, content_type),
                    )
                )
            return

        if content_type == "text/rfc822-headers":
            node.role = "Cabeçalhos Originais (RFC 822)"
            raw_text = decode_text_part(part)
            blocks, _ = _parse_dsn_or_mdn_blocks(part)
            special_parts.append(
                SpecialPart(
                    node=node,
                    kind="rfc822-headers",
                    title="Cabeçalhos da Mensagem Original (text/rfc822-headers)",
                    raw_text=raw_text,
                    blocks=blocks,
                )
            )
            return

        is_crypto = content_type in (
            "application/pkcs7-signature",
            "application/x-pkcs7-signature",
            "application/pkcs7-mime",
            "application/pgp-signature",
            "application/pgp-encrypted",
        ) or ext in (".p7s", ".p7m")

        if (
            not is_crypto
            and content_type == "text/html"
            and disposition != "attachment"
            and (not filename or disposition == "inline")
        ):
            node.role = "Corpo HTML"
            html_parts.append(
                BodyPart(node=node, content_type=content_type, text=decode_text_part(part))
            )
            return

        if (
            not is_crypto
            and content_type == "text/plain"
            and disposition != "attachment"
            and not filename
        ):
            node.role = "Corpo Texto Simples"
            plain_parts.append(
                BodyPart(node=node, content_type=content_type, text=decode_text_part(part))
            )
            return

        resolved_mime = _guess_mime_type(part, content_id.strip("<>"))
        dimensions, data_uri, extra_info = _inspect_attachment_extra(
            part, payload, resolved_mime, filename, is_crypto
        )

        is_image_like = (
            resolved_mime.startswith("image/")
            or ext in _IMAGE_EXTENSIONS
        )
        is_inline = disposition != "attachment" and (
            bool(content_id)
            or bool(content_location)
            or (disposition == "inline" and is_image_like)
        )
        if is_crypto:
            node.role = "Assinatura Digital / Criptografia"
            attachments.append(
                AttachmentPart(
                    node=node,
                    payload=payload,
                    is_inline=False,
                    mime_type=resolved_mime,
                    image_dimensions=dimensions,
                    data_uri=data_uri,
                    extra_info=extra_info,
                )
            )
        elif is_inline:
            node.role = "Recurso Embutido (Inline)"
            inline_resources.append(
                AttachmentPart(
                    node=node,
                    payload=payload,
                    is_inline=True,
                    mime_type=resolved_mime,
                    image_dimensions=dimensions,
                    data_uri=data_uri,
                    extra_info=extra_info,
                )
            )
        else:
            node.role = "Anexo"
            attachments.append(
                AttachmentPart(
                    node=node,
                    payload=payload,
                    is_inline=False,
                    mime_type=resolved_mime,
                    image_dimensions=dimensions,
                    data_uri=data_uri,
                    extra_info=extra_info,
                )
            )

    _walk_node(msg, "1", 0)

    auth_info = parse_authentication_info(headers)
    received_hops = parse_received_hops(headers)
    summary_meta = _build_summary_meta(
        headers,
        auth_info,
        attachments,
        inline_resources,
        embedded_emails,
        file_meta,
    )

    return ParsedEmail(
        headers=headers,
        unixfrom=unixfrom,
        defects=defects,
        summary_meta=summary_meta,
        auth_info=auth_info,
        received_hops=received_hops,
        mime_nodes=mime_nodes,
        html_parts=html_parts,
        plain_parts=plain_parts,
        special_parts=special_parts,
        attachments=attachments,
        inline_resources=inline_resources,
        embedded_emails=embedded_emails,
        embedded_depth_truncated=embedded_depth_truncated,
        file_meta=file_meta,
        raw_bytes=raw_bytes,
    )


def sanitize_attachment_filename(
    raw_name: str, fallback_stem: str, mime_type: str
) -> str:
    """
    Normalizes an attachment filename for safe saving on Windows/POSIX without path traversal.
    """
    ext_guess = (
        _MIME_FALLBACK_EXTENSIONS.get(mime_type.lower())
        or mimetypes.guess_extension(mime_type.lower())
        or ".bin"
    )
    if ext_guess == ".jpe":
        ext_guess = ".jpg"

    cleaned_raw = (raw_name or "").replace("\\", "/")
    segments = [seg for seg in cleaned_raw.split("/") if seg]
    base_name = segments[-1] if segments else ""
    base_name = re.sub(r"[\x00-\x1f\x7f]", "", base_name)
    base_name = re.sub(r'[<>:"/\\|?*]', "_", base_name)
    base_name = re.sub(r"\s+", " ", base_name).strip().rstrip(".")

    if not base_name or base_name in (".", ".."):
        base_name = f"{fallback_stem}{ext_guess}"

    parsed_path = Path(base_name)
    stem = parsed_path.stem.strip().rstrip(".")
    suffix = parsed_path.suffix.strip().rstrip(".")

    if not stem or stem in (".", ".."):
        stem = fallback_stem
    if stem.upper() in _WINDOWS_RESERVED_NAMES:
        stem = f"_{stem}"
    if len(stem) > 150:
        stem = stem[:150].rstrip(" .") or fallback_stem[:150]

    return f"{stem}{suffix}"


def collect_extractable_attachments(
    parsed: ParsedEmail, eml_stem: str
) -> List[Tuple[str, str, bytes]]:
    """
    Collects all attachments (and optionally embedded emails / inline resources) for saving.
    """
    items: List[Tuple[str, str, bytes]] = []

    for att in parsed.attachments:
        items.append((att.node.filename, att.mime_type, att.payload))

    if EXTRACT_INLINE_RESOURCES:
        for res in parsed.inline_resources:
            items.append((res.node.filename, res.mime_type, res.payload))

    if EXTRACT_EMBEDDED_EMAIL_ATTACHMENTS:
        for idx, (node, child) in enumerate(parsed.embedded_emails, start=1):
            if node.content_type in ("message/rfc822", "message/global") and child.raw_bytes:
                if node.filename:
                    suggested_name = node.filename
                else:
                    subject = str(child.summary_meta.get("subject") or "").strip()
                    if subject and subject != "(Sem assunto)":
                        suggested_name = f"{subject}.eml"
                    else:
                        suggested_name = f"{eml_stem}_mensagem_anexada_{idx}.eml"
                items.append((suggested_name, node.content_type, child.raw_bytes))

            items.extend(collect_extractable_attachments(child, eml_stem))

    return items


def extract_attachments(
    parsed: ParsedEmail,
    eml_path: Path,
    reserved_paths: Optional[Set[Path]] = None,
) -> Tuple[List[Path], int]:
    """Extracts and saves all email attachments into the EML file's source folder."""
    items = collect_extractable_attachments(parsed, eml_path.stem)
    if not items:
        return [], 0

    dest_dir = eml_path.parent
    saved_paths: List[Path] = []
    extract_failures = 0

    for idx, (raw_name, mime_type, payload) in enumerate(items, start=1):
        fallback_stem = f"{eml_path.stem}_anexo_{idx}"
        safe_name = sanitize_attachment_filename(raw_name, fallback_stem, mime_type)
        target_path = get_safe_output_path(dest_dir / safe_name, reserved_paths)
        if reserved_paths is not None:
            reserved_paths.add(target_path)

        existed_before = target_path.exists()
        try:
            target_path.write_bytes(payload)
            saved_paths.append(target_path)
            print(
                f"  [+] Extracted attachment: '{target_path.name}' "
                f"({format_bytes(len(payload))})"
            )
        except Exception as e:
            extract_failures += 1
            print_error(
                f"[-] Error saving attachment '{target_path.name}' from '{eml_path.name}': {e}"
            )
            if not existed_before and target_path.exists():
                try:
                    target_path.unlink()
                except OSError:
                    pass

    return saved_paths, extract_failures


def build_inline_lookup_maps(
    inline_resources: List[AttachmentPart],
    attachments: List[AttachmentPart],
) -> Tuple[Dict[str, AttachmentPart], Dict[str, AttachmentPart]]:
    """Builds Content-ID and Content-Location lookup maps pointing to AttachmentParts."""
    cid_map: Dict[str, AttachmentPart] = {}
    location_map: Dict[str, AttachmentPart] = {}

    for part in [*inline_resources, *attachments]:
        if not part.payload:
            continue
        if not part.data_uri:
            encoded = base64.b64encode(part.payload).decode("ascii")
            part.data_uri = f"data:{part.mime_type};base64,{encoded}"

        if part.node.content_id:
            norm_cid = part.node.content_id.strip().strip("<>").strip()
            if norm_cid:
                cid_map.setdefault(norm_cid.lower(), part)
                cid_map.setdefault(urllib.parse.unquote(norm_cid).lower(), part)

        if part.node.content_location:
            norm_loc = part.node.content_location.strip().strip("<>").strip()
            if norm_loc:
                location_map.setdefault(norm_loc.lower(), part)
                location_map.setdefault(urllib.parse.unquote(norm_loc).lower(), part)

    return cid_map, location_map


def resolve_inline_references(
    html_content: str,
    cid_map: Dict[str, AttachmentPart],
    location_map: Dict[str, AttachmentPart],
) -> str:
    """Replaces cid: and Content-Location references with Base64 data URIs."""
    if not cid_map and not location_map:
        return html_content

    def _lookup_key(raw_ref: str, mapping: Dict[str, AttachmentPart]) -> Optional[AttachmentPart]:
        for candidate in (
            raw_ref,
            html.unescape(raw_ref),
            urllib.parse.unquote(html.unescape(raw_ref)),
        ):
            key = candidate.strip().strip("<>").strip().lower()
            if key in mapping:
                return mapping[key]
        return None

    result = html_content
    if cid_map:
        def _replace_cid(match: re.Match) -> str:
            part = _lookup_key(match.group(1), cid_map)
            if part and part.data_uri:
                part.referenced_in_html = True
                return part.data_uri
            return match.group(0)

        result = _CID_PATTERN.sub(_replace_cid, result)

    if location_map:
        def _replace_attr_loc(match: re.Match) -> str:
            prefix, quote, url_val = match.groups()
            part = _lookup_key(url_val, location_map)
            if part and part.data_uri:
                part.referenced_in_html = True
                return f"{prefix}{quote}{part.data_uri}{quote}"
            return match.group(0)

        def _replace_css_loc(match: re.Match) -> str:
            prefix, url_val, suffix = match.groups()
            part = _lookup_key(url_val, location_map)
            if part and part.data_uri:
                part.referenced_in_html = True
                return f"{prefix}{part.data_uri}{suffix}"
            return match.group(0)

        result = _ATTR_URL_PATTERN.sub(_replace_attr_loc, result)
        result = _CSS_URL_PATTERN.sub(_replace_css_loc, result)

    return result


def _rewrite_css_selector_group(selector_text: str) -> str:
    """Rewrites html/body element selectors in a CSS prelude outside declarations."""
    if not selector_text.strip():
        return selector_text
    rewritten = _CSS_SELECTOR_ROOT_TOKEN.sub(".noterun-eml-body-root", selector_text)
    return _CSS_REDUNDANT_ROOT_PATTERN.sub(".noterun-eml-body-root", rewritten)


def scope_email_css(css_text: str) -> str:
    """
    Safely rewrites `html` and `body` selectors in CSS stylesheets to `.noterun-eml-body-root`,
    respecting CSS comments, string literals, declaration blocks, and conditional @-rules.
    """
    if not css_text:
        return ""

    out: List[str] = []
    n = len(css_text)
    i = 0
    prelude_start = 0
    # Stack tracks block kinds: "decl" for rule declarations, "group" for @media/@supports/etc.
    block_stack: List[str] = []

    def _in_selector_context() -> bool:
        return not block_stack or block_stack[-1] == "group"

    while i < n:
        ch = css_text[i]

        # Skip CSS comments without rewriting their contents
        if ch == "/" and i + 1 < n and css_text[i + 1] == "*":
            end = css_text.find("*/", i + 2)
            end = n if end == -1 else end + 2
            prefix = css_text[prelude_start:i]
            out.append(_rewrite_css_selector_group(prefix) if _in_selector_context() else prefix)
            out.append(css_text[i:end])
            prelude_start = end
            i = end
            continue

        # Skip quoted strings without rewriting their contents
        if ch in ("'", '"'):
            quote = ch
            j = i + 1
            while j < n:
                if css_text[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if css_text[j] == quote:
                    j += 1
                    break
                j += 1
            prefix = css_text[prelude_start:i]
            out.append(_rewrite_css_selector_group(prefix) if _in_selector_context() else prefix)
            out.append(css_text[i:j])
            prelude_start = j
            i = j
            continue

        if ch == "{":
            segment = css_text[prelude_start:i]
            if _in_selector_context():
                stripped_seg = segment.lstrip()
                if stripped_seg.startswith("@"):
                    at_name_match = re.match(r"@([a-zA-Z-]+)", stripped_seg)
                    at_name = at_name_match.group(1).lower() if at_name_match else ""
                    is_group = at_name in (
                        "media",
                        "supports",
                        "layer",
                        "container",
                        "document",
                        "scope",
                    )
                    out.append(segment)
                    block_stack.append("group" if is_group else "decl")
                else:
                    out.append(_rewrite_css_selector_group(segment))
                    block_stack.append("decl")
            else:
                out.append(segment)
                block_stack.append("decl")
            out.append("{")
            prelude_start = i + 1
            i += 1
            continue

        if ch == "}":
            segment = css_text[prelude_start:i]
            out.append(segment)
            out.append("}")
            if block_stack:
                block_stack.pop()
            prelude_start = i + 1
            i += 1
            continue

        if ch == ";" and _in_selector_context():
            # @import / @charset / @namespace rule outside block
            out.append(css_text[prelude_start : i + 1])
            prelude_start = i + 1
            i += 1
            continue

        i += 1

    if prelude_start < n:
        out.append(css_text[prelude_start:])
    return "".join(out)


def _strip_unmatched_closing_template_tags(html_text: str) -> str:
    """Prevents malformed or hostile `</template>` tags from escaping Shadow DOM."""
    depth = 0
    parts: List[str] = []
    last_end = 0
    for match in _TEMPLATE_TAG_PATTERN.finditer(html_text):
        is_closing = bool(match.group(1))
        if not is_closing:
            depth += 1
            continue
        if depth > 0:
            depth -= 1
            continue
        parts.append(html_text[last_end : match.start()])
        last_end = match.end()
    parts.append(html_text[last_end:])
    return "".join(parts)


def _extract_body_wrapper_attrs(attrs_text: str) -> Tuple[str, str]:
    """Converts `<body>` HTML attributes into safe root div class and attributes."""
    classes = ["noterun-eml-body-root"]
    inline_styles: List[str] = []
    extra_attrs: List[str] = []

    for match in _HTML_ATTR_PATTERN.finditer(attrs_text):
        name = match.group(1).lower()
        val = match.group(2) if match.group(2) is not None else (
            match.group(3) if match.group(3) is not None else (match.group(4) or "")
        )
        if name == "class" and val.strip():
            classes.append(val.strip())
        elif name == "style" and val.strip():
            inline_styles.append(val.strip().rstrip(";"))
        elif name == "bgcolor" and val.strip():
            inline_styles.insert(0, f"background-color: {val.strip()}")
        elif name == "text" and val.strip():
            inline_styles.insert(0, f"color: {val.strip()}")
        elif name in ("dir", "lang", "id") and val.strip():
            extra_attrs.append(f'{name}="{html.escape(val.strip(), quote=True)}"')

    class_attr = f'class="{html.escape(" ".join(classes), quote=True)}"'
    if inline_styles:
        style_str = "; ".join(inline_styles) + ";"
        extra_attrs.append(f'style="{html.escape(style_str, quote=True)}"')
    attrs_joined = " ".join([class_attr, *extra_attrs])
    return attrs_joined, ""


def prepare_isolated_html_body(raw_html: str) -> str:
    """
    Sanitizes `<script>` and `<meta http-equiv="refresh">`, scopes `html`/`body` CSS rules,
    and isolates the email HTML inside a Declarative Shadow DOM container.
    """
    cleaned = _SCRIPT_TAG_PATTERN.sub("", raw_html)
    cleaned = _META_REFRESH_PATTERN.sub("", cleaned)

    head_styles_parts: List[str] = []
    head_match = _HEAD_BLOCK_PATTERN.search(cleaned)
    if head_match:
        head_content = head_match.group(1)
        for style_m in _STYLE_TAG_PATTERN.finditer(head_content):
            scoped_css = scope_email_css(style_m.group(1))
            head_styles_parts.append(f"<style>\n{scoped_css}\n</style>")
        for link_m in _LINK_STYLESHEET_PATTERN.finditer(head_content):
            head_styles_parts.append(link_m.group(0))
        cleaned = cleaned[: head_match.start()] + cleaned[head_match.end() :]

    body_attrs_str = 'class="noterun-eml-body-root"'
    body_open = _BODY_OPEN_TAG_PATTERN.search(cleaned)
    if body_open:
        body_attrs_str, _ = _extract_body_wrapper_attrs(body_open.group(1))
        pre_body = cleaned[: body_open.start()]
        for style_m in _STYLE_TAG_PATTERN.finditer(pre_body):
            scoped_css = scope_email_css(style_m.group(1))
            head_styles_parts.append(f"<style>\n{scoped_css}\n</style>")
        body_inner = cleaned[body_open.end() :]
        body_close = _BODY_CLOSE_TAG_PATTERN.search(body_inner)
        if body_close:
            body_inner = body_inner[: body_close.start()] + body_inner[body_close.end() :]
    else:
        body_inner = _HTML_TAG_STRIP_PATTERN.sub("", cleaned)

    body_inner = _STYLE_TAG_PATTERN.sub(
        lambda m: f"<style>\n{scope_email_css(m.group(1))}\n</style>",
        body_inner,
    )
    body_inner = _HTML_TAG_STRIP_PATTERN.sub("", body_inner)

    safe_head_styles = _strip_unmatched_closing_template_tags("\n".join(head_styles_parts))
    safe_body_inner = _strip_unmatched_closing_template_tags(body_inner)

    return (
        '<div class="noterun-eml-body-host">\n'
        '  <template shadowrootmode="open">\n'
        "    <style>\n"
        "      :host { display: block; width: 100%; box-sizing: border-box; "
        "color: #24292f; font-family: 'Segoe UI', Arial, sans-serif; "
        "font-size: 13px; line-height: 1.5; }\n"
        "      .noterun-eml-body-root { box-sizing: border-box; overflow-wrap: break-word; }\n"
        '      img:not([width="1"]):not([height="1"]) { max-width: 100%; height: auto; }\n'
        "      pre { white-space: pre-wrap; word-break: break-word; }\n"
        "    </style>\n"
        f"    {safe_head_styles}\n"
        f"    <div {body_attrs_str}>{safe_body_inner}</div>\n"
        "  </template>\n"
        "</div>\n"
    )


def _esc(text: Any) -> str:
    """HTML-escapes text with quotes escaped."""
    return html.escape(str(text), quote=True)


def _verdict_badge_html(label: str, verdict: str, detail: str = "") -> str:
    """Renders a color-coded authentication status pill."""
    v = verdict.strip().lower()
    if v in _VERDICT_GREEN:
        fg, bg, border = "#1a7f37", "#dafbe1", "#aceebb"
    elif v in _VERDICT_RED:
        fg, bg, border = "#cf222e", "#ffebe9", "#ffcecb"
    elif v in _VERDICT_AMBER:
        fg, bg, border = "#9a6700", "#fff8c5", "#fae17d"
    else:
        fg, bg, border = "#57606a", "#eaeef2", "#d0d7de"

    title_attr = f' title="{_esc(detail)}"' if detail else ""
    text = f"{label}: {verdict.upper()}" if verdict else label
    return (
        f'<span class="noterun-badge" style="color: {fg}; background-color: {bg}; '
        f'border-color: {border};"{title_attr}>{_esc(text)}</span>'
    )


def _render_kv_rows(rows: List[Tuple[str, str]]) -> str:
    """Renders a list of (label, plain_text_value) tuples as table rows."""
    return "\n".join(
        f'<tr class="noterun-row">'
        f'<td class="noterun-kv-label">{_esc(label)}</td>'
        f'<td class="noterun-kv-value noterun-wrap">{_esc(value)}</td>'
        f"</tr>"
        for label, value in rows
    )


def build_header_card_html(parsed: ParsedEmail, is_embedded: bool = False) -> str:
    """Builds the main printed-email summary card preserving `De:` as the first row."""
    meta = parsed.summary_meta
    rows_html_parts: List[str] = []

    def _add_row(label: str, value_html: str) -> None:
        rows_html_parts.append(
            f'<tr class="noterun-row">'
            f'<td class="noterun-kv-label">{_esc(label)}</td>'
            f'<td class="noterun-kv-value noterun-wrap">{value_html}</td>'
            f"</tr>"
        )

    # First row MUST be De: for downstream demand extraction script compatibility.
    if meta.get("from"):
        _add_row("De:", _esc(meta["from"]))

    text_fields = (
        ("Remetente:", meta.get("sender")),
        ("Responder para:", meta.get("reply_to")),
        ("Para:", meta.get("to")),
        ("Cc:", meta.get("cc")),
        ("Cco:", meta.get("bcc")),
        ("Entregue para:", meta.get("delivered_to")),
        ("Caminho de retorno:", meta.get("return_path")),
        ("Data:", meta.get("date")),
        ("Message-ID:", meta.get("message_id")),
        ("Em resposta a:", meta.get("in_reply_to")),
        ("Referências:", meta.get("references")),
        ("Tópico (Thread):", meta.get("thread_topic")),
        ("Prioridade / Importância:", meta.get("priority")),
        ("Reenvio (Resent):", meta.get("resent")),
        ("Lista:", meta.get("list_info")),
        ("Cliente / Mailer:", meta.get("mailer")),
    )
    for label, val in text_fields:
        if val:
            _add_row(label, _esc(val))

    if meta.get("extra_subjects"):
        _add_row(
            "Assuntos adicionais:",
            _esc(" | ".join(str(s) for s in meta["extra_subjects"])),
        )

    badges = meta.get("auth_badges") or []
    if badges:
        badges_html = " ".join(
            _verdict_badge_html(lbl, verdict, detail) for lbl, verdict, detail in badges
        )
        _add_row("Autenticação:", badges_html)

    attachments_summary = meta.get("attachments_summary") or []
    if attachments_summary:
        _add_row(
            f"Anexos ({len(attachments_summary)}):",
            _esc("; ".join(attachments_summary)),
        )

    inline_count = int(meta.get("inline_count") or 0)
    if inline_count:
        inline_size = format_bytes(int(meta.get("inline_total_bytes") or 0))
        _add_row("Recursos embutidos:", _esc(f"{inline_count} ({inline_size})"))

    embedded_subjects = meta.get("embedded_subjects") or []
    if embedded_subjects:
        _add_row(
            f"E-mails anexados ({len(embedded_subjects)}):",
            _esc("; ".join(str(s) for s in embedded_subjects)),
        )

    file_meta = meta.get("file_meta")
    if not is_embedded and isinstance(file_meta, dict):
        file_label = f"{file_meta.get('filename', '')} ({file_meta.get('size_human', '')})"
        _add_row("Arquivo EML:", _esc(file_label))

    subject_text = str(meta.get("subject") or "(Sem assunto)")
    card_class = "noterun-eml-header noterun-eml-header-embedded" if is_embedded else "noterun-eml-header"

    return (
        f'<div class="{card_class}">\n'
        f'  <div class="noterun-eml-subject">{_esc(subject_text)}</div>\n'
        '  <table class="noterun-kv-table">\n'
        f"    {''.join(rows_html_parts)}\n"
        "  </table>\n"
        "</div>\n"
    )


def _render_body_section(parsed: ParsedEmail) -> str:
    """Renders the primary HTML or plain-text email body."""
    if parsed.html_parts:
        cid_map, loc_map = build_inline_lookup_maps(
            parsed.inline_resources, parsed.attachments
        )
        chunks: List[str] = []
        total = len(parsed.html_parts)
        for idx, part in enumerate(parsed.html_parts, start=1):
            if total > 1:
                chunks.append(
                    f'<div class="noterun-part-caption">Parte HTML {idx} de {total} '
                    f'[MIME {_esc(part.node.path)}]</div>'
                )
            resolved = resolve_inline_references(part.text, cid_map, loc_map)
            chunks.append(prepare_isolated_html_body(resolved))
        return '<div class="noterun-body-container">\n' + "\n".join(chunks) + "</div>\n"

    if parsed.plain_parts:
        chunks = []
        total = len(parsed.plain_parts)
        for idx, part in enumerate(parsed.plain_parts, start=1):
            if total > 1:
                chunks.append(
                    f'<div class="noterun-part-caption">Parte Texto {idx} de {total} '
                    f'[MIME {_esc(part.node.path)}]</div>'
                )
            chunks.append(f'<div class="noterun-eml-plain">{_esc(part.text)}</div>')
        return '<div class="noterun-body-container">\n' + "\n".join(chunks) + "</div>\n"

    if parsed.special_parts or parsed.embedded_emails:
        return (
            '<div class="noterun-empty-note">'
            "<em>(Mensagem sem corpo HTML ou texto simples dedicado; verifique as seções abaixo.)</em>"
            "</div>\n"
        )

    return '<div class="noterun-empty-note"><em>(Sem conteúdo)</em></div>\n'


def _render_plain_alternative_section(parsed: ParsedEmail) -> str:
    """Renders plain-text parts when an HTML body was also present."""
    if not INCLUDE_PLAIN_TEXT_ALTERNATIVE or not parsed.html_parts or not parsed.plain_parts:
        return ""

    blocks: List[str] = []
    for idx, part in enumerate(parsed.plain_parts, start=1):
        charset = next(
            (v for k, v in part.node.content_type_params if k.lower() == "charset"),
            "não informado",
        )
        meta_line = (
            f"Parte {idx} • MIME {part.node.path} • Charset: {charset} • "
            f"Codificação: {part.node.transfer_encoding or 'não informada'} • "
            f"Tamanho: {format_bytes(part.node.size_bytes)}"
        )
        blocks.append(
            '<div class="noterun-subblock">'
            f'<div class="noterun-part-caption">{_esc(meta_line)}</div>'
            f'<pre class="noterun-code-block">{_esc(part.text)}</pre>'
            "</div>"
        )

    return (
        '<section class="noterun-section">\n'
        '  <h2 class="noterun-section-title">Conteúdo Alternativo — Texto Simples (text/plain)</h2>\n'
        f"  {''.join(blocks)}\n"
        "</section>\n"
    )


def _render_special_parts_section(parsed: ParsedEmail) -> str:
    """Renders calendar invites, DSN/MDN reports, vCards, and rfc822-headers parts."""
    if not INCLUDE_SPECIAL_PARTS or not parsed.special_parts:
        return ""

    items_html: List[str] = []
    for sp in parsed.special_parts:
        meta = (
            f"MIME {sp.node.path} • {sp.node.content_type} • "
            f"{format_bytes(sp.node.size_bytes)}"
        )
        if sp.node.sha256:
            meta += f" • SHA-256: {sp.node.sha256}"

        blocks_html = ""
        for b_idx, rows in enumerate(sp.blocks, start=1):
            caption = (
                f'<div class="noterun-part-caption">Bloco {b_idx}</div>'
                if len(sp.blocks) > 1
                else ""
            )
            blocks_html += (
                f"{caption}"
                '<table class="noterun-kv-table noterun-bordered-table">'
                f"{_render_kv_rows(rows)}"
                "</table>"
            )

        raw_html = (
            f'<div class="noterun-part-caption">Conteúdo Bruto Decodificado</div>'
            f'<pre class="noterun-code-block">{_esc(sp.raw_text)}</pre>'
            if sp.raw_text.strip()
            else ""
        )

        items_html.append(
            '<div class="noterun-subblock">'
            f'<h3 class="noterun-subsection-title">{_esc(sp.title)}</h3>'
            f'<div class="noterun-meta-line">{_esc(meta)}</div>'
            f"{blocks_html}"
            f"{raw_html}"
            "</div>"
        )

    return (
        '<section class="noterun-section">\n'
        '  <h2 class="noterun-section-title">Partes Especiais (Calendário, Relatórios de Entrega/Leitura, vCard)</h2>\n'
        f"  {''.join(items_html)}\n"
        "</section>\n"
    )


def _render_embedded_emails_section(parsed: ParsedEmail) -> str:
    """Renders nested RFC 822 / .eml messages recursively."""
    if not INCLUDE_EMBEDDED_MESSAGES or (
        not parsed.embedded_emails and not parsed.embedded_depth_truncated
    ):
        return ""

    blocks: List[str] = []
    for idx, (node, child) in enumerate(parsed.embedded_emails, start=1):
        subj = child.summary_meta.get("subject", "(Sem assunto)")
        label = (
            f"Mensagem Anexada {idx} [MIME {node.path}"
            + (f" • {node.filename}" if node.filename else "")
            + f"] — {subj}"
        )
        blocks.append(
            '<div class="noterun-embedded-frame">'
            f'<div class="noterun-embedded-banner">{_esc(label)}</div>'
            f"{render_parsed_email_html(child, is_embedded=True)}"
            "</div>"
        )

    for node in parsed.embedded_depth_truncated:
        blocks.append(
            '<div class="noterun-empty-note">'
            f"Mensagem anexada em MIME {_esc(node.path)} atingiu o limite máximo de profundidade "
            f"({MAX_EMBEDDED_EMAIL_DEPTH}) e não foi expandida recursivamente."
            "</div>"
        )

    return (
        '<section class="noterun-section">\n'
        '  <h2 class="noterun-section-title">Mensagens Anexadas (message/rfc822 / .eml)</h2>\n'
        f"  {''.join(blocks)}\n"
        "</section>\n"
    )


def _format_params_str(params: List[Tuple[str, str]]) -> str:
    """Formats MIME parameters list cleanly."""
    return "; ".join(f"{k}={v}" for k, v in params)


def _render_attachment_preview_card(item: AttachmentPart, title: str) -> str:
    """Renders deep preview content for an attachment or unreferenced inline resource."""
    parts: List[str] = []
    meta_pieces = [
        f"MIME {item.node.path}",
        item.mime_type,
        format_bytes(item.node.size_bytes),
    ]
    if item.image_dimensions:
        meta_pieces.append(f"{item.image_dimensions[0]}×{item.image_dimensions[1]} px")
    if item.node.sha256:
        meta_pieces.append(f"SHA-256: {item.node.sha256}")

    parts.append(
        '<div class="noterun-preview-header">'
        f'<div class="noterun-preview-title">{_esc(title)}</div>'
        f'<div class="noterun-meta-line">{_esc(" • ".join(meta_pieces))}</div>'
        "</div>"
    )

    if item.data_uri and (
        item.mime_type.startswith("image/")
        or Path(item.node.filename or "").suffix.lower() in _IMAGE_EXTENSIONS
    ):
        parts.append(
            '<div class="noterun-image-preview-wrap">'
            f'<img class="noterun-image-preview" src="{_esc(item.data_uri)}" alt="{_esc(title)}">'
            "</div>"
        )

    certs = item.extra_info.get("smime_certs")
    if certs:
        for c_idx, cert in enumerate(certs, start=1):
            rows = [
                ("Titular (Subject):", cert.get("subject", "")),
                ("Emissor (Issuer):", cert.get("issuer", "")),
                ("Número de Série (Hex):", cert.get("serial", "")),
                ("Válido de:", cert.get("not_before", "")),
                ("Válido até:", cert.get("not_after", "")),
                ("Impressão Digital SHA-256:", cert.get("sha256", "")),
            ]
            if cert.get("sans"):
                rows.append(("Nomes Alternativos (SAN):", cert["sans"]))
            parts.append(
                f'<div class="noterun-part-caption">Certificado S/MIME {c_idx}</div>'
                '<table class="noterun-kv-table noterun-bordered-table">'
                f"{_render_kv_rows(rows)}"
                "</table>"
            )

    pdf_info = item.extra_info.get("pdf_info")
    if pdf_info:
        pdf_rows: List[Tuple[str, str]] = [
            ("Criptografado:", "Sim" if pdf_info.get("is_encrypted") else "Não")
        ]
        if pdf_info.get("page_count") is not None:
            pdf_rows.append(("Número de Páginas:", str(pdf_info["page_count"])))
        for k, v in pdf_info.get("metadata", []):
            pdf_rows.append((f"{k}:", v))
        parts.append(
            '<div class="noterun-part-caption">Metadados do PDF Anexo</div>'
            '<table class="noterun-kv-table noterun-bordered-table">'
            f"{_render_kv_rows(pdf_rows)}"
            "</table>"
        )

    zip_info = item.extra_info.get("zip_info")
    if zip_info:
        zip_rows_html = []
        for entry in zip_info.get("entries", []):
            flags = []
            if entry["is_dir"]:
                flags.append("Diretório")
            if entry["is_encrypted"]:
                flags.append("Criptografado")
            zip_rows_html.append(
                '<tr class="noterun-row">'
                f'<td class="noterun-wrap noterun-mono">{_esc(entry["filename"])}</td>'
                f'<td>{_esc(format_bytes(entry["file_size"]))}</td>'
                f'<td>{_esc(format_bytes(entry["compress_size"]))}</td>'
                f'<td>{_esc(entry["modified"])}</td>'
                f'<td>{_esc(", ".join(flags) if flags else "Normal")}</td>'
                "</tr>"
            )
        trunc_note = (
            f'<div class="noterun-meta-line">Exibindo {len(zip_info["entries"])} de '
            f'{zip_info["total_entries"]} itens no arquivo ZIP.</div>'
            if zip_info.get("truncated")
            else ""
        )
        parts.append(
            f'<div class="noterun-part-caption">Conteúdo do Arquivo ZIP ({zip_info["total_entries"]} entradas)</div>'
            f"{trunc_note}"
            '<table class="noterun-data-table">'
            "<colgroup>"
            '<col style="width: 38%;"><col style="width: 18%;"><col style="width: 18%;">'
            '<col style="width: 16%;"><col style="width: 10%;">'
            "</colgroup>"
            "<thead><tr>"
            "<th>Caminho Interno</th><th>Original</th><th>Compactado</th><th>Modificado</th><th>Flag</th>"
            "</tr></thead>"
            f"<tbody>{''.join(zip_rows_html)}</tbody>"
            "</table>"
        )

    text_preview = item.extra_info.get("text_preview")
    if text_preview:
        caption = "Conteúdo de Texto"
        if text_preview.get("truncated"):
            caption += (
                f" (truncado em {format_int_ptbr(MAX_TEXT_PREVIEW_CHARS)} de "
                f"{format_int_ptbr(text_preview['total_chars'])} caracteres)"
            )
        parts.append(
            f'<div class="noterun-part-caption">{_esc(caption)}</div>'
            f'<pre class="noterun-code-block">{_esc(text_preview["text"])}</pre>'
        )

    return '<div class="noterun-subblock">' + "\n".join(parts) + "</div>\n"


def _render_attachments_section(parsed: ParsedEmail) -> str:
    """Renders Attachment & Inline Resource inventories plus deep attachment previews."""
    if not INCLUDE_ATTACHMENTS_DETAILS or (
        not parsed.attachments and not parsed.inline_resources
    ):
        return ""

    blocks: List[str] = []

    if parsed.attachments:
        rows_html: List[str] = []
        for idx, att in enumerate(parsed.attachments, start=1):
            name = att.node.filename or f"(sem nome — {att.mime_type})"
            disp_parts = [att.node.disposition or "não especificada"]
            disp_p = _format_params_str(att.node.disposition_params)
            if disp_p:
                disp_parts.append(disp_p)
            mime_extra = f"{att.mime_type}\n{att.node.transfer_encoding or '—'}"
            if att.image_dimensions:
                mime_extra += f"\n{att.image_dimensions[0]}×{att.image_dimensions[1]} px"
            rows_html.append(
                '<tr class="noterun-row">'
                f"<td>{idx}</td>"
                f'<td class="noterun-wrap"><strong>{_esc(name)}</strong><br>'
                f'<span class="noterun-muted">MIME {_esc(att.node.path)}</span></td>'
                f'<td class="noterun-wrap noterun-mono">{_esc(mime_extra).replace(chr(10), "<br>")}</td>'
                f'<td class="noterun-wrap">{_esc(" | ".join(disp_parts))}</td>'
                f'<td class="noterun-wrap">{_esc(format_bytes(att.node.size_bytes))}</td>'
                f'<td class="noterun-wrap noterun-mono noterun-small">{_esc(att.node.sha256 or "—")}</td>'
                "</tr>"
            )
        blocks.append(
            f'<h3 class="noterun-subsection-title">Anexos ({len(parsed.attachments)})</h3>'
            '<table class="noterun-data-table">'
            "<colgroup>"
            '<col style="width: 5%;"><col style="width: 24%;"><col style="width: 17%;">'
            '<col style="width: 18%;"><col style="width: 14%;"><col style="width: 22%;">'
            "</colgroup>"
            "<thead><tr>"
            "<th>#</th><th>Arquivo</th><th>MIME / Codif.</th>"
            "<th>Disposição / Parâmetros</th><th>Tamanho</th><th>SHA-256</th>"
            "</tr></thead>"
            f"<tbody>{''.join(rows_html)}</tbody>"
            "</table>"
        )

    if parsed.inline_resources:
        rows_html = []
        for idx, res in enumerate(parsed.inline_resources, start=1):
            thumb = (
                f'<img class="noterun-thumb" src="{_esc(res.data_uri)}" alt="thumb">'
                if res.data_uri and res.mime_type.startswith("image/")
                else '<span class="noterun-muted">—</span>'
            )
            ident_parts = []
            if res.node.filename:
                ident_parts.append(res.node.filename)
            if res.node.content_id:
                ident_parts.append(f"CID: {res.node.content_id}")
            if res.node.content_location:
                ident_parts.append(f"Loc: {res.node.content_location}")
            ident_parts.append(f"MIME {res.node.path}")
            used_text = "Sim" if res.referenced_in_html else "Não referenciado"
            mime_extra = f"{res.mime_type}\n{res.node.transfer_encoding or '—'}"
            if res.image_dimensions:
                mime_extra += f"\n{res.image_dimensions[0]}×{res.image_dimensions[1]} px"
            rows_html.append(
                '<tr class="noterun-row">'
                f"<td>{idx}</td>"
                f'<td class="noterun-center">{thumb}</td>'
                f'<td class="noterun-wrap">{_esc(chr(10).join(ident_parts)).replace(chr(10), "<br>")}</td>'
                f'<td class="noterun-wrap noterun-mono">{_esc(mime_extra).replace(chr(10), "<br>")}</td>'
                f"<td>{_esc(used_text)}</td>"
                f'<td class="noterun-wrap">{_esc(format_bytes(res.node.size_bytes))}</td>'
                f'<td class="noterun-wrap noterun-mono noterun-small">{_esc(res.node.sha256 or "—")}</td>'
                "</tr>"
            )
        blocks.append(
            f'<h3 class="noterun-subsection-title">Recursos Embutidos / Inline ({len(parsed.inline_resources)})</h3>'
            '<table class="noterun-data-table">'
            "<colgroup>"
            '<col style="width: 4%;"><col style="width: 10%;"><col style="width: 24%;">'
            '<col style="width: 15%;"><col style="width: 11%;"><col style="width: 14%;"><col style="width: 22%;">'
            "</colgroup>"
            "<thead><tr>"
            "<th>#</th><th>Mini</th><th>Identificação / Content-ID</th>"
            "<th>MIME / Codif.</th><th>No HTML</th><th>Tamanho</th><th>SHA-256</th>"
            "</tr></thead>"
            f"<tbody>{''.join(rows_html)}</tbody>"
            "</table>"
        )

    if INCLUDE_ATTACHMENT_PREVIEWS:
        preview_cards: List[str] = []
        for idx, att in enumerate(parsed.attachments, start=1):
            has_preview = bool(
                (att.data_uri and (att.mime_type.startswith("image/") or Path(att.node.filename or "").suffix.lower() in _IMAGE_EXTENSIONS))
                or att.extra_info.get("text_preview")
                or att.extra_info.get("zip_info")
                or att.extra_info.get("pdf_info")
                or att.extra_info.get("smime_certs")
            )
            if has_preview:
                label = att.node.filename or f"Anexo {idx} ({att.mime_type})"
                preview_cards.append(_render_attachment_preview_card(att, f"Anexo {idx}: {label}"))

        for idx, res in enumerate(parsed.inline_resources, start=1):
            if res.referenced_in_html:
                continue
            has_preview = bool(
                (res.data_uri and (res.mime_type.startswith("image/") or Path(res.node.filename or "").suffix.lower() in _IMAGE_EXTENSIONS))
                or res.extra_info.get("text_preview")
                or res.extra_info.get("zip_info")
                or res.extra_info.get("pdf_info")
            )
            if has_preview:
                label = res.node.filename or res.node.content_id or f"Recurso Inline {idx}"
                preview_cards.append(
                    _render_attachment_preview_card(
                        res, f"Recurso Embutido Não Referenciado {idx}: {label}"
                    )
                )

        if preview_cards:
            blocks.append(
                '<h3 class="noterun-subsection-title">Conteúdo e Pré-visualização de Anexos / Recursos</h3>'
                + "".join(preview_cards)
            )

    return (
        '<section class="noterun-section">\n'
        '  <h2 class="noterun-section-title">Anexos e Recursos Embutidos</h2>\n'
        f"  {''.join(blocks)}\n"
        "</section>\n"
    )


def _render_delivery_trace_section(parsed: ParsedEmail) -> str:
    """Renders SPF/DKIM/DMARC/ARC details, security headers, and Received hops."""
    if not INCLUDE_DELIVERY_TRACE:
        return ""

    auth = parsed.auth_info
    hops = parsed.received_hops
    has_auth = bool(
        auth.get("auth_results")
        or auth.get("received_spf")
        or auth.get("dkim_signatures")
        or auth.get("arc_items")
        or auth.get("security_headers")
    )
    if not has_auth and not hops:
        return ""

    blocks: List[str] = []

    if has_auth:
        auth_rows: List[str] = []
        for item in auth.get("auth_results", []):
            auth_rows.append(
                '<tr class="noterun-row">'
                f'<td>{_esc(item["source"])}</td>'
                f'<td>{_verdict_badge_html(item["method"], item["verdict"])}</td>'
                f'<td class="noterun-wrap noterun-mono">{_esc(item["details"] or "—")}</td>'
                "</tr>"
            )
        for spf in auth.get("received_spf", []):
            auth_rows.append(
                '<tr class="noterun-row">'
                "<td>Received-SPF</td>"
                f'<td>{_verdict_badge_html("SPF", spf["verdict"])}</td>'
                f'<td class="noterun-wrap noterun-mono">{_esc(spf["raw"])}</td>'
                "</tr>"
            )
        for dkim in auth.get("dkim_signatures", []):
            details = (
                f"d={dkim['domain'] or '—'}; s={dkim['selector'] or '—'}; "
                f"a={dkim['algorithm'] or '—'}; c={dkim['canonicalization'] or '—'}"
            )
            if dkim["timestamp"]:
                details += f"; t={dkim['timestamp']}"
            if dkim["signed_headers"]:
                details += f"; h={dkim['signed_headers']}"
            auth_rows.append(
                '<tr class="noterun-row">'
                "<td>DKIM-Signature</td>"
                f'<td>{_verdict_badge_html("DKIM", "assinatura")}</td>'
                f'<td class="noterun-wrap noterun-mono">{_esc(details)}</td>'
                "</tr>"
            )
        for arc in auth.get("arc_items", []):
            details = (
                f"i={arc['instance'] or '—'}; cv={arc['cv'] or '—'}; "
                f"d={arc['domain'] or '—'}; s={arc['selector'] or '—'}"
            )
            auth_rows.append(
                '<tr class="noterun-row">'
                f'<td>{_esc(arc["header"])}</td>'
                f'<td>{_verdict_badge_html("ARC", arc["cv"] or "info")}</td>'
                f'<td class="noterun-wrap noterun-mono">{_esc(details)}</td>'
                "</tr>"
            )
        for sec_name, sec_val in auth.get("security_headers", []):
            auth_rows.append(
                '<tr class="noterun-row">'
                f'<td class="noterun-wrap">{_esc(sec_name)}</td>'
                f'<td>{_verdict_badge_html("SEG", "info")}</td>'
                f'<td class="noterun-wrap noterun-mono">{_esc(sec_val)}</td>'
                "</tr>"
            )

        blocks.append(
            '<h3 class="noterun-subsection-title">Autenticação e Cabeçalhos de Segurança</h3>'
            '<table class="noterun-data-table">'
            "<colgroup>"
            '<col style="width: 24%;"><col style="width: 18%;"><col style="width: 58%;">'
            "</colgroup>"
            "<thead><tr><th>Fonte</th><th>Resultado</th><th>Detalhes</th></tr></thead>"
            f"<tbody>{''.join(auth_rows)}</tbody>"
            "</table>"
        )

    if hops:
        hop_rows: List[str] = []
        for hop in hops:
            hop_rows.append(
                '<tr class="noterun-row">'
                f"<td>{hop['hop']}</td>"
                f"<td>#{hop['header_index']}</td>"
                f'<td class="noterun-wrap noterun-mono">{_esc(hop["from_host"] or "—")}</td>'
                f'<td class="noterun-wrap noterun-mono">{_esc(hop["by_host"] or "—")}</td>'
                f'<td class="noterun-wrap">{_esc(hop["protocol"] or "—")}</td>'
                f'<td class="noterun-wrap">{_esc(hop["formatted_time"] or "—")}</td>'
                f'<td class="noterun-wrap">{_esc(hop["delay_str"])}</td>'
                "</tr>"
            )
        blocks.append(
            f'<h3 class="noterun-subsection-title">Rota de Entrega — Saltos Received ({len(hops)} em ordem cronológica)</h3>'
            '<table class="noterun-data-table">'
            "<colgroup>"
            '<col style="width: 5%;"><col style="width: 6%;"><col style="width: 21%;">'
            '<col style="width: 21%;"><col style="width: 12%;"><col style="width: 21%;"><col style="width: 14%;">'
            "</colgroup>"
            "<thead><tr>"
            "<th>Salto</th><th>Cab.</th><th>De (from)</th><th>Por (by)</th>"
            "<th>Protocolo</th><th>Data / Hora</th><th>Atraso</th>"
            "</tr></thead>"
            f"<tbody>{''.join(hop_rows)}</tbody>"
            "</table>"
        )

    return (
        '<section class="noterun-section">\n'
        '  <h2 class="noterun-section-title">Autenticação, Segurança e Rota de Entrega</h2>\n'
        f"  {''.join(blocks)}\n"
        "</section>\n"
    )


def _render_file_and_mime_section(
    parsed: ParsedEmail, is_embedded: bool = False
) -> str:
    """Renders raw EML file metadata and the full recursive MIME node structure."""
    show_file = INCLUDE_FILE_METADATA and not is_embedded and isinstance(parsed.file_meta, dict)
    show_mime = INCLUDE_MIME_STRUCTURE and bool(parsed.mime_nodes)
    if not show_file and not show_mime:
        return ""

    blocks: List[str] = []

    if show_file and parsed.file_meta:
        fm = parsed.file_meta
        file_rows: List[Tuple[str, str]] = [
            ("Nome do Arquivo:", str(fm.get("filename", ""))),
            ("Caminho Completo:", str(fm.get("full_path", ""))),
            ("Tamanho do Arquivo EML:", str(fm.get("size_human", ""))),
            ("SHA-256 do Arquivo EML:", str(fm.get("sha256", ""))),
            ("Data/Hora da Conversão:", str(fm.get("converted_at", ""))),
            ("Contagem de Cabeçalhos:", str(len(parsed.headers))),
            ("Partes MIME Totais:", str(len(parsed.mime_nodes))),
            (
                "Composição:",
                f"{len(parsed.html_parts)} corpo(s) HTML, "
                f"{len(parsed.plain_parts)} corpo(s) texto, "
                f"{len(parsed.special_parts)} parte(s) especial(is), "
                f"{len(parsed.attachments)} anexo(s), "
                f"{len(parsed.inline_resources)} recurso(s) embutido(s), "
                f"{len(parsed.embedded_emails)} e-mail(s) anexado(s)",
            ),
        ]
        if parsed.unixfrom:
            file_rows.append(("Linha Envelope Mbox (From ):", parsed.unixfrom))
        if parsed.defects:
            file_rows.append(("Defeitos de Análise (Parser):", "; ".join(parsed.defects)))

        blocks.append(
            '<h3 class="noterun-subsection-title">Metadados do Arquivo EML</h3>'
            '<table class="noterun-kv-table noterun-bordered-table">'
            f"{_render_kv_rows(file_rows)}"
            "</table>"
        )

    if show_mime:
        node_cards: List[str] = []
        for node in parsed.mime_nodes:
            indent_px = node.depth * 14
            ct_params = _format_params_str(node.content_type_params)
            disp_params = _format_params_str(node.disposition_params)

            node_rows: List[Tuple[str, str]] = [
                ("Content-Type:", f"{node.content_type}" + (f" ({ct_params})" if ct_params else "")),
            ]
            if node.disposition or disp_params:
                node_rows.append(
                    ("Content-Disposition:", f"{node.disposition or '—'}" + (f" ({disp_params})" if disp_params else ""))
                )
            if node.filename:
                node_rows.append(("Nome do Arquivo:", node.filename))
            if node.transfer_encoding:
                node_rows.append(("Transfer-Encoding:", node.transfer_encoding))
            if node.content_id:
                node_rows.append(("Content-ID:", node.content_id))
            if node.content_location:
                node_rows.append(("Content-Location:", node.content_location))
            if node.content_description:
                node_rows.append(("Content-Description:", node.content_description))
            if node.content_language:
                node_rows.append(("Content-Language:", node.content_language))
            if not node.is_multipart:
                node_rows.append(("Tamanho do Payload:", format_bytes(node.size_bytes)))
                if node.sha256:
                    node_rows.append(("SHA-256 do Payload:", node.sha256))
            if node.preamble:
                node_rows.append(("Preâmbulo MIME:", node.preamble))
            if node.epilogue:
                node_rows.append(("Epílogo MIME:", node.epilogue))
            if node.defects:
                node_rows.append(("Defeitos MIME:", "; ".join(node.defects)))

            part_headers_html = ""
            if node.headers:
                hdr_lines = "\n".join(f"{k}: {v}" for k, v in node.headers)
                part_headers_html = (
                    '<div class="noterun-part-caption">Cabeçalhos da Parte MIME</div>'
                    f'<pre class="noterun-code-block noterun-small">{_esc(hdr_lines)}</pre>'
                )

            node_cards.append(
                f'<div class="noterun-mime-node" style="margin-left: {indent_px}px;">'
                '<div class="noterun-mime-node-header">'
                f'<span class="noterun-mime-path">Parte {_esc(node.path)}</span>'
                f'<span class="noterun-role-pill">{_esc(node.role or "Parte MIME")}</span>'
                f'<span class="noterun-mono noterun-small">{_esc(node.content_type)}</span>'
                "</div>"
                '<table class="noterun-kv-table">'
                f"{_render_kv_rows(node_rows)}"
                "</table>"
                f"{part_headers_html}"
                "</div>"
            )

        blocks.append(
            f'<h3 class="noterun-subsection-title">Árvore e Estrutura MIME ({len(parsed.mime_nodes)} nós)</h3>'
            + "".join(node_cards)
        )

    return (
        '<section class="noterun-section">\n'
        '  <h2 class="noterun-section-title">Metadados do Arquivo e Estrutura MIME Completa</h2>\n'
        f"  {''.join(blocks)}\n"
        "</section>\n"
    )


def _render_all_headers_section(parsed: ParsedEmail) -> str:
    """Renders 100% of message headers in original EML order."""
    if not INCLUDE_ALL_HEADERS or not parsed.headers:
        return ""

    rows_html = []
    for idx, (name, val) in enumerate(parsed.headers, start=1):
        rows_html.append(
            '<tr class="noterun-row">'
            f"<td>{idx}</td>"
            f'<td class="noterun-wrap noterun-mono"><strong>{_esc(name)}</strong></td>'
            f'<td class="noterun-wrap noterun-mono">{_esc(val)}</td>'
            "</tr>"
        )

    return (
        '<section class="noterun-section">\n'
        f'  <h2 class="noterun-section-title">Todos os Cabeçalhos do E-mail ({len(parsed.headers)} entradas em ordem original)</h2>\n'
        '  <table class="noterun-data-table">\n'
        "    <colgroup>"
        '<col style="width: 6%;"><col style="width: 28%;"><col style="width: 66%;">'
        "</colgroup>\n"
        "    <thead><tr><th>#</th><th>Cabeçalho</th><th>Valor</th></tr></thead>\n"
        f"    <tbody>{''.join(rows_html)}</tbody>\n"
        "  </table>\n"
        "</section>\n"
    )


def render_parsed_email_html(parsed: ParsedEmail, is_embedded: bool = False) -> str:
    """Renders all sections of a ParsedEmail into outer HTML markup."""
    sections = [
        build_header_card_html(parsed, is_embedded=is_embedded),
        _render_body_section(parsed),
        _render_plain_alternative_section(parsed),
        _render_special_parts_section(parsed),
        _render_embedded_emails_section(parsed),
        _render_attachments_section(parsed),
        _render_delivery_trace_section(parsed),
        _render_file_and_mime_section(parsed, is_embedded=is_embedded),
        _render_all_headers_section(parsed),
    ]
    return "\n".join(part for part in sections if part)


_DOCUMENT_CSS = """
body.noterun-doc {
    margin: 0;
    padding: 0;
    background-color: #ffffff;
    color: #24292f;
    font-family: 'Segoe UI', Arial, sans-serif;
    font-size: 12px;
    line-height: 1.45;
}
.noterun-eml-header {
    font-family: 'Segoe UI', Arial, sans-serif;
    font-size: 12.5px;
    line-height: 1.45;
    color: #24292f;
    background-color: #f6f8fa;
    border: 1px solid #d0d7de;
    border-radius: 6px;
    padding: 12px 16px;
    margin: 0 0 18px 0;
    box-sizing: border-box;
}
.noterun-eml-header-embedded {
    background-color: #ffffff;
    margin-bottom: 12px;
}
.noterun-eml-subject {
    font-size: 15px;
    font-weight: 700;
    color: #1f2328;
    margin: 0 0 8px 0;
    padding-bottom: 8px;
    border-bottom: 1px solid #d8dee4;
    overflow-wrap: anywhere;
    word-break: break-word;
}
.noterun-kv-table {
    border-collapse: collapse;
    width: 100%;
    font-size: 11.5px;
}
.noterun-bordered-table td {
    border: 1px solid #d8dee4;
    padding: 4px 8px;
}
.noterun-kv-label {
    padding: 3px 10px 3px 0;
    font-weight: 600;
    color: #57606a;
    white-space: nowrap;
    vertical-align: top;
    width: 1%;
}
.noterun-kv-value {
    padding: 3px 0;
    color: #24292f;
    vertical-align: top;
}
.noterun-wrap {
    overflow-wrap: anywhere;
    word-break: break-word;
}
.noterun-mono {
    font-family: Consolas, 'Courier New', monospace;
    font-size: 10.5px;
}
.noterun-small {
    font-size: 10px;
}
.noterun-muted {
    color: #57606a;
}
.noterun-center {
    text-align: center;
}
.noterun-badge {
    display: inline-block;
    padding: 1px 7px;
    border: 1px solid #d0d7de;
    border-radius: 12px;
    font-size: 10.5px;
    font-weight: 600;
    margin: 1px 4px 1px 0;
    white-space: nowrap;
}
.noterun-body-container {
    margin: 0 0 18px 0;
}
.noterun-eml-plain {
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    word-break: break-word;
    font-family: 'Segoe UI', Arial, sans-serif;
    font-size: 13px;
    line-height: 1.5;
    color: #24292f;
}
.noterun-empty-note {
    padding: 10px 12px;
    background-color: #f6f8fa;
    border: 1px dashed #d0d7de;
    border-radius: 6px;
    color: #57606a;
    margin-bottom: 16px;
}
.noterun-section {
    margin: 22px 0 0 0;
    padding-top: 14px;
    border-top: 2px solid #d0d7de;
}
.noterun-section-title {
    font-size: 14px;
    font-weight: 700;
    color: #1f2328;
    margin: 0 0 10px 0;
    padding: 6px 10px;
    background-color: #f6f8fa;
    border-left: 4px solid #0969da;
    border-radius: 0 4px 4px 0;
    break-after: avoid;
    page-break-after: avoid;
}
.noterun-subsection-title {
    font-size: 12.5px;
    font-weight: 700;
    color: #24292f;
    margin: 14px 0 6px 0;
    break-after: avoid;
    page-break-after: avoid;
}
.noterun-part-caption {
    font-size: 11px;
    font-weight: 600;
    color: #57606a;
    margin: 8px 0 4px 0;
    break-after: avoid;
    page-break-after: avoid;
}
.noterun-meta-line {
    font-size: 10.5px;
    color: #57606a;
    margin-bottom: 6px;
    overflow-wrap: anywhere;
    word-break: break-word;
}
.noterun-subblock {
    margin-bottom: 12px;
    padding: 8px 10px;
    border: 1px solid #d8dee4;
    border-radius: 6px;
    background-color: #ffffff;
}
.noterun-code-block {
    margin: 4px 0 0 0;
    padding: 8px 10px;
    background-color: #f6f8fa;
    border: 1px solid #d8dee4;
    border-radius: 4px;
    font-family: Consolas, 'Courier New', monospace;
    font-size: 10.5px;
    line-height: 1.4;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    word-break: break-word;
    color: #1f2328;
}
.noterun-data-table {
    border-collapse: collapse;
    table-layout: fixed;
    width: 100%;
    font-size: 11px;
    margin-bottom: 12px;
}
.noterun-data-table thead {
    display: table-header-group;
}
.noterun-data-table th {
    background-color: #f6f8fa;
    color: #1f2328;
    font-weight: 600;
    text-align: left;
    border: 1px solid #d0d7de;
    padding: 5px 6px;
    vertical-align: top;
}
.noterun-data-table td {
    border: 1px solid #d8dee4;
    padding: 5px 6px;
    vertical-align: top;
}
.noterun-row {
    break-inside: avoid;
    page-break-inside: avoid;
}
.noterun-thumb {
    max-width: 48px;
    max-height: 48px;
    border: 1px solid #d0d7de;
    border-radius: 3px;
    display: block;
    margin: 0 auto;
}
.noterun-preview-header {
    break-inside: avoid;
    page-break-inside: avoid;
    break-after: avoid;
    page-break-after: avoid;
}
.noterun-preview-title {
    font-size: 12px;
    font-weight: 700;
    color: #1f2328;
    overflow-wrap: anywhere;
    word-break: break-word;
}
.noterun-image-preview-wrap {
    margin-top: 6px;
    text-align: center;
    background-color: #f6f8fa;
    border: 1px solid #d8dee4;
    border-radius: 4px;
    padding: 8px;
}
.noterun-image-preview {
    max-width: 100%;
    max-height: 750px;
    height: auto;
    display: inline-block;
}
.noterun-embedded-frame {
    border: 2px solid #8c959f;
    border-radius: 8px;
    padding: 12px;
    margin-bottom: 16px;
    background-color: #fafbfc;
}
.noterun-embedded-banner {
    font-size: 12px;
    font-weight: 700;
    color: #0969da;
    background-color: #ddf4ff;
    border: 1px solid #54aeff66;
    border-radius: 4px;
    padding: 6px 10px;
    margin-bottom: 10px;
    overflow-wrap: anywhere;
    word-break: break-word;
    break-after: avoid;
    page-break-after: avoid;
}
.noterun-mime-node {
    border: 1px solid #d0d7de;
    border-left: 3px solid #57606a;
    border-radius: 4px;
    padding: 6px 10px;
    margin-bottom: 8px;
    background-color: #ffffff;
}
.noterun-mime-node-header {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
    margin-bottom: 4px;
    padding-bottom: 4px;
    border-bottom: 1px solid #eaeef2;
    break-after: avoid;
    page-break-after: avoid;
}
.noterun-mime-path {
    font-weight: 700;
    color: #1f2328;
}
.noterun-role-pill {
    font-size: 10px;
    font-weight: 600;
    padding: 1px 6px;
    border-radius: 10px;
    background-color: #eaeef2;
    color: #24292f;
}
"""


def compose_full_document_html(parsed: ParsedEmail) -> str:
    """Wraps all rendered sections of a ParsedEmail in a complete HTML5 document."""
    body_markup = render_parsed_email_html(parsed, is_embedded=False)
    return (
        "<!DOCTYPE html>\n"
        '<html lang="pt-BR">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        f"<style>\n{_DOCUMENT_CSS}\n</style>\n"
        "</head>\n"
        '<body class="noterun-doc">\n'
        f"{body_markup}\n"
        "</body>\n"
        "</html>\n"
    )


def build_email_document(file_path: Path) -> Tuple[str, ParsedEmail]:
    """Reads an .eml file, parses all details, and builds the complete HTML document."""
    raw_bytes = file_path.read_bytes()
    file_sha256 = compute_sha256(raw_bytes)
    file_size = len(raw_bytes)

    parse_bytes = raw_bytes[3:] if raw_bytes.startswith(b"\xef\xbb\xbf") else raw_bytes
    msg = BytesParser(policy=email.policy.default).parsebytes(parse_bytes)

    file_meta = {
        "filename": file_path.name,
        "full_path": str(file_path.resolve()),
        "size_bytes": file_size,
        "size_human": format_bytes(file_size),
        "sha256": file_sha256,
        "converted_at": datetime.now().astimezone().strftime("%d/%m/%Y %H:%M:%S (UTC%z)"),
    }
    parsed = parse_email_message(
        msg, file_meta=file_meta, depth=0, raw_bytes=parse_bytes
    )
    return compose_full_document_html(parsed), parsed


def build_email_html(file_path: Path) -> str:
    """Reads an .eml file and returns the complete HTML document for PDF rendering."""
    html_doc, _ = build_email_document(file_path)
    return html_doc


def _build_pdf_footer_template(filename: str) -> str:
    """Builds the Playwright PDF footer HTML showing filename and page numbers."""
    escaped_name = html.escape(filename, quote=True)
    return (
        '<div style="width: 100%; font-family: Segoe UI, Arial, sans-serif; '
        "font-size: 8px; color: #57606a; padding: 0 12mm; "
        'display: flex; justify-content: space-between; align-items: center;">'
        f'<span style="overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 75%;">{escaped_name}</span>'
        '<span>Página <span class="pageNumber"></span> de <span class="totalPages"></span></span>'
        "</div>"
    )


async def eml_to_pdfs(
    files_to_convert: List[Tuple[Path, Path]],
    reserved_paths: Optional[Set[Path]] = None,
) -> Tuple[int, List[Path], int]:
    """Converts prepared EML HTML documents to PDFs and optionally extracts attachments."""
    failure_count = 0
    processed_files: List[Path] = []
    total_extracted = 0

    working_reserved: Set[Path] = set(reserved_paths or set())
    for src_path, dst_path in files_to_convert:
        working_reserved.add(src_path)
        working_reserved.add(dst_path)

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(java_script_enabled=False)
        try:
            for file_path, output_path in files_to_convert:
                print(f"[*] Converting: '{file_path.name}' -> '{output_path.name}'...")
                existed_before = output_path.exists()
                page = None
                try:
                    final_html, parsed = build_email_document(file_path)
                    print(
                        "  [*] Details: "
                        f"{len(parsed.headers)} header(s), "
                        f"{len(parsed.mime_nodes)} MIME part(s), "
                        f"{len(parsed.attachments)} attachment(s), "
                        f"{len(parsed.inline_resources)} inline resource(s), "
                        f"{len(parsed.embedded_emails)} embedded email(s)"
                    )
                    page = await context.new_page()
                    try:
                        await page.set_content(
                            final_html,
                            wait_until="load",
                            timeout=PAGE_LOAD_TIMEOUT_MS,
                        )
                    except PlaywrightTimeoutError:
                        print(
                            f"  [!] Warning: '{file_path.name}' timed out loading external resources; "
                            "rendering available content..."
                        )

                    pdf_kwargs: Dict[str, Any] = {
                        "path": str(output_path),
                        "format": PDF_FORMAT,
                        "print_background": PDF_PRINT_BACKGROUND,
                        "margin": PDF_MARGIN,
                    }
                    if PDF_DISPLAY_FOOTER:
                        pdf_kwargs["display_header_footer"] = True
                        pdf_kwargs["header_template"] = "<div></div>"
                        pdf_kwargs["footer_template"] = _build_pdf_footer_template(
                            file_path.name
                        )

                    await page.pdf(**pdf_kwargs)
                    print(f"[+] Successfully created '{output_path.name}'.")

                    if EXTRACT_ATTACHMENTS:
                        saved_paths, extract_failures = extract_attachments(
                            parsed, file_path, working_reserved
                        )
                        total_extracted += len(saved_paths)
                        if extract_failures > 0:
                            failure_count += extract_failures
                        else:
                            processed_files.append(file_path)
                    else:
                        processed_files.append(file_path)
                except Exception as e:
                    print_error(f"[-] Error converting '{file_path.name}': {e}")
                    failure_count += 1
                    if not existed_before and output_path.exists():
                        try:
                            output_path.unlink()
                        except OSError:
                            pass
                finally:
                    if page is not None:
                        try:
                            await page.close()
                        except Exception:
                            pass
        finally:
            await context.close()
            await browser.close()

    return failure_count, processed_files, total_extracted


def delete_origin_files(processed_files: List[Path]) -> int:
    """Optionally deletes processed .eml source files based on DELETE_ORIGIN_FILES."""
    if not processed_files:
        return 0

    if DELETE_ORIGIN_FILES is True:
        answer = "y"
    elif DELETE_ORIGIN_FILES is False:
        answer = "n"
    else:
        try:
            answer = read_input("\nDo you want to delete the origin files? (Y/N): ")
        except (EOFError, KeyboardInterrupt):
            answer = "n"

    if answer.strip().lower() != "y":
        return 0

    failure_count = 0
    for file_path in processed_files:
        deleted = False
        last_error = None
        for attempt in range(1, 4):
            try:
                if file_path.exists():
                    file_path.unlink()
                    print(f"[+] Origin file deleted: {file_path.name}")
                deleted = True
                break
            except Exception as e:
                last_error = e
                if attempt < 3:
                    time.sleep(0.4 * attempt)
        if not deleted:
            failure_count += 1
            print_error(f"[-] Error deleting '{file_path.name}': {last_error}")

    return failure_count


def main(force_overwrite: bool = False) -> int:
    print("=" * 50)
    print("   Noterun EML to PDF Converter Initialized")
    print("=" * 50)

    resolved_dir, exit_code = resolve_working_directory()
    if resolved_dir is None:
        return exit_code
    current_dir = Path(resolved_dir)
    print(f"[*] Scanning directory: {current_dir} for EML files...")
    eml_files = find_eml_files(current_dir)
    if eml_files is None:
        return 1
    if not eml_files:
        print("[*] No EML files to convert. Exiting.")
        return 0

    print(f"[+] Found {len(eml_files)} EML file(s) to convert.")
    print("-" * 50)

    files_to_convert: List[Tuple[Path, Path]] = []
    failure_count = 0
    reserved_output_paths: Set[Path] = set()

    if force_overwrite:
        output_groups: Dict[Path, List[Path]] = {}
        for file_path in eml_files:
            output_path = file_path.with_suffix(".pdf")
            output_groups.setdefault(output_path, []).append(file_path)

        for output_path, source_files in output_groups.items():
            if len(source_files) > 1:
                failure_count += len(source_files)
                names = ", ".join(file_path.name for file_path in source_files)
                print_error(
                    f"[-] Multiple EML files map to '{output_path.name}'; "
                    f"skipping to avoid overwriting: {names}"
                )
            else:
                files_to_convert.append((source_files[0], output_path))
    else:
        for file_path in eml_files:
            base_output = file_path.with_suffix(".pdf")
            output_path = get_safe_output_path(
                base_output, reserved_output_paths
            )
            reserved_output_paths.add(output_path)
            files_to_convert.append((file_path, output_path))

    if not files_to_convert:
        print_error("[-] No EML files could be converted.")
        return 1

    print("-" * 50)
    try:
        conversion_failures, processed_files, total_extracted = asyncio.run(
            eml_to_pdfs(files_to_convert, reserved_output_paths)
        )
        failure_count += conversion_failures
    except Exception as e:
        print_error(f"[-] Fatal error launching Chromium/Playwright: {e}")
        return 1

    print("-" * 50)
    print("[*] Conversion process completed.")
    print(f"[+] Successful conversions: {len(processed_files)}")
    if total_extracted > 0:
        print(f"[+] Extracted attachments: {total_extracted}")
    if failure_count:
        print_error(f"[-] Failed conversions: {failure_count}")
    else:
        print("[+] All EML files converted successfully!")

    failure_count += delete_origin_files(processed_files)
    return 1 if failure_count else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n[*] Process interrupted by user.")
        sys.exit(0)
    except Exception as e:
        print_error(f"[-] Fatal error: {e}")
        sys.exit(1)
