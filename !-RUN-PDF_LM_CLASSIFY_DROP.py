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
    matched sibling folder. When a file with the same name already exists in the
    destination folder, queries LM Studio using cataloging standards (ISBD Area 2 /
    AACR2 / RDA / ABNT NBR 6023) for the edition of the incoming PDF (and only if
    `EMPTY`, checks the existing PDF in the destination folder), appending
    ` (<Edition>)` (distinct from Author and Title) and resolving any remaining
    collisions with incremental square-bracket counters (` [2]`, ` [3]`). Failed
    files are moved to `!-ERRORS` with a `.log` trace.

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

import json
import logging
import os
import re
import shutil
import sys
import time
import traceback
import unicodedata
import warnings
from collections import Counter
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple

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


# --- Edition Cataloging Mechanism for Collision Resolution (ISBD Area 2 / AACR2 / ABNT) ---

EDITION_SYSTEM_PROMPT: str = (
    "You are a senior cataloging librarian specialized in ISBD Area 2 (Edition Area), "
    "AACR2R (Rules 1.2 and 2.2), RDA (2.5), and ABNT NBR 6023 (Section 8.2). Your sole task "
    "in this call is to identify the explicit bibliographic Edition statement of the work "
    "without abbreviations, or return EMPTY if none is stated. Respond ONLY with a raw, valid JSON object."
)

EDITION_EXTRACTION_RULES: str = """### CATALOGING STANDARDS FOR EDITION IDENTIFICATION (ISBD AREA 2 / AACR2 1.2 / RDA 2.5 / ABNT NBR 6023) ###

1. HIERARCHY OF CHIEF SOURCES OF INFORMATION FOR THE EDITION AREA:
   - Priority 1: Cataloging-in-Publication record (Ficha Catalográfica / CIP), specifically ISBD Area 2 positioned after ` / [responsibility]. — ` and before ` — [Place : Publisher, Year]` (e.g., `— 2. ed. rev. e ampl. —`).
   - Priority 2: Title Page (Folha de Rosto) and Verso of Title Page / Editorial Credits / Copyright Page (Expediente).
   - Priority 3: Cover (Capa), Half-Title, Preface/Note to the Edition ("Prefácio à 3ª edição"), or Colophon (Colofão).

2. STRICT CATALOGING CRITERIA FOR EDITION (CRITÉRIOS CATALOGRÁFICOS DE EDIÇÃO):
   - NEVER INVENT AN EDITION (AACR2 1.2B3 / ABNT NBR 6023): Only record an edition if explicitly stated in the document. If no edition, revision, or version statement appears anywhere in the work, you MUST return `"edition_found": false` and `"catalog_edition": "EMPTY"`. NEVER guess `"1ª Edição"` unless `"1ª edição"` / `"Primeira edição"` / `"First edition"` is explicitly written in the document!
   - EDITION HISTORY / TIMELINE ON COPYRIGHT PAGE: When the editorial page lists multiple historical editions (e.g., "1ª edição: 2015 | 2ª edição: 2018 | 3ª edição revista e atualizada: 2023"), extract ONLY the CURRENT / LATEST edition corresponding to this copy (`"3ª Edição Revista e Atualizada"`).
   - EDITION VS. PRINTING/IMPRESSION (EDIÇÃO VS. REIMPRESSÃO / TIRAGEM): Ignore simple reprint or impression numbers (`4ª reimpressão`, `2ª tiragem`, `5th printing`). If the text states `"2ª edição, 4ª reimpressão"`, extract ONLY `"2ª Edição"`. If the document mentions ONLY a reprint/impression without an edition statement, return `"EMPTY"`.
   - NAMED & QUALIFIED EDITIONS (AACR2 1.2B1 / RDA 2.5.2): Include integral edition qualifiers (`2ª Edição Revista e Ampliada`, `3ª Edição Atualizada`, `Edição Especial`, `Edição Crítica`, `Edição Bilíngue`, `Edição Comemorativa`, `Edição Definitiva`, `2nd Revised Edition`, `Versão 2.0`).

3. STRICT EXCLUSION & DISJOINTNESS (`EDITION != AUTHOR` AND `EDITION != TITLE`):
   - `catalog_edition` MUST BE STRICTLY DIFFERENT FROM THE AUTHOR AND STRICTLY DIFFERENT FROM THE TITLE!
   - NEVER extract Volume, Tomo, Part, or Issue designations (`Volume 2`, `Vol. II`, `Tomo 1`, `Fascículo 4`).
   - NEVER extract Series/Collection names, Publisher names (`Editora ...`), Cities, ISBNs, or standalone publication years (`2023`, unless explicitly titled `"Edição 2023"` / `"2023 Edition"`).

4. UNABBREVIATED STANDARDIZED FORMAT (ZERO ABREVIAÇÕES DE PALAVRAS):
   - Expand all bibliographic abbreviations into full words in the document's own language, using standard ordinal numerals for numbered editions:
     * Portuguese: `"2ª Edição"`, `"3ª Edição Revista e Ampliada"`, `"1ª Edição"`, `"Edição Especial"`, `"Versão 2.0"` (expand `"2. ed. rev. e ampl."` -> `"2ª Edição Revista e Ampliada"`).
     * English: `"2nd Edition"`, `"3rd Revised Edition"`, `"Special Edition"`.
     * Spanish: `"2ª Edición"`, `"Edición Revisada"`.
     * French: `"2e Édition"`, `"Édition Revue et Corrigée"`.
   - Do NOT wrap `catalog_edition` in parentheses.

### REQUIRED JSON OUTPUT SCHEMA ###
Respond ONLY with a valid JSON object matching these exact keys:
{
  "edition_found": true | false,
  "source_evidence": "Brief 1-sentence citation of where the edition statement was found, or EMPTY",
  "raw_edition_statement": "Exact raw edition statement found in the document, or EMPTY",
  "catalog_edition": "Standardized unabbreviated edition statement (different from Author and Title), or EMPTY"
}"""

_CIP_ANCHOR_REGEX = re.compile(
    r"(?:"
    r"ficha\s+catalogr[aá]fica|"
    r"cataloga[cç][aã]o\s+na\s+(?:publica[cç][aã]o|fonte)|"
    r"cataloga[cç][aã]o-na-publica[cç][aã]o|"
    r"dados\s+internacionais\s+de\s+cataloga[cç][aã]o|"
    r"cip[\s\-–—]*brasil|"
    r"catalogu?ing[\s\-–—]*in[\s\-–—]*publication"
    r")",
    re.IGNORECASE,
)

_CIP_SECONDARY_REGEX = re.compile(
    r"(?:\bCDD\b|\bCDU\b).{0,400}(?:\bI\.\s*T[íi]tulo\b|\b1\.\s+[A-ZÀ-Ý])",
    re.IGNORECASE | re.DOTALL,
)

_EDITION_NULL_TOKENS: Set[str] = {
    "", "empty", "none", "null", "n/a", "na", "unknown", "desconhecida",
    "desconhecido", "sem edição", "sem edicao", "não informada", "nao informada",
    "não consta", "nao consta", "s.ed.", "no edition",
}

_EDITION_LINE_CUE_REGEX = re.compile(
    r"(?:"
    r"\bedi[cç][aã]o\b|\bedition\b|\bedici[oó]n\b|\b[eé]dition\b|\bauflage\b|\bedizione\b|"
    r"\b\d+\s*[ªº°.]\s*ed\.?\b|\b\d+(?:st|nd|rd|th)\s+(?:rev\.?\s+)?ed(?:ition|\.)?\b|"
    r"\bvers[aã]o\b|\bversion\b|\brevisada\b|\brevista\s+e\s+(?:ampliada|atualizada)\b|"
    r"\brevised\s+and\s+(?:expanded|updated)\b"
    r")",
    re.IGNORECASE,
)

_EDITION_SEMANTIC_VALIDATOR_REGEX = re.compile(
    r"(?:"
    r"\bedi[cç][aã]o\b|\bedition\b|\bedici[oó]n\b|\b[eé]dition\b|\bauflage\b|\bedizione\b|"
    r"\bvers[aã]o\b|\bversion\b|\brevis[aã]o\b|\brevision\b|"
    r"\brevista\b|\brevisada\b|\brevised\b|\bampliada\b|\bexpanded\b|"
    r"\batualizada\b|\bupdated\b|\bespecial\b|\bspecial\b|\bcr[íi]tica\b|\bcritical\b|"
    r"\bbil[íi]ngue\b|\bbilingual\b|\bcomemorativa\b|\bdefinitiva\b|\bcomentada\b|"
    r"\banotada\b|\bilustrada\b|\bfac[\s\-]?similar\b|\bbolso\b|\bpocket\b|\bpreliminar\b"
    r")",
    re.IGNORECASE,
)

_PURE_VOLUME_OR_REPRINT_REGEX = re.compile(
    r"^(?:"
    r"(?:vol(?:ume)?|tomo|parte|part|livro|book|fasc[íi]culo|issue|n[úu]mero|no\.?|n\.?)\s*[\dIVXLCDM]+|"
    r"(?:\d+\s*[ªº°a-z]{0,2}\s*)?(?:reimpress[aã]o|tiragem|impress[aã]o|printing|impression|reprint)\b.*"
    r")$",
    re.IGNORECASE,
)

_EDITION_MINOR_WORDS: Set[str] = {
    "e", "ou", "de", "da", "do", "das", "dos", "em", "na", "no", "para", "por", "com", "a", "o",
    "and", "or", "of", "in", "on", "for", "by", "with", "to", "the",
    "y", "o", "del", "la", "el", "en", "con",
    "et", "ou", "du", "des", "la", "le", "en", "avec",
}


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


def parse_author_and_title_from_stem(stem: str) -> Tuple[str, str]:
    """Extracts `(known_author, known_title)` from a cataloged filename stem (`Author ~ Title`)."""
    cleaned = re.sub(r"\s*\[\d+\]\s*$", "", stem.strip())
    ed_tail = re.search(r"\s*\(([^()]+)\)\s*$", cleaned)
    if ed_tail and _EDITION_SEMANTIC_VALIDATOR_REGEX.search(ed_tail.group(1)):
        cleaned = cleaned[:ed_tail.start()].strip()
    if " ~ " in cleaned:
        author_part, title_part = cleaned.split(" ~ ", 1)
        return author_part.strip(), title_part.strip()
    return "", cleaned.strip()


def _author_comparison_variants(catalog_author: str) -> Set[str]:
    """Builds normalized comparison representations for an author (inverted and direct orders)."""
    variants: Set[str] = set()
    norm = normalize_text(catalog_author)
    if norm:
        variants.add(norm)
    if catalog_author and "," in catalog_author:
        left, right = [p.strip() for p in catalog_author.split(",", 1)]
        if left and right:
            reconstructed = normalize_text(f"{right} {left}")
            if reconstructed:
                variants.add(reconstructed)
    return variants


def is_equivalent_to_author(candidate: str, catalog_author: str) -> bool:
    """Returns True if `candidate` matches the Author (`Edition != Author`)."""
    cand_norm = normalize_text(candidate)
    if not cand_norm or not catalog_author:
        return False
    cand_counter = Counter(cand_norm.split())
    for auth_norm in _author_comparison_variants(catalog_author):
        if cand_norm == auth_norm:
            return True
        if len(auth_norm) >= 4 and cand_counter == Counter(auth_norm.split()):
            return True
    return False


def is_equivalent_bibliographic_text(a: str, b: str) -> bool:
    """Returns True if two bibliographic strings normalize to the same text."""
    na = normalize_text(a)
    nb = normalize_text(b)
    return bool(na and nb and na == nb)


def extract_pdf_edition_data(file_path: str) -> Dict[str, Any]:
    """Extracts line-preserved front/closing pages, CIP blocks, and edition cues from a PDF."""
    data: Dict[str, Any] = {
        "front_pages": [],
        "back_pages": [],
        "cip_blocks": [],
        "start_excerpt": "",
    }
    try:
        with open(file_path, "rb") as pdf_file:
            reader = pypdf.PdfReader(pdf_file)
            if getattr(reader, "is_encrypted", False):
                try:
                    reader.decrypt("")
                except Exception:
                    pass
            total_pages = len(reader.pages)
            if total_pages <= 0:
                return data

            def _read_norm_lines(p_idx: int) -> str:
                try:
                    raw = reader.pages[p_idx].extract_text() or ""
                except Exception:
                    return ""
                cleaned = clean_text_for_llm(raw)
                lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in cleaned.split("\n")]
                return "\n".join(ln for ln in lines if ln)

            front_indices: Set[int] = set()
            front_words: List[str] = []
            for p in range(total_pages):
                if len(data["front_pages"]) >= 8:
                    break
                txt = _read_norm_lines(p)
                if not txt:
                    continue
                data["front_pages"].append((p + 1, txt[:6000]))
                front_indices.add(p)
                front_words.extend(txt.split())
                if len(front_words) >= 5000:
                    break

            data["start_excerpt"] = " ".join(front_words[:3500])

            back_rev: List[Tuple[int, str]] = []
            for p in range(total_pages - 1, -1, -1):
                if p in front_indices or len(back_rev) >= 3:
                    if p in front_indices:
                        break
                    continue
                txt = _read_norm_lines(p)
                if txt:
                    back_rev.append((p + 1, txt[:5000]))
            data["back_pages"] = list(reversed(back_rev))

            seen_cip: Set[str] = set()
            for p_num, p_txt in data["front_pages"] + data["back_pages"]:
                lines = p_txt.split("\n")
                block: Optional[str] = None
                for idx, ln in enumerate(lines):
                    if _CIP_ANCHOR_REGEX.search(ln):
                        block = f"[Page {p_num}]\n" + "\n".join(lines[max(0, idx - 2):min(len(lines), idx + 28)])
                        break
                if block is None and _CIP_SECONDARY_REGEX.search(p_txt):
                    block = f"[Page {p_num}]\n" + p_txt[:2000]
                if block:
                    sig = re.sub(r"\s+", " ", block).lower()[:300]
                    if sig not in seen_cip:
                        seen_cip.add(sig)
                        data["cip_blocks"].append(block[:2400])
    except Exception as e:
        print_error(f"Edition PDF Extraction failed for '{file_path}': {e}")
    return data


def _extract_edition_candidate_lines(doc_data: Dict[str, Any]) -> List[str]:
    """Scans front and closing pages for lines containing bibliographic edition cues."""
    matches: List[str] = []
    seen: Set[str] = set()
    for page_num, page_text in list(doc_data.get("front_pages") or []) + list(doc_data.get("back_pages") or []):
        lines = page_text.split("\n")
        for idx, line in enumerate(lines):
            if _EDITION_LINE_CUE_REGEX.search(line):
                snippet = f"[Page {page_num}] " + " | ".join(lines[max(0, idx - 1):min(len(lines), idx + 2)])
                sig = snippet.lower()[:220]
                if sig not in seen:
                    seen.add(sig)
                    matches.append(snippet[:450])
                if len(matches) >= 20:
                    return matches
    return matches


def _build_edition_llm_context(doc_data: Dict[str, Any], known_author: str, known_title: str) -> str:
    """Constructs the bibliographic context for Edition identification on collision."""
    sections: List[str] = []
    constraints: List[str] = []
    if known_author:
        constraints.append(f"- Author (FORBIDDEN as Edition): {known_author}")
    if known_title:
        constraints.append(f"- Title (FORBIDDEN as Edition): {known_title}")
    if constraints:
        sections.append(
            "=== [BIBLIOGRAPHIC DISJOINTNESS CONSTRAINTS (EDITION MUST DIFFER FROM AUTHOR AND TITLE!)] ===\n"
            + "\n".join(constraints)
        )
    if doc_data.get("cip_blocks"):
        sections.append(
            "=== [PRIORITY 1] DETECTED CATALOGING-IN-PUBLICATION (CIP / FICHA CATALOGRÁFICA - ISBD AREA 2) ===\n"
            + "\n\n---\n\n".join(doc_data["cip_blocks"])
        )
    ed_lines = _extract_edition_candidate_lines(doc_data)
    if ed_lines:
        sections.append(
            "=== [HIGH-SIGNAL EDITION CANDIDATE LINES DETECTED IN FRONT/BACK MATTER] ===\n"
            + "\n".join(ed_lines)
        )
    if doc_data.get("front_pages"):
        sections.append(
            "=== [PRIORITY 2] OPENING PAGES WITH LINE BREAKS (TITLE PAGE, COPYRIGHT/EXPEDIENTE, COVER, PREFACE) ===\n"
            + "\n\n".join(f"--- [FRONT PAGE {p_num}] ---\n{p_txt}" for p_num, p_txt in doc_data["front_pages"])
        )
    if doc_data.get("back_pages"):
        sections.append(
            "=== [PRIORITY 3] CLOSING PAGES / COLOPHON ===\n"
            + "\n\n".join(f"--- [CLOSING PAGE {p_num}] ---\n{p_txt}" for p_num, p_txt in doc_data["back_pages"])
        )
    if doc_data.get("start_excerpt"):
        sections.append("=== [OPENING TEXT EXCERPT] ===\n" + doc_data["start_excerpt"][:12000])
    return "\n\n".join(sections).strip()


def _parse_json_object_from_llm(raw_content: str) -> Dict[str, Any]:
    """Parses a JSON dictionary from an LLM response, tolerating <think> blocks and markdown fences."""
    cleaned = clean_text_for_llm(raw_content).strip()
    cleaned = re.sub(r"<think>.*?</think>", "", cleaned, flags=re.DOTALL | re.IGNORECASE).strip()
    if "<think>" in cleaned.lower() and "</think>" not in cleaned.lower():
        first_b, last_b = cleaned.find("{"), cleaned.rfind("}")
        if first_b != -1 and last_b > first_b:
            cleaned = cleaned[first_b:last_b + 1]
    if cleaned.startswith("```json"):
        cleaned = cleaned[7:]
    elif cleaned.startswith("```"):
        cleaned = cleaned[3:]
    if cleaned.endswith("```"):
        cleaned = cleaned[:-3]
    cleaned = cleaned.strip()

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    decoder = json.JSONDecoder()
    for pos in reversed([m.start() for m in re.finditer(r"\{", cleaned)]):
        snippet = cleaned[pos:]
        for cand in (snippet, re.sub(r",\s*\}", "}", snippet)):
            try:
                obj, _ = decoder.raw_decode(cand)
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue
    raise json.JSONDecodeError("Could not locate a valid JSON object in model response", cleaned, 0)


def _expand_edition_abbreviations(raw_ed: str) -> str:
    """Expands standard bibliographic CIP edition abbreviations into full unabbreviated words."""
    s = raw_ed.strip()
    if not s:
        return ""
    is_english = bool(re.search(r"\b(?:\d+(?:st|nd|rd|th)|edition|revised|expanded|updated|first|second|third)\b", s, re.IGNORECASE))
    if is_english:
        s = re.sub(r"\b(\d+)(?:st|nd|rd|th)\s+rev\.?\s*ed\.?(?=\b|$)", lambda m: f"{m.group(0).split()[0]} Revised Edition", s, flags=re.IGNORECASE)
        s = re.sub(r"\b(\d+)(st|nd|rd|th)\s+ed\.?(?=\W|$)", lambda m: f"{m.group(1)}{m.group(2).lower()} Edition", s, flags=re.IGNORECASE)
        s = re.sub(r"\brev\.?\s+ed\.?(?=\W|$)", "Revised Edition", s, flags=re.IGNORECASE)
        s = re.sub(r"\bexp\.?(?=\s|$|,)", "Expanded", s, flags=re.IGNORECASE)
        s = re.sub(r"\brev\.?(?=\s|$|,)", "Revised", s, flags=re.IGNORECASE)
        s = re.sub(r"\bed\.?(?=\W|$)", "Edition", s, flags=re.IGNORECASE)
    else:
        s = re.sub(r"\b(\d+)\s*(?:[ªº°a]|\.)\s*ed(?:i[cç][aã]o|\.?)(?=\W|$)", r"\1ª Edição", s, flags=re.IGNORECASE)
        s = re.sub(r"\b(\d+)\s+ed(?:i[cç][aã]o|\.?)(?=\W|$)", r"\1ª Edição", s, flags=re.IGNORECASE)
        s = re.sub(r"\brev\.?(?=\W|$)", "Revista", s, flags=re.IGNORECASE)
        s = re.sub(r"\bampl\.?(?=\W|$)", "Ampliada", s, flags=re.IGNORECASE)
        s = re.sub(r"\batual\.?(?=\W|$)", "Atualizada", s, flags=re.IGNORECASE)
        s = re.sub(r"\baument\.?(?=\W|$)", "Aumentada", s, flags=re.IGNORECASE)
        s = re.sub(r"\bcorr\.?(?=\W|$)", "Corrigida", s, flags=re.IGNORECASE)
        s = re.sub(r"\bil(?:ustr)?\.?(?=\W|$)", "Ilustrada", s, flags=re.IGNORECASE)
        s = re.sub(r"\bed\.?(?=\W|$)", "Edição", s, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", s).strip(" ,;.-–—")


def _format_edition_case(ed_text: str) -> str:
    """Applies clean Title Case to an unabbreviated edition statement while preserving ordinals."""
    out: List[str] = []
    for idx, tok in enumerate(ed_text.split()):
        ord_m = re.fullmatch(r"(\d+)([ªº°]|st|nd|rd|th|e|er|ère)", tok, flags=re.IGNORECASE)
        if ord_m:
            num_part, suf_part = ord_m.groups()
            out.append(f"{num_part}{'ª' if suf_part in ('º', '°') else suf_part.lower()}")
            continue
        if re.fullmatch(r"v?\d+(?:\.\d+)+[a-z]?", tok, flags=re.IGNORECASE):
            out.append(tok)
            continue
        low_w = re.sub(r"[^A-Za-zÀ-ÿ]", "", tok).lower()
        if idx > 0 and low_w in _EDITION_MINOR_WORDS:
            out.append(tok.lower())
        elif "-" in tok:
            out.append("-".join(
                p.lower() if (i > 0 and p.lower() in _EDITION_MINOR_WORDS) else (p[0].upper() + p[1:].lower() if p else "")
                for i, p in enumerate(tok.split("-"))
            ))
        else:
            out.append(tok[0].upper() + tok[1:].lower() if tok else "")
    return capitalize_first_letter(" ".join(out).strip())


def normalize_and_format_edition(
    payload: Optional[Dict[str, Any]],
    known_author: str = "",
    known_title: str = "",
) -> str:
    """Validates and normalizes edition JSON, enforcing `Edition != Author` and `Edition != Title`."""
    if not payload or not isinstance(payload, dict) or payload.get("edition_found") is False:
        return ""
    raw_cat_ed = str(payload.get("catalog_edition") or "").strip()
    raw_stmt = str(payload.get("raw_edition_statement") or "").strip()
    candidate = raw_cat_ed if raw_cat_ed.lower() not in _EDITION_NULL_TOKENS else ""
    if not candidate and raw_stmt.lower() not in _EDITION_NULL_TOKENS:
        candidate = raw_stmt
    if not candidate:
        return ""

    s = clean_text_for_llm(candidate).strip().strip("\"'«»“”()[]{}")
    s = re.sub(r"^(?:indica[cç][aã]o\s+de\s+edi[cç][aã]o|edition\s+statement|edi[cç][aã]o|edition)\s*:\s*", "", s, flags=re.IGNORECASE).strip()
    s = re.sub(
        r"\s*(?:,|;|/|\s[-–—]\s)\s*(?:\d+\s*[ªº°a-z]{0,2}\s*)?(?:reimpress[aã]o|tiragem|printing|impression|reprint)\b.*$",
        "",
        s,
        flags=re.IGNORECASE,
    ).strip()

    for forbidden in (known_author, known_title):
        fb = (forbidden or "").strip()
        if fb:
            fb_esc = re.escape(fb)
            s = re.sub(rf"^{fb_esc}\s*(?:~|[:\-–—,;])\s*", "", s, flags=re.IGNORECASE).strip()
            s = re.sub(rf"\s*(?:~|[:\-–—,;])\s*{fb_esc}$", "", s, flags=re.IGNORECASE).strip()

    if re.fullmatch(r"\d+\s*[ªº°]", s):
        s = f"{re.sub(r'[º°]', 'ª', s.replace(' ', ''))} Edição"
    elif re.fullmatch(r"\d+(?:st|nd|rd|th)", s, flags=re.IGNORECASE):
        s = f"{s.lower()} Edition"

    s = _expand_edition_abbreviations(s).strip(" ()[]\"'.,;:-–—/~")
    if not s or s.lower() in _EDITION_NULL_TOKENS or re.fullmatch(r"\d{4}", s):
        return ""
    if _PURE_VOLUME_OR_REPRINT_REGEX.fullmatch(s) or not _EDITION_SEMANTIC_VALIDATOR_REGEX.search(s):
        return ""
    if is_equivalent_to_author(s, known_author) or (known_title and is_equivalent_bibliographic_text(s, known_title)):
        return ""

    formatted = _format_edition_case(s)
    if is_equivalent_to_author(formatted, known_author) or (known_title and is_equivalent_bibliographic_text(formatted, known_title)):
        return ""
    return formatted


def query_edition_for_pdf(
    pdf_path: str,
    known_author: str,
    known_title: str,
    target_label: str,
) -> str:
    """Extracts bibliographic edition evidence from `pdf_path` and queries LM Studio for its Edition."""
    print_step(f"Edition Mechanism: Inspecting {target_label} ('{os.path.basename(pdf_path)}') for edition...")
    doc_data = extract_pdf_edition_data(pdf_path)
    if not doc_data.get("front_pages") and not doc_data.get("back_pages"):
        return ""
    context = _build_edition_llm_context(doc_data, known_author, known_title)
    user_prompt = (
        f"{EDITION_EXTRACTION_RULES}\n\n"
        f"### DOCUMENT BIBLIOGRAPHIC EVIDENCE ({target_label.upper()}) ###\n{context}"
    )
    safe_sys = clean_text_for_llm(EDITION_SYSTEM_PROMPT)
    safe_input = clean_text_for_llm(user_prompt)

    for attempt in range(1, 4):
        try:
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
                payload = _parse_json_object_from_llm(content)
                edition = normalize_and_format_edition(payload, known_author, known_title)
                print_success(f"Edition Mechanism ({target_label}): '{edition or 'EMPTY'}'")
                return edition
            if attempt < 3:
                time.sleep(attempt)
        except json.JSONDecodeError as je:
            print_error(f"Edition Mechanism ({target_label}): JSON decode error ({je})")
            return ""
        except Exception as e:
            if attempt < 3:
                time.sleep(attempt * 2)
            else:
                print_error(f"Edition Mechanism ({target_label}): API Error ({e})")
                return ""
    return ""


def sanitize_windows_filename_base(base_name: str) -> str:
    """Sanitizes illegal Windows filename characters while keeping full unabbreviated words."""
    sanitized = re.sub(r'[\\/*?:"<>|\r\n\t]', "_", base_name)
    sanitized = re.sub(r"_{2,}", "_", sanitized)
    sanitized = re.sub(r"\s+", " ", sanitized).strip(" _.")
    if len(sanitized) > 243:
        clipped = sanitized[:243].rsplit(" ", 1)[0].strip(" ._-~")
        sanitized = clipped if len(clipped) >= 80 else sanitized[:243].strip(" .")
    return sanitized


def build_base_with_edition(base_name: str, edition: str) -> str:
    """Appends `(edition)` at the end of `base_name` -> `autor ~ título (edição)`."""
    clean_ed = sanitize_windows_filename_base(edition).strip("()[] ")
    if not clean_ed:
        return base_name
    suffix = f" ({clean_ed})"
    if base_name.lower().endswith(suffix.lower()):
        return base_name
    max_stem_len = max(60, 240 - len(suffix))
    stem = base_name
    if len(stem) > max_stem_len:
        clipped = stem[:max_stem_len].rsplit(" ", 1)[0].strip(" ._-~")
        stem = clipped if len(clipped) >= 40 else stem[:max_stem_len].strip(" .")
    return f"{stem}{suffix}"


def get_bracket_unique_path(target_dir: str, base_name: str, ext: str, source_path: str) -> str:
    """Returns `<target_dir>/<base_name><ext>` if free, else `<base_name> [2]<ext>`, `<base_name> [3]<ext>`, etc."""
    candidate = os.path.join(target_dir, f"{base_name}{ext}")
    norm_src = os.path.normcase(os.path.abspath(source_path))
    if not os.path.exists(candidate) or norm_src == os.path.normcase(os.path.abspath(candidate)):
        return candidate
    counter = 2
    while True:
        candidate = os.path.join(target_dir, f"{base_name} [{counter}]{ext}")
        if not os.path.exists(candidate) or norm_src == os.path.normcase(os.path.abspath(candidate)):
            return candidate
        counter += 1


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

                if f_base_name == orig_base_name and f.lower() != orig_pdf_name.lower():
                    print_step(f"Found associated file: '{f}'")
                    new_f_path = get_bracket_unique_path(target_dir, final_base_name, f_ext, f_path)
                    new_f_name = os.path.basename(new_f_path)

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


def _move_with_retries(src: str, dst: str) -> Tuple[bool, Optional[Exception]]:
    """Moves `src` to `dst` with up to 3 attempts for transient Windows file locks."""
    last_err: Optional[Exception] = None
    for attempt in range(1, 4):
        try:
            shutil.move(src, dst)
            return True, None
        except Exception as e:
            last_err = e
            if attempt < 3:
                time.sleep(0.4 * attempt)
    return False, last_err


def move_file_and_related(file_path: str, target_dir: str, current_dir: str) -> bool:
    """
    Moves the PDF file and any related files sharing the exact same base name.
    When a file with the same name already exists in `target_dir`:
      1. Queries LLM for the edition of the incoming PDF (`file_path`).
      2. Only if `EMPTY`, inspects the existing PDF in `target_dir` for its edition.
      3. Appends `(<Edition>)` to whichever file has edition metadata, and resolves
         any remaining collisions with incremental square-bracket counters (` [2]`, ` [3]`).
    """
    print_step(f"Preparing to move files to: {target_dir}")

    src_main = file_path if os.path.isabs(file_path) else os.path.join(current_dir, file_path)
    file_name = os.path.basename(src_main)
    base_name, ext = os.path.splitext(file_name)
    primary_target_path = os.path.join(target_dir, file_name)
    norm_src = os.path.normcase(os.path.abspath(src_main))

    if not os.path.exists(primary_target_path) or norm_src == os.path.normcase(os.path.abspath(primary_target_path)):
        target_path = primary_target_path
    else:
        print_step(f"Destination already has '{file_name}'. Querying LLM for edition of incoming file...")
        known_author, known_title = parse_author_and_title_from_stem(base_name)
        incoming_edition = query_edition_for_pdf(src_main, known_author, known_title, "incoming file")

        if incoming_edition:
            ed_base = build_base_with_edition(base_name, incoming_edition)
            target_path = get_bracket_unique_path(target_dir, ed_base, ext, src_main)
        else:
            print_step("Incoming file edition is EMPTY. Querying LLM for edition of existing file in destination...")
            existing_edition = query_edition_for_pdf(
                primary_target_path, known_author, known_title, "existing file in destination"
            )

            if existing_edition:
                existing_ed_base = build_base_with_edition(base_name, existing_edition)
                renamed_existing_path = get_bracket_unique_path(target_dir, existing_ed_base, ext, primary_target_path)
                renamed_existing_name = os.path.basename(renamed_existing_path)
                renamed_existing_stem = os.path.splitext(renamed_existing_name)[0]

                print_step(f"Renaming existing file '{file_name}' to '{renamed_existing_name}'")
                moved_existing, existing_err = _move_with_retries(primary_target_path, renamed_existing_path)
                if moved_existing:
                    move_associated_files(
                        target_dir, target_dir, base_name, renamed_existing_stem, renamed_existing_name
                    )
                    target_path = get_bracket_unique_path(target_dir, base_name, ext, src_main)
                else:
                    print_error(f"Could not rename existing file ({existing_err}); using bracket counter.")
                    target_path = get_bracket_unique_path(target_dir, base_name, ext, src_main)
            else:
                target_path = get_bracket_unique_path(target_dir, base_name, ext, src_main)

    moved, last_err = _move_with_retries(src_main, target_path)
    if moved:
        print_success(f"Moved main PDF to: {target_path}")
        final_base_name = os.path.splitext(os.path.basename(target_path))[0]
        move_associated_files(current_dir, target_dir, base_name, final_base_name, os.path.basename(target_path))
        return True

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
