# Copyright (c) 2026 emuvi
# SPDX-License-Identifier: MIT

import asyncio
import base64
import email
import email.policy
import email.utils
import html
import logging
import mimetypes
import re
import sys
import time
import urllib.parse
import warnings
from email.parser import BytesParser
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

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

# ==============================================================================
# GLOBAL CONFIGURATION
# ==============================================================================
# True deletes converted EML files automatically.
# False keeps them. None prompts after conversion.
DELETE_ORIGIN_FILES = False
PDF_FORMAT = "A4"
PDF_MARGIN = {"top": "12mm", "right": "12mm", "bottom": "12mm", "left": "12mm"}
PDF_PRINT_BACKGROUND = True
PAGE_LOAD_TIMEOUT_MS = 20000
# ==============================================================================

_CID_PATTERN = re.compile(r'cid:([^\s"\'<>)]+)', re.IGNORECASE)
_HEAD_OPEN_PATTERN = re.compile(r"<head\b[^>]*>", re.IGNORECASE)
_HEAD_CLOSE_PATTERN = re.compile(r"</head>", re.IGNORECASE)
_HTML_OPEN_PATTERN = re.compile(r"<html\b[^>]*>", re.IGNORECASE)
_BODY_OPEN_PATTERN = re.compile(r"<body\b[^>]*>", re.IGNORECASE)
_CHARSET_META_PATTERN = re.compile(r"<meta\b[^>]*charset\s*=", re.IGNORECASE)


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


def get_header_text(msg: email.message.EmailMessage, name: str) -> str:
    """Safely extracts a single header value as a stripped string."""
    try:
        value = msg.get(name)
    except Exception:
        try:
            raw_values = msg.get_all(name, [])
            value = ", ".join(str(item) for item in raw_values if item)
        except Exception:
            return ""
    if value is None:
        return ""
    return str(value).strip()


def format_email_date(raw_date: str) -> str:
    """Formats an RFC-2822 email date string as DD/MM/YYYY HH:MM with timezone offset."""
    if not raw_date:
        return ""
    try:
        dt = email.utils.parsedate_to_datetime(raw_date)
    except (TypeError, ValueError, IndexError):
        return raw_date
    if dt is None:
        return raw_date

    formatted = dt.strftime("%d/%m/%Y %H:%M")
    if dt.tzinfo is not None:
        offset = dt.utcoffset()
        if offset is not None:
            total_minutes = int(offset.total_seconds() // 60)
            if total_minutes == 0:
                formatted += " (UTC)"
            else:
                sign = "+" if total_minutes > 0 else "-"
                abs_minutes = abs(total_minutes)
                hours, minutes = divmod(abs_minutes, 60)
                formatted += f" (UTC{sign}{hours:02d}:{minutes:02d})"
    return formatted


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

    candidates = []
    declared_charset = part.get_content_charset()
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


def extract_email_body(msg: email.message.EmailMessage) -> str:
    """Extracts the HTML body from an email message, falling back to plain text."""
    html_part = None
    try:
        html_part = msg.get_body(preferencelist=("html",))
    except Exception:
        html_part = None

    if html_part is None or html_part.get_content_type() != "text/html":
        html_part = None
        for part in msg.walk():
            if part.is_multipart():
                continue
            if (
                part.get_content_type() == "text/html"
                and part.get_content_disposition() != "attachment"
            ):
                html_part = part
                break

    if html_part is not None:
        html_text = decode_text_part(html_part)
        if html_text.strip():
            return html_text

    plain_part = None
    try:
        plain_part = msg.get_body(preferencelist=("plain",))
    except Exception:
        plain_part = None

    if plain_part is None or plain_part.get_content_type() != "text/plain":
        plain_part = None
        for part in msg.walk():
            if part.is_multipart():
                continue
            if (
                part.get_content_type() == "text/plain"
                and part.get_content_disposition() != "attachment"
            ):
                plain_part = part
                break

    if plain_part is not None:
        plain_text = decode_text_part(plain_part)
        escaped_text = html.escape(plain_text)
        return (
            '<div class="noterun-eml-plain" '
            "style=\"white-space: pre-wrap; font-family: 'Segoe UI', Arial, sans-serif; "
            'font-size: 13px; line-height: 1.5; color: #24292f;">'
            f"{escaped_text}</div>"
        )

    return '<p style="font-family: \'Segoe UI\', Arial, sans-serif; color: #57606a;"><em>(Sem conteúdo)</em></p>'


def collect_attachment_names(msg: email.message.EmailMessage) -> List[str]:
    """Collects filenames of regular (non-inline) attachments."""
    attachments = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        disposition = (part.get_content_disposition() or "").lower()
        filename = part.get_filename()
        content_id = part.get("Content-ID")
        maintype = part.get_content_maintype()

        is_regular_attachment = disposition == "attachment" or (
            bool(filename) and not content_id and maintype != "text"
        )
        if not is_regular_attachment:
            continue

        if filename:
            attachments.append(str(filename).strip())
        elif disposition == "attachment":
            attachments.append(f"anexo ({part.get_content_type()})")

    return attachments


def parse_eml_file(file_path: Path) -> Tuple[email.message.EmailMessage, Dict[str, object], str]:
    """Reads and parses an .eml file, returning the message, header metadata, and body HTML."""
    raw_bytes = file_path.read_bytes()
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        raw_bytes = raw_bytes[3:]

    msg = BytesParser(policy=email.policy.default).parsebytes(raw_bytes)

    subject = get_header_text(msg, "Subject") or "(Sem assunto)"
    sender = get_header_text(msg, "From")
    recipients = get_header_text(msg, "To")
    cc = get_header_text(msg, "Cc")
    date_str = format_email_date(get_header_text(msg, "Date"))
    attachments = collect_attachment_names(msg)

    metadata: Dict[str, object] = {
        "subject": subject,
        "from": sender,
        "to": recipients,
        "cc": cc,
        "date": date_str,
        "attachments": attachments,
    }
    body_html = extract_email_body(msg)
    return msg, metadata, body_html


def _guess_mime_type(
    part: email.message.Message, cid_hint: str = ""
) -> str:
    """Determines a reliable MIME type for an inline resource."""
    content_type = (part.get_content_type() or "").lower()
    if content_type and content_type != "application/octet-stream":
        return content_type

    for hint in (part.get_filename() or "", cid_hint):
        if hint:
            guessed, _ = mimetypes.guess_type(hint)
            if guessed:
                return guessed

    return "image/png"


def extract_cid_map(msg: email.message.EmailMessage) -> Dict[str, str]:
    """Builds a mapping from normalized Content-ID / Content-Location values to Base64 data URIs."""
    cid_map: Dict[str, str] = {}

    for part in msg.walk():
        if part.is_multipart():
            continue

        raw_cid = part.get("Content-ID")
        raw_location = part.get("Content-Location")
        if not raw_cid and not raw_location:
            continue

        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes) or not payload:
            continue

        normalized_cid = ""
        if raw_cid:
            normalized_cid = str(raw_cid).strip().strip("<>").strip()

        mime_type = _guess_mime_type(part, normalized_cid)
        encoded = base64.b64encode(payload).decode("ascii")
        data_uri = f"data:{mime_type};base64,{encoded}"

        if normalized_cid:
            cid_map.setdefault(normalized_cid.lower(), data_uri)
            unquoted = urllib.parse.unquote(normalized_cid).lower()
            cid_map.setdefault(unquoted, data_uri)

        if raw_location:
            loc = str(raw_location).strip().strip("<>").strip()
            if loc:
                cid_map.setdefault(loc.lower(), data_uri)
                cid_map.setdefault(urllib.parse.unquote(loc).lower(), data_uri)

    return cid_map


def resolve_cid_references(html_content: str, cid_map: Dict[str, str]) -> str:
    """Replaces cid:... references in HTML attributes and CSS url() with Base64 data URIs."""
    if not cid_map:
        return html_content

    def _replace_match(match: re.Match) -> str:
        raw_ref = match.group(1)
        candidates = [
            raw_ref,
            html.unescape(raw_ref),
            urllib.parse.unquote(html.unescape(raw_ref)),
        ]
        for candidate in candidates:
            key = candidate.strip().strip("<>").strip().lower()
            if key in cid_map:
                return cid_map[key]
        return match.group(0)

    return _CID_PATTERN.sub(_replace_match, html_content)


def build_header_html(metadata: Dict[str, object]) -> str:
    """Creates a clean printed-email header block with HTML-escaped metadata."""
    rows: List[Tuple[str, str]] = []
    if metadata.get("from"):
        rows.append(("De:", str(metadata["from"])))
    if metadata.get("to"):
        rows.append(("Para:", str(metadata["to"])))
    if metadata.get("cc"):
        rows.append(("Cc:", str(metadata["cc"])))
    if metadata.get("date"):
        rows.append(("Data:", str(metadata["date"])))

    attachments = metadata.get("attachments") or []
    if attachments:
        rows.append(("Anexos:", ", ".join(str(item) for item in attachments)))

    subject = html.escape(str(metadata.get("subject") or "(Sem assunto)"), quote=True)

    rows_html = "\n".join(
        (
            "        <tr>"
            f'<td style="padding: 3px 10px 3px 0; font-weight: 600; color: #57606a; '
            f'white-space: nowrap; vertical-align: top; width: 1%;">{html.escape(label)}</td>'
            f'<td style="padding: 3px 0; color: #24292f; word-break: break-word;">'
            f"{html.escape(value, quote=True)}</td>"
            "</tr>"
        )
        for label, value in rows
    )

    return (
        '<div class="noterun-eml-header" '
        "style=\"font-family: 'Segoe UI', Arial, sans-serif; font-size: 12.5px; "
        "line-height: 1.45; color: #24292f; background-color: #f6f8fa; "
        "border: 1px solid #d0d7de; border-radius: 6px; padding: 12px 16px; "
        'margin: 0 0 18px 0; page-break-inside: avoid; box-sizing: border-box;">\n'
        f'  <div style="font-size: 15px; font-weight: 700; color: #1f2328; '
        f'margin: 0 0 8px 0; padding-bottom: 8px; border-bottom: 1px solid #d8dee4; '
        f'word-break: break-word;">{subject}</div>\n'
        '  <table style="border-collapse: collapse; width: 100%; font-size: 12.5px;">\n'
        f"{rows_html}\n"
        "  </table>\n"
        "</div>\n"
    )


def compose_email_html(body_html: str, header_html: str) -> str:
    """Injects UTF-8 charset metadata and the visual email header into the email HTML."""
    result = body_html

    if _HEAD_OPEN_PATTERN.search(result):
        if not _CHARSET_META_PATTERN.search(result):
            result = _HEAD_OPEN_PATTERN.sub(
                lambda m: f'{m.group(0)}\n<meta charset="utf-8">',
                result,
                count=1,
            )
    elif _HTML_OPEN_PATTERN.search(result):
        result = _HTML_OPEN_PATTERN.sub(
            lambda m: f'{m.group(0)}\n<head><meta charset="utf-8"></head>',
            result,
            count=1,
        )

    if _BODY_OPEN_PATTERN.search(result):
        return _BODY_OPEN_PATTERN.sub(
            lambda m: f"{m.group(0)}\n{header_html}",
            result,
            count=1,
        )

    if _HEAD_CLOSE_PATTERN.search(result):
        return _HEAD_CLOSE_PATTERN.sub(
            lambda m: f"{m.group(0)}\n{header_html}",
            result,
            count=1,
        )

    if _HTML_OPEN_PATTERN.search(result):
        return _HTML_OPEN_PATTERN.sub(
            lambda m: f"{m.group(0)}\n{header_html}",
            result,
            count=1,
        )

    return (
        "<!DOCTYPE html>\n"
        "<html>\n"
        '<head><meta charset="utf-8"></head>\n'
        '<body style="margin: 0; padding: 0; background-color: #ffffff;">\n'
        f"{header_html}"
        f"{result}\n"
        "</body>\n"
        "</html>\n"
    )


def build_email_html(file_path: Path) -> str:
    """Runs steps 1-3: reads .eml, resolves cid: images, and injects the visual header."""
    msg, metadata, body_html = parse_eml_file(file_path)
    cid_map = extract_cid_map(msg)
    resolved_body = resolve_cid_references(body_html, cid_map)
    header_html = build_header_html(metadata)
    return compose_email_html(resolved_body, header_html)


async def eml_to_pdfs(
    files_to_convert: List[Tuple[Path, Path]],
) -> Tuple[int, List[Path]]:
    """Converts prepared EML HTML documents to PDFs using Playwright Chromium."""
    failure_count = 0
    processed_files: List[Path] = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            for file_path, output_path in files_to_convert:
                print(f"[*] Converting: '{file_path.name}' -> '{output_path.name}'...")
                existed_before = output_path.exists()
                page = None
                try:
                    final_html = build_email_html(file_path)
                    page = await browser.new_page()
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

                    await page.pdf(
                        path=str(output_path),
                        format=PDF_FORMAT,
                        print_background=PDF_PRINT_BACKGROUND,
                        margin=PDF_MARGIN,
                    )
                    print(f"[+] Successfully created '{output_path.name}'.")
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
            await browser.close()

    return failure_count, processed_files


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

    current_dir = Path.cwd()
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
        conversion_failures, processed_files = asyncio.run(
            eml_to_pdfs(files_to_convert)
        )
        failure_count += conversion_failures
    except Exception as e:
        print_error(f"[-] Fatal error launching Chromium/Playwright: {e}")
        return 1

    print("-" * 50)
    print("[*] Conversion process completed.")
    print(f"[+] Successful conversions: {len(processed_files)}")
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
