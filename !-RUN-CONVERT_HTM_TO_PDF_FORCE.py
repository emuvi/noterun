# Copyright (c) 2026 emuvi
# SPDX-License-Identifier: MIT

"""
!-RUN-CONVERT_HTM_TO_PDF_FORCE.py - Convert HTML Files to PDF Overwriting Existing Outputs

Overview:
    Thin wrapper around `!-RUN-CONVERT_HTM_TO_PDF.py` (loaded dynamically via
    `runpy.run_path` from the same directory) that invokes `main(force_overwrite=True)`.
    Converts all `.htm` and `.html` files in the target directory (non-recursively)
    to A3 PDFs via Playwright Chromium, overwriting existing `<stem>.pdf` outputs
    directly (while still refusing to clobber outputs when two source files such as
    `page.htm` and `page.html` map to the same `.pdf` filename).

Parameters:
    Command-Line Arguments:
        --ask-dir: Optional flag forwarded via `sys.argv` to
            `!-RUN-CONVERT_HTM_TO_PDF.py` to prompt interactively for the target
            directory.
    Interactive Prompts:
        - Target directory path (only when `--ask-dir` is passed).
        - Confirmation (`Y/N`) to delete converted source HTML files (inherited from
          `DELETE_ORIGIN_FILES` in `!-RUN-CONVERT_HTM_TO_PDF.py`).
    Configuration Constants:
        None in this wrapper (uses `DELETE_ORIGIN_FILES` from
        `!-RUN-CONVERT_HTM_TO_PDF.py`).

Environment Variables:
    None directly read by the script. Standard OS environment variables referenced
    inside a path entered at the `--ask-dir` prompt are expanded via
    `os.path.expandvars()`, and Playwright variables (e.g.,
    `PLAYWRIGHT_BROWSERS_PATH`) are honored if set.
"""

import runpy
import sys
from pathlib import Path


def print_error(message: str) -> None:
    print(message, file=sys.stderr)


if __name__ == "__main__":
    try:
        script_path = Path(__file__).resolve().with_name("!-RUN-CONVERT_HTM_TO_PDF.py")
        namespace = runpy.run_path(str(script_path), run_name="convert_htm_to_pdf")
        sys.exit(namespace["main"](force_overwrite=True))
    except KeyboardInterrupt:
        print("\n[*] Process interrupted by user.")
        sys.exit(0)
    except Exception as e:
        print_error(f"[-] Fatal error: {e}")
        sys.exit(1)
