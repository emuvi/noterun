# Copyright (c) 2026 emuvi
# SPDX-License-Identifier: MIT

"""
!-RUN-RENAME_BY_TIME_AND_REPLACE.py - Standardize Timestamp Prefix and Apply Text/Regex Replacements

Overview:
    Scans the target directory (non-recursively), standardizes each eligible file's
    leading timestamp to `YYYY.MM.DD-HH.MM.SS` (preserving any `[ Prefix ] - ` tag
    and parsing existing numeric or English/Portuguese named-month dates or file
    modification metadata), and applies an ordered list of literal or regular-expression
    replacements (`REPLACEMENTS`) to the base filename (excluding timestamp and
    extension). Falls back to `"Unnamed_File"` if replacements leave the stem empty,
    skips `!-` and `_` prefixed files and `.py`/`.url`/`.lnk` files, and resolves
    naming collisions with ` (1)`, ` (2)`, etc.

Parameters:
    Command-Line Arguments:
        --ask-dir: Optional flag. Prompts interactively on stdin for the target
            directory to process instead of using the current working directory.
    Interactive Prompts:
        Target directory path (only when `--ask-dir` is passed).
    Configuration Constants:
        REPLACEMENTS (List[Tuple[str, str, bool]]): Ordered list of
            `(pattern, replacement, is_regex)` rules applied to the filename stem
            (default: `[]`). When `is_regex` is `True`, `re.sub` is used; otherwise
            literal `str.replace` is applied.

Environment Variables:
    None directly read by the script. Standard OS environment variables referenced
    inside a path entered at the `--ask-dir` prompt are expanded via
    `os.path.expandvars()`.
"""

import calendar
import os
import datetime
import sys
import re
import time
from typing import Optional, Tuple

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


# Configuration for string/regex replacements
# List of tuples: (pattern, replacement, is_regex)
# If is_regex is True, pattern is treated as a regular expression.
# If is_regex is False, pattern is treated as a literal string.
REPLACEMENTS = [
    # Example: ("old_string", "new_string", False),
    # Example: (r"old_regex", "new_string", True),
]

def get_file_time(filepath: str) -> Optional[datetime.datetime]:
    """
    Retrieves the file's modification time, falling back safely if timestamps are invalid.
    """
    try:
        stat = os.stat(filepath)
    except OSError as e:
        print_error(f"[-] OS Error getting file time for '{os.path.basename(filepath)}': {e}")
        return None
    except Exception as e:
        print_error(f"[-] Unexpected error getting file time for '{os.path.basename(filepath)}': {e}")
        return None

    for ts_attr in ("st_mtime", "st_ctime"):
        ts = getattr(stat, ts_attr, None)
        if ts is not None:
            try:
                return datetime.datetime.fromtimestamp(ts)
            except (OSError, OverflowError, ValueError):
                continue
    return datetime.datetime.now()

def _extract_rest_if_valid_boundary(filename: str, length: int, fmt: str) -> Optional[str]:
    """
    Verifies that filename[:length] ends on a valid separator or extension boundary
    and returns the remaining filename with any leading separator stripped.
    """
    rest = filename[length:]
    if not rest:
        return "" if fmt != "%Y" else None

    _, ext = os.path.splitext(filename)
    has_real_ext = bool(ext and re.match(r"^\.[A-Za-z0-9]{1,10}$", ext) and not ext[1:].isdigit())

    for separator, sep_len in ((' - ', 3), ('- ', 2), (' -', 2), (' ', 1), ('-', 1), ('_', 1)):
        if rest.startswith(separator):
            if fmt == "%Y":
                if separator == ' ':
                    return None
                after = rest[sep_len:]
                if not after or (has_real_ext and after == ext):
                    return None
            return rest[sep_len:]

    if has_real_ext and rest == ext and fmt != "%Y":
        return rest

    if length >= 8 and fmt != "%Y" and rest[0].isalpha():
        return rest

    return None


def needs_datetime_completion(fmt: Optional[str]) -> bool:
    """Returns True if any date/time component (month, day, hour, minute, second) is missing from fmt."""
    if not fmt:
        return True
    has_month = any(tok in fmt for tok in ("%m", "%B", "%b"))
    has_hour = any(tok in fmt for tok in ("%H", "%I"))
    return not (has_month and "%d" in fmt and has_hour and "%M" in fmt and "%S" in fmt)


def complete_datetime_from_file(
    dt: datetime.datetime,
    fmt: Optional[str],
    file_dt: datetime.datetime,
) -> datetime.datetime:
    """
    Completes only the missing date/time components in `dt` (according to `fmt`)
    using the file's modification timestamp `file_dt`.
    """
    if not fmt:
        return file_dt

    year = dt.year
    has_month = any(tok in fmt for tok in ("%m", "%B", "%b"))
    month = dt.month if has_month else file_dt.month

    if "%d" in fmt:
        day = dt.day
    else:
        max_day = calendar.monthrange(year, month)[1]
        day = min(file_dt.day, max_day)

    has_hour = any(tok in fmt for tok in ("%H", "%I"))
    hour = dt.hour if has_hour else file_dt.hour
    minute = dt.minute if "%M" in fmt else file_dt.minute
    second = dt.second if "%S" in fmt else file_dt.second

    return datetime.datetime(year, month, day, hour, minute, second)


def parse_date_prefix(filename: str) -> Tuple[Optional[datetime.datetime], str, Optional[str]]:
    """
    Attempts to parse date/time prefix from the filename based on known full and partial formats.
    
    Args:
        filename (str): The name of the file to parse.
        
    Returns:
        tuple: (parsed_datetime, remaining_filename, matched_format_string)
               Returns (None, filename, None) if parsing fails.
    """
    month_names = {
        "january": 1, "february": 2, "march": 3, "april": 4,
        "may": 5, "june": 6, "july": 7, "august": 8,
        "september": 9, "october": 10, "november": 11, "december": 12,
        "janeiro": 1, "fevereiro": 2, "março": 3, "marc\u0327o": 3, "marco": 3, "abril": 4,
        "maio": 5, "junho": 6, "julho": 7, "agosto": 8,
        "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12,
    }
    named_month_patterns = (
        (r"^([A-Za-zÀ-ÿ\u0300-\u036f]+)\s+(\d{1,2}),?\s+(\d{4})\s+(\d{2})-(\d{2})-(\d{2})", "%B %d %Y %H-%M-%S", "mdy_hms"),
        (r"^([A-Za-zÀ-ÿ\u0300-\u036f]+)\s+(\d{1,2}),?\s+(\d{4})\s+(\d{2})-(\d{2})", "%B %d %Y %H-%M", "mdy_hm"),
        (r"^([A-Za-zÀ-ÿ\u0300-\u036f]+)\s+(\d{1,2}),?\s+(\d{4})", "%B %d %Y", "mdy"),
        (r"^([A-Za-zÀ-ÿ\u0300-\u036f]+)(?:\s+de)?\s+(\d{4})", "%B %Y", "my"),
        (r"^(\d{1,2})\s+(?:de\s+)?([A-Za-zÀ-ÿ\u0300-\u036f]+)(?:\s+de)?,?\s+(\d{4})\s+(\d{2})-(\d{2})-(\d{2})", "%d %B %Y %H-%M-%S", "dmy_hms"),
        (r"^(\d{1,2})\s+(?:de\s+)?([A-Za-zÀ-ÿ\u0300-\u036f]+)(?:\s+de)?,?\s+(\d{4})\s+(\d{2})-(\d{2})", "%d %B %Y %H-%M", "dmy_hm"),
        (r"^(\d{1,2})\s+(?:de\s+)?([A-Za-zÀ-ÿ\u0300-\u036f]+)(?:\s+de)?,?\s+(\d{4})", "%d %B %Y", "dmy"),
    )
    for pat, named_fmt, kind in named_month_patterns:
        m = re.match(pat, filename, re.IGNORECASE)
        if not m:
            continue
        month_group_idx = 2 if kind.startswith("dmy") else 1
        month_name = m.group(month_group_idx).casefold()
        month = month_names.get(month_name)
        if month is None:
            continue
        rest_candidate = _extract_rest_if_valid_boundary(filename, m.end(), named_fmt)
        if rest_candidate is None:
            continue
        try:
            if kind == "mdy_hms":
                day, year, hour, minute, second = map(int, m.groups()[1:])
                dt = datetime.datetime(year, month, day, hour, minute, second)
            elif kind == "mdy_hm":
                day, year, hour, minute = map(int, m.groups()[1:])
                dt = datetime.datetime(year, month, day, hour, minute)
            elif kind == "mdy":
                day, year = map(int, m.groups()[1:])
                dt = datetime.datetime(year, month, day)
            elif kind == "my":
                year = int(m.group(2))
                dt = datetime.datetime(year, month, 1)
            elif kind == "dmy_hms":
                day = int(m.group(1))
                year, hour, minute, second = map(int, m.groups()[2:])
                dt = datetime.datetime(year, month, day, hour, minute, second)
            elif kind == "dmy_hm":
                day = int(m.group(1))
                year, hour, minute = map(int, m.groups()[2:])
                dt = datetime.datetime(year, month, day, hour, minute)
            else:
                day = int(m.group(1))
                year = int(m.group(3))
                dt = datetime.datetime(year, month, day)
            if 1900 <= dt.year <= 2100:
                return dt, rest_candidate, named_fmt
        except ValueError:
            continue

    formats = [
        "%Y.%m.%d-%H.%M.%S", "%Y.%m.%d_%H.%M.%S", "%Y.%m.%d %H.%M.%S",
        "%Y-%m-%d-%H-%M-%S", "%Y-%m-%d_%H-%M-%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H-%M-%S",
        "%Y-%m-%d-%H.%M.%S", "%Y-%m-%d_%H.%M.%S", "%Y-%m-%d %H.%M.%S",
        "%d.%m.%Y-%H.%M.%S", "%d-%m-%Y-%H.%M.%S", "%d-%m-%Y_%H-%M.%S",
        "%Y%m%d_%H%M%S", "%Y%m%d-%H%M%S", "%y%m%d_%H%M%S", "%y%m%d-%H%M%S", "%Y%m%d%H%M%S",
        "%Y.%m.%d-%H.%M", "%Y.%m.%d_%H.%M", "%Y.%m.%d %H.%M",
        "%Y-%m-%d-%H-%M", "%Y-%m-%d_%H-%M", "%Y-%m-%d %H-%M",
        "%Y-%m-%d-%H.%M", "%Y-%m-%d_%H.%M", "%Y-%m-%d %H.%M",
        "%d.%m.%Y-%H.%M", "%d-%m-%Y-%H.%M", "%d-%m-%Y_%H.%M",
        "%Y%m%d_%H%M", "%Y%m%d-%H%M", "%y%m%d_%H%M", "%y%m%d-%H%M", "%Y%m%d%H%M",
        "%Y.%m.%d-%H", "%Y.%m.%d_%H",
        "%Y-%m-%d-%H", "%Y-%m-%d_%H",
        "%d.%m.%Y-%H", "%d-%m-%Y-%H",
        "%Y%m%d_%H", "%Y%m%d-%H",
        "%Y.%m.%d", "%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y", "%Y%m%d",
        "%Y.%m", "%Y-%m", "%m.%Y", "%m-%Y",
        "%Y",
    ]
    
    # Check string prefixes from length 25 down to 4 characters
    for length in range(25, 3, -1):
        if length > len(filename):
            continue
        prefix = filename[:length]
        for fmt in formats:
            if fmt == "%Y" and not (length == 4 and prefix.isdigit()):
                continue
            try:
                dt = datetime.datetime.strptime(prefix, fmt)
                if not (1900 <= dt.year <= 2100):
                    continue
                if any(c in fmt for c in ("%Y%m", "%y%m", "%m%d", "%H%M", "%M%S")) and dt.strftime(fmt) != prefix:
                    continue
                rest_candidate = _extract_rest_if_valid_boundary(filename, length, fmt)
                if rest_candidate is not None:
                    return dt, rest_candidate, fmt
            except ValueError:
                continue
    return None, filename, None

def generate_new_filename(filename: str, filepath: str) -> Tuple[Optional[str], Optional[str], list]:
    """
    Generates the targeted standard filename using parsed or file system dates,
    and applies configured string/regex replacements.
    
    Args:
        filename (str): The current name of the file.
        filepath (str): The absolute path to the file.
        
    Returns:
        tuple: (new_name, skip_reason, replacements_made). The newly generated formatted filename, or None if no change is needed/possible.
    """
    prefix_match = re.match(r"^(\[ .*? \] - )(.*)$", filename)
    if prefix_match:
        existing_prefix = prefix_match.group(1)
        name_to_parse = prefix_match.group(2)
    else:
        existing_prefix = ""
        name_to_parse = filename

    dt, rest_of_name, fmt = parse_date_prefix(name_to_parse)
    target_fmt = "%Y.%m.%d-%H.%M.%S"
    _, name_ext = os.path.splitext(name_to_parse)
    has_real_ext = bool(name_ext and re.match(r"^\.[A-Za-z0-9]{1,10}$", name_ext) and not name_ext[1:].isdigit())

    if dt:
        if needs_datetime_completion(fmt):
            file_dt = get_file_time(filepath)
            if not file_dt:
                return None, "Cannot process without a valid date in file metadata", []
            dt = complete_datetime_from_file(dt, fmt, file_dt)
    else:
        # No date recognized in string, rely purely on file metadata
        dt = get_file_time(filepath)
        if not dt:
            return None, "Cannot process without a valid date in file metadata", []
            
        rest_of_name = name_to_parse
        
        # Clean leading separators if any
        if rest_of_name.startswith(' - '):
            rest_of_name = rest_of_name[3:]
        elif rest_of_name.startswith('- ') or rest_of_name.startswith(' -'):
            rest_of_name = rest_of_name[2:]

    formatted_dt = dt.strftime(target_fmt)

    if dt and ((has_real_ext and rest_of_name == name_ext) or rest_of_name == ""):
        replacements_made = []
        new_name = f"{existing_prefix}{formatted_dt}{rest_of_name}"
    else:
        # Apply replacements to the filename (excluding the date prefix and extension)
        name_part, ext = os.path.splitext(rest_of_name)
        
        replacements_made = []
        
        for pattern, repl, is_regex in REPLACEMENTS:
            try:
                old_name_part = name_part
                if is_regex:
                    name_part = re.sub(pattern, repl, name_part)
                else:
                    name_part = name_part.replace(pattern, repl)
                    
                if old_name_part != name_part:
                    replacements_made.append((pattern, repl))
            except Exception as e:
                print_error(f"[-] Error applying replacement '{pattern}' to '{name_part}': {e}")
                
        # Clean up invalid Windows chars and leading/trailing spaces/dots
        name_part = re.sub(r'[\\/*?:"<>|]', '', name_part).strip(" .")
        
        # If name_part becomes empty after replacements, provide a default
        if not name_part:
            name_part = "Unnamed_File"
            
        rest_of_name = name_part + ext
        new_name = f"{existing_prefix}{formatted_dt} - {rest_of_name}"
    
    if new_name == filename:
        return None, "Already perfectly formatted with date prefix and no replacements applied", []
        
    return new_name, None, replacements_made

def get_safe_target_path(directory: str, filename: str) -> str:
    """
    Generates a unique file path within the given directory to avoid overwriting.
    
    Args:
        directory (str): The directory where the file will reside.
        filename (str): The desired filename.
        
    Returns:
        str: A safe, unique file path.
    """
    target_path = os.path.join(directory, filename)
    name_part, ext = os.path.splitext(filename)
    counter = 1
    
    while os.path.exists(target_path):
        new_name = f"{name_part} ({counter}){ext}"
        target_path = os.path.join(directory, new_name)
        counter += 1
        
    return target_path

def rename_file(filepath: str, directory: str, filename: str) -> bool:
    """
    Handles the date extraction, replacements, and renaming operation for a single file.
    
    Args:
        filepath (str): The absolute path to the source file.
        directory (str): The directory of the file.
        filename (str): The current name of the file.
        
    Returns:
        bool: True if renamed or skipped intentionally, False if an error occurred.
    """
    try:
        new_name, skip_reason, replacements_made = generate_new_filename(filename, filepath)
        if not new_name:
            # File is already correctly named or couldn't be parsed
            print(f"[*] Skipping file...")
            print(f"    File: '{filename}'")
            print(f"    Reason: {skip_reason}\n")
            return True

        last_error = None
        for attempt in range(1, 4):
            try:
                new_filepath = get_safe_target_path(directory, new_name)
                final_name = os.path.basename(new_filepath)
                if attempt == 1:
                    print(f"[*] Renaming file...")
                    print(f"    From: '{filename}'")
                    print(f"    To:   '{final_name}'")
                    if replacements_made:
                        print(f"    Replacements applied:")
                        for pat, rep in replacements_made:
                            print(f"      - '{pat}' -> '{rep}'")
                os.rename(filepath, new_filepath)
                print(f"[+] Successfully renamed '{filename}'.\n")
                return True
            except PermissionError as e:
                last_error = f"Permission Denied renaming '{filename}': {e}"
                if attempt < 3:
                    time.sleep(0.4 * attempt)
                    continue
            except OSError as e:
                last_error = f"OS Error renaming '{filename}': {e}"
                if attempt < 3:
                    time.sleep(0.4 * attempt)
                    continue

        print_error(f"[-] {last_error}\n")
        return False
    except Exception as e:
        print_error(f"[-] Unexpected error renaming '{filename}': {e}\n")
        return False

def filter_eligible_files(directory: str) -> tuple:
    """
    Scans the directory for files that are eligible for renaming.
    """
    print(f"[*] Scanning directory '{directory}' for files to rename...")
    eligible_files = []
    
    try:
        files = os.listdir(directory)
    except PermissionError as e:
        print_error(f"[-] Permission Denied accessing directory '{directory}': {e}")
        return [], False
    except Exception as e:
        print_error(f"[-] Unexpected error accessing directory '{directory}': {e}")
        return [], False

    self_name = os.path.basename(__file__)
    self_bat = os.path.splitext(self_name)[0] + ".bat"

    for filename in files:
        filepath = os.path.join(directory, filename)
        
        try:
            if not os.path.isfile(filepath):
                continue
        except OSError:
            continue
            
        # Ignore system/script files, files starting with _, or .py/.url/.lnk files
        if filename.startswith('!-') or filename.startswith('_') or filename in (self_name, self_bat) or filename.lower().endswith(('.py', '.url', '.lnk')):
            continue
            
        eligible_files.append(filename)
        
    print(f"[+] Found {len(eligible_files)} eligible file(s) for renaming evaluation.\n")
    return eligible_files, True

def main():
    """
    Main execution function. Orchestrates the filtering, date-based renaming,
    and string/regex replacing of files within the script's directory.
    """
    print("=" * 60)
    print("   Noterun Date-Based Rename & Replace Script Initialized")
    print("=" * 60)
    
    script_dir, exit_code = resolve_working_directory()
    if script_dir is None:
        return exit_code
    files_to_process, scan_ok = filter_eligible_files(script_dir)
    if not scan_ok:
        return 1
    
    if not files_to_process:
        print("[*] No files to process. Exiting.")
        return 0
        
    print("-" * 60)
    
    success_count = 0
    failure_count = 0
    
    for filename in files_to_process:
        filepath = os.path.join(script_dir, filename)
        if rename_file(filepath, script_dir, filename):
            success_count += 1
        else:
            failure_count += 1
            
    print("-" * 60)
    print(f"[*] Renaming process completed.")
    print(f"[+] Processed successfully: {success_count}")
    
    if failure_count > 0:
        print_error(f"[-] Errors encountered: {failure_count}")
        return 1
    else:
        print("[+] All files processed without errors!")
        return 0

if __name__ == '__main__':
    try:
        exit_code = main()
        sys.exit(exit_code)
    except KeyboardInterrupt:
        print("\n[*] Process interrupted by user.")
        sys.exit(0)
    except Exception as e:
        print_error(f"[-] Fatal error: {e}")
        sys.exit(1)
