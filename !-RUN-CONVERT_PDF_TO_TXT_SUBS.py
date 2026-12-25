# Copyright (c) 2026 emuvi
# SPDX-License-Identifier: MIT

"""
!-RUN-CONVERT_PDF_TO_TXT_SUBS.py - Recursively Extract Text from PDFs into UTF-8 `.txt` Files

Overview:
    Recursively traverses the target directory and all subdirectories (`os.walk`)
    for `.pdf` files, extracts and normalizes text from all pages using `pypdf`, and
    saves `<stem>.txt` next to each PDF in UTF-8 encoding. Skips PDFs whose `.txt`
    counterpart already exists or that contain no extractable text, writes per-file
    `<stem>.log` error reports on failure, and optionally deletes converted source
    PDFs according to `DELETE_ORIGIN_FILES`.

Parameters:
    Command-Line Arguments:
        --ask-dir: Optional flag. Prompts interactively on stdin for the root
            directory to process recursively instead of using the current directory.
    Interactive Prompts:
        - Target directory path (only when `--ask-dir` is passed).
        - Confirmation (`Y/N`) to delete converted source PDF files (when
          `DELETE_ORIGIN_FILES` is `None`).
    Configuration Constants:
        SUPPORTED_EXTENSIONS (Tuple[str, ...]): File extensions to scan
            (`default: (".pdf",)`).
        OUTPUT_ENCODING (str): Encoding used for output `.txt` files
            (`default: "utf-8"`).
        PAGE_SEPARATOR (str): Delimiter inserted between extracted pages
            (`default: "\\n\\n"`).
        DELETE_ORIGIN_FILES (Optional[bool]): `True` deletes converted source PDFs
            automatically, `False` keeps them, `None` prompts (`default: None`).

Environment Variables:
    None directly read by the script. Standard OS environment variables referenced
    inside a path entered at the `--ask-dir` prompt are expanded via
    `os.path.expandvars()`.
"""

import logging
import os
import re
import sys
import time
import traceback
import warnings
from datetime import datetime

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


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


warnings.filterwarnings("ignore", category=UserWarning)
warnings.filterwarnings("ignore", category=DeprecationWarning)
warnings.filterwarnings("ignore", category=FutureWarning)
logging.getLogger("pypdf").setLevel(logging.ERROR)

try:
    from pypdf import PdfReader
except ImportError as e:
    print(f"🔴 [ERROR] Required library missing: {e}. Install with: pip install pypdf", file=sys.stderr)
    sys.exit(1)

# Configuration constants
SUPPORTED_EXTENSIONS = (".pdf",)
OUTPUT_ENCODING = "utf-8"
PAGE_SEPARATOR = "\n\n"

# ==============================================================================
# GLOBAL CONFIGURATION
# ==============================================================================
# Determines whether to delete origin files after processing.
# True  -> Deletes the files automatically without asking.
# False -> Keeps the files without asking.
# None  -> Prompts the user to decide.
DELETE_ORIGIN_FILES = None
# ==============================================================================


def get_current_time() -> str:
    """
    Returns the current time formatted as HH:MM:SS.

    Returns:
        str: The current time string.
    """
    return datetime.now().strftime("%H:%M:%S")


def print_log(emoji: str, category: str, function_name: str, message: str) -> None:
    """
    Prints a formatted log message following the standard Noterun pattern.

    Args:
        emoji (str): The emoji indicator (e.g., ℹ️, 🔹, ✅, 🔴).
        category (str): The category of the log (e.g., LOG, STEP, SUCCESS, ERROR).
        function_name (str): The name of the function or step.
        message (str): The message to log.
    """
    stream = sys.stderr if category == "ERROR" else sys.stdout
    print(f"[{get_current_time()}] {emoji} [{category}] [{function_name}] {message}", file=stream)


def get_pdf_files(base_folder: str) -> tuple[list[tuple[str, str]], int]:
    """
    Recursively gets a sorted list of all PDF files in base_folder and its subfolders.

    Args:
        base_folder (str): The root directory path to search recursively.

    Returns:
        tuple[list[tuple[str, str]], int]: A list of (dirpath, filename) tuples sorted
            deterministically per folder, and the count of folder scan errors.

    Raises:
        Exception: If recursive directory traversal encounters an unexpected failure.
    """
    print_log("🔹", "STEP", "get_pdf_files", f"Starting recursive search in {base_folder} and subfolders")
    files: list[tuple[str, str]] = []
    scan_errors = [0]

    def _on_walk_error(err: OSError) -> None:
        scan_errors[0] += 1
        print_log("🔴", "ERROR", "get_pdf_files", f"Error accessing folder during scan: {err}")

    try:
        for dirpath, dirnames, filenames in os.walk(base_folder, onerror=_on_walk_error):
            dirnames.sort(key=str.lower)
            for entry in sorted(filenames, key=str.lower):
                entry_path = os.path.join(dirpath, entry)
                try:
                    if os.path.isfile(entry_path) and entry.lower().endswith(SUPPORTED_EXTENSIONS):
                        files.append((dirpath, entry))
                except OSError:
                    continue

        if scan_errors[0] == 0:
            print_log("✅", "SUCCESS", "get_pdf_files", f"Completed finding {len(files)} file(s)")
        else:
            print_log("ℹ️", "LOG", "get_pdf_files", f"Completed finding {len(files)} file(s) with {scan_errors[0]} scan error(s)")
        return files, scan_errors[0]
    except Exception as e:
        print_log("🔴", "ERROR", "get_pdf_files", f"Failed to scan files: {e}. Fix by checking directory permissions or path validity.")
        raise


def normalize_extracted_text(text: str) -> str:
    """
    Cleans extracted PDF text while preserving internal paragraph breaks.

    Args:
        text (str): Raw text extracted from a PDF page or document.

    Returns:
        str: Normalized UTF-8-safe text without BOM, NUL bytes, trailing spaces, or outer blank lines.
    """
    if not text:
        return ""
    cleaned = text.replace("\ufeff", "").replace("\x00", "")
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = re.sub(r"[ \t]+$", "", cleaned, flags=re.MULTILINE)
    return cleaned.strip("\n")


def extract_text_from_pdf(file_path: str) -> tuple[str, int]:
    """
    Extracts and normalizes text from every page of a PDF file.

    Args:
        file_path (str): Path to the source PDF file.

    Returns:
        tuple[str, int]: Combined normalized text and count of per-page extraction errors.

    Raises:
        RuntimeError: If the PDF is encrypted and cannot be decrypted with an empty password.
        Exception: If opening or parsing the PDF file fails.
    """
    file_name = os.path.basename(file_path)
    print_log("🔹", "STEP", "extract_text_from_pdf", f"Starting text extraction for {file_name}")
    page_texts = []
    page_errors = 0

    try:
        with open(file_path, "rb") as pdf_file:
            reader = PdfReader(pdf_file)
            if getattr(reader, "is_encrypted", False):
                try:
                    decrypt_result = reader.decrypt("")
                except Exception as e:
                    raise RuntimeError(f"PDF is password-protected and could not be decrypted: {e}") from e
                if decrypt_result == 0:
                    raise RuntimeError("PDF is password-protected and could not be decrypted.")
                _ = len(reader.pages)

            for idx, page in enumerate(reader.pages):
                try:
                    extracted = page.extract_text()
                    normalized = normalize_extracted_text(extracted or "")
                    if normalized:
                        page_texts.append(normalized)
                except Exception as page_err:
                    page_errors += 1
                    print_log("🔴", "ERROR", "extract_text_from_pdf", f"Failed to extract page {idx + 1} of {file_name}: {page_err}")

        combined_text = PAGE_SEPARATOR.join(page_texts)
        if page_errors == 0:
            print_log("✅", "SUCCESS", "extract_text_from_pdf", f"Completed text extraction ({len(combined_text)} characters)")
        else:
            print_log("ℹ️", "LOG", "extract_text_from_pdf", f"Completed text extraction with {page_errors} page error(s) ({len(combined_text)} characters)")
        return combined_text, page_errors
    except Exception as e:
        print_log("🔴", "ERROR", "extract_text_from_pdf", f"Failed to extract text from {file_name}: {e}")
        raise


def write_text_file(txt_path: str, content: str) -> None:
    """
    Writes extracted text content to a UTF-8 file with retries on transient OS locks.

    Args:
        txt_path (str): Destination `.txt` file path.
        content (str): Text content to write.

    Raises:
        Exception: If writing fails after all retry attempts.
    """
    print_log("🔹", "STEP", "write_text_file", f"Starting write to {os.path.basename(txt_path)}")
    last_error = None
    for attempt in range(1, 4):
        try:
            with open(txt_path, "w", encoding=OUTPUT_ENCODING, newline="\n") as txt_file:
                txt_file.write(content + "\n")
            print_log("✅", "SUCCESS", "write_text_file", f"Completed writing {os.path.basename(txt_path)}")
            return
        except (PermissionError, OSError) as e:
            last_error = e
            if attempt < 3:
                time.sleep(0.4 * attempt)
                continue

    if os.path.exists(txt_path):
        try:
            os.remove(txt_path)
        except OSError:
            pass
    print_log("🔴", "ERROR", "write_text_file", f"Failed to write {os.path.basename(txt_path)}: {last_error}")
    raise last_error


def process_single_file(folder_path: str, file_name: str) -> tuple[bool, bool]:
    """
    Processes a single PDF file and converts its text content to a `.txt` file.

    Args:
        folder_path (str): The directory containing the file.
        file_name (str): The PDF filename to process.

    Returns:
        tuple[bool, bool]: (success, converted) where converted is True only when a new
            `.txt` file was written completely without page errors.
    """
    print_log("🔹", "STEP", "process_single_file", "Starting")
    print_log("ℹ️", "LOG", "process_single_file", f"Processing: {file_name} with folder_path={folder_path}")

    file_path = os.path.join(folder_path, file_name)
    txt_path = os.path.join(folder_path, os.path.splitext(file_name)[0] + ".txt")

    if os.path.exists(txt_path):
        print_log("ℹ️", "LOG", "process_single_file", f"Skipping {file_name} (TXT already exists)")
        print_log("✅", "SUCCESS", "process_single_file", f"Completed skipping {file_name}")
        return True, False

    write_started = False
    try:
        text, page_errors = extract_text_from_pdf(file_path)

        if text:
            write_started = True
            write_text_file(txt_path, text)
            print_log("✅", "SUCCESS", "process_single_file", f"Completed saving: {os.path.basename(txt_path)}")
            return page_errors == 0, page_errors == 0
        elif page_errors > 0:
            return False, False
        else:
            print_log("ℹ️", "LOG", "process_single_file", f"File {file_name} did not contain extractable text.")
            print_log("✅", "SUCCESS", "process_single_file", f"Completed processing empty/image PDF {file_name}")
            return True, False

    except Exception as e:
        print_log("🔴", "ERROR", "process_single_file", f"Failed to process {file_name}: {e}. Fix by validating PDF integrity, decryption, and permissions.")
        if write_started and os.path.exists(txt_path):
            try:
                os.remove(txt_path)
            except OSError:
                pass

        log_file_name = os.path.splitext(file_name)[0] + ".log"
        log_path = os.path.join(folder_path, log_file_name)
        try:
            with open(log_path, "w", encoding="utf-8") as log_file:
                log_file.write(f"--- Error Log for {file_name} ---\n")
                log_file.write(f"Time: {get_current_time()}\n\n")
                log_file.write("--- Error Details ---\n")
                log_file.write(f"{traceback.format_exc()}\n")
                log_file.write("--- Parameters Used ---\n")
                log_file.write(f"folder_path: {folder_path}\n")
                log_file.write(f"file_name: {file_name}\n")
                log_file.write(f"SUPPORTED_EXTENSIONS: {SUPPORTED_EXTENSIONS}\n")
                log_file.write(f"OUTPUT_ENCODING: {OUTPUT_ENCODING}\n")
                log_file.write(f"PAGE_SEPARATOR: {repr(PAGE_SEPARATOR)}\n")
        except Exception as log_e:
            print_log("🔴", "ERROR", "process_single_file", f"Failed to save error log for {file_name}: {log_e}")
        return False, False


def main() -> int:
    """
    Main orchestrator function for the recursive PDF to TXT conversion script.

    Returns:
        int: 0 on success, 1 on failure.
    """
    print_log("🔹", "STEP", "main", "Starting PDF to TXT (Subfolders) Conversion Script")
    base_folder, exit_code = resolve_working_directory()
    if base_folder is None:
        return exit_code
    print_log("ℹ️", "LOG", "main", f"Resolved runtime context. Target directory: {base_folder}")

    try:
        files, scan_errors = get_pdf_files(base_folder)
    except Exception as e:
        print_log("🔴", "ERROR", "main", f"Could not gather work items: {e}")
        return 1

    if not files:
        print_log("ℹ️", "LOG", "main", "No PDF files found to process.")
        return 1 if scan_errors > 0 else 0

    successes = 0
    failures = scan_errors
    total = len(files)
    processed_files: list[str] = []

    for i, (dirpath, file_name) in enumerate(files, 1):
        print_log("🔹", "STEP", "main", f"Processing item {i} of {total}")
        success, converted = process_single_file(dirpath, file_name)
        if success:
            successes += 1
            if converted:
                processed_files.append(os.path.join(dirpath, file_name))
        else:
            failures += 1

    # End of cycle: Summary with totals
    print_log("✅", "SUCCESS", "main", f"Completed cycle. Successes: {successes}, Failures: {failures}")

    # Visual Summary Box
    box_width = 50
    inner_width = box_width - 2

    summary_box = (
        f"╔{'═' * inner_width}╗\n"
        f"║{'Processing Summary'.center(inner_width)}║\n"
        f"╠{'═' * inner_width}╣\n"
        f"║ {f'Total Processed: {total}'.ljust(inner_width - 2)} ║\n"
        f"║ {f'Successes:       {successes}'.ljust(inner_width - 2)} ║\n"
        f"║ {f'Failures:        {failures}'.ljust(inner_width - 2)} ║\n"
        f"╚{'═' * inner_width}╝"
    )
    print(summary_box)

    if processed_files:
        if DELETE_ORIGIN_FILES is True:
            ans = "y"
        elif DELETE_ORIGIN_FILES is False:
            ans = "n"
        else:
            try:
                ans = read_input("\nDo you want to delete the origin files? (Y/N): ")
            except (EOFError, KeyboardInterrupt):
                ans = "n"

        if ans.strip().lower() == "y":
            for file_path in processed_files:
                rel_display = os.path.relpath(file_path, base_folder)
                deleted = False
                last_err = None
                for attempt in range(1, 4):
                    try:
                        os.remove(file_path)
                        print(f"[+] Origin file deleted: {rel_display}")
                        deleted = True
                        break
                    except Exception as e:
                        last_err = e
                        if attempt < 3:
                            time.sleep(0.4 * attempt)
                if not deleted:
                    failures += 1
                    print_log("🔴", "ERROR", "main", f"Error deleting {rel_display}: {last_err}")

    return 1 if failures > 0 else 0


if __name__ == "__main__":
    try:
        exit_code = main()
        sys.exit(exit_code)
    except KeyboardInterrupt:
        print("\n[*] Process interrupted by user.")
        sys.exit(0)
    except Exception as e:
        print_log("🔴", "ERROR", "main", f"Fatal error: {e}")
        sys.exit(1)
