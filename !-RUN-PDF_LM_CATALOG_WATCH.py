"""
!-RUN-PDF_LM_CATALOG_WATCH.py - Continuously Watch Folder and Catalog PDFs via LM Studio

Overview:
    Continuously monitors the target directory (polling every 5 seconds when idle)
    for `.pdf` files, extracts up to `PDF_LM_WORDS_SIZE` words across the start,
    middle, and end of each PDF using `pypdf`, queries a local LM Studio server
    (`lmstd`) for structured bibliographic JSON (`Author`, `Series`, `Volume`,
    `Title`, `Subtitle`, `Edition`), deduplicates overlapping phrases, applies
    `langdetect` + `spaCy` POS-aware title-casing and progressive abbreviation
    (<=180 characters) into
    `<Author> ~ { <Series> } [ <Volume> ] <Title> - <Subtitle> ( <Edition> ).pdf`,
    and moves the renamed PDF (plus any companion sidecar files sharing the same
    base name) into the parent directory. Collisions use ` (2)`, ` (3)`, etc., and
    failed/empty-metadata files are quarantined into `!-ERRORS` with a `.log` trace.

Parameters:
    Command-Line Arguments:
        --ask-dir: Optional flag. Prompts interactively on stdin for the directory
            to monitor instead of using the current working directory.
    Interactive Prompts:
        Target directory path (only when `--ask-dir` is passed).
    Configuration Constants:
        CHECK_RAND_PREFIX (bool): When `True`, processes **only** PDFs whose
            filenames start with `"RAND "` (`default: False`, which processes all
            PDFs).
        FIELD_PROMPTS (Dict[str, str]): Per-field extraction rules for `"Author"`,
            `"Series"`, `"Volume"`, `"Title"`, `"Subtitle"`, and `"Edition"`.
        DEFAULT_PDF_LM_WORDS_SIZE (int): Default maximum word sample size per PDF
            when `PDF_LM_WORDS_SIZE` is unset or invalid (`default: 48000`).

Environment Variables:
    LMSTD_HOST (str, optional): Base URL of the LM Studio server
        (`default: "http://localhost:1234"`).
    LMSTD_APIKEY (str, optional): API bearer token for LM Studio authentication
        (`default: None`).
    PDF_LM_WORDS_SIZE (str, optional): Positive integer overriding the maximum
        number of words sampled from each PDF (`default: "48000"`).
    Standard OS environment variables referenced inside a path entered at the
    `--ask-dir` prompt are also expanded via `os.path.expandvars()`.
"""

import difflib
import glob
import importlib
import json
import logging
import os
import re
import shutil
import sys
import time
import traceback
import warnings
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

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


warnings.filterwarnings("ignore", category=UserWarning)
warnings.filterwarnings("ignore", category=DeprecationWarning)
logging.getLogger("pypdf").setLevel(logging.ERROR)

try:
    import pypdf
    from lmstd import ChatResponse, ListModelsResponse, LMStd
except ImportError as e:
    print(f"🔴 [ERROR] Required library missing: {e}. Install with: pip install pypdf lmstd", file=sys.stderr)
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

# Global cache for loaded Spacy models
nlp_models_cache: Dict[str, Any] = {}
_failed_to_move_files = set()

# When True, only files whose names start with "RAND " are processed
CHECK_RAND_PREFIX: bool = False


def clean_text_for_llm(value: Any) -> str:
    """Normalizes text to valid UTF-8 for LLM prompts and responses."""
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


def capitalize_first_letter(text: str) -> str:
    """Ensures the first alphabetic character starting a word in text is upper case."""
    if not text or text.upper() == "EMPTY":
        return text
    for i, ch in enumerate(text):
        if ch.isalpha():
            if i == 0 or not text[i - 1].isalnum():
                return text[:i] + ch.upper() + text[i + 1:]
            break
    return text


def get_current_time() -> str:
    """
    Returns the current time formatted as HH:MM:SS.

    Returns:
        str: Formatted current time string.
    """
    try:
        return datetime.now().strftime('%H:%M:%S')
    except Exception as e:
        print(f"🔴 [Error] get_current_time failed: {e}", file=sys.stderr)
        return "00:00:00"


def log_message(message: str) -> None:
    """Logs a general message to the console with a timestamp."""
    try:
        msg = f"[{get_current_time()}] ℹ️ [LOG] {message}"
        print(msg)
        event_chain.append(msg)
    except Exception as e:
        print(f"[{get_current_time()}] 🔴 [Error] log_message failed: {e}", file=sys.stderr)


def log_step(step_name: str, status: str = "STARTING") -> None:
    """Logs a specific step of a function."""
    try:
        msg = f"[{get_current_time()}] 🔹 [STEP] [{step_name}] {status}"
        print(msg)
        event_chain.append(msg)
    except Exception as e:
        print(f"[{get_current_time()}] 🔴 [Error] log_step failed: {e}", file=sys.stderr)


def log_step_success(step_name: str, message: str = "") -> None:
    """Logs the success of a specific step."""
    try:
        status_msg = f"{message}" if message else "SUCCESS"
        msg = f"[{get_current_time()}] ✅ [SUCCESS] [{step_name}] {status_msg}"
        print(msg)
        event_chain.append(msg)
    except Exception as e:
        print(f"[{get_current_time()}] 🔴 [Error] log_step_success failed: {e}", file=sys.stderr)


def log_step_error(step_name: str, error_msg: str) -> None:
    """Logs an error occurring in a specific step."""
    try:
        msg = f"[{get_current_time()}] 🔴 [ERROR] [{step_name}] {error_msg}"
        print(msg, file=sys.stderr)
        event_chain.append(msg)
    except Exception as e:
        print(f"[{get_current_time()}] 🔴 [Error] log_step_error failed: {e}", file=sys.stderr)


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
        log_step_error("Print Summary Box",
                       f"Failed to print summary box: {e}")


def load_spacy_model(lang_code: str) -> Any:
    """Loads spacy and the appropriate NLP model based on language."""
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
        log_message("Spacy is not installed; using lightweight rule-based fallback.")
        return None

    primary = spacy_models_map.get(lang_code, "xx_ent_wiki_sm")
    candidates = [primary] + [m for m in ("xx_ent_wiki_sm", "pt_core_news_sm", "en_core_web_sm") if m != primary]

    for model_name in candidates:
        if model_name in nlp_models_cache:
            log_step_success(
                f"Loading Spacy model for language '{lang_code}'", f"Found in cache: {model_name}")
            return nlp_models_cache[model_name]

        try:
            log_step(f"Loading Spacy model for language '{lang_code}'", f"Trying {model_name}")
            try:
                model_module = importlib.import_module(model_name)
                model = model_module.load()
            except (ImportError, AttributeError):
                model = spacy.load(model_name)
            nlp_models_cache[model_name] = model
            log_step_success(
                f"Loading Spacy model for language '{lang_code}'", f"Loaded model: {model_name}")
            return model
        except Exception:
            continue

    log_message(f"No Spacy model available for '{lang_code}'; using lightweight rule-based fallback.")
    return None


# Initialize the LM Studio client pointing to the local LM Studio server.
try:
    log_step("Initializing LM Studio client")
    client = LMStd(base_url=os.environ.get("LMSTD_HOST", "http://localhost:1234"),
                   api_token=os.environ.get("LMSTD_APIKEY"))
    log_step_success("Initializing LM Studio client")
except Exception as e:
    log_step_error("Initializing LM Studio client", str(e))
    client = None  # type: ignore

FIELD_PROMPTS: Dict[str, str] = {
    "Author": """Extract the primary author (person or institution). 
Rules: Return only the first/main author. Omit titles (Dr., Prof.). Use well-known acronyms for institutions (e.g., WHO). Return EMPTY if none.""",

    "Series": """Extract the macro-group or collection name (e.g., 'Nature', 'The Lord of the Rings'). 
Rules: Do not include the main title or publisher name. Return EMPTY if the document is standalone.""",

    "Volume": """Extract the volume, issue, or sequence number within its series. 
Rules: Return the specific identifier (e.g., 'Vol. 2', 'Issue 4'). Ignore dates unless they act as the primary identifier. Return EMPTY if none.""",

    "Title": """Extract the main title. 
Rules: Exclude the subtitle, author, and labels like 'Title:'. If a title is not found, you must make a title as a summary with up to 100 characters of the content of the document.""",

    "Subtitle": """Extract the secondary/explanatory subtitle. 
Rules: Exclude labels like 'Subtitle:'. Return EMPTY if no clear subtitle exists.""",

    "Edition": """Extract the edition version (e.g., '1st Edition', 'Revised'). 
Rules: Exclude dates, volumes, or publishers. Return EMPTY if none."""
}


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
            log_step_error("Extracting PDF text", f"Failed to extract text from page {page_idx + 1}: {page_err}")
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
            return re.sub(r"\s+", " ", " ".join(selected)).strip()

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
            return re.sub(r"\s+", " ", " ".join(selected)).strip()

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

        return re.sub(r"\s+", " ", " ".join(selected)).strip()
    except Exception as e:
        log_step_error("Extracting PDF text", f"Critical error during word extraction: {e}")
        return ""


def extract_pdf_text(file_path: str) -> str:
    """Extracts text content from a PDF file using pypdf."""
    text = ""
    try:
        log_step("Extracting PDF text")
        with open(file_path, 'rb') as pdf_file:
            reader = pypdf.PdfReader(pdf_file)
            if getattr(reader, "is_encrypted", False):
                try:
                    reader.decrypt("")
                except Exception:
                    pass
            if len(reader.pages) > 0:
                max_words = get_words_limit()
                text = extract_words_from_reader(reader, max_words)
        log_step_success("Extracting PDF text", f"Extracted {len(text)} chars")
    except Exception as e:
        log_step_error("Extracting PDF text", f"Error reading PDF '{file_path}': {e}")
    return re.sub(r"\s+", " ", text).strip()


def query_model_single_call(pdf_text: str, fields: List[str], prompts: Dict[str, str]) -> Dict[str, str]:
    """Queries the local AI model to extract all specific fields at once in JSON format."""
    content: Optional[str] = None
    try:
        log_step("Querying AI model for fields")
        master_prompt = "You are a highly capable AI assistant specialized in extracting metadata from documents.\n"
        master_prompt += "Your task is to extract multiple specific fields from the document text provided below based on the rules.\n\n"
        master_prompt += "### FIELD RULES ###\n"
        for field in fields:
            master_prompt += f"--- {field.upper()} ---\n{prompts[field]}\n\n"

        master_prompt += """### OUTPUT FORMAT ###
You MUST respond with ONLY a valid JSON object. Do not wrap the JSON in markdown blocks (like ```json), just output the raw JSON object.
Do not include any conversational text, explanations, or formatting.
The JSON object must contain exactly the following keys:
"""
        for field in fields:
            master_prompt += f'- "{field}"\n'

        master_prompt += """
The value for each key must be the extracted string exactly as found in the text (unless formatting is instructed), or "EMPTY" if no value was found.

Example Response:
{
  "Author": "John Doe",
  "Series": "EMPTY",
  "Volume": "EMPTY",
  "Title": "The Great Book",
  "Subtitle": "A story of a book",
  "Edition": "2nd Edition"
}

### DOCUMENT TEXT ###
"""
        full_prompt = f"{master_prompt}\n{clean_text_for_llm(pdf_text)}"

        if client is None:
            raise ConnectionError("LM Studio client is not initialized.")

        safe_input = clean_text_for_llm(full_prompt)
        last_api_error: Optional[Exception] = None
        for attempt in range(1, 4):
            content = None
            try:
                log_step("Querying AI model for fields", f"Attempt {attempt}/3")
                response: ChatResponse = client.chat(
                    system_prompt="You are a helpful assistant specialized in extracting specific information from documents into JSON format. You only respond with raw, valid JSON.",
                    input_data=safe_input,
                    temperature=0.0,
                )
                if "output" in response:
                    for item in response.get("output", []):
                        if item.get("type") == "message":
                            content = item.get("content")
                            break
                if content:
                    break
                if attempt < 3:
                    log_message(f"Empty response from LM Studio (attempt {attempt}/3). Retrying...")
                    time.sleep(attempt)
            except Exception as api_err:
                last_api_error = api_err
                if attempt < 3:
                    log_message(f"Transient LM Studio error (attempt {attempt}/3): {api_err}. Retrying...")
                    time.sleep(attempt * 2)
                else:
                    raise api_err

        if not content:
            log_step_error("Querying AI model for fields",
                           f"Empty response content{f' ({last_api_error})' if last_api_error else ''}")
            return {f: "EMPTY" for f in fields}

        content = clean_text_for_llm(content).strip()
        if content.startswith("```json"):
            content = content[7:]
        if content.startswith("```"):
            content = content[3:]
        if content.endswith("```"):
            content = content[:-3]
        content = content.strip()

        try:
            extracted_data = json.loads(content)
        except json.JSONDecodeError:
            match = re.search(r"\{.*\}", content, re.DOTALL)
            if match:
                candidate = re.sub(r",\s*\}", "}", match.group(0))
                extracted_data = json.loads(candidate)
            else:
                raise

        if not isinstance(extracted_data, dict):
            raise json.JSONDecodeError("Expected JSON object", content, 0)

        result = {}
        for field in fields:
            val = extracted_data.get(field)
            if val is None and isinstance(extracted_data, dict):
                val = next((v for k, v in extracted_data.items() if k.lower() == field.lower()), "EMPTY")
            if val is None:
                val = "EMPTY"
            if not isinstance(val, str):
                val = str(val)
            val = val.strip().replace('\n', ' ').replace('\r', '')
            val = val.strip('"').strip("'")
            if val and val.upper() != "EMPTY":
                val = capitalize_first_letter(val)
            result[field] = val if val else "EMPTY"

        log_step_success("Querying AI model for fields")
        return result

    except json.JSONDecodeError as e:
        log_step_error(
            "Querying AI model for fields",
            f"Error decoding JSON from model response: {e}\nResponse was:\n{content}",
        )
        return {f: "EMPTY" for f in fields}
    except Exception as e:
        log_step_error("Querying AI model for fields", f"API Error: {e}")
        raise ConnectionError(f"API Error: {e}")


def format_author(text: str, nlp_model: Any) -> str:
    """Formats the author string using the pattern SOBRENOME, N."""
    try:
        log_step("Formatting author")
        if not text or text.upper() == "EMPTY":
            log_step_success("Formatting author", "Empty author")
            return ""
        text = text.strip()

        if " " not in text and text.isupper():
            log_step_success("Formatting author", "Acronym detected")
            return capitalize_first_letter(text)

        parts = text.split()
        if len(parts) == 1:
            log_step_success("Formatting author", "Single word author")
            return text.upper()

        last_name = parts[-1].upper()
        initials: List[str] = []

        text_to_analyze = " ".join(parts[:-1])
        if text_to_analyze.isupper():
            text_to_analyze = text_to_analyze.lower()

        if nlp_model is None:
            stopwords = {
                "de", "da", "do", "dos", "das", "e", "van", "von", "del",
                "la", "le", "di", "du", "and", "of", "the", "et"
            }
            for token_text in parts[:-1]:
                clean_text = re.sub(r'[^a-zA-ZÀ-ÿ]', '', token_text)
                if clean_text and clean_text.lower() not in stopwords:
                    initials.append(clean_text[0].upper() + ".")
        else:
            doc = nlp_model(text_to_analyze)

            for token in doc:
                clean_text = re.sub(r'[^a-zA-ZÀ-ÿ]', '', token.text)
                if clean_text and token.pos_ not in ["ADP", "CCONJ", "SCONJ", "DET", "PRON", "PART"]:
                    initials.append(clean_text[0].upper() + ".")

        if initials:
            res = f"{last_name}, {' '.join(initials)}"
        else:
            res = last_name

        res = capitalize_first_letter(res)
        log_step_success("Formatting author", f"Result: {res}")
        return res
    except Exception as e:
        log_step_error("Formatting author", str(e))
        return capitalize_first_letter(text) if text else text


def format_title_case_nlp(text: str, nlp_model: Any) -> str:
    """Capitalizes nouns, proper nouns, verbs, adjectives, and adverbs using NLP."""
    try:
        log_step("Formatting title case")
        if not text or text.upper() == "EMPTY":
            log_step_success("Formatting title case", "Empty text")
            return ""

        original_text = text

        if text.isupper():
            text = text.lower()

        if nlp_model is None:
            minor_words = {
                "a", "o", "os", "as", "e", "ou", "de", "da", "do", "das", "dos",
                "em", "na", "no", "nas", "nos", "por", "para", "com", "sem", "um", "uma",
                "the", "of", "and", "in", "on", "at", "to", "for", "by", "with", "from", "an", "or"
            }
            tokens = re.findall(r'\S+|\s+', text)
            orig_tokens = re.findall(r'\S+|\s+', original_text)
            out_parts = []
            for idx, tok in enumerate(tokens):
                if tok.isspace():
                    out_parts.append(tok)
                    continue
                orig_tok = orig_tokens[idx] if idx < len(orig_tokens) else tok
                clean_alpha = re.sub(r'[^a-zA-ZÀ-ÿ]', '', tok)
                if clean_alpha and len(clean_alpha) <= 4 and orig_tok.isupper():
                    out_parts.append(orig_tok)
                elif clean_alpha.lower() in minor_words:
                    out_parts.append(tok.lower())
                else:
                    out_parts.append(tok.capitalize())
            res = "".join(out_parts).strip()
        else:
            doc = nlp_model(text)

            result = ""
            for token in doc:
                word = token.text
                original_word = original_text[token.idx:token.idx + len(word)]
                has_alpha = any(c.isalpha() for c in word)

                if has_alpha:
                    if token.pos_ == "PROPN" and len(word) <= 4 and original_word.isupper():
                        word_fmt = original_word
                    elif token.pos_ in ["NOUN", "PROPN", "VERB", "AUX", "ADJ", "ADV"]:
                        word_fmt = word.capitalize()
                    else:
                        word_fmt = word.lower()
                else:
                    word_fmt = word.lower()

                result += word_fmt + token.whitespace_

            res = result.strip()
        if res:
            res = capitalize_first_letter(res)
        log_step_success("Formatting title case")
        return res
    except Exception as e:
        log_step_error("Formatting title case", str(e))
        return capitalize_first_letter(text) if text else text


def abbreviate_words(text: str, nlp_model: Any, target_pos: List[str], preserve_first: bool = True) -> str:
    """Abbreviates words in text matching specific POS tags."""
    try:
        log_step("Abbreviating words")
        if not text or text.upper() == "EMPTY":
            log_step_success("Abbreviating words", "Empty text")
            return ""

        if nlp_model is None:
            words = text.split()
            out_words = []
            first_alpha_seen = False
            for word in words:
                has_alpha = any(c.isalpha() for c in word)
                is_candidate = has_alpha and len(word) > 2
                if has_alpha and preserve_first and not first_alpha_seen:
                    is_candidate = False
                    first_alpha_seen = True
                if is_candidate:
                    out_words.append(word[0].upper() + ".")
                else:
                    out_words.append(word)
            res = " ".join(out_words).strip()
        else:
            doc = nlp_model(text)
            out = ""
            first_alpha_seen = False

            for token in doc:
                word = token.text
                has_alpha = any(c.isalpha() for c in word)

                is_candidate = token.pos_ in target_pos and has_alpha and len(
                    word) > 2

                if has_alpha and preserve_first and not first_alpha_seen:
                    is_candidate = False
                    first_alpha_seen = True

                if is_candidate:
                    out += word[0].upper() + "." + token.whitespace_
                else:
                    out += word + token.whitespace_

            res = out.strip()
        if res:
            res = capitalize_first_letter(res)
        log_step_success("Abbreviating words")
        return res
    except Exception as e:
        log_step_error("Abbreviating words", str(e))
        return capitalize_first_letter(text) if text else text


def assemble_filename(author: str, series: str, volume: str, title: str, subtitle: str, edition: str, nlp_model: Any) -> str:
    """Assembles the final filename string applying progressive abbreviation rules."""
    try:
        log_step("Assembling filename")

        def build_name(t_ser: str, t_vol: str, t_title: str, t_sub: str, t_ed: str) -> str:
            parts = []
            if author:
                parts.append(f"{author} ~")
            if t_ser:
                parts.append(f"{{ {t_ser} }}")
            if t_vol:
                parts.append(f"[ {t_vol} ]")

            main_part = ""
            if t_title:
                main_part += t_title
            if t_sub:
                main_part += f" - {t_sub}"

            if main_part:
                parts.append(main_part)
            if t_ed:
                parts.append(f"( {t_ed} )")

            return " ".join(parts).strip()

        name = build_name(series, volume, title, subtitle, edition)
        if len(name) <= 180:
            log_step_success("Assembling filename", "No abbreviations needed")
            return name

        # Phase 1: Abbreviate Adverbs (ADV)
        adv_pos = ["ADV"]
        subtitle = abbreviate_words(subtitle, nlp_model, adv_pos)
        name = build_name(series, volume, title, subtitle, edition)
        if len(name) <= 180:
            log_step_success("Assembling filename", "Abbreviated phase 1")
            return name

        title = abbreviate_words(title, nlp_model, adv_pos)
        name = build_name(series, volume, title, subtitle, edition)
        if len(name) <= 180:
            log_step_success("Assembling filename", "Abbreviated phase 1")
            return name

        series = abbreviate_words(series, nlp_model, adv_pos)
        name = build_name(series, volume, title, subtitle, edition)
        if len(name) <= 180:
            log_step_success("Assembling filename", "Abbreviated phase 1")
            return name

        # Phase 2: Abbreviate Adjectives and Verbs (ADJ, VERB)
        adj_verb_pos = ["ADJ", "VERB"]
        subtitle = abbreviate_words(subtitle, nlp_model, adj_verb_pos)
        name = build_name(series, volume, title, subtitle, edition)
        if len(name) <= 180:
            log_step_success("Assembling filename", "Abbreviated phase 2")
            return name

        title = abbreviate_words(title, nlp_model, adj_verb_pos)
        name = build_name(series, volume, title, subtitle, edition)
        if len(name) <= 180:
            log_step_success("Assembling filename", "Abbreviated phase 2")
            return name

        series = abbreviate_words(series, nlp_model, adj_verb_pos)
        name = build_name(series, volume, title, subtitle, edition)
        if len(name) <= 180:
            log_step_success("Assembling filename", "Abbreviated phase 2")
            return name

        # Phase 3: Abbreviate Nouns and Proper Nouns (NOUN, PROPN)
        noun_pos = ["NOUN", "PROPN"]
        subtitle = abbreviate_words(subtitle, nlp_model, noun_pos)
        name = build_name(series, volume, title, subtitle, edition)
        if len(name) <= 180:
            log_step_success("Assembling filename", "Abbreviated phase 3")
            return name

        title = abbreviate_words(title, nlp_model, noun_pos)
        name = build_name(series, volume, title, subtitle, edition)
        if len(name) <= 180:
            log_step_success("Assembling filename", "Abbreviated phase 3")
            return name

        series = abbreviate_words(series, nlp_model, noun_pos)
        name = build_name(series, volume, title, subtitle, edition)
        if len(name) <= 180:
            log_step_success("Assembling filename", "Abbreviated phase 3")
            return name

        # Phase 4: Abbreviate other fields aggressively (Edition, Volume)
        all_pos = ["ADV", "ADJ", "VERB", "NOUN", "PROPN"]
        edition = abbreviate_words(edition, nlp_model, all_pos)
        name = build_name(series, volume, title, subtitle, edition)
        if len(name) <= 180:
            log_step_success("Assembling filename", "Abbreviated phase 4")
            return name

        volume = abbreviate_words(volume, nlp_model, all_pos)
        name = build_name(series, volume, title, subtitle, edition)
        if len(name) <= 180:
            log_step_success("Assembling filename", "Abbreviated phase 4")
            return name

        # Phase 5: Force truncate characters if still > 180
        if len(name) > 180:
            name = name[:180].strip()
        log_step_success("Assembling filename", "Forced truncation")
        return name
    except Exception as e:
        log_step_error("Assembling filename", str(e))
        return "Unknown_Filename_Error"


def should_process(file_name: str) -> bool:
    """Checks if the file meets the criteria to be processed."""
    try:
        log_step("Checking if file should be processed")
        if CHECK_RAND_PREFIX and not file_name.startswith("RAND "):
            log_step_success("Checking if file should be processed",
                             "False: Does not start with RAND")
            return False
        log_step_success("Checking if file should be processed", "True")
        return True
    except Exception as e:
        log_step_error("Checking if file should be processed", str(e))
        return False


def remove_overlapping_phrases(current_text: str, previous_text: str) -> str:
    """Intelligently detects and removes overlapping multi-word phrases."""
    try:
        log_step("Removing overlapping phrases")
        if not current_text or not previous_text or current_text == "EMPTY" or previous_text == "EMPTY":
            log_step_success("Removing overlapping phrases", "Empty input")
            return current_text

        curr_words = re.findall(r'\b\w+\b', current_text)
        prev_words = [w.lower() for w in re.findall(r'\b\w+\b', previous_text)]

        if not curr_words or not prev_words:
            log_step_success("Removing overlapping phrases", "No words found")
            return current_text

        matcher = difflib.SequenceMatcher(
            None, [w.lower() for w in curr_words], prev_words)
        match = matcher.find_longest_match(
            0, len(curr_words), 0, len(prev_words))

        cleaned_text = current_text
        if match.size > 0:
            matched_words = curr_words[match.a: match.a + match.size]
            match_str_len = sum(len(w) for w in matched_words)
            is_significant = False

            if match_str_len >= 3:
                if match.size == len(prev_words):
                    is_significant = True
                elif match.size >= 2:
                    is_significant = True
                elif match.size == 1 and len(matched_words[0]) >= 5:
                    is_significant = True

            if is_significant:
                regex_pattern = r'[\s\-:.,]*'.join([re.escape(w)
                                                   for w in matched_words])
                cleaned_text = re.sub(
                    regex_pattern, "", cleaned_text, count=1, flags=re.IGNORECASE).strip()

        cleaned_text = re.sub(r'^[-\s:.,]+|[-\s:.,]+$',
                              '', cleaned_text).strip()

        if not cleaned_text:
            log_step_success("Removing overlapping phrases",
                             "Cleaned to empty")
            return "EMPTY"

        if cleaned_text != current_text:
            cleaned_text = remove_overlapping_phrases(
                cleaned_text, previous_text)

        log_step_success("Removing overlapping phrases")
        return cleaned_text
    except Exception as e:
        log_step_error("Removing overlapping phrases", str(e))
        return current_text


def clean_repetitive_fields(current_field: str, raw_result: str, extracted_data: Dict[str, str]) -> str:
    """Iterates through previously extracted fields to prevent repetitions in the current field."""
    try:
        log_step("Cleaning repetitive fields")
        if raw_result == "EMPTY":
            log_step_success("Cleaning repetitive fields", "Empty raw result")
            return raw_result

        cleaned_result = raw_result
        for prev_field, prev_value in extracted_data.items():
            if prev_field != "Author" and prev_value != "EMPTY":
                cleaned_result = remove_overlapping_phrases(
                    cleaned_result, prev_value)
                if cleaned_result == "EMPTY":
                    break

        log_step_success("Cleaning repetitive fields")
        return cleaned_result
    except Exception as e:
        log_step_error("Cleaning repetitive fields", str(e))
        return raw_result


def get_files_to_process(current_dir: str) -> List[str]:
    """Scans the directory for PDF files that need processing."""
    try:
        log_step("Scanning for PDF files")
        pdf_files = glob.glob(os.path.join(current_dir, "*.pdf"))
        files_to_process = [os.path.basename(
            f) for f in pdf_files
            if not CHECK_RAND_PREFIX or os.path.basename(f).startswith("RAND ")]
        files_to_process = sorted(
            [f for f in files_to_process if f not in _failed_to_move_files])
        log_step_success("Scanning for PDF files",
                         f"Found {len(files_to_process)} file(s)")
        return files_to_process
    except Exception as e:
        log_step_error("Scanning for PDF files", str(e))
        return []


def handle_unreadable_file(file: str, current_dir: str, error_log: str) -> None:
    """Moves an unreadable file to '!-ERRORS' to prevent looping."""
    global _failed_to_move_files
    try:
        log_step(f"Handling unreadable file: {file}")
        def _unique_dest(dest_dir: str, fname: str) -> str:
            candidate = os.path.join(dest_dir, fname)
            b, e = os.path.splitext(fname)
            c = 2
            while os.path.exists(candidate):
                candidate = os.path.join(dest_dir, f"{b} ({c}){e}")
                c += 1
            return candidate

        base_name, ext = os.path.splitext(file)
        errors_dir = os.path.join(current_dir, "!-ERRORS")
        os.makedirs(errors_dir, exist_ok=True)

        src_main = os.path.join(current_dir, file)
        if os.path.exists(src_main):
            shutil.move(src_main, _unique_dest(errors_dir, file))
            log_message(
                f"[{file}] -> Moved to '!-ERRORS' to prevent looping.")

        log_file_path = _unique_dest(errors_dir, f"{base_name}.log")
        with open(log_file_path, "w", encoding="utf-8") as f:
            f.write("\n".join(event_chain) + "\n\n[FINAL ERROR]\n" + error_log)

        for related_file in os.listdir(current_dir):
            if related_file != file and os.path.splitext(related_file)[0] == base_name:
                try:
                    shutil.move(os.path.join(current_dir, related_file),
                                _unique_dest(errors_dir, related_file))
                    log_step_success(
                        "Handling unreadable file", f"Moved related file '{related_file}' to '!-ERRORS'")
                except Exception as inner_e:
                    log_step_error(
                        "Handling unreadable file", f"Failed to move related file '{related_file}': {inner_e}")
        log_step_success(f"Handling unreadable file: {file}")
    except Exception as e:
        log_step_error(f"Handling unreadable file: {file}", str(e))
        _failed_to_move_files.add(file)


def handle_error_file(file: str, current_dir: str, error_log: str) -> None:
    """Moves a file that caused an error to '!-ERRORS' to prevent looping."""
    global _failed_to_move_files
    try:
        log_step(f"Handling error file: {file}")
        def _unique_dest(dest_dir: str, fname: str) -> str:
            candidate = os.path.join(dest_dir, fname)
            b, e = os.path.splitext(fname)
            c = 2
            while os.path.exists(candidate):
                candidate = os.path.join(dest_dir, f"{b} ({c}){e}")
                c += 1
            return candidate

        base_name, ext = os.path.splitext(file)
        errors_dir = os.path.join(current_dir, "!-ERRORS")
        os.makedirs(errors_dir, exist_ok=True)

        src_main = os.path.join(current_dir, file)
        if os.path.exists(src_main):
            shutil.move(src_main, _unique_dest(errors_dir, file))
            log_message(
                f"[{file}] -> Moved to '!-ERRORS' to prevent looping on this file.")

        log_file_path = _unique_dest(errors_dir, f"{base_name}.log")
        with open(log_file_path, "w", encoding="utf-8") as f:
            f.write("\n".join(event_chain) + "\n\n[FINAL ERROR]\n" + error_log)

        for related_file in os.listdir(current_dir):
            if related_file != file and os.path.splitext(related_file)[0] == base_name:
                try:
                    shutil.move(os.path.join(current_dir, related_file),
                                _unique_dest(errors_dir, related_file))
                    log_step_success(
                        "Handling error file", f"Moved related file '{related_file}' to '!-ERRORS'")
                except Exception as inner_e:
                    log_step_error(
                        "Handling error file", f"Failed to move related file '{related_file}': {inner_e}")
        log_step_success(f"Handling error file: {file}")
    except Exception as rename_e:
        log_step_error(f"Handling error file: {file}", str(rename_e))
        _failed_to_move_files.add(file)


def rename_file(old_path: str, new_path: str) -> bool:
    """Renames/Moves a file from old_path to new_path."""
    log_step(
        f"Attempting to move/rename '{os.path.basename(old_path)}' to '{os.path.basename(new_path)}'")
    last_error = None
    for attempt in range(1, 4):
        try:
            shutil.move(old_path, new_path)
            log_step_success(
                "Renaming file", f"Successfully moved/renamed file to '{os.path.basename(new_path)}'")
            return True
        except FileNotFoundError:
            log_step_error("Renaming file",
                           f"Original file '{old_path}' not found for renaming.")
            return False
        except (PermissionError, OSError) as e:
            last_error = f"Error moving/renaming '{old_path}' to '{new_path}': {e}"
            if attempt < 3:
                time.sleep(0.4 * attempt)
                continue
        except Exception as e:
            last_error = f"Error renaming file '{old_path}' to '{new_path}': {e}"
            break

    log_step_error("Renaming file", last_error or f"Failed to move/rename '{old_path}'.")
    return False


def rename_associated_files(current_dir: str, target_dir: str, old_base_name: str, final_new_base_name: str, new_pdf_name: str) -> None:
    """Searches for and renames/moves other files in the directory that share the same old base name."""
    log_step(
        f"Searching for associated files with base name '{old_base_name}' in '{current_dir}'")
    success_count = 0
    fail_count = 0
    total = 0

    try:
        files_in_dir = os.listdir(current_dir)
        total = len(files_in_dir)
        log_step_success("Searching for associated files",
                         f"Found {total} files in directory. Filtering associated files.")

        for idx, f in enumerate(files_in_dir):
            log_step(f"Checking file for association: {f}")
            f_path = os.path.join(current_dir, f)
            try:
                if not os.path.isfile(f_path):
                    continue

                f_base_name, f_ext = os.path.splitext(f)

                if f_base_name == old_base_name and f != new_pdf_name:
                    log_step(f"Found associated file: '{f}'")
                    new_f_name = f"{final_new_base_name}{f_ext}"
                    new_f_path = os.path.join(target_dir, new_f_name)

                    log_step(f"Checking if target path '{new_f_path}' exists")
                    if os.path.exists(new_f_path) and f_path.lower() != new_f_path.lower():
                        counter = 2
                        while os.path.exists(new_f_path) and f_path.lower() != new_f_path.lower():
                            new_f_name = f"{final_new_base_name} ({counter}){f_ext}"
                            new_f_path = os.path.join(target_dir, new_f_name)
                            counter += 1

                    log_step(
                        f"Attempting to rename associated file '{f}' to '{new_f_name}'")
                    if rename_file(f_path, new_f_path):
                        log_step_success(
                            "Renaming associated file", f"Renamed associated file '{f}' to '{new_f_name}'")
                        success_count += 1
                    else:
                        log_step_error("Renaming associated file",
                                       f"Failed to rename associated file '{f}'.")
                        fail_count += 1
            except Exception as file_err:
                log_step_error("Processing associated file",
                               f"Error processing potential associated file '{f}': {file_err}")
                fail_count += 1

        log_step_success("Scanning associated files",
                         "Completed scanning and renaming associated files.")
        if success_count > 0 or fail_count > 0:
            print_summary_box("Associated Files Renaming",
                              success_count + fail_count, success_count, fail_count)

    except Exception as e:
        log_step_error("Associated files renaming process",
                       f"Error during associated files renaming process: {e}")


def process_single_file(file: str, current_dir: str, fields: List[str], prompts: Dict[str, str]) -> bool:
    """Processes a single PDF file, extracting text, querying model, formatting fields and renaming. Returns True if successful."""
    event_chain.clear()
    try:
        log_message(f"[{file}] -> Starting processing...")
        if not should_process(file):
            return False

        log_message(f"[{file}] -> Extracting text...")
        text = extract_pdf_text(os.path.join(current_dir, file))

        if not text:
            error_msg = f"[{file}] -> Failed: Could not extract text from the PDF."
            log_step_error("Extracting PDF text", error_msg)
            handle_unreadable_file(file, current_dir, error_msg)
            return False

        try:
            log_step("Detecting language")
            lang_code = detect(text) if detect is not None else "xx"
            log_step_success("Detecting language",
                             f"Language detected: {lang_code}")
        except Exception as e:
            lang_code = "xx"
            log_message(
                f"Could not detect language ({e}), defaulting to (xx)")

        current_nlp = load_spacy_model(lang_code)

        log_message(f"[{file}] -> Analyzing fields in a single call...")
        start_time = time.time()

        raw_extracted_data = query_model_single_call(text, fields, prompts)

        elapsed_time = time.time() - start_time
        log_message(f"[{file}] -> LLM call completed in {elapsed_time:.2f}s")

        extracted_data: Dict[str, str] = {}
        for field in fields:
            raw_result = raw_extracted_data.get(field, "EMPTY")
            cleaned_result = clean_repetitive_fields(
                field, raw_result, extracted_data)
            extracted_data[field] = cleaned_result
            print(f"  - {field}: {cleaned_result}")

        if extracted_data.get("Author", "EMPTY") == "EMPTY" and extracted_data.get("Series", "EMPTY") == "EMPTY" and extracted_data.get("Title", "EMPTY") == "EMPTY":
            error_msg = f"[{file}] -> Skipped: No Author, Series, or Title found. Moving to !-ERRORS."
            log_step_error("Metadata extraction", error_msg)
            handle_error_file(file, current_dir, error_msg)
            return False

        fmt_author = capitalize_first_letter(format_author(extracted_data["Author"], current_nlp))
        fmt_series = capitalize_first_letter(format_title_case_nlp(
            extracted_data["Series"], current_nlp))
        fmt_volume = capitalize_first_letter(format_title_case_nlp(
            extracted_data["Volume"], current_nlp))
        fmt_title = capitalize_first_letter(format_title_case_nlp(extracted_data["Title"], current_nlp))
        fmt_subtitle = capitalize_first_letter(format_title_case_nlp(
            extracted_data["Subtitle"], current_nlp))
        fmt_edition = capitalize_first_letter(format_title_case_nlp(
            extracted_data["Edition"], current_nlp))

        if not fmt_title:
            fmt_title = "No Title"

        new_base_name = assemble_filename(
            fmt_author, fmt_series, fmt_volume, fmt_title, fmt_subtitle, fmt_edition, current_nlp)

        new_base_name = re.sub(r'[\\/*?:"<>|]', "_", new_base_name)
        new_base_name = re.sub(r'_{2,}', "_", new_base_name)
        new_file_name = f"{new_base_name}.pdf"

        old_path = os.path.join(current_dir, file)
        target_dir = os.path.dirname(current_dir)
        new_path = os.path.join(target_dir, new_file_name)

        if os.path.exists(new_path) and old_path.lower() != new_path.lower():
            counter = 2
            while True:
                new_file_name = f"{new_base_name} ({counter}).pdf"
                new_path = os.path.join(target_dir, new_file_name)
                if not os.path.exists(new_path) or old_path.lower() == new_path.lower():
                    break
                counter += 1

        try:
            log_step("Renaming file")
            success = rename_file(old_path, new_path)

            if success:
                orig_base_name = os.path.splitext(file)[0]
                final_base_name = os.path.splitext(new_file_name)[0]

                log_step_success(
                    "Renaming file", "Primary PDF renamed successfully. Proceeding to rename associated files.")
                rename_associated_files(
                    current_dir, target_dir, orig_base_name, final_base_name, new_file_name)
                return True
            else:
                log_step_error(
                    "Renaming file", "Primary PDF renaming failed. Associated files will not be renamed.")
                time.sleep(2)
                return False
        except Exception as e:
            log_step_error("Renaming file", str(e))
            error_msg = f"Failed to rename or move file '{file}' to '{new_path}': {e}"
            handle_error_file(file, current_dir, error_msg)
            time.sleep(2)
            return False

    except ConnectionError as ce:
        log_step_error("API Error", f"[{file}] -> API Error: {ce}. Skipping to next file.")
        return False
    except Exception as e:
        error_msg = f"[{file}] -> Unexpected error during file processing: {e}\n{traceback.format_exc()}"
        log_step_error("Processing file", error_msg)
        handle_error_file(file, current_dir, error_msg)
        return False


def main_loop() -> None:
    """The main infinite loop for monitoring and processing files."""
    fields = ["Author", "Series", "Volume", "Title", "Subtitle", "Edition"]
    prompts = FIELD_PROMPTS

    log_message("Entering continuous monitoring mode. Press Ctrl+C to exit.")
    print("-" * 90)

    waiting = False
    total_processed_files = 0
    total_failed_files = 0

    while True:
        try:
            current_dir = os.getcwd()
            files_to_process = get_files_to_process(current_dir)

            if not files_to_process:
                if not waiting:
                    print(
                        f"\r[{get_current_time()}] ⏳ Waiting for new PDF files... (Checking every 5s)", end="", flush=True)
                    waiting = True
                time.sleep(5)
                continue

            if waiting:
                print()
                waiting = False

            try:
                log_step("Checking LM Studio connection")
                if client is None:
                    raise ConnectionError(
                        "LM Studio client is not initialized.")
                _models: ListModelsResponse = client.list_models()
                log_step_success("Checking LM Studio connection")
            except Exception as e:
                log_step_error("Checking LM Studio connection", str(e))
                log_step_error(
                    "LM Studio connection",
                    "Could not connect to LM Studio server. Retrying in 10s...",
                )
                time.sleep(10)
                continue

            processed_files = 0
            failed_files = 0
            total_files_in_cycle = len(files_to_process)

            for index, file in enumerate(files_to_process):
                file_success = 0
                file_fail = 0
                try:
                    progress_percentage = (
                        (index + 1) / total_files_in_cycle) * 100
                    print(
                        f"\n[{get_current_time()}] [PROGRESS] Processing file {index + 1} of {total_files_in_cycle} ({progress_percentage:.1f}%)")

                    success = process_single_file(
                        file, current_dir, fields, prompts)

                    if success:
                        processed_files += 1
                        file_success = 1
                        log_message(
                            f"[{file}] -> Success! Cycle total: {processed_files}")
                    else:
                        failed_files += 1
                        file_fail = 1
                        log_step_error(
                            "Cycle", f"[{file}] -> Failed! Cycle total: {failed_files}")
                except Exception as e:
                    log_step_error(f"Processing file {file}", str(e))
                    failed_files += 1
                    file_fail = 1

                print_summary_box(
                    title=f"Cycle Summary",
                    total=1,
                    success=file_success,
                    fails=file_fail
                )
                print_summary_box(
                    title=f"Overall Session Summary",
                    total=total_processed_files + total_failed_files + processed_files + failed_files,
                    success=total_processed_files + processed_files,
                    fails=total_failed_files + failed_files
                )

            if processed_files > 0 or failed_files > 0:
                total_processed_files += processed_files
                total_failed_files += failed_files
                print_summary_box(
                    title=f"Overall Session Summary",
                    total=total_processed_files + total_failed_files,
                    success=total_processed_files,
                    fails=total_failed_files
                )

            time.sleep(2)

        except Exception as e:
            log_step_error("Main loop", f"Critical error in main execution loop: {e}")
            traceback.print_exc(file=sys.stderr)
            time.sleep(10)


def main() -> int:
    try:
        resolved_dir, exit_code = resolve_working_directory()
        if resolved_dir is None:
            return exit_code
        main_loop()
        return 0
    except KeyboardInterrupt:
        log_message("Process interrupted by user. Exiting.")
        return 0
    except Exception as e:
        log_step_error("Main", f"Fatal error: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
