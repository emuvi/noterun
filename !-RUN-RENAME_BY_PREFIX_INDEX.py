# Copyright (c) 2026 emuvi
# SPDX-License-Identifier: MIT

"""
!-RUN-RENAME_BY_PREFIX_INDEX.py - Prepend Custom Prefix and Sequential Numeric Index

Overview:
    Prompts the user for a custom prefix string, scans the target directory
    (non-recursively), sorts eligible files by modification time (oldest first),
    detects the highest existing `[ ... ] - NNN - ` index, and renames unprefixed
    files into:
        `[ <Prefix> ] - <Index> - <OriginalName>`
    starting at `max_existing_index + 1`. Skips files already matching the
    prefix-index pattern, `!-` and `_` prefixed files, and `.py`, `.url`, and `.lnk`
    files. Resolves collisions with ` (1)`, ` (2)`, etc.

Parameters:
    Command-Line Arguments:
        --ask-dir: Optional flag. Prompts interactively on stdin for the target
            directory to process instead of using the current working directory.
    Interactive Prompts:
        - Target directory path (only when `--ask-dir` is passed).
        - Custom prefix string (`"Enter the string to use as prefix: "`); characters
          invalid in Windows filenames are stripped automatically.
    Configuration Constants:
        INDEX_PADDING (int): Number of zero-padded digits in the sequential index
            (default: `3`, producing `001`, `002`, etc.).

Environment Variables:
    None directly read by the script. Standard OS environment variables referenced
    inside a path entered at the `--ask-dir` prompt are expanded via
    `os.path.expandvars()`.
"""

import os
import sys
import re
import time
from typing import Optional, List, Tuple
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

# Global variable for the number of zero-padded places in the index
INDEX_PADDING = 3

def get_current_time() -> str:
    """
    Returns the current time in HH:MM:SS format.
    
    Returns:
        str: Current time formatted as a string.
    """
    return datetime.now().strftime("%H:%M:%S")

def log_info(func_name: str, message: str) -> None:
    """
    Logs a general informational message.
    
    Args:
        func_name (str): The name of the function generating the log.
        message (str): The message to log.
    """
    print(f"[{get_current_time()}] ℹ️ [LOG] [{func_name}] {message}")

def log_step(func_name: str, message: str) -> None:
    """
    Logs a step start, execution, or process beginning.
    
    Args:
        func_name (str): The name of the function generating the log.
        message (str): The step message to log.
    """
    print(f"[{get_current_time()}] 🔹 [STEP] [{func_name}] {message}")

def log_success(func_name: str, message: str) -> None:
    """
    Logs a successful step completion or operation.
    
    Args:
        func_name (str): The name of the function generating the log.
        message (str): The success message to log.
    """
    print(f"[{get_current_time()}] ✅ [SUCCESS] [{func_name}] {message}")

def log_error(func_name: str, message: str) -> None:
    """
    Logs an error occurrence or failure to stderr.
    
    Args:
        func_name (str): The name of the function generating the log.
        message (str): The error details.
    """
    print(f"[{get_current_time()}] 🔴 [ERROR] [{func_name}] {message}", file=sys.stderr)

def print_summary_box(total: int, successes: int, failures: int) -> None:
    """
    Prints a visual summary box with Unicode drawing characters.
    
    Args:
        total (int): Total number of files processed.
        successes (int): Number of successful operations.
        failures (int): Number of failed operations.
    """
    box_width = 47
    print(f"╔{'═' * box_width}╗")
    print(f"║{'Processing Summary'.center(box_width)}║")
    print(f"╠{'═' * box_width}╣")
    print(f"║ Total Processed: {str(total).ljust(box_width - 17)}║")
    print(f"║ Successes:       {str(successes).ljust(box_width - 17)}║")
    print(f"║ Failures:        {str(failures).ljust(box_width - 17)}║")
    print(f"╚{'═' * box_width}╝")

def is_already_prefixed(filename: str) -> bool:
    """
    Checks if the filename is already prefixed with the required format.
    
    Args:
        filename (str): The name of the file to check.
        
    Returns:
        bool: True if already prefixed, False otherwise.
    """
    pattern = rf"^\[ .*? \] - \d{{{INDEX_PADDING}}} - "
    return bool(re.match(pattern, filename))

def generate_new_filename(filename: str, index: int, user_prefix: str) -> Optional[str]:
    """
    Generates the targeted standard filename with the user prefix and index.
    
    Args:
        filename (str): The current name of the file.
        index (int): The current index to apply.
        user_prefix (str): The prefix entered by the user.
        
    Returns:
        Optional[str]: The newly generated formatted filename, or None if already correctly named.
    """
    if is_already_prefixed(filename):
        return None

    # Format the index with leading zeros based on INDEX_PADDING
    formatted_index = f"{index:0{INDEX_PADDING}d}"
    new_name = f"[ {user_prefix} ] - {formatted_index} - {filename}"
    
    return new_name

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

def rename_file(filepath: str, directory: str, filename: str, index: int, user_prefix: str) -> bool:
    """
    Handles the prefixing and renaming operation for a single file.
    
    Args:
        filepath (str): The absolute path to the source file.
        directory (str): The directory of the file.
        filename (str): The current name of the file.
        index (int): The index to use for prefixing.
        user_prefix (str): The prefix string from user input.
        
    Returns:
        bool: True if renamed or skipped intentionally, False if an error occurred.
    """
    func_name = "rename_file"
    log_step(func_name, f"Starting rename evaluation for '{filename}' with index {index} and prefix '{user_prefix}'")
    
    try:
        new_name = generate_new_filename(filename, index, user_prefix)
        if not new_name:
            log_info(func_name, f"File '{filename}' is already correctly named. Skipping rename.")
            log_success(func_name, f"Completed evaluation for '{filename}' without changes.")
            return True

        last_error = None
        for attempt in range(1, 4):
            try:
                new_filepath = get_safe_target_path(directory, new_name)
                final_name = os.path.basename(new_filepath)
                if attempt == 1:
                    log_info(func_name, f"Renaming from '{filename}' to '{final_name}'")
                os.rename(filepath, new_filepath)
                log_success(func_name, f"Successfully renamed '{filename}' to '{final_name}'")
                return True
            except PermissionError as e:
                last_error = f"Permission Denied renaming '{filename}': {e}. Ensure file is not in use."
                if attempt < 3:
                    time.sleep(0.4 * attempt)
                    continue
            except OSError as e:
                last_error = f"OS Error renaming '{filename}': {e}. Check filesystem permissions or path limits."
                if attempt < 3:
                    time.sleep(0.4 * attempt)
                    continue

        log_error(func_name, last_error or f"Failed renaming '{filename}'.")
        return False
    except Exception as e:
        log_error(func_name, f"Unexpected error renaming '{filename}': {e}.")
        return False

def filter_eligible_files(directory: str) -> Tuple[List[str], bool]:
    """
    Scans the directory for files that are eligible for renaming.
    """
    func_name = "filter_eligible_files"
    log_step(func_name, f"Starting scan in directory '{directory}'")
    
    eligible_files = []
    
    try:
        files = os.listdir(directory)
    except PermissionError as e:
        log_error(func_name, f"Permission Denied accessing directory '{directory}': {e}")
        return [], False
    except Exception as e:
        log_error(func_name, f"Unexpected error accessing directory '{directory}': {e}")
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
        
    log_success(func_name, f"Completed scan. Found {len(eligible_files)} eligible file(s).")
    return eligible_files, True

def get_max_existing_index(files_to_process: List[str]) -> int:
    """
    Scans the eligible files to find the highest existing index to prevent duplications.
    
    Args:
        files_to_process (List[str]): List of filenames to process.
        
    Returns:
        int: The highest existing index found.
    """
    func_name = "get_max_existing_index"
    log_step(func_name, "Starting to scan for max existing index")
    
    max_existing_index = 0
    pattern = rf"^\[ .*? \] - (\d{{{INDEX_PADDING}}}) - "
    
    for filename in files_to_process:
        match = re.match(pattern, filename)
        if match:
            try:
                idx = int(match.group(1))
                if idx > max_existing_index:
                    max_existing_index = idx
            except ValueError:
                log_error(func_name, f"Failed to parse index from '{filename}'")
                pass
                
    log_success(func_name, f"Completed. Max existing index found: {max_existing_index}")
    return max_existing_index

def process_renaming_cycle(files_to_process: List[str], script_dir: str, start_index: int, user_prefix: str) -> Tuple[int, int]:
    """
    Orchestrates the iteration over files and manages the loop logging and renaming calls.
    
    Args:
        files_to_process (List[str]): Files eligible for renaming.
        script_dir (str): The directory containing the files.
        start_index (int): The index to start assigning to new files.
        user_prefix (str): The prefix string to add to the files.
        
    Returns:
        Tuple[int, int]: A tuple containing (success_count, failure_count).
    """
    func_name = "process_renaming_cycle"
    total_files = len(files_to_process)
    log_step(func_name, f"Starting renaming cycle for {total_files} files with start index {start_index}")
    
    success_count = 0
    failure_count = 0
    current_index = start_index
    
    for i, filename in enumerate(files_to_process, 1):
        log_step(func_name, f"Processing item {i} of {total_files}")
        filepath = os.path.join(script_dir, filename)
        log_info(func_name, f"Processing: '{filename}'")
        
        if is_already_prefixed(filename):
            log_info(func_name, f"Skipping file '{filename}' - already correctly prefixed")
            success_count += 1
            log_success(func_name, f"Item {i} handled successfully (skipped)")
            continue
            
        if rename_file(filepath, script_dir, filename, current_index, user_prefix):
            success_count += 1
            current_index += 1
            log_success(func_name, f"Item {i} renamed successfully")
        else:
            failure_count += 1
            log_error(func_name, f"Failed to rename item {i}")
            
    log_success(func_name, f"Completed renaming cycle. Successes: {success_count}, Failures: {failure_count}")
    return success_count, failure_count

def main():
    """
    Main execution function. Orchestrates the filtering, prefix-index calculation,
    and renaming process for files within the script's directory.
    """
    func_name = "main"
    print("=" * 50)
    print("   Noterun Prefix-Index Rename Script Initialized")
    print("=" * 50)
    log_step(func_name, "Starting main process")

    script_dir, exit_code = resolve_working_directory()
    if script_dir is None:
        return exit_code

    try:
        user_prefix = read_input("Enter the string to use as prefix: ").strip()
    except (EOFError, KeyboardInterrupt):
        log_info(func_name, "Operation canceled by user.")
        return 0

    user_prefix = re.sub(r'[\\/*?:"<>|]', '', user_prefix).strip()
    if not user_prefix:
        log_info(func_name, "No valid prefix entered. Exiting.")
        return 0

    files_to_process, scan_ok = filter_eligible_files(script_dir)
    if not scan_ok:
        return 1
    
    if not files_to_process:
        log_info(func_name, "No files to process. Exiting.")
        print_summary_box(0, 0, 0)
        return 0
        
    # Sort files to ensure consistent indexing (by modification time, oldest first)
    log_step(func_name, "Sorting files by modification time")
    def _safe_mtime(fname: str) -> float:
        try:
            return os.path.getmtime(os.path.join(script_dir, fname))
        except OSError:
            return 0.0
    files_to_process.sort(key=_safe_mtime)
    log_success(func_name, "Files sorted successfully")
    
    max_existing_index = get_max_existing_index(files_to_process)
    current_index = max_existing_index + 1
    
    success_count, failure_count = process_renaming_cycle(files_to_process, script_dir, current_index, user_prefix)
    
    log_step(func_name, "Generating summary report")
    print_summary_box(len(files_to_process), success_count, failure_count)
    log_success(func_name, "Main process completed")
    
    if failure_count > 0:
        return 1
    else:
        return 0

if __name__ == '__main__':
    try:
        exit_code = main()
        sys.exit(exit_code)
    except KeyboardInterrupt:
        print("\n[*] Process interrupted by user.")
        sys.exit(0)
    except Exception as e:
        log_error("main", f"Fatal error: {e}")
        sys.exit(1)