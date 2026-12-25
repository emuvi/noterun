# Copyright (c) 2026 emuvi
# SPDX-License-Identifier: MIT

"""
!-RUN-MOVE_PARENT.py - Move Eligible Files to the Parent Directory

Overview:
    Scans the target directory (non-recursively) and moves all eligible files into
    its immediate parent directory. Directories, this script and its `.bat`
    launcher, and any files starting with `!-` are skipped. Naming collisions in the
    parent directory are resolved safely by appending ` (1)`, ` (2)`, etc. before
    the file extension, with automatic retries on transient filesystem locks.
    Aborts safely if the target directory is already a filesystem root.

Parameters:
    Command-Line Arguments:
        --ask-dir: Optional flag. Prompts interactively on stdin for the source
            directory whose files will be moved to its parent directory.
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
import shutil
import sys
import time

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


def get_safe_target_path(target_dir: str, filename: str) -> str:
    """
    Generates a safe target path to avoid overwriting existing files.
    Appends (1), (2), etc., to the filename if a file with the same name already exists.
    
    Args:
        target_dir (str): The directory where the file will be moved.
        filename (str): The original name of the file.
        
    Returns:
        str: A safe, unique file path in the target directory.
    """
    base, ext = os.path.splitext(filename)
    target_path = os.path.join(target_dir, filename)
    counter = 1
    
    while os.path.exists(target_path):
        new_name = f"{base} ({counter}){ext}"
        target_path = os.path.join(target_dir, new_name)
        counter += 1
        
    return target_path

def move_file(source_path: str, target_dir: str) -> bool:
    """
    Moves a single file to the target directory while handling potential naming collisions
    and file system errors.
    
    Args:
        source_path (str): The absolute path to the source file.
        target_dir (str): The absolute path to the destination directory.
        
    Returns:
        bool: True if the file was moved successfully, False otherwise.
    """
    filename = os.path.basename(source_path)
    last_error = None

    for attempt in range(1, 4):
        target_path = get_safe_target_path(target_dir, filename)
        if attempt == 1:
            print(f"[*] Moving '{filename}'...")
            print(f"    Source: {source_path}")
            print(f"    Target: {target_path}")
        try:
            shutil.move(source_path, target_path)
            print(f"[+] Successfully moved '{filename}'.\n")
            return True
        except FileNotFoundError as e:
            print_error(f"[-] File Not Found Error for '{filename}': {e}\n")
            return False
        except PermissionError as e:
            last_error = f"Permission Denied while moving '{filename}': {e}"
            if attempt < 3:
                time.sleep(0.4 * attempt)
                continue
        except OSError as e:
            last_error = f"OS Error while moving '{filename}': {e}"
            if attempt < 3:
                time.sleep(0.4 * attempt)
                continue
        except Exception as e:
            last_error = f"An unexpected error occurred while moving '{filename}': {e}"
            break

    print_error(f"[-] {last_error}\n")
    return False

def filter_eligible_files(directory: str) -> tuple:
    """
    Filters files in the given directory to find those eligible for moving.
    Ignores directories, the script itself, and files starting with '!-'.
    
    Args:
        directory (str): The directory to scan.
        
    Returns:
        tuple: (list of eligible filenames, bool indicating whether scanning succeeded)
    """
    print(f"[*] Scanning directory '{directory}' for files to move...")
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

        # Only process files
        try:
            if not os.path.isfile(filepath):
                continue
        except OSError:
            continue

        # Skip system/script files or files explicitly marked with '!-RUN' or similar
        if filename.startswith('!-') or filename in (self_name, self_bat):
            print(f"[*] Skipping excluded script or system file: '{filename}'")
            continue

        eligible_files.append(filename)
        
    print(f"[+] Found {len(eligible_files)} eligible file(s) to move.\n")
    return eligible_files, True

def main():
    """
    Main execution function. Orchestrates the scanning, filtering, and moving
    of eligible files to the parent directory.
    """
    print("=" * 50)
    print("   Noterun Move to Parent Script Initialized")
    print("=" * 50)
    
    script_dir, exit_code = resolve_working_directory()
    if script_dir is None:
        return exit_code
    parent_dir = os.path.dirname(script_dir)
    
    print(f"[*] Current Directory: {script_dir}")
    print(f"[*] Target Parent Directory: {parent_dir}\n")

    if os.path.abspath(script_dir) == os.path.abspath(parent_dir):
        print_error("[-] Current directory has no parent directory (filesystem root). Aborting.")
        return 1

    files_to_move, scan_ok = filter_eligible_files(script_dir)
    if not scan_ok:
        return 1
    
    if not files_to_move:
        print("[*] No files to move. Exiting.")
        return 0
        
    print("-" * 50)
    
    success_count = 0
    failure_count = 0
    
    for filename in files_to_move:
        filepath = os.path.join(script_dir, filename)
        if move_file(filepath, parent_dir):
            success_count += 1
        else:
            failure_count += 1

    print("-" * 50)
    print(f"[*] Move process completed.")
    print(f"[+] Successful moves: {success_count}")
    
    if failure_count > 0:
        print_error(f"[-] Failed moves: {failure_count}")
        return 1
    else:
        print("[+] All files moved successfully!")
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
