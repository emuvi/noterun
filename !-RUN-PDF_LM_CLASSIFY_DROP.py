"""
!-RUN-PDF_LM_CLASSIFY_DROP.py - PyQt5 Drag-and-Drop PDF Classifier into Sibling Folders (LM Studio)

Overview:
    Opens a PyQt5 drag-and-drop window ("PDF Classify Drop"). When `.pdf` files are
    dropped onto the window, inspects the sibling folders inside the parent
    directory of the dropped file's folder as candidate categories, samples up to
    `PDF_LM_WORDS_SIZE` words across the start, middle, and end of the PDF via
    `pypdf`, queries a local LM Studio server (`lmstd`) to select the best category,
    matches the target folder (exact or accent-insensitive fuzzy match), and moves
    the PDF (plus any companion sidecar files sharing the same base name) into the
    matched sibling folder. Collisions use ` (2)`, ` (3)`, etc., and failed files
    are moved to `!-ERRORS` with a `.log` trace.

Parameters:
    Command-Line Arguments:
        Standard Qt `QApplication` arguments (passed via `sys.argv`), if any; no
        custom script CLI flags.
    Interactive Inputs:
        PDF files dragged and dropped onto the PyQt5 GUI window.
    Configuration Constants:
        DEFAULT_PDF_LM_WORDS_SIZE (int): Default maximum word sample size per PDF
            when `PDF_LM_WORDS_SIZE` is unset or invalid (`default: 48000`).

Environment Variables:
    LMSTD_HOST (str, optional): Base URL of the LM Studio server
        (`default: "http://localhost:1234"`).
    LMSTD_APIKEY (str, optional): API bearer token for LM Studio authentication
        (`default: None`).
    PDF_LM_WORDS_SIZE (str, optional): Positive integer overriding the maximum
        number of words sampled from each PDF (`default: "48000"`).
    QT_LOGGING_RULES (str, optional): Set via `os.environ.setdefault` to
        `"*.debug=false;*.info=false;*.warning=false"` unless pre-set by the user.
"""

import logging
import os
import re
import shutil
import sys
import time
import traceback
import unicodedata
import warnings
from datetime import datetime
from typing import Any, Dict, List, Optional

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

warnings.filterwarnings("ignore", category=UserWarning)
warnings.filterwarnings("ignore", category=DeprecationWarning)
logging.getLogger("pypdf").setLevel(logging.ERROR)
os.environ.setdefault("QT_LOGGING_RULES", "*.debug=false;*.info=false;*.warning=false")

try:
    import pypdf
    from lmstd import ChatResponse, LMStd
    from PyQt5.QtCore import Qt
    from PyQt5.QtGui import QDragEnterEvent, QDropEvent
    from PyQt5.QtWidgets import (QApplication, QLabel, QMainWindow, QVBoxLayout,
                                 QWidget)
except ImportError as e:
    print(f"🔴 [ERROR] Required library missing: {e}. Install with: pip install pypdf lmstd PyQt5", file=sys.stderr)
    sys.exit(1)

# Global event chain to track execution trace for each file
event_chain: List[str] = []


def clean_text_for_llm(value: Any) -> str:
    """Normalizes text to valid UTF-8 before sending it to the LLM."""
    if value is None:
        return ""

    text = str(value)
    text = text.replace("\ufeff", "")
    text = text.replace("\x00", "")
    text = text.encode("utf-8", errors="replace").decode("utf-8")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(ch if ch.isprintable() or ch in "\n\t" else " " for ch in text)
    text = re.sub(r"[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]", " ", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# Initialize the LM Studio client pointing to the local LM Studio server.
try:
    client = LMStd(base_url=os.environ.get("LMSTD_HOST", "http://localhost:1234"),
                   api_token=os.environ.get("LMSTD_APIKEY"))
except Exception as e:
    print(f"🔴 [Error] Failed to initialize LMStd client: {e}", file=sys.stderr)
    sys.exit(1)


def get_current_time() -> str:
    """
    Returns the current time formatted as HH:MM:SS.
    """
    try:
        return datetime.now().strftime('%H:%M:%S')
    except Exception as e:
        print(f"🔴 [Error] get_current_time failed: {e}", file=sys.stderr)
        return "00:00:00"


def print_step(message: str) -> None:
    """Prints a step in a process."""
    try:
        msg = f"[{get_current_time()}] 🔹 [STEP] {message}"
        print(msg)
        event_chain.append(msg)
    except Exception as e:
        print(f"[{get_current_time()}] 🔴 [Error] print_step failed: {e}", file=sys.stderr)


def print_success(message: str) -> None:
    """Prints a successful step completion."""
    try:
        msg = f"[{get_current_time()}] ✅ [SUCCESS] {message}"
        print(msg)
        event_chain.append(msg)
    except Exception as e:
        print(f"[{get_current_time()}] 🔴 [Error] print_success failed: {e}", file=sys.stderr)


def print_error(message: str) -> None:
    """Prints an error message."""
    try:
        msg = f"[{get_current_time()}] 🔴 [ERROR] {message}"
        print(msg, file=sys.stderr)
        event_chain.append(msg)
    except Exception as e:
        print(f"[{get_current_time()}] 🔴 [Error] print_error failed: {e}", file=sys.stderr)


def print_progress(current: int, total: int, prefix: str = '', suffix: str = '', decimals: int = 1, length: int = 50, fill: str = '█', printEnd: str = "\n") -> None:
    """
    Call in a loop to create terminal progress bar.
    """
    try:
        if total == 0:
            return
        percent = ("{0:." + str(decimals) + "f}").format(100 *
                                                         (current / float(total)))
        filledLength = int(length * current // total)
        bar = fill * filledLength + '-' * (length - filledLength)
        print(
            f'[{get_current_time()}] 🔄 {prefix} |{bar}| {percent}% {suffix}', end=printEnd)
    except Exception as e:
        print_error(f"Failed to print progress: {e}")


def print_summary_box(title: str, total: int, success: int, fails: int) -> None:
    """
    Prints a visually clear box summarizing the cycle.
    """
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
        print_error(f"Failed to print summary box: {e}")




_cached_prompt = None
_cached_prompt_key = None
_cached_parent_mtime = 0


def get_classify_prompt(parent_dir: str, current_dir: str) -> str:
    """Generates the prompt instruction dynamically based on parent directory folders."""
    global _cached_prompt, _cached_prompt_key, _cached_parent_mtime
    cache_key = (
        os.path.normcase(os.path.abspath(parent_dir)),
        os.path.normcase(os.path.abspath(current_dir)),
    )
    try:
        current_mtime = os.stat(parent_dir).st_mtime
    except OSError:
        current_mtime = 0

    if _cached_prompt is not None and cache_key == _cached_prompt_key and current_mtime == _cached_parent_mtime:
        return _cached_prompt

    print_step("Scanning target categories in parent directory...")

    prompt = (
        "Você é um especialista em classificação de documentos e arquivologia.\n"
        "Sua tarefa é analisar o documento fornecido e classificá-lo em EXATAMENTE UMA das categorias listadas.\n\n"
        "### CATEGORIAS DISPONÍVEIS ###\n"
    )

    try:
        current_dir_name = os.path.basename(current_dir)
        dirs = []
        for entry in os.listdir(parent_dir):
            full_path = os.path.join(parent_dir, entry)
            if os.path.isdir(full_path):
                if entry != current_dir_name:
                    dirs.append(entry)

        if not dirs:
            print_error("No category folders found in the parent directory.")
            return ""

        for d in sorted(dirs):
            prompt += f"- {d}\n"

        print_success(f"Found {len(dirs)} category folders to use in prompt.")

    except Exception as e:
        print_error(f"Error reading parent directory to generate prompt: {e}")
        return ""

    prompt += (
        "\n### INSTRUÇÕES CRÍTICAS ###\n"
        "1. Analise o tema principal e o conteúdo do documento com cuidado.\n"
        "2. Escolha a categoria da lista acima que melhor descreve o documento.\n"
        "3. Sua resposta DEVE SER APENAS O NOME EXATO DA CATEGORIA. Não inclua absolutamente mais nada.\n"
        "4. NÃO forneça justificativas, NÃO escreva frases como 'A categoria é', e NÃO coloque pontos finais após o nome.\n"
    )
    _cached_prompt = prompt
    _cached_prompt_key = cache_key
    _cached_parent_mtime = current_mtime
    return prompt


DEFAULT_PDF_LM_WORDS_SIZE: int = 48000


def get_words_limit() -> int:
    """Reads target word count from PDF_LM_WORDS_SIZE env var (default: 48000)."""
    raw = os.environ.get("PDF_LM_WORDS_SIZE", "").strip()
    if not raw:
        return DEFAULT_PDF_LM_WORDS_SIZE
    cleaned = re.sub(r"[._,\s]", "", raw) if re.fullmatch(r"\d{1,3}(?:[._,\s]\d{3})+", raw) else raw.replace("_", "")
    try:
        value = int(cleaned)
        if value > 0:
            return value
    except ValueError:
        pass
    return DEFAULT_PDF_LM_WORDS_SIZE


def _slice_words_thirds(words: List[str], max_words: int) -> List[str]:
    """Selects 1/3 from start, 1/3 from middle, and 1/3 from end when words exceed max_words."""
    total_words = len(words)
    if total_words <= max_words:
        return words
    first_count = max_words // 3
    last_count = max_words // 3
    mid_count = max_words - first_count - last_count

    first_part = words[:first_count]
    remaining = total_words - first_count - last_count
    mid_start = first_count + (remaining - mid_count) // 2
    mid_part = words[mid_start:mid_start + mid_count]
    last_part = words[total_words - last_count:] if last_count > 0 else []
    return first_part + mid_part + last_part


def extract_words_from_reader(reader: pypdf.PdfReader, max_words: int) -> str:
    """Extracts up to max_words words (1/3 start, 1/3 middle, 1/3 end) from a PDF reader."""
    total_pages = len(reader.pages)
    if total_pages <= 0 or max_words <= 0:
        return ""

    first_count = max_words // 3
    last_count = max_words // 3
    mid_count = max_words - first_count - last_count
    print_step(
        f"Starting word extraction cycle for up to {max_words} words ({first_count}/{mid_count}/{last_count}) across {total_pages} pages.")

    page_words_cache: List[Optional[List[str]]] = [None] * total_pages
    pages_processed = 0
    success_count = 0
    fail_count = 0

    def _read_page_words(page_idx: int) -> List[str]:
        nonlocal pages_processed, success_count, fail_count
        cached = page_words_cache[page_idx]
        if cached is not None:
            return cached
        pages_processed += 1
        words_list: List[str] = []
        try:
            extracted = reader.pages[page_idx].extract_text()
            if extracted:
                words_list = re.sub(r"\s+", " ", extracted).strip().split()
            success_count += 1
        except Exception as page_err:
            print_error(
                f"Error extracting text from page {page_idx + 1}: {page_err}")
            fail_count += 1
        page_words_cache[page_idx] = words_list
        return words_list

    try:
        front_words_acc: List[str] = []
        front_end_page = -1
        if first_count > 0:
            for p in range(total_pages):
                front_words_acc.extend(_read_page_words(p))
                front_end_page = p
                if len(front_words_acc) >= first_count:
                    break

        if front_end_page >= total_pages - 1:
            selected = _slice_words_thirds(front_words_acc, max_words)
            text = re.sub(r"\s+", " ", " ".join(selected)).strip()
            print_success(
                f"Successfully finished word extraction loop. Extracted {len(selected)} words ({len(text)} characters).")
            print_summary_box("Page Extraction Cycle", pages_processed,
                              success_count, fail_count)
            return text

        back_pages_words: List[List[str]] = []
        back_words_count = 0
        back_start_page = total_pages
        if last_count > 0:
            for p in range(total_pages - 1, front_end_page, -1):
                pw = _read_page_words(p)
                back_pages_words.append(pw)
                back_words_count += len(pw)
                back_start_page = p
                if back_words_count >= last_count:
                    break

        gap_left = front_end_page + 1
        gap_right = back_start_page - 1

        if gap_left > gap_right:
            all_words = list(front_words_acc)
            for pw in reversed(back_pages_words):
                all_words.extend(pw)
            selected = _slice_words_thirds(all_words, max_words)
            text = re.sub(r"\s+", " ", " ".join(selected)).strip()
            print_success(
                f"Successfully finished word extraction loop. Extracted {len(selected)} words ({len(text)} characters).")
            print_summary_box("Page Extraction Cycle", pages_processed,
                              success_count, fail_count)
            return text

        mid_center = (gap_left + gap_right) // 2
        mid_left = mid_center
        mid_right = mid_center
        mid_words_count = len(_read_page_words(mid_center)) if mid_count > 0 else 0

        while mid_words_count < mid_count and (mid_left > gap_left or mid_right < gap_right):
            if mid_right < gap_right:
                mid_right += 1
                mid_words_count += len(_read_page_words(mid_right))
                if mid_words_count >= mid_count:
                    break
            if mid_left > gap_left:
                mid_left -= 1
                mid_words_count += len(_read_page_words(mid_left))

        if mid_left == gap_left and mid_right == gap_right:
            all_words = []
            for p in range(total_pages):
                pw = page_words_cache[p]
                if pw:
                    all_words.extend(pw)
            selected = _slice_words_thirds(all_words, max_words)
        else:
            first_part = front_words_acc[:first_count]
            mid_pool: List[str] = []
            for p in range(mid_left, mid_right + 1):
                pw = page_words_cache[p]
                if pw:
                    mid_pool.extend(pw)
            m_start = (len(mid_pool) - mid_count) // 2
            mid_part = mid_pool[m_start:m_start + mid_count]

            back_words_acc: List[str] = []
            for pw in reversed(back_pages_words):
                back_words_acc.extend(pw)
            last_part = back_words_acc[len(back_words_acc) - last_count:] if last_count > 0 else []
            selected = first_part + mid_part + last_part

        text = re.sub(r"\s+", " ", " ".join(selected)).strip()
        print_success(
            f"Successfully finished word extraction loop. Extracted {len(selected)} words ({len(text)} characters).")
        print_summary_box("Page Extraction Cycle", pages_processed,
                          success_count, fail_count)
        return text
    except Exception as e:
        print_error(f"Critical error during word extraction loop: {e}")
        print_summary_box("Page Extraction Cycle (Interrupted)",
                          pages_processed, success_count, fail_count)
        return ""


def extract_pdf_text(file_path: str) -> str:
    """Opens a PDF file and extracts text content from it."""
    print_step(f"Starting text extraction for PDF file: '{file_path}'")
    text = ""
    try:
        print_step(f"Opening file '{file_path}' in binary read mode.")
        with open(file_path, 'rb') as pdf_file:
            print_success("File opened successfully.")

            print_step("Initializing pypdf PdfReader.")
            reader = pypdf.PdfReader(pdf_file)
            if getattr(reader, "is_encrypted", False):
                try:
                    reader.decrypt("")
                except Exception:
                    pass
            total_pages = len(reader.pages)
            print_success(
                f"PDF reader initialized successfully. Total pages found: {total_pages}.")

            if total_pages <= 0:
                print_error("No pages to extract. Aborting extraction.")
                return ""

            max_words = get_words_limit()
            print_step(f"Calling extract_words_from_reader (max_words={max_words}).")
            text = extract_words_from_reader(reader, max_words)
            print_success("Text extraction completed.")
    except FileNotFoundError:
        print_error(f"File not found at '{file_path}'.")
    except PermissionError:
        print_error(f"Permission denied when accessing '{file_path}'.")
    except Exception as e:
        print_error(f"Unexpected error reading PDF '{file_path}': {e}")

    return text


def query_model_classification(pdf_text: str, prompt: str) -> str:
    """Queries the local AI model for classification based on the extracted text."""
    print_step("Preparing payload for LLM query.")

    system_prompt = (
        "You are an expert automated document classification system. "
        "You must rigidly follow the instructions and output ONLY the exact category name requested. "
        "Do not provide any explanations, reasoning, or conversational text."
    )

    safe_prompt = clean_text_for_llm(prompt)
    safe_pdf_text = clean_text_for_llm(pdf_text)
    full_prompt = f"{safe_prompt}\n\n### TEXTO DO DOCUMENTO ###\n{safe_pdf_text}\n\n### SUA RESPOSTA (APENAS A CATEGORIA EXATA) ###\n"

    safe_sys = clean_text_for_llm(system_prompt)
    safe_input = clean_text_for_llm(full_prompt)
    last_error: Optional[Exception] = None
    for attempt in range(1, 4):
        try:
            print_step(f"Sending request to the model (attempt {attempt}/3)...")
            response: ChatResponse = client.chat(
                system_prompt=safe_sys,
                input_data=safe_input,
                temperature=0.0,
            )
            content: Optional[str] = None
            if "output" in response:
                for item in response.get("output", []):
                    if item.get("type") == "message":
                        content = item.get("content")
                        break

            if content:
                cleaned_content = clean_text_for_llm(content).strip()
                print_success(f"Model responded: {cleaned_content}")
                return cleaned_content

            if attempt < 3:
                print_step(f"Empty response on attempt {attempt}/3. Retrying...")
                time.sleep(attempt)
        except Exception as e:
            last_error = e
            if attempt < 3:
                print_step(f"Transient API error on attempt {attempt}/3 ({e}). Retrying...")
                time.sleep(attempt * 2)
            else:
                print_error(f"API Error communicating with Local LM Studio: {e}")
                return ""

    print_error(f"Model returned an empty response{f' ({last_error})' if last_error else ''}.")
    return ""


def normalize_text(text: str) -> str:
    """Normalize text to lowercase, strip accents, and remove punctuation."""
    normalized = unicodedata.normalize('NFD', text)
    normalized = ''.join(
        ch for ch in normalized if unicodedata.category(ch) != 'Mn')
    normalized = re.sub(r'[^a-z0-9\s]', ' ', normalized.lower())
    normalized = re.sub(r'\s+', ' ', normalized).strip()
    return normalized


def find_target_directory(parent_dir: str, current_dir: str, llm_response: str) -> Optional[str]:
    """Finds the most appropriate target directory based on the LLM response."""
    print_step("Analyzing LLM response to match target folder...")

    if not llm_response:
        print_error("LLM response is empty, cannot match directory.")
        return None

    normalized_response = normalize_text(llm_response)
    normalized_response_words = set(normalized_response.split())

    best_score = 0
    best_match = None
    current_dir_name = os.path.basename(current_dir)

    try:
        for entry in os.listdir(parent_dir):
            if entry == current_dir_name:
                continue

            full_path = os.path.join(parent_dir, entry)
            if not os.path.isdir(full_path):
                continue

            normalized_entry = normalize_text(entry)
            score = 0

            if normalized_entry == normalized_response:
                score += 200

            if normalized_entry in normalized_response:
                score += 100
            if normalized_response in normalized_entry:
                score += 80

            common_words = normalized_response_words.intersection(
                set(normalized_entry.split()))
            score += len(common_words) * 10

            if score > best_score:
                best_score = score
                best_match = full_path

            if score >= 200:
                print_success(
                    f"Exact/High confidence match found: {full_path}")
                return full_path

    except Exception as e:
        print_error(f"Error reading parent directory: {e}")

    if best_match and best_score > 0:
        print_success(
            f"Best fuzzy match found: {best_match} (Score: {best_score})")
        return best_match

    print_error("No suitable target directory matched.")
    return None


def move_associated_files(current_dir: str, target_dir: str, orig_base_name: str, final_base_name: str, orig_pdf_name: str) -> None:
    """
    Searches for and moves other files in the directory that share the same old base name.
    Includes a progress cycle.
    """
    print_step(
        f"Searching for associated files with base name '{orig_base_name}' in '{current_dir}'.")
    success_count = 0
    fail_count = 0
    total = 0

    try:
        files_in_dir = os.listdir(current_dir)
        total = len(files_in_dir)
        print_success(
            f"Found {total} files in directory. Filtering associated files.")

        for idx, f in enumerate(files_in_dir):
            print_step(f"Checking file for association: {f}")
            f_path = os.path.join(current_dir, f)
            try:
                if not os.path.isfile(f_path):
                    continue

                f_base_name, f_ext = os.path.splitext(f)

                # Check if this file is an associated file
                if f_base_name == orig_base_name and f != orig_pdf_name:
                    print_step(f"Found associated file: '{f}'")
                    new_f_name = f"{final_base_name}{f_ext}"
                    new_f_path = os.path.join(target_dir, new_f_name)

                    print_step(
                        f"Checking if target path '{new_f_path}' exists.")
                    if os.path.exists(new_f_path) and f_path.lower() != new_f_path.lower():
                        counter = 2
                        while os.path.exists(new_f_path) and f_path.lower() != new_f_path.lower():
                            new_f_name = f"{final_base_name} ({counter}){f_ext}"
                            new_f_path = os.path.join(target_dir, new_f_name)
                            counter += 1

                    print_step(
                        f"Attempting to move associated file '{f}' to '{new_f_name}'.")
                    moved = False
                    last_move_err = None
                    for attempt in range(1, 4):
                        try:
                            shutil.move(f_path, new_f_path)
                            moved = True
                            break
                        except Exception as move_err:
                            last_move_err = move_err
                            if attempt < 3:
                                time.sleep(0.4 * attempt)
                    if moved:
                        print_success(
                            f"Moved associated file '{f}' to '{new_f_name}'")
                        success_count += 1
                    else:
                        print_error(f"Failed to move associated file '{f}': {last_move_err}")
                        fail_count += 1

            except Exception as file_err:
                print_error(
                    f"Error processing potential associated file '{f}': {file_err}")
                fail_count += 1

        print_success("Completed scanning and moving associated files.")
        if success_count > 0 or fail_count > 0:
            print_summary_box("Associated Files Moving",
                              success_count + fail_count, success_count, fail_count)

    except Exception as e:
        print_error(f"Error during associated files moving process: {e}")


def move_file_and_related(file_path: str, target_dir: str, current_dir: str) -> bool:
    """Moves the PDF file and any related files sharing the exact same base name."""
    print_step(f"Preparing to move files to: {target_dir}")

    file_name = os.path.basename(file_path)
    target_path = os.path.join(target_dir, file_name)
    base_name, ext = os.path.splitext(file_name)

    # Collision avoidance for main file
    if os.path.exists(target_path):
        counter = 2
        while True:
            new_file_name = f"{base_name} ({counter}){ext}"
            new_target_path = os.path.join(target_dir, new_file_name)
            if not os.path.exists(new_target_path):
                target_path = new_target_path
                break
            counter += 1

    last_err = None
    for attempt in range(1, 4):
        try:
            shutil.move(file_path, target_path)
            print_success(f"Moved main PDF to: {target_path}")

            orig_base_name = os.path.splitext(file_name)[0]
            final_base_name = os.path.splitext(os.path.basename(target_path))[0]

            # Move related files
            move_associated_files(current_dir, target_dir, orig_base_name, final_base_name, file_name)

            return True
        except Exception as e:
            last_err = e
            if attempt < 3:
                time.sleep(0.4 * attempt)
    print_error(f"Error moving main file {file_path}: {last_err}")
    return False


def classify_and_move_pdf(file_path: str, pdf_text: str) -> bool:
    """
    Coordinates the process of classifying the PDF and moving it and its associated files.
    """
    print_step(
        f"Starting classification process for '{os.path.basename(file_path)}'.")

    current_dir = os.path.dirname(os.path.abspath(file_path))
    parent_dir = os.path.dirname(current_dir)

    print_step("Calling get_classify_prompt")
    prompt = get_classify_prompt(parent_dir, current_dir)
    if not prompt:
        print_error("Failed to build prompt. Aborting classify process.")
        return False

    print_step("Calling query_model_classification")
    llm_response = query_model_classification(pdf_text, prompt)
    if not llm_response:
        print_error(
            "Failed to get classification from model. Aborting classify process.")
        return False

    print_step("Calling find_target_directory")
    target_dir = find_target_directory(parent_dir, current_dir, llm_response)
    if not target_dir:
        print_error(
            "Failed to find target directory. Aborting classify process.")
        return False

    print_step("Calling move_file_and_related")
    success = move_file_and_related(file_path, target_dir, current_dir)

    if success:
        print_success("Primary PDF moved successfully.")
        return True
    else:
        print_error("Primary PDF moving failed.")
        return False


def handle_file_error(file_path: str, current_dir: str, error_log: str) -> None:
    """
    Moves the file to '!-ERRORS' to prevent it from being endlessly processed.
    Also attempts to move related files sharing the same basename.
    Saves a detailed log file of the error.
    """
    print_step(f"Moving '{file_path}' to '!-ERRORS'...")
    def _unique_dest(dest_dir: str, fname: str) -> str:
        candidate = os.path.join(dest_dir, fname)
        b, e = os.path.splitext(fname)
        c = 2
        while os.path.exists(candidate):
            candidate = os.path.join(dest_dir, f"{b} ({c}){e}")
            c += 1
        return candidate

    base_name, ext = os.path.splitext(file_path)
    errors_dir = os.path.join(current_dir, "!-ERRORS")
    os.makedirs(errors_dir, exist_ok=True)
    error_path = _unique_dest(errors_dir, file_path)
    src_main = os.path.join(current_dir, file_path)

    try:
        if os.path.exists(src_main):
            shutil.move(src_main, error_path)
            print_success("Moved main file to '!-ERRORS'")

        # Save the error log
        log_file_path = _unique_dest(errors_dir, f"{base_name}.log")
        with open(log_file_path, "w", encoding="utf-8") as f:
            f.write("\n".join(event_chain) + "\n\n[FINAL ERROR]\n" + error_log)
        print_success(f"Saved error log to '{log_file_path}'")

        # Move related files
        for related_file in os.listdir(current_dir):
            if related_file != file_path and os.path.splitext(related_file)[0] == base_name:
                try:
                    shutil.move(os.path.join(current_dir, related_file),
                                _unique_dest(errors_dir, related_file))
                    print_success(
                        f"Moved related file '{related_file}' to '!-ERRORS'")
                except Exception as e:
                    print_error(
                        f"Failed to move related file {related_file}: {e}")
    except Exception as e:
        print_error(f"Failed to move main file {file_path}: {e}")


class DropZone(QLabel):
    """A QLabel subclass that accepts PDF file drops."""

    def __init__(self) -> None:
        """Initializes the DropZone widget with styling and drop events enabled."""
        try:
            print_step("Initializing DropZone widget.")
            super().__init__()
            self.session_success_count = 0
            self.session_fail_count = 0
            self.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.setText(
                "Drag and Drop PDF File Here\n\n🔹 Action: Classify & Move\n(Moves to the best matching category folder)")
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
            print_success("DropZone widget initialized successfully.")
        except Exception as e:
            print_error(f"Error initializing DropZone: {e}")

    def dragEnterEvent(self, a0: Optional[QDragEnterEvent]) -> None:
        """
        Handles the drag enter event to accept only PDF files.
        """
        try:
            if a0 is None:
                return

            mime_data = a0.mimeData()
            if mime_data is not None and mime_data.hasUrls():
                urls = mime_data.urls()
                if any(u.toLocalFile().lower().endswith('.pdf') for u in urls):
                    a0.accept()
                    return
            a0.ignore()
        except Exception as e:
            print_error(f"Error in dragEnterEvent: {e}")
            if a0 is not None:
                a0.ignore()

    def dropEvent(self, a0: Optional[QDropEvent]) -> None:
        """
        Handles the drop event and processes the PDF file.
        """
        try:
            print_step("Drop event triggered.")
            if a0 is None:
                print_error("Received None for dropEvent. Ignoring.")
                return

            mime_data = a0.mimeData()
            if mime_data is not None and mime_data.hasUrls():
                urls = mime_data.urls()
                for url in urls:
                    file_path = url.toLocalFile()
                    if file_path.lower().endswith('.pdf') and os.path.isfile(file_path):
                        print_success(f"Valid PDF file dropped: {file_path}")
                        self.process_file(file_path)
                    else:
                        print_error(f"Dropped item is not a valid PDF file: {file_path}")
        except Exception as e:
            print_error(f"Error in dropEvent: {e}")

    def process_file(self, file_path: str) -> None:
        """
        Extracts text from the PDF and triggers command execution.
        """
        event_chain.clear()
        print_step(
            f"=== Beginning processing cycle for dropped file: {file_path} ===")
        file_success = 0
        file_fail = 0

        try:
            print_step("Attempting to extract text from dropped PDF.")
            text = extract_pdf_text(file_path)

            if not text:
                error_msg = "Failed to extract text or PDF is empty. Processing aborted."
                print_error(error_msg)
                handle_file_error(os.path.basename(file_path),
                                  os.path.dirname(file_path), error_msg)
                file_fail = 1
                self.session_fail_count += 1
            else:
                print_success(f"Extracted {len(text)} characters of text.")
                print_step("Proceeding to classify and move the PDF.")

                classify_success = classify_and_move_pdf(file_path, text)
                if classify_success:
                    file_success = 1
                    self.session_success_count += 1
                    print_success(
                        f"Completed processing for dropped file: {file_path}")
                else:
                    error_msg = f"Failed to classify and move dropped file: {file_path}"
                    print_error(error_msg)
                    handle_file_error(os.path.basename(
                        file_path), os.path.dirname(file_path), error_msg)
                    file_fail = 1
                    self.session_fail_count += 1

            print_progress(1, 1, prefix='Dropped File Progress',
                           suffix='Complete', length=30)
            print_success("Batch processing cycle complete.")
            print_summary_box("Cycle Summary", 1,
                              file_success, file_fail)
            print_summary_box("Overall Session Summary",
                              self.session_success_count + self.session_fail_count, self.session_success_count, self.session_fail_count)

        except Exception as e:
            error_msg = f"Critical error during batch processing: {e}\n{traceback.format_exc()}"
            print_error(error_msg)
            handle_file_error(os.path.basename(file_path),
                              os.path.dirname(file_path), error_msg)
            file_fail = 1
            self.session_fail_count += 1
            print_summary_box("Cycle Summary (Interrupted)",
                              1, file_success, file_fail)
            print_summary_box(
                "Overall Session Summary (Interrupted)", self.session_success_count + self.session_fail_count, self.session_success_count, self.session_fail_count)


class MainWindow(QMainWindow):
    """Main application window containing the drop zone."""

    def __init__(self) -> None:
        """Initializes the main window and its layout."""
        try:
            print_step("Initializing MainWindow.")
            super().__init__()
            self.setWindowTitle("PDF Classify Drop")
            self.resize(600, 400)

            print_step("Setting up central widget and layout.")
            self.central_widget = QWidget()
            self.setCentralWidget(self.central_widget)

            layout = QVBoxLayout()

            self.drop_zone = DropZone()
            layout.addWidget(self.drop_zone)

            self.central_widget.setLayout(layout)
            print_success("MainWindow initialized successfully.")
        except Exception as e:
            print_error(f"Error initializing MainWindow: {e}")


def main() -> None:
    """Main application entry point."""
    print_step("Application entry point reached.")
    try:
        print_step("Initializing QApplication.")
        app = QApplication(sys.argv)

        print_step("Creating MainWindow instance.")
        window = MainWindow()
        window.show()

        print_success(
            "Application started successfully. Waiting for PDF drops...")
        sys.exit(app.exec_())
    except Exception as e:
        print_error(f"Error in main application loop: {e}")
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print(f"[{get_current_time()}] ℹ️ [LOG] Process interrupted by user. Exiting.")
        sys.exit(0)
    except Exception as e:
        print_error(f"Fatal error: {e}")
        sys.exit(1)
