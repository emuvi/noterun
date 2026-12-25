# Copyright (c) 2026 emuvi
# SPDX-License-Identifier: MIT

"""
!-RUN-CONVERT_PNG_TO_JPG.py - Convert PNG Images to JPEG Format

Overview:
    Scans the target directory (non-recursively) for `.png` images and converts each
    one to `<stem>.jpg` (JPEG quality `95`) using `Pillow`. Images with alpha
    transparency (`RGBA`, `LA`, or palette transparency) are composited onto a solid
    white RGB background before saving. Skips any PNG whose target `.jpg` file
    already exists, and optionally deletes converted source PNGs according to
    `DELETE_ORIGIN_FILES`.

Parameters:
    Command-Line Arguments:
        --ask-dir: Optional flag. Prompts interactively on stdin for the target
            directory to process instead of using the current working directory.
    Interactive Prompts:
        - Target directory path (only when `--ask-dir` is passed).
        - Confirmation (`Y/N`) to delete converted source `.png` files (when
          `DELETE_ORIGIN_FILES` is `None`).
    Configuration Constants:
        DELETE_ORIGIN_FILES (Optional[bool]): `True` deletes converted `.png` files
            automatically, `False` keeps them, `None` prompts (`default: None`).

Environment Variables:
    None directly read by the script. Standard OS environment variables referenced
    inside a path entered at the `--ask-dir` prompt are expanded via
    `os.path.expandvars()`.
"""

import os
import sys
import time
import warnings

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

warnings.filterwarnings("ignore", category=UserWarning)
warnings.filterwarnings("ignore", category=DeprecationWarning)

try:
    from PIL import Image
except ImportError as e:
    print(f"[-] Required library 'Pillow' is not installed: {e}. Install with: pip install Pillow", file=sys.stderr)
    sys.exit(1)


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


# ==============================================================================
# GLOBAL CONFIGURATION
# ==============================================================================
# Determines whether to delete origin files after processing.
# True  -> Deletes the files automatically without asking.
# False -> Keeps the files without asking.
# None  -> Prompts the user to decide.
DELETE_ORIGIN_FILES = None
# ==============================================================================

def convert_image(filepath: str, directory: str, filename: str) -> tuple:
    """
    Handles the operation to convert a single PNG file to JPG.
    """
    jpg_filename = os.path.splitext(filename)[0] + ".jpg"
    jpg_path = os.path.join(directory, jpg_filename)

    if os.path.exists(jpg_path):
        print(f"[*] Skipping file...")
        print(f"    File: '{filename}'")
        print(f"    Reason: Target '{jpg_filename}' already exists\n")
        return True, False

    last_error = None
    for attempt in range(1, 4):
        try:
            if attempt == 1:
                print(f"[*] Converting file...")
                print(f"    From: '{filename}'")
                print(f"    To:   '{jpg_filename}'")

            with Image.open(filepath) as img:
                # Composite alpha transparency onto white background when present
                if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                    try:
                        rgba = img.convert("RGBA")
                        background = Image.new("RGB", rgba.size, (255, 255, 255))
                        background.paste(rgba, mask=rgba.split()[-1])
                        rgb_im = background
                    except Exception:
                        rgb_im = img.convert("RGB")
                else:
                    rgb_im = img.convert("RGB")

                rgb_im.save(jpg_path, quality=95)

            print(f"[+] Successfully converted '{filename}'.\n")
            return True, True
        except PermissionError as e:
            last_error = f"Permission Denied converting '{filename}': {e}"
            if attempt < 3:
                time.sleep(0.4 * attempt)
                continue
        except OSError as e:
            last_error = f"OS Error converting '{filename}': {e}"
            if attempt < 3:
                time.sleep(0.4 * attempt)
                continue
        except Exception as e:
            last_error = f"Unexpected error converting '{filename}': {e}"
            break

    if os.path.exists(jpg_path):
        try:
            os.remove(jpg_path)
        except OSError:
            pass
    print_error(f"[-] {last_error}\n")
    return False, False

def filter_eligible_files(directory: str) -> tuple:
    """
    Scans the directory for PNG files that are eligible for conversion.
    """
    print(f"[*] Scanning directory '{directory}' for PNG files to convert...")
    eligible_files = []
    
    try:
        files = os.listdir(directory)
    except PermissionError as e:
        print_error(f"[-] Permission Denied accessing directory '{directory}': {e}")
        return [], False
    except Exception as e:
        print_error(f"[-] Unexpected error accessing directory '{directory}': {e}")
        return [], False

    for filename in files:
        filepath = os.path.join(directory, filename)
        
        try:
            if not os.path.isfile(filepath):
                continue
        except OSError:
            continue
            
        if not filename.lower().endswith(".png"):
            continue
            
        eligible_files.append(filename)
        
    print(f"[+] Found {len(eligible_files)} eligible PNG file(s) for conversion.\n")
    return eligible_files, True

def main():
    """
    Main execution function. Orchestrates the filtering and conversion
    of PNG files to JPG within the script's directory.
    """
    print("=" * 50)
    print("   Noterun PNG to JPG Converter Script Initialized")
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
    processed_files = []
    
    for filename in files_to_process:
        filepath = os.path.join(script_dir, filename)
        success, converted = convert_image(filepath, script_dir, filename)
        if success:
            success_count += 1
            if converted:
                processed_files.append(filepath)
        else:
            failure_count += 1
            
    print("-" * 50)
    print(f"[*] Conversion process completed.")
    print(f"[+] Processed successfully: {success_count}")
    
    if failure_count > 0:
        print_error(f"[-] Errors encountered: {failure_count}")
    else:
        print("[+] All files processed without errors!")

    if processed_files:
        if DELETE_ORIGIN_FILES is True:
            ans = 'y'
        elif DELETE_ORIGIN_FILES is False:
            ans = 'n'
        else:
            try:
                ans = read_input("\nDo you want to delete the origin files? (Y/N): ")
            except (EOFError, KeyboardInterrupt):
                ans = 'n'
            
        if ans.strip().lower() == 'y':
            for fp in processed_files:
                deleted = False
                last_err = None
                for attempt in range(1, 4):
                    try:
                        os.remove(fp)
                        print(f"[+] Origin file deleted: {os.path.basename(fp)}")
                        deleted = True
                        break
                    except Exception as e:
                        last_err = e
                        if attempt < 3:
                            time.sleep(0.4 * attempt)
                if not deleted:
                    failure_count += 1
                    print_error(f"[-] Error deleting {os.path.basename(fp)}: {last_err}")

    return 1 if failure_count > 0 else 0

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
