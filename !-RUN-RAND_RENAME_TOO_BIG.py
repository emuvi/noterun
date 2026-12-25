"""
!-RUN-RAND_RENAME_TOO_BIG.py - Randomly Rename PDFs and Quarantine Oversized PDFs (>300 MB)

Overview:
    Asks for explicit `"yes"` confirmation, scans `.pdf` files in the target
    directory (non-recursively, skipping `!-` prefixed files), moves any PDF larger
    than 300 MB into a `Too Big` subfolder (resolving name collisions with ` (1)`,
    ` (2)`, etc.), and renames all remaining PDFs to
    `RAND <18-character uppercase alphanumeric string>.pdf`.

Parameters:
    Command-Line Arguments:
        --ask-dir: Optional flag. Prompts interactively on stdin for the target
            directory to process instead of using the current working directory.
    Interactive Prompts:
        - Target directory path (only when `--ask-dir` is passed).
        - Confirmation prompt (`"Do you want to proceed with random renaming all files in ...? (yes/no): "`);
          proceeds only when the user enters `"yes"`.
    Configuration Constants:
        None (the `300 * 1024 * 1024` byte threshold and 18-character random token
        length are defined inline).

Environment Variables:
    None directly read by the script. Standard OS environment variables referenced
    inside a path entered at the `--ask-dir` prompt are expanded via
    `os.path.expandvars()`.
"""

import os
import random
import shutil
import string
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


def get_random_name(length=18):
    characters = string.ascii_uppercase + string.digits
    return ''.join(random.choice(characters) for i in range(length))


def get_safe_target_path(directory, filename):
    target_path = os.path.join(directory, filename)
    base, ext = os.path.splitext(filename)
    counter = 1
    while os.path.exists(target_path):
        target_path = os.path.join(directory, f"{base} ({counter}){ext}")
        counter += 1
    return target_path


def rename_files_in_directory():
    current_dir = os.getcwd()
    failures = 0

    try:
        entries = os.listdir(current_dir)
    except OSError as e:
        print(f"[-] Error listing directory '{current_dir}': {e}", file=sys.stderr)
        return 1

    for filename in entries:
        file_path = os.path.join(current_dir, filename)

        try:
            if not os.path.isfile(file_path):
                continue
        except OSError:
            continue

        if filename.startswith("!-"):
            continue
        file_extension = os.path.splitext(filename)[1].lower()
        if file_extension != '.pdf':
            continue

        try:
            file_size = os.path.getsize(file_path)
        except OSError as e:
            failures += 1
            print(f"[-] Failed to get size of '{filename}': {e}", file=sys.stderr)
            continue

        if file_size > 300 * 1024 * 1024:
            moved = False
            last_error = None
            for attempt in range(1, 4):
                try:
                    too_big_dir = os.path.join(current_dir, 'Too Big')
                    os.makedirs(too_big_dir, exist_ok=True)
                    dest_path = get_safe_target_path(too_big_dir, filename)
                    shutil.move(file_path, dest_path)
                    print(f'Moved to Too Big: {filename}')
                    moved = True
                    break
                except OSError as e:
                    last_error = e
                    if attempt < 3:
                        time.sleep(0.4 * attempt)
                except Exception as e:
                    last_error = e
                    break
            if not moved:
                failures += 1
                print(f"[-] Failed to move '{filename}' to Too Big: {last_error}", file=sys.stderr)
            continue

        renamed = False
        last_error = None
        for attempt in range(1, 4):
            new_name = "RAND " + get_random_name() + file_extension
            new_file_path = os.path.join(current_dir, new_name)
            while os.path.exists(new_file_path):
                new_name = "RAND " + get_random_name() + file_extension
                new_file_path = os.path.join(current_dir, new_name)

            try:
                os.rename(file_path, new_file_path)
                print(f'Renamed: {filename} -> {new_name}')
                renamed = True
                break
            except OSError as e:
                last_error = e
                if attempt < 3:
                    time.sleep(0.4 * attempt)
            except Exception as e:
                last_error = e
                break

        if not renamed:
            failures += 1
            print(f"[-] Failed to rename '{filename}': {last_error}", file=sys.stderr)

    return 1 if failures > 0 else 0


def main():
    target_dir, exit_code = resolve_working_directory()
    if target_dir is None:
        return exit_code

    target_label = f"'{target_dir}'" if "--ask-dir" in sys.argv[1:] else "the current directory"
    try:
        proceed = read_input(
            f"Do you want to proceed with random renaming all files in {target_label}? (yes/no): ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print("\nOperation canceled.")
        return 0

    if proceed == 'yes':
        exit_code = rename_files_in_directory()
        print("Renaming completed.")
        return exit_code
    else:
        print("Operation canceled.")
        return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nOperation canceled.")
        sys.exit(0)
    except Exception as e:
        print(f"[-] Fatal error: {e}", file=sys.stderr)
        sys.exit(1)
