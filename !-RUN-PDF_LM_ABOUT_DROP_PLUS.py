"""
!-RUN-PDF_LM_ABOUT_DROP_PLUS.py - PyQt5 Drag-and-Drop PDF Summary Appender (`~`, LM Studio)

Overview:
    Opens a PyQt5 drag-and-drop window ("PDF Drop & Execute"). When `.pdf` files are
    dropped onto the window (skipping any PDF whose filename already contains `'~'`),
    samples up to `PDF_LM_WORDS_SIZE` words across the start, middle, and end of
    each PDF via `pypdf`, queries a local LM Studio server (`lmstd`) for a concise
    (<=100 character) summary in the document's language, applies phased `spaCy` +
    `langdetect` abbreviation if needed, appends the summary separated by `'~'`
    (`<OriginalBase>~<Summary>.pdf`), and moves the PDF (plus any companion sidecar
    files sharing the same base name) into the parent directory of its source
    folder. Collisions use ` (2)`, ` (3)`, etc., and failed files are moved to
    `!-ERRORS` with a `.log` trace.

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

import importlib
import logging
import os
import re
import shutil
import sys
import time
import traceback
import warnings
from datetime import datetime
from typing import Any, Dict, List, Optional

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

try:
    import spacy
except ImportError:
    spacy = None

try:
    from langdetect import detect
except ImportError:
    detect = None

# Global event chain to track execution trace for each file
event_chain: List[str] = []


def clean_text_for_llm(value: Any) -> str:
    """Normalizes text to valid UTF-8 for safe LLM prompts."""
    if value is None:
        return ""

    text = str(value)
    text = text.replace("\ufeff", "")
    text = text.replace("\x00", "")
    try:
        text = text.encode("utf-8", errors="surrogatepass").decode("utf-8")
    except Exception:
        text = text.encode("utf-8", errors="replace").decode("utf-8")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(ch if ch.isprintable() or ch in "\n\t" else " " for ch in text)
    text = re.sub(r"[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]", " ", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# --- Visualization and Logging Helpers ---

def get_current_time() -> str:
    """
    Returns the current time formatted as HH:MM:SS.

    Returns:
        str: Formatted current time string.
    """
    try:
        return datetime.now().strftime('%H:%M:%S')
    except Exception as e:
        print(f"🔴 [ERROR] [get_current_time] get_current_time failed: {e}", file=sys.stderr)
        return "00:00:00"

def log_info(func_name: str, message: str) -> None:
    """
    Logs a general informational message to the console with a timestamp.

    Args:
        func_name (str): The name of the function calling the logger.
        message (str): The message to log.
    """
    try:
        msg = f"[{get_current_time()}] ℹ️ [LOG] [{func_name}] {message}"
        print(msg)
        event_chain.append(msg)
    except Exception as e:
        print(f"[{get_current_time()}] 🔴 [ERROR] [log_info] log_info failed: {e}", file=sys.stderr)

def log_step(func_name: str, message: str) -> None:
    """
    Prints a step being executed with a visual indicator.

    Args:
        func_name (str): The name of the function calling the logger.
        message (str): The step message.
    """
    try:
        msg = f"[{get_current_time()}] 🔹 [STEP] [{func_name}] {message}"
        print(msg)
        event_chain.append(msg)
    except Exception as e:
        print(f"[{get_current_time()}] 🔴 [ERROR] [log_step] log_step failed: {e}", file=sys.stderr)

def log_success(func_name: str, message: str) -> None:
    """
    Prints a success message with a visual indicator.

    Args:
        func_name (str): The name of the function calling the logger.
        message (str): The success message.
    """
    try:
        msg = f"[{get_current_time()}] ✅ [SUCCESS] [{func_name}] {message}"
        print(msg)
        event_chain.append(msg)
    except Exception as e:
        print(f"[{get_current_time()}] 🔴 [ERROR] [log_success] log_success failed: {e}", file=sys.stderr)

def log_error(func_name: str, message: str) -> None:
    """
    Prints an error message with a visual indicator.

    Args:
        func_name (str): The name of the function calling the logger.
        message (str): The error message.
    """
    try:
        msg = f"[{get_current_time()}] 🔴 [ERROR] [{func_name}] {message}"
        print(msg, file=sys.stderr)
        event_chain.append(msg)
    except Exception as e:
        print(f"[{get_current_time()}] 🔴 [ERROR] [log_error] log_error failed: {e}", file=sys.stderr)


def print_progress(current: int, total: int, prefix: str = '', suffix: str = '', decimals: int = 1, length: int = 50, fill: str = '█', printEnd: str = "\n") -> None:
    """
    Call in a loop to create terminal progress bar.

    Args:
        current (int): Current iteration.
        total (int): Total iterations.
        prefix (str): Prefix string.
        suffix (str): Suffix string.
        decimals (int): Positive number of decimals in percent complete.
        length (int): Character length of bar.
        fill (str): Bar fill character.
        printEnd (str): End character (e.g. "\r", "\r\n").
    """
    func_name = "print_progress"
    try:
        if total == 0:
            return
        percent = ("{0:." + str(decimals) + "f}").format(100 * (current / float(total)))
        filledLength = int(length * current // total)
        bar = fill * filledLength + '-' * (length - filledLength)
        msg = f'[{get_current_time()}] 🔄 {prefix} |{bar}| {percent}% {suffix}'
        print(msg, end=printEnd)
    except Exception as e:
        log_error(func_name, f"Failed to print progress: {e}")


def print_summary_box(title: str, total: int, success: int, fails: int) -> None:
    """
    Prints a visually clear box summarizing the cycle using Unicode drawing characters.

    Args:
        title (str): The title of the summary box.
        total (int): Total number of items processed.
        success (int): Number of successful operations.
        fails (int): Number of failed operations.
    """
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


def init_lmstd_client() -> Optional[LMStd]:
    """
    Initializes and returns the LM Studio client.

    Returns:
        Optional[LMStd]: Initialized client or None if error.
    """
    func_name = "init_lmstd_client"
    log_step(func_name, "Starting - Parameters: initializing LMStd Client")
    try:
        client = LMStd(
            base_url=os.environ.get("LMSTD_HOST", "http://localhost:1234"),
            api_token=os.environ.get("LMSTD_APIKEY")
        )
        log_success(func_name, "LMStd client initialized successfully.")
        return client
    except Exception as e:
        log_error(func_name, f"Failed to initialize LMStd client: {e}. Check if server is running.")
        return None


def handle_file_error(file_path: str, current_dir: str, error_log: str) -> None:
    """
    Moves the file to '!-ERRORS' to prevent it from being endlessly processed.
    Also attempts to move related files sharing the same basename.
    Saves a detailed log file of the error.

    Args:
        file_path (str): The name of the file that encountered an error.
        current_dir (str): The current working directory.
        error_log (str): The detailed error log to save.
    """
    func_name = "handle_file_error"
    log_step(func_name, f"Starting - Parameters: file_path={file_path}")
    log_step(func_name, f"Moving '{file_path}' to '!-ERRORS'...")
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
            log_success(func_name, f"Moved main file to '!-ERRORS'")
        
        # Save the error log
        log_file_path = _unique_dest(errors_dir, f"{base_name}.log")
        with open(log_file_path, "w", encoding="utf-8") as f:
            f.write("\n".join(event_chain) + "\n\n[FINAL ERROR]\n" + error_log)
        log_success(func_name, f"Saved error log to '{log_file_path}'")

        # Move related files
        for related_file in os.listdir(current_dir):
            if related_file != file_path and os.path.splitext(related_file)[0] == base_name:
                try:
                    shutil.move(os.path.join(current_dir, related_file),
                                _unique_dest(errors_dir, related_file))
                    log_success(func_name, f"Moved related file '{related_file}' to '!-ERRORS'")
                except Exception as e:
                    log_error(func_name, f"Failed to move related file {related_file}: {e}")
    except Exception as e:
        log_error(func_name, f"Failed to move main file {file_path}: {e}")

# --- NLP Functions ---

# Global cache for loaded Spacy models
nlp_models_cache: Dict[str, Any] = {}


def load_spacy_model(lang_code: str) -> Any:
    """
    Loads spacy and the appropriate NLP model based on language.

    Args:
        lang_code (str): The ISO language code (e.g., 'en', 'pt').

    Returns:
        Any: The loaded Spacy NLP model object.
    """
    func_name = "load_spacy_model"
    log_step(func_name, f"Starting - Parameters: lang_code={lang_code}")
    spacy_models_map: Dict[str, str] = {
        "pt": "pt_core_news_sm",
        "en": "en_core_web_sm",
        "es": "es_core_news_sm",
        "it": "it_core_news_sm",
        "de": "de_core_news_sm",
        "fr": "fr_core_news_sm",
        "nl": "nl_core_news_sm",
        "el": "el_core_news_sm",
        "ru": "ru_core_news_sm",
        "xx": "xx_ent_wiki_sm"
    }
    if spacy is None:
        log_info(func_name, "Spacy is not installed; using lightweight rule-based fallback.")
        return None

    primary = spacy_models_map.get(lang_code, "xx_ent_wiki_sm")
    candidates = [primary] + [m for m in ("xx_ent_wiki_sm", "pt_core_news_sm", "en_core_web_sm") if m != primary]

    for model_name in candidates:
        if model_name in nlp_models_cache:
            log_success(func_name, f"Found in cache: {model_name}")
            return nlp_models_cache[model_name]
        try:
            log_step(func_name, f"Loading Spacy model '{model_name}' for language '{lang_code}'")
            try:
                model_module = importlib.import_module(model_name)
                model = model_module.load()
            except (ImportError, AttributeError):
                model = spacy.load(model_name)
            nlp_models_cache[model_name] = model
            log_success(func_name, f"Loaded model: {model_name}")
            return model
        except Exception:
            continue

    log_info(func_name, f"No Spacy model available for '{lang_code}'; using lightweight rule-based fallback.")
    return None


def abbreviate_words(text: str, nlp_model: Any, target_pos: List[str], preserve_first: bool = True) -> str:
    """
    Abbreviates words in text matching specific POS tags.

    Args:
        text (str): The text to abbreviate.
        nlp_model (Any): The Spacy NLP model.
        target_pos (List[str]): List of POS tags to abbreviate.
        preserve_first (bool): Whether to preserve the first word intact.

    Returns:
        str: The abbreviated text.
    """
    func_name = "abbreviate_words"
    log_step(func_name, f"Starting - Parameters: target_pos={target_pos}, preserve_first={preserve_first}")
    try:
        log_step(func_name, "Abbreviating words based on POS tags.")
        if not text or text.upper() == "EMPTY":
            log_success(func_name, "Empty text, nothing to abbreviate.")
            return ""

        if nlp_model is None:
            words = text.split()
            out_words = []
            for idx, word in enumerate(words):
                has_alpha = any(c.isalpha() for c in word)
                if has_alpha and len(word) > 2 and not (preserve_first and idx == 0):
                    out_words.append(word[0] + ".")
                else:
                    out_words.append(word)
            return " ".join(out_words).strip()

        doc = nlp_model(text)
        out = ""
        first_alpha_seen = False

        for token in doc:
            word = token.text
            has_alpha = any(c.isalpha() for c in word)

            is_candidate = token.pos_ in target_pos and has_alpha and len(word) > 2

            if has_alpha and preserve_first and not first_alpha_seen:
                is_candidate = False
                first_alpha_seen = True

            if is_candidate:
                out += word[0] + "." + token.whitespace_
            else:
                out += word + token.whitespace_

        res = out.strip()
        log_success(func_name, f"Abbreviated result length: {len(res)}")
        return res
    except Exception as e:
        log_error(func_name, f"Failed to abbreviate words: {e}")
        return text


def apply_abbreviation_phases(summary: str, nlp_model: Any) -> str:
    """
    Applies progressive abbreviation rules to the summary if it exceeds 100 chars.

    Args:
        summary (str): The generated summary string.
        nlp_model (Any): The Spacy NLP model to use for part-of-speech tagging.

    Returns:
        str: The abbreviated summary string.
    """
    func_name = "apply_abbreviation_phases"
    log_step(func_name, "Starting - Parameters: summary evaluation")
    if len(summary) <= 100:
        log_success(func_name, "Summary is within limit, no abbreviation needed.")
        return summary

    log_step(func_name, "Summary > 100 chars. Applying NLP abbreviation phases.")

    # Phase 1: Abbreviate Adverbs (ADV)
    adv_pos = ["ADV"]
    summary = abbreviate_words(summary, nlp_model, adv_pos)
    if len(summary) <= 100:
        log_success(func_name, "Completed at Phase 1.")
        return summary

    # Phase 2: Abbreviate Adjectives and Verbs (ADJ, VERB)
    adj_verb_pos = ["ADJ", "VERB"]
    summary = abbreviate_words(summary, nlp_model, adj_verb_pos)
    if len(summary) <= 100:
        log_success(func_name, "Completed at Phase 2.")
        return summary

    # Phase 3: Abbreviate Nouns and Proper Nouns (NOUN, PROPN)
    noun_pos = ["NOUN", "PROPN"]
    summary = abbreviate_words(summary, nlp_model, noun_pos)
    if len(summary) <= 100:
        log_success(func_name, "Completed at Phase 3.")
        return summary

    # Phase 4: Abbreviate all
    all_pos = ["ADV", "ADJ", "VERB", "NOUN", "PROPN"]
    summary = abbreviate_words(summary, nlp_model, all_pos)

    log_success(func_name, "Completed NLP abbreviation phases (all phases).")
    return summary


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
    func_name = "extract_words_from_reader"
    total_pages = len(reader.pages)
    if total_pages <= 0 or max_words <= 0:
        return ""

    first_count = max_words // 3
    last_count = max_words // 3
    mid_count = max_words - first_count - last_count
    log_step(func_name, f"Extracting up to {max_words} words ({first_count}/{mid_count}/{last_count}) across {total_pages} pages.")

    page_words_cache: List[Optional[List[str]]] = [None] * total_pages

    def _read_page_words(page_idx: int) -> List[str]:
        cached = page_words_cache[page_idx]
        if cached is not None:
            return cached
        words_list: List[str] = []
        try:
            extracted = reader.pages[page_idx].extract_text()
            if extracted:
                words_list = re.sub(r"\s+", " ", extracted).strip().split()
        except Exception as page_err:
            log_error(func_name, f"Error extracting text from page {page_idx + 1}: {page_err}")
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
            log_success(func_name, f"Successfully extracted {len(selected)} words ({len(text)} characters).")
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
            log_success(func_name, f"Successfully extracted {len(selected)} words ({len(text)} characters).")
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
        log_success(func_name, f"Successfully extracted {len(selected)} words ({len(text)} characters).")
        return text
    except Exception as e:
        log_error(func_name, f"Critical error during word extraction: {e}")
        return ""


def extract_pdf_text(file_path: str) -> str:
    """
    Opens a PDF file and extracts text content from it.

    Args:
        file_path (str): Path to the PDF file.

    Returns:
        str: The text extracted from the PDF.
    """
    func_name = "extract_pdf_text"
    log_step(func_name, f"Starting - Parameters: file_path='{file_path}'")
    text = ""
    try:
        log_step(func_name, f"Opening file '{file_path}' in binary read mode.")
        with open(file_path, 'rb') as pdf_file:
            log_success(func_name, "File opened successfully.")

            log_step(func_name, "Initializing pypdf PdfReader.")
            reader = pypdf.PdfReader(pdf_file)
            if getattr(reader, "is_encrypted", False):
                try:
                    reader.decrypt("")
                except Exception:
                    pass
            total_pages = len(reader.pages)
            log_success(func_name, f"PDF reader initialized successfully. Total pages found: {total_pages}.")

            if total_pages <= 0:
                log_error(func_name, "No pages to extract. Aborting extraction.")
                return ""

            max_words = get_words_limit()
            log_step(func_name, f"Calling extract_words_from_reader (max_words={max_words}).")
            text = extract_words_from_reader(reader, max_words)
            log_success(func_name, "Text extraction completed.")
    except FileNotFoundError:
        log_error(func_name, f"File not found at '{file_path}'.")
    except PermissionError:
        log_error(func_name, f"Permission denied when accessing '{file_path}'.")
    except Exception as e:
        log_error(func_name, f"Unexpected error reading PDF '{file_path}': {e}")

    return text


def build_summary_prompt(text: str) -> str:
    """
    Builds the prompt string for the LLM to generate a summary.

    Args:
        text (str): The extracted PDF text to summarize.

    Returns:
        str: The formatted prompt for the LLM.
    """
    func_name = "build_summary_prompt"
    log_step(func_name, "Starting - Parameters: text length evaluation")
    prompt = ""
    try:
        log_step(func_name, "Constructing final prompt string.")
        safe_text = clean_text_for_llm(text)
        prompt = (
            "Based on the following text extracted from a PDF, tell me what it is about "
            "in a maximum of 100 characters. Be concise and direct, providing only the summary "
            "without conversational filler. Do not use quotes or special characters that "
            "are invalid in filenames. Respond in the exact same language as the provided text, "
            "and ensure perfect spell checking on the language of the document.\n\n"
            f"### TEXT ###\n{safe_text}"
        )
        log_success(func_name, "Prompt built successfully.")
    except Exception as e:
        log_error(func_name, f"Error building prompt: {e}")
    return prompt


def get_summary_from_llm(client: LMStd, prompt: str) -> Optional[str]:
    """
    Calls the Local LM Studio API to get a summary based on the prompt.

    Args:
        client (LMStd): The instantiated LM Studio API client.
        prompt (str): The prompt containing the instructions and text.

    Returns:
        Optional[str]: The summary generated by the LLM, or None if failed.
    """
    func_name = "get_summary_from_llm"
    log_step(func_name, "Starting - Parameters: prompt sent to API")
    clean_prompt = clean_text_for_llm(prompt)
    last_error = None
    for attempt in range(1, 4):
        content: Optional[str] = None
        try:
            log_step(func_name, f"Sending chat request to LM Studio (attempt {attempt}/3).")
            response: ChatResponse = client.chat(
                system_prompt="You are a helpful assistant that summarizes documents extremely concisely for filenames. Always respond in the same language as the input text and ensure perfect spelling.",
                input_data=clean_prompt,
                temperature=0.0
            )
            log_success(func_name, "Received response from LM Studio.")

            log_step(func_name, "Parsing response output.")
            if "output" in response:
                for item in response.get("output", []):
                    if item.get("type") == "message":
                        content = item.get("content")
                        log_success(func_name, "Successfully extracted message content from response.")
                        break

            if not content:
                last_error = "Model returned an empty or invalid response."
                if attempt < 3:
                    time.sleep(attempt)
                    continue
                break

            content = clean_text_for_llm(content)
            log_success(func_name, f"Final LLM content: {content.strip()}")
            return content.strip()
        except Exception as e:
            last_error = f"Error calling Local LM Studio API: {e}. Check API settings or server status."
            if attempt < 3:
                log_info(func_name, f"Transient LM Studio error (attempt {attempt}/3). Retrying...")
                time.sleep(attempt * 2)
                continue
            break

    log_error(func_name, last_error or "Unknown LM Studio error.")
    return None


def sanitize_filename(summary: str) -> Optional[str]:
    """
    Cleans up the generated summary to be a valid and safe filename.

    Args:
        summary (str): The generated summary string.

    Returns:
        Optional[str]: A sanitized filename string, or None if invalid.
    """
    func_name = "sanitize_filename"
    log_step(func_name, f"Starting - Parameters: summary length {len(summary)}")
    try:
        log_step(func_name, "Removing potential markdown formatting.")
        if summary.startswith("```"):
            summary = summary.split('\n', 1)[-1]
            if summary.endswith("```"):
                summary = summary[:-3]
        summary = summary.strip()

        log_step(func_name, "Enforcing the 100 character limit.")
        if len(summary) > 100:
            summary = summary[:100].strip()

        log_step(func_name, "Replacing invalid characters with underscores.")
        new_base_name = re.sub(r'[\\/*?:"<>|\n\r\t]', "_", summary)

        log_step(func_name, "Removing consecutive underscores and trailing/leading invalid characters.")
        new_base_name = re.sub(r'_{2,}', "_", new_base_name).strip(" _.")

        if not new_base_name:
            log_error(func_name, "Sanitized summary is empty. Cannot use as a filename.")
            return None

        log_success(func_name, f"Successfully sanitized filename base: '{new_base_name}'")
        return new_base_name
    except Exception as e:
        log_error(func_name, f"Error sanitizing filename: {e}")
        return None


def get_unique_new_path(target_dir: str, new_base_name: str, original_path: str) -> Optional[str]:
    """
    Generates a unique file path by appending a counter if the file already exists.

    Args:
        target_dir (str): Destination directory where the file will be moved.
        new_base_name (str): Desired new basename.
        original_path (str): The full original path to avoid collisions with itself.

    Returns:
        Optional[str]: A unique file path or None if error.
    """
    func_name = "get_unique_new_path"
    log_step(func_name, f"Starting - Parameters: new_base_name='{new_base_name}'")
    try:
        new_file_name = f"{new_base_name}.pdf"
        new_path = os.path.join(target_dir, new_file_name)
        norm_orig = os.path.normcase(os.path.abspath(original_path))

        log_step(func_name, f"Checking if path '{new_path}' already exists.")
        if os.path.exists(new_path) and norm_orig != os.path.normcase(os.path.abspath(new_path)):
            log_step(func_name, "Path already exists. Finding a unique filename with a counter.")
            counter = 2
            while True:
                new_file_name = f"{new_base_name} ({counter}).pdf"
                new_path = os.path.join(target_dir, new_file_name)
                if not os.path.exists(new_path) or norm_orig == os.path.normcase(os.path.abspath(new_path)):
                    log_success(func_name, f"Found unique filename: '{new_file_name}'")
                    break
                counter += 1
        else:
            log_success(func_name, f"Path '{new_path}' is available.")

        return new_path
    except Exception as e:
        log_error(func_name, f"Error generating unique new path: {e}")
        return None


def rename_file(old_path: str, new_path: str) -> bool:
    """
    Renames/Moves a file from old_path to new_path.

    Args:
        old_path (str): Original file path.
        new_path (str): Destination file path.

    Returns:
        bool: True if renamed/moved successfully, False otherwise.
    """
    func_name = "rename_file"
    log_step(func_name, f"Attempting to move/rename '{old_path}' to '{new_path}'.")
    last_error = None
    for attempt in range(1, 4):
        try:
            shutil.move(old_path, new_path)
            log_success(func_name, f"Successfully moved/renamed file to '{os.path.basename(new_path)}'.")
            return True
        except FileNotFoundError:
            log_error(func_name, f"Original file '{old_path}' not found for renaming.")
            return False
        except (PermissionError, OSError) as e:
            last_error = f"Error moving/renaming '{old_path}' to '{new_path}': {e}"
            if attempt < 3:
                time.sleep(0.4 * attempt)
                continue
        except Exception as e:
            last_error = f"Error renaming file '{old_path}' to '{new_path}': {e}"
            break

    log_error(func_name, last_error or f"Failed to move/rename '{old_path}'.")
    return False


def rename_associated_files(current_dir: str, target_dir: str, old_base_name: str, final_new_base_name: str, new_pdf_name: str) -> None:
    """
    Searches for and renames/moves other files in the directory that share the same old base name.
    Includes a progress cycle.

    Args:
        current_dir (str): Directory where the files reside.
        target_dir (str): Destination directory where files should be moved.
        old_base_name (str): Original base name of the files.
        final_new_base_name (str): New base name to assign.
        new_pdf_name (str): The newly renamed PDF name to avoid renaming it again.
    """
    func_name = "rename_associated_files"
    log_step(func_name, f"Starting - Parameters: old_base_name='{old_base_name}' in '{current_dir}'")
    success_count = 0
    fail_count = 0
    total = 0

    try:
        files_in_dir = os.listdir(current_dir)
        total = len(files_in_dir)
        log_success(func_name, f"Found {total} files in directory. Filtering associated files.")

        for idx, f in enumerate(files_in_dir):
            log_info(func_name, f"Processing associated file check: {f}")
            f_path = os.path.join(current_dir, f)
            try:
                if not os.path.isfile(f_path):
                    continue

                f_base_name, f_ext = os.path.splitext(f)

                # Check if this file is an associated file
                if f_base_name == old_base_name and f.lower() != new_pdf_name.lower():
                    log_step(func_name, f"Found associated file: '{f}'")
                    new_f_name = f"{final_new_base_name}{f_ext}"
                    new_f_path = os.path.join(target_dir, new_f_name)

                    log_step(func_name, f"Checking if target path '{new_f_path}' exists.")
                    norm_f_path = os.path.normcase(os.path.abspath(f_path))
                    if os.path.exists(new_f_path) and norm_f_path != os.path.normcase(os.path.abspath(new_f_path)):
                        counter = 2
                        while os.path.exists(new_f_path) and norm_f_path != os.path.normcase(os.path.abspath(new_f_path)):
                            new_f_name = f"{final_new_base_name} ({counter}){f_ext}"
                            new_f_path = os.path.join(target_dir, new_f_name)
                            counter += 1

                    log_step(func_name, f"Attempting to rename associated file '{f}' to '{new_f_name}'.")
                    if rename_file(f_path, new_f_path):
                        log_success(func_name, f"Renamed associated file '{f}' to '{new_f_name}'")
                        success_count += 1
                    else:
                        log_error(func_name, f"Failed to rename associated file '{f}'.")
                        fail_count += 1
            except Exception as file_err:
                log_error(func_name, f"Error processing potential associated file '{f}': {file_err}")
                fail_count += 1

        log_success(func_name, "Completed scanning and renaming associated files.")
        if success_count > 0 or fail_count > 0:
            print_summary_box("Associated Files Renaming", success_count + fail_count, success_count, fail_count)

    except Exception as e:
        log_error(func_name, f"Error during associated files renaming process: {e}")


def rename_pdf_from_summary(client: LMStd, file_path: str, pdf_text: str) -> bool:
    """
    Coordinates the process of generating a summary and renaming the PDF and its associated files.
    This PLUS version appends the summary using a '~' separator.

    Args:
        client (LMStd): The instantiated LM Studio API client.
        file_path (str): The original PDF file path.
        pdf_text (str): The extracted text from the PDF.

    Returns:
        bool: True if process was completely successful, False otherwise.
    """
    func_name = "rename_pdf_from_summary"
    log_step(func_name, f"Starting - Parameters: file='{os.path.basename(file_path)}'")

    log_step(func_name, "Calling build_summary_prompt")
    prompt = build_summary_prompt(pdf_text)
    if not prompt:
        log_error(func_name, "Failed to build prompt. Aborting rename process.")
        return False

    log_step(func_name, "Calling get_summary_from_llm")
    summary = get_summary_from_llm(client, prompt)
    if not summary:
        log_error(func_name, "Failed to generate summary. Aborting rename process.")
        return False

    try:
        lang_code = detect(summary) if detect is not None else "xx"
    except Exception:
        lang_code = "xx"
    current_nlp = load_spacy_model(lang_code)
    summary = apply_abbreviation_phases(summary, current_nlp)

    log_step(func_name, "Calling sanitize_filename")
    summary_suffix = sanitize_filename(summary)
    if not summary_suffix:
        log_error(func_name, "Failed to sanitize filename. Aborting rename process.")
        return False

    current_dir = os.path.dirname(os.path.abspath(file_path))
    target_dir = os.path.dirname(current_dir)
    old_base_name = os.path.splitext(os.path.basename(file_path))[0]
    
    # Append the description to the original filename separated by ~
    new_base_name = f"{old_base_name}~{summary_suffix}"

    log_step(func_name, "Calling get_unique_new_path")
    new_path = get_unique_new_path(target_dir, new_base_name, file_path)
    if not new_path:
        log_error(func_name, "Failed to determine a unique new path. Aborting rename process.")
        return False

    new_file_name = os.path.basename(new_path)
    final_new_base_name = os.path.splitext(new_file_name)[0]

    log_step(func_name, f"Ready to rename from '{old_base_name}.pdf' to '{new_file_name}'.")
    success = rename_file(file_path, new_path)

    if success:
        log_success(func_name, "Primary PDF renamed successfully. Proceeding to rename associated files.")
        rename_associated_files(current_dir, target_dir, old_base_name, final_new_base_name, new_file_name)
        return True
    else:
        log_error(func_name, "Primary PDF renaming failed. Associated files will not be renamed.")
        return False


class DropZone(QLabel):
    """A QLabel subclass that accepts PDF file drops."""

    def __init__(self, client: LMStd) -> None:
        """
        Initializes the DropZone widget with styling and drop events enabled.

        Args:
            client (LMStd): The instantiated LM Studio API client.
        """
        func_name = "DropZone.__init__"
        try:
            log_step(func_name, "Initializing DropZone widget.")
            super().__init__()
            self.client = client
            self.session_success_count = 0
            self.session_fail_count = 0
            self.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.setText(
                "Drag and Drop PDF File Here\n\n🔹 Action: Append Summary\n(Appends a short summary separated by '~' and moves to parent folder)")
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
        """
        Handles the drag enter event to accept only PDF files.
        """
        func_name = "DropZone.dragEnterEvent"
        try:
            if a0 is None:
                return

            mime_data = a0.mimeData()
            if mime_data is not None and mime_data.hasUrls():
                urls = mime_data.urls()
                if urls and urls[0].toLocalFile().lower().endswith('.pdf'):
                    a0.accept()
                    return
            a0.ignore()
        except Exception as e:
            log_error(func_name, f"Error in dragEnterEvent: {e}")
            if a0 is not None:
                a0.ignore()

    def dropEvent(self, a0: Optional[QDropEvent]) -> None:
        """
        Handles the drop event and processes the PDF file.
        """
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
                    if file_path.lower().endswith('.pdf') and os.path.isfile(file_path):
                        log_success(func_name, f"Valid PDF file dropped: {file_path}")
                        self.process_file(file_path)
                    else:
                        log_error(func_name, f"Dropped item is not a valid PDF file: {file_path}")
        except Exception as e:
            log_error(func_name, f"Error in dropEvent: {e}")

    def process_file(self, file_path: str) -> None:
        """
        Extracts text from the PDF and triggers command execution.

        Args:
            file_path (str): The full path to the dropped PDF file.
        """
        func_name = "DropZone.process_file"
        event_chain.clear()
        log_step("Cycle", f"Processing dropped file: {file_path}")
        
        if "~" in os.path.basename(file_path):
            log_step("Cycle", f"Skipping {os.path.basename(file_path)} as it already contains a '~'.")
            print_progress(1, 1, prefix='Dropped File Progress',
                           suffix='Skipped (already processed)', length=30)
            return

        cycle_success = 0
        cycle_fail = 0

        try:
            log_step(func_name, "Attempting to extract text from dropped PDF.")
            text = extract_pdf_text(file_path)

            if not text:
                error_msg = "Failed to extract text or PDF is empty. Processing aborted."
                log_error(func_name, error_msg)
                handle_file_error(os.path.basename(file_path), os.path.dirname(file_path), error_msg)
                cycle_fail = 1
            else:
                log_success(func_name, f"Extracted {len(text)} characters of text.")
                log_step(func_name, "Proceeding to rename the PDF based on summary.")

                rename_success = rename_pdf_from_summary(self.client, file_path, text)
                if rename_success:
                    cycle_success = 1
                    log_success("Cycle", f"Completed processing for dropped file: {file_path}")
                else:
                    error_msg = f"Failed to rename dropped file: {file_path}"
                    log_error("Cycle", error_msg)
                    handle_file_error(os.path.basename(file_path), os.path.dirname(file_path), error_msg)
                    cycle_fail = 1

            self.session_success_count += cycle_success
            self.session_fail_count += cycle_fail
            session_total = self.session_success_count + self.session_fail_count

            print_progress(1, 1, prefix='Dropped File Progress',
                           suffix='Complete', length=30)
            print_summary_box("Cycle Summary", 1, cycle_success, cycle_fail)
            print_summary_box("Processing Summary", session_total, self.session_success_count, self.session_fail_count)

        except Exception as e:
            error_msg = f"Critical error processing dropped file: {e}\n{traceback.format_exc()}"
            log_error(func_name, error_msg)
            handle_file_error(os.path.basename(file_path), os.path.dirname(file_path), error_msg)
            
            cycle_fail = 1
            self.session_fail_count += cycle_fail
            session_total = self.session_success_count + self.session_fail_count
            
            print_summary_box("Cycle Summary (Interrupted)", 1, cycle_success, cycle_fail)
            print_summary_box("Processing Summary (Interrupted)", session_total, self.session_success_count, self.session_fail_count)


class MainWindow(QMainWindow):
    """Main application window containing the drop zone."""

    def __init__(self, client: LMStd) -> None:
        """
        Initializes the main window and its layout.
        
        Args:
            client (LMStd): The instantiated LM Studio API client.
        """
        func_name = "MainWindow.__init__"
        try:
            log_step(func_name, "Initializing MainWindow.")
            super().__init__()
            self.setWindowTitle("PDF Drop & Execute")
            self.resize(600, 400)

            log_step(func_name, "Setting up central widget and layout.")
            self.central_widget = QWidget()
            self.setCentralWidget(self.central_widget)

            layout = QVBoxLayout()

            self.drop_zone = DropZone(client)
            layout.addWidget(self.drop_zone)

            self.central_widget.setLayout(layout)
            log_success(func_name, "MainWindow initialized successfully.")
        except Exception as e:
            log_error(func_name, f"Error initializing MainWindow: {e}")


def main() -> None:
    """Main application entry point."""
    func_name = "main"
    log_step(func_name, "Application entry point reached.")
    
    client = init_lmstd_client()
    if not client:
        log_error(func_name, "Fatal Error: Could not initialize LMStd Client. Exiting.")
        sys.exit(1)

    try:
        log_step(func_name, "Initializing QApplication.")
        app = QApplication(sys.argv)

        log_step(func_name, "Creating MainWindow instance.")
        window = MainWindow(client)
        window.show()

        log_success(func_name, "Application started successfully. Waiting for PDF drops...")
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
