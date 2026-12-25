# Copyright (c) 2026 emuvi
# SPDX-License-Identifier: MIT

"""
!-RUN-ALL_LOAD.py - Synchronize All Noterun Scripts from GitHub

Overview:
    Queries the GitHub Contents API for the `emuvi/noterun` repository, downloads
    all files matching the `!-RUN` prefix (both `.py` scripts and `.bat` launchers)
    into the target working directory, skips rewriting files whose local contents
    are already identical, and deletes any local `!-RUN*.py` or `!-RUN*.bat` files
    that no longer exist in the remote repository.

Parameters:
    Command-Line Arguments:
        --ask-dir: Optional flag. Prompts interactively on stdin for the target
            directory where scripts should be synchronized instead of using the
            current working directory.
    Interactive Prompts:
        Target directory path (only when `--ask-dir` is passed).
    Configuration Constants:
        REPO_API_URL (str): GitHub Contents API endpoint
            (default: `"https://api.github.com/repos/emuvi/noterun/contents"`).
        SCRIPT_PREFIX (str): Filename prefix filter for remote and local scripts
            (default: `"!-RUN"`).
        REQUEST_TIMEOUT (int): HTTP request timeout in seconds (default: `30`).
        MAX_RETRIES (int): Maximum retry attempts for transient network or file I/O
            failures (default: `3`).

Environment Variables:
    None directly read by the script. Standard OS environment variables (such as
    `%USERPROFILE%` or `$HOME`) referenced inside a path entered at the `--ask-dir`
    prompt are expanded via `os.path.expandvars()`. Standard `urllib` proxy
    variables (`HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY`) are respected if set.
"""

import urllib.request
import urllib.error
import json
import os
import sys
import glob
import time

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

REPO_API_URL = "https://api.github.com/repos/emuvi/noterun/contents"
SCRIPT_PREFIX = "!-RUN"
REQUEST_TIMEOUT = 30
MAX_RETRIES = 3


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


def fetch_repository_contents(url: str) -> list:
    """
    Fetches the directory contents from the given GitHub repository API URL.
    
    Args:
        url (str): The GitHub API URL for the repository contents.
        
    Returns:
        list: A list of dictionaries representing the contents of the repository.
              Returns an empty list if the request fails.
    """
    print(f"[*] Fetching repository contents from GitHub API...")
    req = urllib.request.Request(url)
    req.add_header('User-Agent', 'Python-urllib')
    last_error = None

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as response:
                response_data = response.read().decode('utf-8', errors='replace')
                data = json.loads(response_data)
                print("[+] Successfully retrieved repository contents.")
                return data
        except urllib.error.HTTPError as e:
            last_error = f"HTTP Error {e.code} while fetching repository contents: {e.reason}"
            if 500 <= e.code < 600 and attempt < MAX_RETRIES:
                print(f"[*] Transient HTTP {e.code} (attempt {attempt}/{MAX_RETRIES}). Retrying...")
                time.sleep(attempt * 2)
                continue
            break
        except urllib.error.URLError as e:
            last_error = f"Network Error while reaching GitHub: {e.reason}"
            if attempt < MAX_RETRIES:
                print(f"[*] Transient network error (attempt {attempt}/{MAX_RETRIES}). Retrying...")
                time.sleep(attempt * 2)
                continue
            break
        except json.JSONDecodeError as e:
            last_error = f"Error decoding JSON response from GitHub API: {e}"
            break
        except Exception as e:
            last_error = f"An unexpected error occurred while fetching repository contents: {e}"
            if attempt < MAX_RETRIES:
                time.sleep(attempt * 2)
                continue
            break

    if last_error:
        print_error(f"[-] {last_error}")
    return []

def filter_scripts(contents: list, prefix: str) -> list:
    """
    Filters the repository contents to find files matching the target prefix.
    
    Args:
        contents (list): The list of items from the repository.
        prefix (str): The prefix that target scripts must start with.
        
    Returns:
        list: A list of dictionaries representing the filtered files.
    """
    print(f"[*] Filtering files matching prefix '{prefix}'...")
    filtered_scripts = []
    
    if not isinstance(contents, list):
        print_error(f"[-] Invalid contents format received from API. Expected a list, got {type(contents).__name__}.")
        return filtered_scripts

    for item in contents:
        # Check if item has expected keys to avoid KeyErrors
        if not isinstance(item, dict) or not all(k in item for k in ("type", "name", "download_url")):
            continue

        if item["type"] == "file" and item["name"].startswith(prefix) and item.get("download_url"):
            # Include this script as well — we'll handle self-updates after download
            filtered_scripts.append(item)
            
    print(f"[+] Found {len(filtered_scripts)} script(s) to download.")
    return filtered_scripts

def download_script(download_url: str, target_path: str) -> bool:
    """
    Downloads a single file from the given URL and saves it locally.
    
    Args:
        download_url (str): The direct download URL of the file.
        target_path (str): The absolute path where the file should be saved.
        
    Returns:
        bool: True if download was successful, False otherwise.
    """
    file_name = os.path.basename(target_path)

    print(f"[*] Downloading '{file_name}'...")
    last_error = None
    new_data = None

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            req = urllib.request.Request(download_url)
            req.add_header('User-Agent', 'Python-urllib')
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as response:
                new_data = response.read()
            break
        except urllib.error.HTTPError as e:
            last_error = f"HTTP Error {e.code} while downloading '{file_name}': {e.reason}"
            if 500 <= e.code < 600 and attempt < MAX_RETRIES:
                print(f"[*] Transient HTTP {e.code} for '{file_name}' (attempt {attempt}/{MAX_RETRIES}). Retrying...")
                time.sleep(attempt * 2)
                continue
            break
        except urllib.error.URLError as e:
            last_error = f"Network Error while downloading '{file_name}': {e.reason}"
            if attempt < MAX_RETRIES:
                print(f"[*] Transient network error for '{file_name}' (attempt {attempt}/{MAX_RETRIES}). Retrying...")
                time.sleep(attempt * 2)
                continue
            break
        except Exception as e:
            last_error = f"An unexpected error occurred while downloading '{file_name}': {e}"
            if attempt < MAX_RETRIES:
                time.sleep(attempt * 2)
                continue
            break

    if new_data is None:
        print_error(f"[-] {last_error or f'Failed to download {file_name}'}")
        return False

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            if os.path.exists(target_path):
                try:
                    with open(target_path, 'rb') as f:
                        if f.read() == new_data:
                            print(f"[+] File '{file_name}' is already up-to-date. Skipping write.")
                            return True
                except OSError:
                    pass

            with open(target_path, 'wb') as f:
                f.write(new_data)
            print(f"[+] Successfully saved '{file_name}'.")
            return True
        except OSError as e:
            last_error = f"File System Error while saving '{file_name}': {e}"
            if attempt < MAX_RETRIES:
                time.sleep(0.5 * attempt)
                continue
        except Exception as e:
            last_error = f"An unexpected error occurred while saving '{file_name}': {e}"
            break

    print_error(f"[-] {last_error}")
    return False

def main():
    """
    Main execution function. Orchestrates the fetching, filtering, and downloading
    of scripts from the GitHub repository.
    """
    print("=" * 50)
    print("   Noterun Scripts Downloader Initialized")
    print("=" * 50)

    script_dir, exit_code = resolve_working_directory()
    if script_dir is None:
        return exit_code

    contents = fetch_repository_contents(REPO_API_URL)
    
    if not contents:
        print_error("[-] Aborting download process due to failure in fetching contents.")
        return 1
        
    scripts_to_download = filter_scripts(contents, SCRIPT_PREFIX)
    repo_script_names = {script["name"] for script in scripts_to_download}
    
    local_scripts = (
        glob.glob(os.path.join(script_dir, f"{SCRIPT_PREFIX}*.py"))
        + glob.glob(os.path.join(script_dir, f"{SCRIPT_PREFIX}*.bat"))
    )
    delete_failures = 0

    for path in local_scripts:
        name = os.path.basename(path)
        if name not in repo_script_names:
            print(f"[*] Local script '{name}' is not in the repository. Deleting...")
            deleted = False
            last_err = None
            for attempt in range(1, MAX_RETRIES + 1):
                try:
                    os.remove(path)
                    print(f"[+] Successfully deleted '{name}'.")
                    deleted = True
                    break
                except OSError as e:
                    last_err = e
                    if attempt < MAX_RETRIES:
                        time.sleep(0.5 * attempt)
            if not deleted:
                delete_failures += 1
                print_error(f"[-] Failed to delete '{name}': {last_err}")
    
    if not scripts_to_download:
        print("[*] No scripts to download. Exiting.")
        return 1 if delete_failures > 0 else 0
        
    print("-" * 50)
    
    success_count = 0
    failure_count = 0
    
    for script in scripts_to_download:
        target_path = os.path.join(script_dir, script["name"])
        success = download_script(script["download_url"], target_path)
        if success:
            success_count += 1
        else:
            failure_count += 1
            
    print("-" * 50)
    print(f"[*] Download process completed.")
    print(f"[+] Successful downloads: {success_count}")
    
    if failure_count > 0 or delete_failures > 0:
        if failure_count > 0:
            print_error(f"[-] Failed downloads: {failure_count}")
        if delete_failures > 0:
            print_error(f"[-] Failed deletions: {delete_failures}")
        return 1
    else:
        print("[+] All scripts downloaded successfully!")
        return 0

if __name__ == "__main__":
    try:
        exit_code = main()
        sys.exit(exit_code)
    except KeyboardInterrupt:
        print("\n[*] Process interrupted by user.")
        sys.exit(0)
    except Exception as e:
        print_error(f"[-] Fatal error: {e}")
        sys.exit(1)
