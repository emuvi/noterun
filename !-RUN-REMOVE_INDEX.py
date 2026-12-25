# Copyright (c) 2026 emuvi
# SPDX-License-Identifier: MIT

"""
!-RUN-REMOVE_INDEX.py - Strip Sequential Numeric Index Prefixes from Filenames

Overview:
    Scans the target directory (non-recursively) and strips numeric index prefixes
    added by the index-renaming scripts—handling both `[ Prefix ] - 001 - <Name>`
    (preserving `[ Prefix ] - `) and `001 - <Name>`—from eligible filenames. Skips
    files without a matching index prefix, files where stripping the index would
    leave an empty name, `!-` prefixed files, and `.py`, `.url`, and `.lnk` files.
    Resolves collisions with ` (1)`, ` (2)`, etc.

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

def remove_index_from_filename(filename: str) -> Tuple[Optional[str], Optional[str]]:
    """
    Checks if the filename contains the index format added by the rename scripts
    and removes it, preserving the rest of the filename (e.g. prefix, time, original name).
    
    Args:
        filename (str): The current name of the file.
        
    Returns:
        tuple: (new_name, skip_reason). The newly generated filename, or None if no change is needed/possible.
    """
    # Pattern 1: [ PREFIX ] - 001 - filename
    pattern_prefix_index = r"^(\[ .*? \] - )\d+ - (.*)$"
    match = re.match(pattern_prefix_index, filename)
    if match:
        prefix_part = match.group(1)
        rest_part = match.group(2)
        if not rest_part:
            return None, "Removing index would leave file without name/extension"
        return f"{prefix_part}{rest_part}", None
        
    # Pattern 2: 001 - filename
    pattern_index = r"^\d+ - (.*)$"
    match = re.match(pattern_index, filename)
    if match:
        rest_part = match.group(1)
        if not rest_part:
            return None, "Removing index would leave file without name/extension"
        return rest_part, None
        
    return None, "No matching index format found in filename"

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
    Handles the operation to remove index from a single file's name.
    
    Args:
        filepath (str): The full path to the current file.
        directory (str): The directory containing the file.
        filename (str): The current name of the file.
        
    Returns:
        bool: True if operation was successful or file was cleanly skipped, False on error.
    """
    print(f"{get_current_time()} 🔹 [STEP] [rename_file] Starting - filepath: '{filepath}'")
    try:
        new_name, skip_reason = remove_index_from_filename(filename)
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
    of files within the script's directory to remove index formats.
    
    Returns:
        int: Exit code (0 for success, 1 for errors).
    """
    print("=" * 50)
    print(f"{get_current_time()} 🔹 [STEP] [main] Noterun Remove-Index Rename Script Initialized")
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
