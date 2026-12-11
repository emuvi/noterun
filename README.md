# Noterun

Noterun is a collection of Python utility scripts designed to automate common file and media management tasks.

## Features

- **`!-RUN - ALL_LOAD.py`**: Fetches and updates the repository scripts directly from the `emuvi/noterun` GitHub repository.
- **`!-RUN - MOVE_PARENT.py`**: Moves files to their parent directories safely, automatically handling naming collisions by appending a counter (e.g., `(1)`).
- **`!-RUN - RENAME_FILES.py`**: Standardizes file names by parsing and prefixing them with their creation or modification dates.
- **`!-RUN - SPLIT_LARGE_MEDIA.py`**: Automatically splits large media files that exceed a specific size (default: 180MB) into smaller chunks.
- **`!-RUN-CONVERT_XLS_TO_PDF.py`**: Converts spreadsheets and CSV files to PDF. CSV rows with extra fields are retained in additional columns, and missing fields are left empty; recovery is reported in the log.
- **`!-RUN-CONVERT_EML_TO_PDF.py`**: Converts `.eml` email files to PDF using Playwright, injecting a printed-style header (`De`, `Para`, `Data`, `Assunto`) and embedding inline `cid:` images as Base64 data URIs.
- **`!-RUN-CONVERT_PDF_TO_TXT.py`**: Extracts text from PDF files and saves each as a UTF-8 `.txt` file, skipping files whose `.txt` target already exists.
- **`!-RUN-CONVERT_PDF_TO_TXT_SUBS.py`**: Recursively extracts text from PDF files in the current directory and all subfolders into UTF-8 `.txt` files, skipping files whose `.txt` target already exists.

## Prerequisites

- Python 3.x
- `ffmpeg` and `ffprobe` must be installed and available in your system's PATH (required for `SPLIT_LARGE_MEDIA.py`).

## Usage

You can run any of the utility scripts using Python from the command line or by double-clicking them (if Python is configured to execute `.py` files).

Example:
```bash
python "!-RUN - SPLIT_LARGE_MEDIA.py"
```
