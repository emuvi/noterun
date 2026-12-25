# Copyright (c) 2026 emuvi
# SPDX-License-Identifier: MIT

"""
!-RUN-REMOVE_TIME.py - Strip Leading Date/Time Prefixes from Filenames

Overview:
    Scans the target directory (non-recursively) and strips recognized leading
    date/time prefixes (full or partial numeric formats and English/Portuguese
    month-name dates) from eligible filenames while preserving any leading
    `[ Prefix ] - ` tag and the rest of the filename. Skips files where removing the
    timestamp would leave an empty stem, as well as `!-` prefixed files and `.py`,
    `.url`, and `.lnk` files. Resolves collisions with ` (1)`, ` (2)`, etc.

Parameters:
    Command-Line Arguments:
        --ask-dir: Optional flag. Prompts interactively on stdin for the target
            directory to process instead of using the current working directory.
    Interactive Prompts:
        Target directory path (only when `--ask-dir` is passed).
    Configuration Constants:
        None.

Environment Variables:
    None directly read by the script. Standard OS environment variables referenced
    inside a path entered at the `--ask-dir` prompt are expanded via
    `os.path.expandvars()`.
"""

import os
import re
import sys
import time
import datetime
from typing import Optional, Tuple, List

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

def get_current_time() -> str:
    """
    Returns the current local time formatted as [HH:MM:SS].
    
    Returns:
        str: The formatted timestamp.
    """
    return time.strftime("[%H:%M:%S]")

def _extract_rest_if_valid_boundary(filename: str, length: int, fmt: str) -> Optional[str]:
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


def parse_date_prefix(filename: str) -> Tuple[Optional[datetime.datetime], str, Optional[str]]:
    """
    Attempts to parse a date/time prefix from the filename based on known full and partial formats.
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
    ]
    
    for length in range(25, 5, -1):
        if length > len(filename):
            continue
        prefix = filename[:length]
        for fmt in formats:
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

def remove_time_from_filename(filename: str) -> Tuple[Optional[str], Optional[str]]:
    """
    Checks if the filename contains any known time format added by the rename scripts
    and removes it, preserving prefixes and the rest of the filename.
    
    Args:
        filename (str): The current name of the file.
        
    Returns:
        tuple: (new_name, skip_reason). The newly generated filename, or None if no change is needed/possible.
    """
    # Check if there's a user prefix like "[ PREFIX ] - "
    match = re.match(r"^(\[ .*? \] - )(.*)$", filename)
    if match:
        prefix_part = match.group(1)
        name_to_parse = match.group(2)
    else:
        prefix_part = ""
        name_to_parse = filename
        
    _, ext = os.path.splitext(name_to_parse)
    dt, rest_part, fmt = parse_date_prefix(name_to_parse)
    if dt:
        if not rest_part or (ext and rest_part == ext):
            return None, "Removing time would leave file without name/extension"
        return f"{prefix_part}{rest_part}", None
        
    return None, "No matching time format found in filename"

def get_safe_target_path(directory: str, filename: str) -> str:
    """
    Generates a unique file path within the given directory to avoid overwriting.
    
    Args:
        directory (str): The destination directory path.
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
    Handles the operation to remove time from a single file's name.
    
    Args:
        filepath (str): The full path to the current file.
        directory (str): The directory containing the file.
        filename (str): The current name of the file.
        
    Returns:
        bool: True if operation was successful or file was cleanly skipped, False on error.
    """
    print(f"{get_current_time()} 🔹 [STEP] [rename_file] Starting - filepath: '{filepath}'")
    try:
        new_name, skip_reason = remove_time_from_filename(filename)
        if not new_name:
            print(f"{get_current_time()} ℹ️ [LOG] Skipping file '{filename}' - Reason: {skip_reason}")
            print(f"{get_current_time()} ✅ [SUCCESS] [rename_file] Completed gracefully without changes")
            return True

        last_error = None
        for attempt in range(1, 4):
            try:
                new_filepath = get_safe_target_path(directory, new_name)
                final_name = os.path.basename(new_filepath)
                if attempt == 1:
                    print(f"{get_current_time()} ℹ️ [LOG] Renaming file from '{filename}' to '{final_name}'")
                os.rename(filepath, new_filepath)
                print(f"{get_current_time()} ✅ [SUCCESS] [rename_file] Successfully renamed '{filename}' to '{final_name}'")
                return True
            except PermissionError as e:
                last_error = f"Permission Denied renaming '{filename}': {e}. Fix: Check if the file is open in another program and ensure you have write permissions."
                if attempt < 3:
                    time.sleep(0.4 * attempt)
                    continue
            except OSError as e:
                last_error = f"OS Error renaming '{filename}': {e}. Fix: Verify path validity and disk space."
                if attempt < 3:
                    time.sleep(0.4 * attempt)
                    continue

        print_error(f"{get_current_time()} 🔴 [ERROR] [rename_file] {last_error}")
        return False
    except Exception as e:
        print_error(f"{get_current_time()} 🔴 [ERROR] [rename_file] Unexpected error renaming '{filename}': {e}. Fix: Check logs for further details.")
        return False

def filter_eligible_files(directory: str) -> Tuple[List[str], bool]:
    """
    Scans the directory for files that are eligible for renaming.
    """
    print(f"{get_current_time()} 🔹 [STEP] [filter_eligible_files] Starting - directory: '{directory}'")
    eligible_files = []
    
    try:
        files = os.listdir(directory)
    except PermissionError as e:
        print_error(f"{get_current_time()} 🔴 [ERROR] [filter_eligible_files] Permission Denied accessing directory '{directory}': {e}. Fix: Ensure you have read permissions for the directory.")
        return [], False
    except Exception as e:
        print_error(f"{get_current_time()} 🔴 [ERROR] [filter_eligible_files] Unexpected error accessing directory '{directory}': {e}. Fix: Verify directory path and system state.")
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
            
        # Ignore system/script files or .py/.url/.lnk files
        if filename.startswith('!-') or filename in (self_name, self_bat) or filename.lower().endswith(('.py', '.url', '.lnk')):
            continue
            
        eligible_files.append(filename)
        
    print(f"{get_current_time()} ✅ [SUCCESS] [filter_eligible_files] Found {len(eligible_files)} eligible file(s) for renaming evaluation")
    return eligible_files, True

def print_summary_box(total: int, successes: int, failures: int) -> None:
    """
    Prints a visual summary box with Unicode drawing characters showing the final results.
    
    Args:
        total (int): Total number of files processed.
        successes (int): Total number of successfully renamed files.
        failures (int): Total number of failures during renaming.
    """
    print(f"\n{get_current_time()} 🔹 [STEP] [print_summary_box] Starting summary display")
    print("╔═══════════════════════════════════════════════╗")
    print("║          Processing Summary                   ║")
    print("╠═══════════════════════════════════════════════╣")
    print(f"║ Total Processed: {total:<29}║")
    print(f"║ Successes:       {successes:<29}║")
    print(f"║ Failures:        {failures:<29}║")
    print("╚═══════════════════════════════════════════════╝")
    print(f"{get_current_time()} ✅ [SUCCESS] [print_summary_box] Summary display completed\n")

def main() -> int:
    """
    Main execution function. Orchestrates the filtering and renaming
    of files within the script's directory to remove time formats.
    
    Returns:
        int: Exit code (0 for success, 1 for errors).
    """
    print("=" * 50)
    print(f"{get_current_time()} 🔹 [STEP] [main] Noterun Remove-Time Rename Script Initialized")
    print("=" * 50)
    
    script_dir, exit_code = resolve_working_directory()
    if script_dir is None:
        return exit_code
    files_to_process, scan_ok = filter_eligible_files(script_dir)
    if not scan_ok:
        return 1
    
    if not files_to_process:
        print(f"{get_current_time()} ℹ️ [LOG] No eligible files to process. Exiting.")
        return 0
        
    print("-" * 50)
    
    success_count = 0
    failure_count = 0
    total_files = len(files_to_process)
    
    for i, filename in enumerate(files_to_process, 1):
        print(f"{get_current_time()} 🔹 [STEP] [rename_cycle] Processing item {i} of {total_files}")
        print(f"{get_current_time()} ℹ️ [LOG] Processing: '{filename}' in directory '{script_dir}'")
        filepath = os.path.join(script_dir, filename)
        if rename_file(filepath, script_dir, filename):
            success_count += 1
        else:
            failure_count += 1
            
    print("-" * 50)
    print(f"{get_current_time()} ✅ [SUCCESS] [main] Renaming process completed")
    
    print_summary_box(total_files, success_count, failure_count)
    
    if failure_count > 0:
        print_error(f"{get_current_time()} 🔴 [ERROR] [main] Completed with {failure_count} errors")
        return 1
    else:
        print(f"{get_current_time()} ✅ [SUCCESS] [main] All files processed without errors!")
        return 0

if __name__ == '__main__':
    try:
        exit_code = main()
        sys.exit(exit_code)
    except KeyboardInterrupt:
        print("\n[*] Process interrupted by user.")
        sys.exit(0)
    except Exception as e:
        print_error(f"{get_current_time()} 🔴 [ERROR] [main] Fatal error: {e}")
        sys.exit(1)