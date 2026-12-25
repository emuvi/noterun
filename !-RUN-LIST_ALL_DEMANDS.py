"""
!-RUN-LIST_ALL_DEMANDS.py - Generate Deduplicated Summary Report of Demand PDFs

Overview:
    Scans the target directory (non-recursively) for `.pdf` files matching the
    demand naming convention `<Timestamp> - <DemandNumber> - <Title>.pdf` (supporting
    `YYYY.MM` through `YYYY.MM.DD-HH.MM.SS` timestamps), keeps only the record with
    the most recent timestamp for each unique demand number, sorts the deduplicated
    demands in descending order by demand number and timestamp, and writes the
    summary list to `!-LIST_ALL_DEMANDS.txt` in UTF-8 encoding.

Parameters:
    Command-Line Arguments:
        --ask-dir: Optional flag. Prompts interactively on stdin for the target
            directory to scan instead of using the current working directory.
    Interactive Prompts:
        Target directory path (only when `--ask-dir` is passed).
    Configuration Constants:
        OUTPUT_FILENAME (str): Name of the generated UTF-8 summary text file
            (`default: "!-LIST_ALL_DEMANDS.txt"`).
        FILENAME_PATTERN (re.Pattern): Compiled regular expression matching
            `<Timestamp> - <Number> - <Title>.pdf`.

Environment Variables:
    None directly read by the script. Standard OS environment variables referenced
    inside a path entered at the `--ask-dir` prompt are expanded via
    `os.path.expandvars()`.
"""

import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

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



OUTPUT_FILENAME = "!-LIST_ALL_DEMANDS.txt"
FILENAME_PATTERN = re.compile(
    r"^(\d{4}\.\d{2}(?:\.\d{2}(?:-\d{2}(?:\.\d{2}(?:\.\d{2})?)?)?)?) - (\d+) - (.+)\.pdf$",
    re.IGNORECASE,
)


def parse_demand_filename(filename):
    """Extract the timestamp, demand number, and title from a matching PDF name."""
    match = FILENAME_PATTERN.match(filename)
    if not match:
        return None

    timestamp, number, title = match.groups()
    parsed_timestamp = None
    for fmt in ("%Y.%m.%d-%H.%M.%S", "%Y.%m.%d-%H.%M", "%Y.%m.%d-%H", "%Y.%m.%d", "%Y.%m"):
        try:
            parsed_timestamp = datetime.strptime(timestamp, fmt)
            break
        except ValueError:
            continue
    if parsed_timestamp is None:
        return None

    title = title.strip()
    if not title:
        return None

    return parsed_timestamp, timestamp, number, title


def collect_latest_demands(directory):
    """Return the latest matching PDF record for each demand number."""
    latest_by_number = {}

    for filepath in directory.iterdir():
        try:
            if not filepath.is_file() or filepath.suffix.lower() != ".pdf":
                continue

            record = parse_demand_filename(filepath.name)
            if record is None:
                continue

            parsed_timestamp, _, number, _ = record
            current = latest_by_number.get(number)
            if current is None or parsed_timestamp >= current[0]:
                latest_by_number[number] = record
        except OSError as error:
            print(f"[-] Skipping unreadable entry '{filepath}': {error}", file=sys.stderr)
            continue

    return sorted(latest_by_number.values(), key=lambda record: f"{record[2]}{record[1]}", reverse=True)


def write_report(directory, demands):
    """Write the selected demand rows to the text report."""
    report_path = directory / OUTPUT_FILENAME
    report_lines = [
        f"{timestamp} - {number} - {title}"
        for _, timestamp, number, title in demands
    ]
    content = "\n".join(report_lines) + ("\n" if report_lines else "")
    last_error = None
    for attempt in range(1, 4):
        try:
            report_path.write_text(content, encoding="utf-8")
            return report_path
        except OSError as error:
            last_error = error
            if attempt < 3:
                time.sleep(0.4 * attempt)
    raise last_error


def main():
    resolved_dir, exit_code = resolve_working_directory()
    if resolved_dir is None:
        return exit_code
    directory = Path(resolved_dir)
    print(f"[*] Scanning '{directory}' for matching PDF files...")

    try:
        demands = collect_latest_demands(directory)
        report_path = write_report(directory, demands)
    except OSError as error:
        print(f"[-] Failed to generate the demand list: {error}", file=sys.stderr)
        return 1
    except Exception as error:
        print(f"[-] Unexpected error generating the demand list: {error}", file=sys.stderr)
        return 1

    print(f"[+] Wrote {len(demands)} unique demands to '{report_path.name}'.")
    return 0


if __name__ == "__main__":
    try:
        exit_code = main()
        sys.exit(exit_code)
    except KeyboardInterrupt:
        print("\n[*] Process interrupted by user.")
        sys.exit(0)
    except Exception as error:
        print(f"[-] Fatal error: {error}", file=sys.stderr)
        sys.exit(1)