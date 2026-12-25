# Copyright (c) 2026 emuvi
# SPDX-License-Identifier: MIT

"""
!-RUN-REMOVE_OLD_UNDERSCORES.py - Remove Single Leading Underscore from Aged Files

Overview:
    Scans the target directory (non-recursively) for files starting with a single
    leading underscore (`_`) and strips that leading underscore (plus any
    immediately following spaces) if the file has not been modified for more than
    `MIN_DAYS_WITHOUT_MODIFICATION` days. Files starting with two or more
    underscores (`__*`), `!-` prefixed files, and `.py`, `.url`, and `.lnk` files
    are ignored. Naming collisions are resolved safely with ` (1)`, ` (2)`, etc.

Parameters:
    Command-Line Arguments:
        --ask-dir: Optional flag. Prompts interactively on stdin for the target
            directory to process instead of using the current working directory.
    Interactive Prompts:
        Target directory path (only when `--ask-dir` is passed).
    Configuration Constants:
        MIN_DAYS_WITHOUT_MODIFICATION (int | float): Minimum age in days since the
            file's last modification (`mtime`) required before removing its leading
            underscore (default: `7`; supports fractional days such as `0.5`).

Environment Variables:
    None directly read by the script. Standard OS environment variables referenced
    inside a path entered at the `--ask-dir` prompt are expanded via
    `os.path.expandvars()`.
"""

import os
import sys
import time
from typing import Optional, Tuple, List

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

# ==============================================================================
# CONFIGURATION
# ==============================================================================
# Minimum number of days without modification before removing the leading "_"
# (supports integers or decimals, e.g. 7 = 1 week, 1 = 24 hours, 0.5 = 12 hours)
MIN_DAYS_WITHOUT_MODIFICATION = 7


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

def remove_underscore_from_filename(filename: str) -> Tuple[Optional[str], Optional[str]]:
    """
    Checks if the filename starts with exactly one underscore and removes it
    along with any spaces immediately following it. Files starting with two or
    more underscores are ignored.
    
    Args:
        filename (str): The current name of the file.
        
    Returns:
        tuple: (new_name, skip_reason). The newly generated filename, or None if no change is needed/possible.
    """
    if not filename.startswith("_"):
        return None, "Filename does not start with an underscore"

    if filename.startswith("__"):
        return None, "Filename starts with two or more underscores"

    new_name = filename[1:].lstrip()
    _, orig_ext = os.path.splitext(filename)
    if not new_name or (orig_ext and new_name == orig_ext):
        return None, "Removing leading underscore would leave file without name/extension"

    return new_name, None

def check_file_age(
    filepath: str,
    reference_time: Optional[float] = None,
    min_days: Optional[float] = None,
) -> Tuple[Optional[bool], str]:
    """
    Checks whether a file has not been modified for more than the configured threshold.
    
    Args:
        filepath (str): The full path to the file.
        reference_time (Optional[float]): Reference epoch timestamp. Defaults to current time.
        min_days (Optional[float]): Minimum days without modification. Defaults to MIN_DAYS_WITHOUT_MODIFICATION.
        
    Returns:
        tuple: (is_older_than_threshold, message). Returns (True, detail) when older than
            the configured threshold, (False, reason) when modified more recently,
            or (None, error_message) on OS error.
    """
    try:
        mtime = os.path.getmtime(filepath)
    except PermissionError as e:
        return None, f"Permission Denied reading modification time of '{filepath}': {e}. Fix: Ensure you have read permissions for the file."
    except OSError as e:
        return None, f"OS Error reading modification time of '{filepath}': {e}. Fix: Verify the file still exists and is accessible."

    threshold_days = MIN_DAYS_WITHOUT_MODIFICATION if min_days is None else min_days
    threshold_seconds = threshold_days * 24 * 60 * 60
    now = time.time() if reference_time is None else reference_time
    age_seconds = now - mtime
    age_days = age_seconds / 86400
    mtime_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime))

    if age_seconds > threshold_seconds:
        return True, f"Last modified {age_days:.1f} day(s) ago ({mtime_str})"

    return False, f"File modified within the last {threshold_days:g} day(s) ({age_days:.1f} day(s) ago, last modified: {mtime_str})"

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

def rename_file(
    filepath: str,
    directory: str,
    filename: str,
    reference_time: Optional[float] = None,
) -> bool:
    """
    Handles the operation to remove a single leading underscore (and trailing spaces after it)
    from a file's name if it has not been modified for more than MIN_DAYS_WITHOUT_MODIFICATION days.
    
    Args:
        filepath (str): The full path to the current file.
        directory (str): The directory containing the file.
        filename (str): The current name of the file.
        reference_time (Optional[float]): Reference epoch timestamp for age comparison.
        
    Returns:
        bool: True if operation was successful or file was cleanly skipped, False on error.
    """
    print(f"{get_current_time()} 🔹 [STEP] [rename_file] Starting - filepath: '{filepath}'")
    try:
        new_name, skip_reason = remove_underscore_from_filename(filename)
        if not new_name:
            print(f"{get_current_time()} ℹ️ [LOG] Skipping file '{filename}' - Reason: {skip_reason}")
            print(f"{get_current_time()} ✅ [SUCCESS] [rename_file] Completed gracefully without changes")
            return True

        is_old, age_message = check_file_age(filepath, reference_time=reference_time)
        if is_old is None:
            print_error(f"{get_current_time()} 🔴 [ERROR] [rename_file] {age_message}")
            return False
        if not is_old:
            print(f"{get_current_time()} ℹ️ [LOG] Skipping file '{filename}' - Reason: {age_message}")
            print(f"{get_current_time()} ✅ [SUCCESS] [rename_file] Completed gracefully without changes")
            return True

        print(f"{get_current_time()} ℹ️ [LOG] Eligible by age - {age_message}")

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
    Scans the directory for files starting with a single underscore that are eligible for evaluation.
    """
    print(f"{get_current_time()} 🔹 [STEP] [filter_eligible_files] Starting - directory: '{directory}'")
    eligible_files = []
    
    try:
        files = sorted(os.listdir(directory))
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

        # Only consider files starting with exactly one underscore
        if not filename.startswith('_') or filename.startswith('__'):
            continue
            
        eligible_files.append(filename)
        
    print(f"{get_current_time()} ✅ [SUCCESS] [filter_eligible_files] Found {len(eligible_files)} eligible file(s) for renaming evaluation")
    return eligible_files, True

def print_summary_box(total: int, successes: int, failures: int) -> None:
    """
    Prints a visual summary box with Unicode drawing characters showing the final results.
    
    Args:
        total (int): Total number of files processed.
        successes (int): Total number of successfully processed files.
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
    of files within the script's directory to remove a single leading underscore
    when unmodified for more than MIN_DAYS_WITHOUT_MODIFICATION days.
    
    Returns:
        int: Exit code (0 for success, 1 for errors).
    """
    print("=" * 50)
    print(f"{get_current_time()} 🔹 [STEP] [main] Noterun Remove-Old-Underscores Rename Script Initialized")
    print(f"{get_current_time()} ℹ️ [LOG] Minimum age without modification: {MIN_DAYS_WITHOUT_MODIFICATION:g} day(s)")
    print("=" * 50)
    
    script_dir, exit_code = resolve_working_directory()
    if script_dir is None:
        return exit_code
    reference_time = time.time()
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
        if rename_file(filepath, script_dir, filename, reference_time=reference_time):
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
