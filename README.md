# Noterun

Noterun is a collection of series of standalone Python utility scripts—each paired with a companion Windows `.bat` launcher—designed to automate file organization, batch renaming, document and media conversion, local-LLM PDF processing, and Windows system workflows.

## Naming & Mode Conventions

Scripts follow a consistent naming convention where suffixes indicate the execution mode or behavior:

- **`_SUBS`**: Recursively processes the current directory and all subfolders.
- **`_ALL`**: Processes all eligible files in the current directory in a single batch run.
- **`_WATCH`**: Continuously monitors the current directory and processes newly added files.
- **`_DROP`**: Opens a PyQt5 drag-and-drop window for interactive file processing.
- **`_FORCE`**: Overwrites or re-processes files that would normally be skipped.
- **`_JOINED`**: Merges converted outputs into a single combined file.
- **`_PLUS`**: Appends generated information to the existing filename (` - `) instead of replacing it.

Every `!-RUN-*.py` script is paired with a `!-RUN-*.bat` launcher that configures UTF-8 console encoding, automatically detects `python` or `py`, logs `stderr` to a timestamped `.log` file on failure (removing it on success), and pauses if errors occur.

## Scripts Catalog

### Repository & Environment Management (4)

- **`!-RUN-ALL_LOAD.py`**: Downloads and updates all `!-RUN*` scripts from the `emuvi/noterun` GitHub repository into the current directory.
- **`!-RUN-ALL_UPDATE.py`**: Updates only the `!-RUN*` scripts already present in the current directory from the `emuvi/noterun` GitHub repository.
- **`!-RUN-LIBRARIES_INSTALL.py`**: Installs core Python packages, 10 `spaCy` language models, and Playwright's Chromium browser.
- **`!-RUN-HOURLY_SCRIPTS.py`**: Executes a configurable `SCRIPTS` list sequentially every hour, writing timestamped error logs on failures.

### File Organization & Timestamps (3)

- **`!-RUN-MOVE_PARENT.py`**: Moves eligible files to the parent directory safely, resolving naming collisions with `(1)`, `(2)`, etc.
- **`!-RUN-MOVE_DESTINY.py`**: Interactively moves eligible files to a destination directory selected from `!-RUN-MOVE_DESTINY.txt`, with collision protection.
- **`!-RUN-UPDATE_MTIME.py`**: Recursively updates file modification and access timestamps (`mtime`/`atime`) to the current time (clearing Windows read-only attributes if needed).

### File Renaming & Cleanup (23)

- **`!-RUN-RENAME_BY_TIME.py`** / **`!-RUN-RENAME_BY_TIME_SUBS.py`**: Standardizes filenames with a leading timestamp parsed from full or partial date prefixes (including English and Portuguese month names) or file modification time.
- **`!-RUN-RENAME_BY_PREFIX_TIME.py`** / **`!-RUN-RENAME_BY_PREFIX_TIME_SUBS.py`**: Prompts for a custom prefix and standardizes filenames with the prefix followed by a timestamp.
- **`!-RUN-RENAME_BY_TIME_AND_REPLACE.py`** / **`!-RUN-RENAME_BY_TIME_AND_REPLACE_SUBS.py`**: Standardizes filenames by timestamp and applies configurable string/regex `REPLACEMENTS`.
- **`!-RUN-RENAME_BY_INDEX.py`** / **`!-RUN-RENAME_BY_INDEX_SUBS.py`**: Prepends zero-padded sequential numeric indexes (default: 3 digits).
- **`!-RUN-RENAME_BY_PREFIX_INDEX.py`** / **`!-RUN-RENAME_BY_PREFIX_INDEX_SUBS.py`**: Prompts for a custom prefix and prepends the prefix followed by sequential numeric indexes.
- **`!-RUN-REMOVE_TIME.py`** / **`!-RUN-REMOVE_TIME_SUBS.py`** / **`!-RUN-REMOVE_TIME_DROP.py`**: Strips recognized timestamp prefixes while preserving custom prefixes and the rest of each filename.
- **`!-RUN-REMOVE_INDEX.py`** / **`!-RUN-REMOVE_INDEX_SUBS.py`**: Strips numeric index prefixes added by the index-renaming scripts.
- **`!-RUN-REMOVE_PREFIX.py`** / **`!-RUN-REMOVE_PREFIX_SUBS.py`**: Strips custom prefixes added by the prefix-renaming scripts.
- **`!-RUN-REMOVE_OLD_UNDERSCORES.py`** / **`!-RUN-REMOVE_OLD_UNDERSCORES_SUBS.py`**: Removes a single leading underscore (and any immediately following spaces) from files unmodified for more than a configurable threshold (`MIN_DAYS_WITHOUT_MODIFICATION`, default: 7 days), ignoring files starting with two or more underscores.
- **`!-RUN-PRETTIFY_NAME.py`** / **`!-RUN-PRETTIFY_NAME_SUBS.py`**: Applies smart title-casing and incremental abbreviation using `langdetect` and `spaCy` POS tagging while preserving date prefixes.
- **`!-RUN-RAND_RENAME.py`**: Renames PDFs in the current directory to random 18-character names prefixed with `RAND `.
- **`!-RUN-RAND_RENAME_TOO_BIG.py`**: Same as `!-RUN-RAND_RENAME.py`, moving PDFs larger than 300 MB into a `Too Big` subfolder instead of renaming them.

### Document, Web & Image Conversion (10)

- **`!-RUN-CONVERT_DOCX_TO_SEI.py`**: Converts `.docx` Word documents (a single file argument or all `.docx` files in the current folder) to HTML styled with SEI CSS classes and heading hierarchy.
- **`!-RUN-CONVERT_EML_TO_PDF.py`**: Converts `.eml` email files to detailed A4 PDFs via Playwright, printing complete headers (`RFC 5322`), SPF/DKIM/DMARC/ARC authentication, chronological `Received` delivery hops, isolated HTML and plain-text bodies, inline `cid:`/`Content-Location` and attached previews (images, text, ZIP, PDF metadata, S/MIME certificates), calendar/DSN/vCard parts, nested `message/rfc822` messages, the full MIME tree, and file SHA-256 metadata, and extracts all attachments to the EML's source folder.
- **`!-RUN-CONVERT_HTM_TO_PDF.py`**: Converts `.htm`/`.html` files to individual PDFs via Playwright (Chromium) with collision-safe output paths and optional source deletion.
- **`!-RUN-CONVERT_HTM_TO_PDF_FORCE.py`**: Runs `!-RUN-CONVERT_HTM_TO_PDF.py` with `force_overwrite=True` to overwrite existing `.pdf` outputs directly.
- **`!-RUN-CONVERT_HTM_TO_PDF_JOINED.py`**: Converts all HTML files in the folder to PDF via Playwright and merges them into a single PDF using `pypdf`.
- **`!-RUN-CONVERT_PDF_TO_TXT.py`** / **`!-RUN-CONVERT_PDF_TO_TXT_SUBS.py`**: Extracts and normalizes text from PDFs into UTF-8 `.txt` files, skipping files whose `.txt` output already exists.
- **`!-RUN-CONVERT_PNG_TO_JPG.py`**: Converts `.png` images to `.jpg` using Pillow with optional source deletion.
- **`!-RUN-CONVERT_XLS_TO_PDF.py`**: Converts spreadsheets and CSV files (`.xls`, `.xlsx`, `.xlsm`, `.ods`, `.odf`, `.csv`) to PDF via `pandas` and `fpdf2`. Irregular CSV rows retain extra fields in additional columns, leave missing fields empty, and report recovery in the log.
- **`!-RUN-LH2MM.py`**: Converts hierarchical numbered text outlines (`.lh`) into Freeplane mind maps (`.mm`).

### Media & PDF Archiving / Splitting (5)

- **`!-RUN-SPLIT_LARGE_MEDIA.py`**: Splits media files exceeding a size threshold (default: 180 MB) into smaller halves using `ffmpeg` and `ffprobe`, falling back to re-encoding if stream copy fails.
- **`!-RUN-SPLIT_LARGE_PDFS.py`**: Splits PDFs exceeding a size threshold (default: 20 MB) into ordered, numerically suffixed PDF parts using `pypdf`.
- **`!-RUN-MAKE_AUDIO_ARCH.py`**: Compresses audio and video files (excluding `.m4a`) into mono AAC `.m4a` archives via `ffmpeg`.
- **`!-RUN-MAKE_AUDIO_ARCH_FORCE.py`**: Same as `!-RUN-MAKE_AUDIO_ARCH.py`, also re-compressing existing `.m4a` files.
- **`!-RUN-MAKE_AUDIO_ARCH_JOINED.py`**: Extracts, normalizes, and concatenates all audio and video files in the folder into a single mono AAC file (`union_audio_archive.m4a`) via `ffmpeg`.

### AI-Powered PDF Processing (LM Studio) (13)

These scripts connect to a local **LM Studio** server (`http://localhost:1234`, configurable via `LMSTD_HOST` and `LMSTD_APIKEY`), sample words across the document (start, middle, and end), and keep companion files with the same base name renamed or moved in sync:

- **`!-RUN-PDF_LM_ABOUT_ALL.py`** / **`!-RUN-PDF_LM_ABOUT_WATCH.py`** / **`!-RUN-PDF_LM_ABOUT_DROP.py`**: Summarizes PDFs via LM Studio and replaces their filenames with the generated summary.
- **`!-RUN-PDF_LM_ABOUT_ALL_PLUS.py`** / **`!-RUN-PDF_LM_ABOUT_WATCH_PLUS.py`** / **`!-RUN-PDF_LM_ABOUT_DROP_PLUS.py`**: Appends the AI summary to the existing filename separated by ` - ` (skipping files that already contain ` - `).
- **`!-RUN-PDF_LM_CATALOG_ALL.py`** / **`!-RUN-PDF_LM_CATALOG_WATCH.py`** / **`!-RUN-PDF_LM_CATALOG_DROP.py`**: Extracts bibliographic metadata (`Author`, `Series`, `Volume`, `Title`, `Subtitle`, `Edition`) via LM Studio and formats/abbreviates filenames using `spaCy` and `langdetect`.
- **`!-RUN-PDF_LM_CLASSIFY_ALL.py`** / **`!-RUN-PDF_LM_CLASSIFY_WATCH.py`** / **`!-RUN-PDF_LM_CLASSIFY_DROP.py`**: Classifies PDFs into sibling folders of the parent directory using LM Studio and moves each PDF (and companion files) automatically.
- **`!-RUN-RENAME_INVOICE.py`**: Extracts issue date, issuer, and total value from invoice (nota fiscal) PDFs via LM Studio and renames them to `YYYY-MM-DD - COMPANY - Value.pdf`.

### Specialized Workflows (Demands, Clipboard & Windows Certificates) (5)

- **`!-RUN-RENAME_BY_TIME_AND_DEMAND.py`**: Renames files by timestamp and extracts 7-digit demand numbers and titles from PDFs (with `spaCy` and `langdetect` cleanup).
- **`!-RUN-LIST_ALL_DEMANDS.py`**: Collects the latest matching demand PDF per demand number and writes a sorted summary to `!-LIST_ALL_DEMANDS.txt`.
- **`!-RUN-CLIPBOARD_WATCH.py`**: Monitors the clipboard via `pyperclip`, applies configurable regex replacements and searches (default: URL extraction), and saves results to `cliproc*.txt`.
- **`!-RUN-LIST_USER_CERTIFICATES.py`**: Lists and inspects digital certificates in the Windows `CurrentUser\MY` store (including ICP-Brasil e-CPF/e-CNPJ OIDs) with text and JSON report export.
- **`!-RUN-REQUEST_ON_WIN_CERT.py`**: Runs a configurable sequence of HTTP GET/POST requests via WinHTTP (`pywin32`) authenticated with a Windows user certificate.

## Prerequisites & Setup

- **Python 3.x** (Windows recommended for `.bat` launchers and Windows certificate / WinHTTP scripts).
- **Python Libraries & Models**: Run `!-RUN-LIBRARIES_INSTALL.py` (or double-click `!-RUN-LIBRARIES_INSTALL.bat`) to install the main packages (`pip-system-certs`, `PyQt5`, `pypdf`, `lmstd`, `click`, `spacy`, `pyperclip`, `langdetect`, `playwright`, `Pillow`, `pandas`, `fpdf2`, `openpyxl`, `xlrd`, `odfpy`, `cryptography`, `pywin32`), 10 `spaCy` language models, and Playwright's Chromium browser.
- **Additional Python Package**: Install `python-docx` separately if using `!-RUN-CONVERT_DOCX_TO_SEI.py`:
  ```bash
  pip install python-docx
  ```
- **External Tools**:
  - **`ffmpeg` and `ffprobe`**: Must be installed and available in your system's `PATH` (required by `!-RUN-SPLIT_LARGE_MEDIA.py` and `!-RUN-MAKE_AUDIO_ARCH*.py`).
  - **LM Studio**: Local server running at `http://localhost:1234` (or configured via `LMSTD_HOST` and `LMSTD_APIKEY`) for `!-RUN-PDF_LM_*.py` and `!-RUN-RENAME_INVOICE.py`.

## Usage

### Windows (`.bat` launchers)

Place the desired `!-RUN-*.py` and `!-RUN-*.bat` pair in the target folder and double-click the `.bat` file.

### Command Line

Run any script directly from the target working directory using Python:

```bash
python "!-RUN-SPLIT_LARGE_MEDIA.py"
```

To choose a different target directory interactively in the terminal instead of using the current working directory, pass `--ask-dir` (supported by all folder-processing scripts as well as `!-RUN-ALL_LOAD` and `!-RUN-ALL_UPDATE`, via `.py` or `.bat`):

```bash
python "!-RUN-SPLIT_LARGE_MEDIA.py" --ask-dir
"!-RUN-SPLIT_LARGE_MEDIA.bat" --ask-dir
```

### Keeping Scripts Up to Date

- Double-click **`!-RUN-ALL_LOAD.bat`** (or run `python "!-RUN-ALL_LOAD.py"`) to download all `!-RUN*` scripts from GitHub.
- Double-click **`!-RUN-ALL_UPDATE.bat`** (or run `python "!-RUN-ALL_UPDATE.py"`) to update only the `!-RUN*` scripts already present in the current directory.

## Roadmap & License

- See [ROADMAP.md](ROADMAP.md) for planned improvements and future directions.
- Licensed under the [MIT License](LICENSE).
