"""
!-RUN-REMOVE_TIME_DROP.py - PyQt5 Drag-and-Drop Window to Strip Date/Time Prefixes

Overview:
    Opens a PyQt5 graphical drag-and-drop window ("Remove Time from Filename Drop &
    Execute"). When one or more files are dropped onto the window, strips recognized
    leading date/time prefixes (full or partial numeric dates and English/Portuguese
    month-name dates) from each file's name in place while preserving any leading
    `[ Prefix ] - ` tag. Resolves collisions with ` (1)`, ` (2)`, etc. If renaming
    fails after retries, moves the problematic file into an `!-ERRORS` subfolder in
    its source directory alongside a `.log` execution trace.

Parameters:
    Command-Line Arguments:
        Standard Qt `QApplication` arguments (passed via `sys.argv`), if any; no
        custom script CLI flags.
    Interactive Inputs:
        Files dragged and dropped onto the PyQt5 GUI window.
    Configuration Constants:
        None.

Environment Variables:
    QT_LOGGING_RULES (str, optional): Configured via `os.environ.setdefault` to
        `"*.debug=false;*.info=false;*.warning=false"` to suppress verbose Qt debug
        and warning logs unless pre-set by the user. Standard Qt display/scaling
        variables (such as `QT_QPA_PLATFORM`, `QT_SCALE_FACTOR`) are also honored by
        `PyQt5`.
"""

import os
import re
import sys
import shutil
import time
import traceback
import warnings
from datetime import datetime
from typing import Optional, Tuple, List

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass



def print_error(message: str) -> None:
    """Prints an error message to stderr."""
    print(message, file=sys.stderr)


warnings.filterwarnings("ignore", category=UserWarning)
warnings.filterwarnings("ignore", category=DeprecationWarning)
os.environ.setdefault("QT_LOGGING_RULES", "*.debug=false;*.info=false;*.warning=false")

try:
    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QDragEnterEvent, QDropEvent
    from PyQt5.QtWidgets import QApplication, QLabel, QMainWindow, QVBoxLayout, QWidget
except ImportError as e:
    print(f"🔴 [ERROR] Required library 'PyQt5' is not installed: {e}. Install with: pip install PyQt5", file=sys.stderr)
    sys.exit(1)

# Global event chain to track execution trace for each file
event_chain: List[str] = []

# --- Visualization and Logging Helpers ---

def get_current_time() -> str:
    try:
        return datetime.now().strftime('%H:%M:%S')
    except Exception as e:
        print(f"🔴 [ERROR] [get_current_time] get_current_time failed: {e}", file=sys.stderr)
        return "00:00:00"

def log_info(func_name: str, message: str) -> None:
    try:
        msg = f"[{get_current_time()}] ℹ️ [LOG] [{func_name}] {message}"
        print(msg)
        event_chain.append(msg)
    except Exception as e:
        print(f"[{get_current_time()}] 🔴 [ERROR] [log_info] log_info failed: {e}", file=sys.stderr)

def log_step(func_name: str, message: str) -> None:
    try:
        msg = f"[{get_current_time()}] 🔹 [STEP] [{func_name}] {message}"
        print(msg)
        event_chain.append(msg)
    except Exception as e:
        print(f"[{get_current_time()}] 🔴 [ERROR] [log_step] log_step failed: {e}", file=sys.stderr)

def log_success(func_name: str, message: str) -> None:
    try:
        msg = f"[{get_current_time()}] ✅ [SUCCESS] [{func_name}] {message}"
        print(msg)
        event_chain.append(msg)
    except Exception as e:
        print(f"[{get_current_time()}] 🔴 [ERROR] [log_success] log_success failed: {e}", file=sys.stderr)

def log_error(func_name: str, message: str) -> None:
    try:
        msg = f"[{get_current_time()}] 🔴 [ERROR] [{func_name}] {message}"
        print(msg, file=sys.stderr)
        event_chain.append(msg)
    except Exception as e:
        print(f"[{get_current_time()}] 🔴 [ERROR] [log_error] log_error failed: {e}", file=sys.stderr)

def print_summary_box(title: str, total: int, success: int, fails: int) -> None:
    func_name = "print_summary_box"
    try:
        box_width = 50
        lines = [
            "\n" + "╔" + "═" * (box_width - 2) + "╗",
            "║" + f"{title}".center(box_width - 2) + "║",
            "╠" + "═" * (box_width - 2) + "╣",
            "║" + f"Total Processed: {total}".ljust(box_width - 2) + "║",
            "║" + f"Successes:       {success}".ljust(box_width - 2) + "║",
            "║" + f"Failures:        {fails}".ljust(box_width - 2) + "║",
            "╚" + "═" * (box_width - 2) + "╝\n"
        ]
        for line in lines:
            print(line)
        event_chain.extend(lines)
    except Exception as e:
        log_error(func_name, f"Failed to print summary box: {e}")

def handle_file_error(file_path: str, current_dir: str, error_log: str) -> None:
    func_name = "handle_file_error"
    log_step(func_name, f"Starting - Parameters: file_path={file_path}")
    log_step(func_name, f"Moving '{file_path}' to '!-ERRORS'...")
    base_name, ext = os.path.splitext(file_path)
    errors_dir = os.path.join(current_dir, "!-ERRORS")
    os.makedirs(errors_dir, exist_ok=True)
    error_path = get_safe_target_path(errors_dir, file_path)

    try:
        shutil.move(os.path.join(current_dir, file_path), error_path)
        log_success(func_name, f"Moved main file to '!-ERRORS'")
        
        # Save the error log
        log_file_path = get_safe_target_path(errors_dir, f"{base_name}.log")
        with open(log_file_path, "w", encoding="utf-8") as f:
            f.write("\n".join(event_chain) + "\n\n[FINAL ERROR]\n" + error_log)
        log_success(func_name, f"Saved error log to '{log_file_path}'")
    except Exception as e:
        log_error(func_name, f"Failed to move main file {file_path}: {e}")

# --- Time Removal Logic ---

def _extract_rest_if_valid_boundary(filename: str, length: int, fmt: str) -> Optional[str]:
    rest = filename[length:]
    if not rest:
        return "" if fmt != "%Y" else None

    _, ext = os.path.splitext(filename)
    has_real_ext = bool(ext and re.match(r"^\.[A-Za-z0-9]{1,10}$", ext) and not ext[1:].isdigit())

    for separator, sep_len in ((' - ', 3), ('- ', 2), (' -', 2), (' ', 1), ('-', 1), ('_', 1)):
        if rest.startswith(separator):
            if fmt == "%Y":
                if separator == ' ':
                    return None
                after = rest[sep_len:]
                if not after or (has_real_ext and after == ext):
                    return None
            return rest[sep_len:]

    if has_real_ext and rest == ext and fmt != "%Y":
        return rest

    if length >= 8 and fmt != "%Y" and rest[0].isalpha():
        return rest

    return None


def parse_date_prefix(filename: str) -> Tuple[Optional[datetime], str, Optional[str]]:
    month_names = {
        "january": 1, "february": 2, "march": 3, "april": 4,
        "may": 5, "june": 6, "july": 7, "august": 8,
        "september": 9, "october": 10, "november": 11, "december": 12,
        "janeiro": 1, "fevereiro": 2, "março": 3, "marc\u0327o": 3, "marco": 3, "abril": 4,
        "maio": 5, "junho": 6, "julho": 7, "agosto": 8,
        "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12,
    }
    named_month_patterns = (
        (r"^([A-Za-zÀ-ÿ\u0300-\u036f]+)\s+(\d{1,2}),?\s+(\d{4})\s+(\d{2})-(\d{2})-(\d{2})", "%B %d %Y %H-%M-%S", "mdy_hms"),
        (r"^([A-Za-zÀ-ÿ\u0300-\u036f]+)\s+(\d{1,2}),?\s+(\d{4})\s+(\d{2})-(\d{2})", "%B %d %Y %H-%M", "mdy_hm"),
        (r"^([A-Za-zÀ-ÿ\u0300-\u036f]+)\s+(\d{1,2}),?\s+(\d{4})", "%B %d %Y", "mdy"),
        (r"^([A-Za-zÀ-ÿ\u0300-\u036f]+)(?:\s+de)?\s+(\d{4})", "%B %Y", "my"),
        (r"^(\d{1,2})\s+(?:de\s+)?([A-Za-zÀ-ÿ\u0300-\u036f]+)(?:\s+de)?,?\s+(\d{4})\s+(\d{2})-(\d{2})-(\d{2})", "%d %B %Y %H-%M-%S", "dmy_hms"),
        (r"^(\d{1,2})\s+(?:de\s+)?([A-Za-zÀ-ÿ\u0300-\u036f]+)(?:\s+de)?,?\s+(\d{4})\s+(\d{2})-(\d{2})", "%d %B %Y %H-%M", "dmy_hm"),
        (r"^(\d{1,2})\s+(?:de\s+)?([A-Za-zÀ-ÿ\u0300-\u036f]+)(?:\s+de)?,?\s+(\d{4})", "%d %B %Y", "dmy"),
    )
    for pat, named_fmt, kind in named_month_patterns:
        m = re.match(pat, filename, re.IGNORECASE)
        if not m:
            continue
        month_group_idx = 2 if kind.startswith("dmy") else 1
        month_name = m.group(month_group_idx).casefold()
        month = month_names.get(month_name)
        if month is None:
            continue
        rest_candidate = _extract_rest_if_valid_boundary(filename, m.end(), named_fmt)
        if rest_candidate is None:
            continue
        try:
            if kind == "mdy_hms":
                day, year, hour, minute, second = map(int, m.groups()[1:])
                dt = datetime(year, month, day, hour, minute, second)
            elif kind == "mdy_hm":
                day, year, hour, minute = map(int, m.groups()[1:])
                dt = datetime(year, month, day, hour, minute)
            elif kind == "mdy":
                day, year = map(int, m.groups()[1:])
                dt = datetime(year, month, day)
            elif kind == "my":
                year = int(m.group(2))
                dt = datetime(year, month, 1)
            elif kind == "dmy_hms":
                day = int(m.group(1))
                year, hour, minute, second = map(int, m.groups()[2:])
                dt = datetime(year, month, day, hour, minute, second)
            elif kind == "dmy_hm":
                day = int(m.group(1))
                year, hour, minute = map(int, m.groups()[2:])
                dt = datetime(year, month, day, hour, minute)
            else:
                day = int(m.group(1))
                year = int(m.group(3))
                dt = datetime(year, month, day)
            if 1900 <= dt.year <= 2100:
                return dt, rest_candidate, named_fmt
        except ValueError:
            continue

    formats = [
        "%Y.%m.%d-%H.%M.%S", "%Y.%m.%d_%H.%M.%S", "%Y.%m.%d %H.%M.%S",
        "%Y-%m-%d-%H-%M-%S", "%Y-%m-%d_%H-%M-%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H-%M-%S",
        "%Y-%m-%d-%H.%M.%S", "%Y-%m-%d_%H.%M.%S", "%Y-%m-%d %H.%M.%S",
        "%d.%m.%Y-%H.%M.%S", "%d-%m-%Y-%H.%M.%S", "%d-%m-%Y_%H-%M.%S",
        "%Y%m%d_%H%M%S", "%Y%m%d-%H%M%S", "%y%m%d_%H%M%S", "%y%m%d-%H%M%S", "%Y%m%d%H%M%S",
        "%Y.%m.%d-%H.%M", "%Y.%m.%d_%H.%M", "%Y.%m.%d %H.%M",
        "%Y-%m-%d-%H-%M", "%Y-%m-%d_%H-%M", "%Y-%m-%d %H-%M",
        "%Y-%m-%d-%H.%M", "%Y-%m-%d_%H.%M", "%Y-%m-%d %H.%M",
        "%d.%m.%Y-%H.%M", "%d-%m-%Y-%H.%M", "%d-%m-%Y_%H.%M",
        "%Y%m%d_%H%M", "%Y%m%d-%H%M", "%y%m%d_%H%M", "%y%m%d-%H%M", "%Y%m%d%H%M",
        "%Y.%m.%d-%H", "%Y.%m.%d_%H",
        "%Y-%m-%d-%H", "%Y-%m-%d_%H",
        "%d.%m.%Y-%H", "%d-%m-%Y-%H",
        "%Y%m%d_%H", "%Y%m%d-%H",
        "%Y.%m.%d", "%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y", "%Y%m%d",
        "%Y.%m", "%Y-%m", "%m.%Y", "%m-%Y",
    ]
    
    for length in range(25, 5, -1):
        if length > len(filename):
            continue
        prefix = filename[:length]
        for fmt in formats:
            try:
                dt = datetime.strptime(prefix, fmt)
                if not (1900 <= dt.year <= 2100):
                    continue
                if any(c in fmt for c in ("%Y%m", "%y%m", "%m%d", "%H%M", "%M%S")) and dt.strftime(fmt) != prefix:
                    continue
                rest_candidate = _extract_rest_if_valid_boundary(filename, length, fmt)
                if rest_candidate is not None:
                    return dt, rest_candidate, fmt
            except ValueError:
                continue
    return None, filename, None

def remove_time_from_filename(filename: str) -> Tuple[Optional[str], Optional[str]]:
    # Check if there's a user prefix like "[ PREFIX ] - "
    match = re.match(r"^(\[ .*? \] - )(.*)$", filename)
    if match:
        prefix_part = match.group(1)
        name_to_parse = match.group(2)
    else:
        prefix_part = ""
        name_to_parse = filename
        
    _, ext = os.path.splitext(name_to_parse)
    dt, rest_part, fmt = parse_date_prefix(name_to_parse)
    if dt:
        if not rest_part or (ext and rest_part == ext):
            return None, "Removing time would leave file without name/extension"
        return f"{prefix_part}{rest_part}", None
        
    return None, "No matching time format found in filename"

def get_safe_target_path(directory: str, filename: str) -> str:
    target_path = os.path.join(directory, filename)
    name_part, ext = os.path.splitext(filename)
    counter = 1
    
    while os.path.exists(target_path):
        new_name = f"{name_part} ({counter}){ext}"
        target_path = os.path.join(directory, new_name)
        counter += 1
        
    return target_path

# --- UI and Drop Event Handling ---

class DropZone(QLabel):
    def __init__(self) -> None:
        func_name = "DropZone.__init__"
        try:
            log_step(func_name, "Initializing DropZone widget.")
            super().__init__()
            self.session_success_count = 0
            self.session_fail_count = 0
            self.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.setText(
                "Drag and Drop File(s) Here\n\n🔹 Action: Remove Time from Filename\n(Removes date/time prefix from the filename)")
            self.setStyleSheet('''
                QLabel {
                    border: 4px dashed #aaa;
                    font-size: 24px;
                    color: #555;
                    background-color: #f9f9f9;
                    border-radius: 10px;
                    margin: 20px;
                }
            ''')
            self.setAcceptDrops(True)
            log_success(func_name, "DropZone widget initialized successfully.")
        except Exception as e:
            log_error(func_name, f"Error initializing DropZone: {e}")

    def dragEnterEvent(self, a0: Optional[QDragEnterEvent]) -> None:
        func_name = "DropZone.dragEnterEvent"
        try:
            if a0 is None:
                return

            mime_data = a0.mimeData()
            if mime_data is not None and mime_data.hasUrls():
                a0.accept()
                return
            a0.ignore()
        except Exception as e:
            log_error(func_name, f"Error in dragEnterEvent: {e}")
            if a0 is not None:
                a0.ignore()

    def dropEvent(self, a0: Optional[QDropEvent]) -> None:
        func_name = "DropZone.dropEvent"
        try:
            log_step(func_name, "Drop event triggered.")
            if a0 is None:
                log_error(func_name, "Received None for dropEvent. Ignoring.")
                return

            mime_data = a0.mimeData()
            if mime_data is not None and mime_data.hasUrls():
                urls = mime_data.urls()
                for url in urls:
                    file_path = url.toLocalFile()
                    if os.path.isfile(file_path):
                        log_success(func_name, f"Valid file dropped: {file_path}")
                        self.process_file(file_path)
                    else:
                        log_error(func_name, f"Dropped item is not a valid file: {file_path}")
        except Exception as e:
            log_error(func_name, f"Error in dropEvent: {e}")

    def process_file(self, file_path: str) -> None:
        func_name = "DropZone.process_file"
        event_chain.clear()
        log_step("Cycle", f"Processing dropped file: {file_path}")
        cycle_success = 0
        cycle_fail = 0

        try:
            filename = os.path.basename(file_path)
            directory = os.path.dirname(file_path)
            new_name, skip_reason = remove_time_from_filename(filename)
            
            if not new_name:
                log_info(func_name, f"No changes needed for '{filename}': {skip_reason}")
                cycle_success = 1
            else:
                new_filepath = get_safe_target_path(directory, new_name)
                log_step(func_name, f"Renaming to '{os.path.basename(new_filepath)}'")
                
                renamed = False
                last_rename_err = None
                for attempt in range(1, 4):
                    try:
                        new_filepath = get_safe_target_path(directory, new_name)
                        os.rename(file_path, new_filepath)
                        log_success(func_name, f"Successfully renamed file.")
                        cycle_success = 1
                        renamed = True
                        break
                    except Exception as rename_e:
                        last_rename_err = rename_e
                        if attempt < 3:
                            time.sleep(0.4 * attempt)
                if not renamed:
                    error_msg = f"Failed to rename file: {last_rename_err}"
                    log_error(func_name, error_msg)
                    handle_file_error(filename, directory, error_msg)
                    cycle_fail = 1

            self.session_success_count += cycle_success
            self.session_fail_count += cycle_fail
            session_total = self.session_success_count + self.session_fail_count

            print_summary_box("Cycle Summary", 1, cycle_success, cycle_fail)
            print_summary_box("Processing Summary", session_total, self.session_success_count, self.session_fail_count)

        except Exception as e:
            error_msg = f"Critical error processing dropped file: {e}\n{traceback.format_exc()}"
            log_error(func_name, error_msg)
            handle_file_error(os.path.basename(file_path), os.path.dirname(file_path), error_msg)
            
            cycle_fail = 1
            self.session_fail_count += cycle_fail
            session_total = self.session_success_count + self.session_fail_count
            
            print_summary_box("Cycle Summary (Interrupted)", 1, 0, cycle_fail)
            print_summary_box("Processing Summary (Interrupted)", session_total, self.session_success_count, self.session_fail_count)

class MainWindow(QMainWindow):
    def __init__(self) -> None:
        func_name = "MainWindow.__init__"
        try:
            log_step(func_name, "Initializing MainWindow.")
            super().__init__()
            self.setWindowTitle("Remove Time from Filename Drop & Execute")
            self.resize(600, 400)

            log_step(func_name, "Setting up central widget and layout.")
            self.central_widget = QWidget()
            self.setCentralWidget(self.central_widget)

            layout = QVBoxLayout()

            self.drop_zone = DropZone()
            layout.addWidget(self.drop_zone)

            self.central_widget.setLayout(layout)
            log_success(func_name, "MainWindow initialized successfully.")
        except Exception as e:
            log_error(func_name, f"Error initializing MainWindow: {e}")

def main() -> None:
    func_name = "main"
    log_step(func_name, "Application entry point reached.")
    
    try:
        log_step(func_name, "Initializing QApplication.")
        app = QApplication(sys.argv)

        log_step(func_name, "Creating MainWindow instance.")
        window = MainWindow()
        window.show()

        log_success(func_name, "Application started successfully. Waiting for file drops...")
        sys.exit(app.exec_())
    except Exception as e:
        log_error(func_name, f"Error in main application loop: {e}")
        sys.exit(1)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print(f"[{get_current_time()}] ℹ️ [LOG] [main] Process interrupted by user. Exiting.")
        sys.exit(0)
    except Exception as e:
        print(f"[{get_current_time()}] 🔴 [ERROR] [main] Fatal error: {e}", file=sys.stderr)
        sys.exit(1)
