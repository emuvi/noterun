# Copyright (c) 2026 emuvi
# SPDX-License-Identifier: MIT

"""
!-RUN-UPDATE_MTIME.py - Update File Access and Modification Timestamps to Now

Overview:
    Scans the target directory (non-recursively) and updates both the access time
    (`atime`) and modification time (`mtime`) of every eligible file to the current
    system time via `os.utime(filepath, None)`. Automatically clears Windows
    read-only attributes (`stat.S_IWRITE | stat.S_IREAD`) and retries if a
    `PermissionError` occurs. Skips directories, `!-` and `_` prefixed files, and
    `.py`, `.url`, and `.lnk` files.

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
import stat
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


def filter_eligible_files(directory: str) -> tuple:
    """
    Scans the directory for files that are eligible for modification time updates.
    
    Args:
        directory (str): The root directory to scan.
        
    Returns:
        tuple: (list of tuples (dirpath, filename), bool scan_ok).
    """
    print(f"[*] Scanning directory '{directory}' for files to update...")
    eligible_files = []

    try:
        entries = os.listdir(directory)
    except PermissionError as e:
        print_error(f"[-] Permission Denied accessing directory '{directory}': {e}")
        return [], False
    except Exception as e:
        print_error(f"[-] Unexpected error accessing directory '{directory}': {e}")
        return [], False

    self_name = os.path.basename(__file__)
    self_bat = os.path.splitext(self_name)[0] + ".bat"

    for filename in entries:
        filepath = os.path.join(directory, filename)
        
        try:
            if not os.path.isfile(filepath):
                continue
        except OSError:
            continue
            
        # Ignore system/script files, files starting with _, or .py/.url/.lnk files
        if filename.startswith('!-') or filename.startswith('_') or filename in (self_name, self_bat) or filename.lower().endswith(('.py', '.url', '.lnk')):
            continue
            
        eligible_files.append((directory, filename))
        
    print(f"[+] Found {len(eligible_files)} eligible file(s) for updating.\n")
    return eligible_files, True

def update_file_time(filepath: str, filename: str) -> bool:
    """
    Updates the modification and access time for a single file.
    
    Args:
        filepath (str): The absolute path to the target file.
        filename (str): The name of the file.
        
    Returns:
        bool: True if updated successfully, False if an error occurred.
    """
    print(f"[*] Updating file...")
    print(f"    File: '{filepath}'")
    last_error = None

    for attempt in range(1, 4):
        try:
            os.utime(filepath, None)
            print(f"[+] Successfully updated time for '{filename}'.\n")
            return True
        except PermissionError as e:
            last_error = f"Permission Denied updating '{filepath}': {e}"
            # Workaround: file might have read-only flag on Windows
            try:
                os.chmod(filepath, stat.S_IWRITE | stat.S_IREAD)
                os.utime(filepath, None)
                print(f"[+] Successfully updated time for '{filename}' (cleared read-only attribute).\n")
                return True
            except OSError:
                pass
            if attempt < 3:
                time.sleep(0.4 * attempt)
                continue
        except OSError as e:
            last_error = f"OS Error updating '{filepath}': {e}"
            if attempt < 3:
                time.sleep(0.4 * attempt)
                continue
        except Exception as e:
            last_error = f"Unexpected error updating '{filepath}': {e}"
            break

    print_error(f"[-] {last_error}\n")
    return False

def main() -> int:
    """
    Main execution function. Orchestrates the filtering and modification time
    updates of files within the script's directory.
    """
    print("=" * 50)
    print("   Noterun Modification Time Update Script Initialized")
    print("=" * 50)
    
    script_dir, exit_code = resolve_working_directory()
    if script_dir is None:
        return exit_code
    files_to_process, scan_ok = filter_eligible_files(script_dir)
    if not scan_ok:
        return 1
    
    if not files_to_process:
        print("[*] No files to process. Exiting.")
        return 0
        
    print("-" * 50)
    
    success_count = 0
    failure_count = 0
    
    for dirpath, filename in files_to_process:
        filepath = os.path.join(dirpath, filename)
        if update_file_time(filepath, filename):
            success_count += 1
        else:
            failure_count += 1
            
    print("-" * 50)
    print(f"[*] Update process completed.")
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
