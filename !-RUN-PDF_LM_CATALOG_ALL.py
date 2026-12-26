"""
!-RUN-PDF_LM_CATALOG_ALL.py - Batch Bibliographic PDF Cataloger (Author & Title) via LM Studio

Overview:
    Processes all `.pdf` files in the target directory in a single batch run:
    extracts structured bibliographic evidence (Cataloging-in-Publication / CIP
    blocks, line-preserved front and back pages, filtered embedded PDF metadata,
    and up to `PDF_LM_WORDS_SIZE` words sampled across the start, middle, and end
    of the document) via `pypdf`, executes two distinct, specialized LLM calls
    against a local LM Studio server (`lmstd`) following AACR2 / RDA / ISBD /
    ABNT NBR 6023 cataloging standards:
        1. Author Mechanism: determines primary authorship (personal main entry
           `SOBRENOME, Prenome` in full or corporate body in full direct order,
           with zero abbreviations).
        2. Title Mechanism: isolates the unabbreviated main title (title proper,
           excluding subtitles, series, volumes, editions, and responsibility
           statements, or devises a cataloging title when untitled).
    Formats the output without any word or name abbreviations into:
        `<Author> ~ <Title>.pdf` (or `<Title>.pdf` when entry is under title),
    enforcing strict bibliographic disjointness (`Title != Author`,
    `Edition != Author`, `Edition != Title`), and moves the renamed PDF (plus any
    companion sidecar files sharing the same base name) into the parent directory.
    When a destination file with the same name already exists, invokes a third
    dedicated Edition Mechanism call on the incoming PDF (and only if `EMPTY`,
    inspects the existing PDF in the parent directory) to append `(Edition)` per
    cataloging standards (`<Author> ~ <Title> (<Edition>).pdf`), resolving any
    remaining collisions with incremental square-bracket counters (` [2]`, ` [3]`).
    Unreadable/erroring files are moved to `!-ERRORS` with a `.log` trace.

Parameters:
    Command-Line Arguments:
        --ask-dir: Optional flag. Prompts interactively on stdin for the target
            directory to process instead of using the current working directory.
    Interactive Prompts:
        Target directory path (only when `--ask-dir` is passed).
    Configuration Constants:
        AUTHOR_SYSTEM_PROMPT / AUTHOR_EXTRACTION_RULES (str): Dedicated AACR2 /
            RDA / ABNT NBR 6023 cataloging instructions for primary author
            identification and unabbreviated main-entry formatting.
        TITLE_SYSTEM_PROMPT / TITLE_EXTRACTION_RULES (str): Dedicated ISBD /
            AACR2 / RDA / ABNT NBR 6023 cataloging instructions for main title
            (title proper) identification without abbreviations.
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
    """Returns the current time formatted as HH:MM:SS."""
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
    """Prints a visually clear box summarizing the cycle."""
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
        log_step_error("Summary Box", f"Failed to print summary box: {e}")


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


# ==============================================================================
# DISTINCT BIBLIOGRAPHIC CATALOGING PROMPTS & RULES (AACR2 / RDA / ISBD / ABNT)
# ==============================================================================

AUTHOR_SYSTEM_PROMPT: str = (
    "You are a senior cataloging librarian specialized in AACR2R, RDA, and ABNT NBR 6023 "
    "authority control. Your sole task in this call is to determine the primary author "
    "(main entry / entrada principal) of the work with strict bibliographic precision and "
    "zero abbreviations. Respond ONLY with a raw, valid JSON object."
)

AUTHOR_EXTRACTION_RULES: str = """### CATALOGING STANDARDS FOR AUTHOR IDENTIFICATION (AACR2 / RDA / ABNT NBR 6023) ###

1. HIERARCHY OF CHIEF SOURCES OF INFORMATION (FONTE PRINCIPAL DE INFORMAÇÃO):
   - Priority 1: Cataloging-in-Publication record (Ficha Catalográfica / CIP) on the verso of the title page or colophon. Its main entry is authoritative.
   - Priority 2: Title Page (Folha de Rosto) statement of primary intellectual responsibility.
   - Priority 3: First-page caption header (for journal articles, technical reports, legal opinions, normativa/official acts) or formal closing signature/colophon.
   - Priority 4: Cover (Capa) or Half-Title (Falsa Folha de Rosto).
   - Auxiliary PDF `/Author` metadata is UNTRUSTED unless confirmed by the document text.

2. STRICT ROLE FILTERING (WHO IS NOT THE AUTHOR):
   - NEVER extract: Translator (Tradutor), Reviewer (Revisor), Illustrator, Preface/Foreword/Afterword writer (Prefaciador/Apresentador), Thesis/Dissertation Advisor or Co-advisor (Orientador/Coorientador — in theses/dissertations/TCCs, the STUDENT/CANDIDATE is the sole author, NEVER the advisor or university!), Examining Board (Banca), Publisher/Editora, Printer/Gráfica, Series Editor, or digitization operator.
   - NEVER extract cited authors from epigraphs, footnotes, literature reviews, or the final Bibliography/References list.

3. MULTIPLE AUTHORS, COLLECTIVE WORKS & ANONYMOUS WORKS:
   - Co-authored works (2 or more authors): Extract ONLY the first/principal author. NEVER list multiple authors and NEVER use "et al." or "e outros".
   - Edited/Organized collective volumes (coletâneas/antologias without a single primary author): If the title page prominently credits an intellectual Organizer, Coordinator, Compiler, or Editor (Organizador / Coordenador / Compilador / Editor), extract ONLY the first-named organizer/editor (pure name only, omitting "(Org.)", "(Coord.)", "(Ed.)").
   - Corporate Authorship (Entidade Coletiva — AACR2 21.1B2 / Cap. 24): Choose "CORPORATE" ONLY when the work emanates from an institution, government organ, ministry, court, commission, company, or organization expressing collective institutional thought/normative authority with no personal primary author (e.g., institutional manuals, official reports, laws/resolutions, statistical yearbooks).
   - Entry under Title (`entity_type = "NONE"`): If authorship is genuinely anonymous, unknown, or diffuse without a prominent primary author, organizer, or responsible corporate body, return `"NONE"` and `"EMPTY"`.

4. ZERO ABBREVIATIONS RULE (PROIBIÇÃO TOTAL DE ABREVIAÇÕES):
   - NEVER abbreviate given names, middle names, surnames, or institutional names!
   - If the cover abbreviates a name (e.g., "J. M. Machado de Assis", "M. Foucault") or shows an acronym (e.g., "OMS", "IBGE", "WHO"), search the CIP record, title page, credits, headers, biography, and text to recover and write the FULL UNABBREVIATED NAME (e.g., "Joaquim Maria Machado de Assis", "Michel Foucault", "Organização Mundial da Saúde", "Instituto Brasileiro de Geografia e Estatística").
   - Strip all academic, professional, religious, military, or honorific titles (Dr., Dra., Prof., Profa., Ph.D., Me., M.Sc., Pe., Dom, Sir, Des., Min.), life dates (1839-1908), and role labels.

5. MAIN ENTRY FORMATTING RULES (ENTRADA PRINCIPAL):
   - For `"PERSON"`: Format as `SOBRENOME, Prenome Completo` (entry surname in ALL CAPS, comma, space, full given names in Title Case with lowercase particles):
     * Standard Portuguese/Brazilian names: particles (`de`, `da`, `do`, `dos`, `das`, `e`) NEVER lead the entry surname; place them lowercase at the end of `given_names`.
       Example: `Joaquim Maria Machado de Assis` -> `entry_surname`: `"ASSIS"`, `given_names`: `"Joaquim Maria Machado de"`, `catalog_author`: `"ASSIS, Joaquim Maria Machado de"`.
     * Kinship agnomes (`FILHO`, `NETO`, `SOBRINHO`, `JÚNIOR`, `JUNIOR`, `SEGUNDO`, `TERCEIRO`): MUST remain attached to the preceding surname!
       Example: `João Cabral de Melo Neto` -> `entry_surname`: `"MELO NETO"`, `given_names`: `"João Cabral de"`, `catalog_author`: `"MELO NETO, João Cabral de"`.
     * Compound / hyphenated / Hispanic surnames: keep compound or paternal+maternal Hispanic surnames together in `entry_surname`.
       Examples: `"CASTELO BRANCO, Camilo"`, `"SAINT-EXUPÉRY, Antoine de"`, `"GARCÍA MÁRQUEZ, Gabriel"`.
     * Mononyms / classical single-name authors: `entry_surname`: `"PLATÃO"`, `given_names`: `""`, `catalog_author`: `"PLATÃO"`.
   - For `"CORPORATE"`: Direct order in FULL (por extenso), Title Case with lowercase grammatical prepositions/articles, NEVER inverted and NEVER accompanied by parenthetical acronyms!
     Examples: `"Organização Mundial da Saúde"`, `"Instituto Brasileiro de Geografia e Estatística"`, `"Ministério da Saúde"`.

### REQUIRED JSON OUTPUT SCHEMA ###
Respond ONLY with a valid JSON object matching these exact keys:
{
  "entity_type": "PERSON" | "CORPORATE" | "NONE",
  "source_evidence": "Brief 1-sentence citation of where primary authorship was verified",
  "full_name_direct": "Full unabbreviated name in direct order, or EMPTY",
  "entry_surname": "For PERSON: authoritative uppercase entry surname(s); for CORPORATE or NONE: EMPTY",
  "given_names": "For PERSON: full unabbreviated given names and trailing lowercase particles ( or EMPTY if mononym ); for CORPORATE or NONE: EMPTY",
  "corporate_full_name": "For CORPORATE: full unabbreviated institutional name in direct order; for PERSON or NONE: EMPTY",
  "catalog_author": "Final formatted author main entry without abbreviations, or EMPTY"
}"""


TITLE_SYSTEM_PROMPT: str = (
    "You are a senior cataloging librarian specialized in ISBD, AACR2R (Rule 1.1B), RDA (2.3.2), "
    "and ABNT NBR 6023 bibliographic description. Your sole task in this call is to identify the "
    "unabbreviated Main Title (Title Proper / Título Principal) of the work. Respond ONLY with a "
    "raw, valid JSON object."
)

TITLE_EXTRACTION_RULES: str = """### CATALOGING STANDARDS FOR TITLE PROPER IDENTIFICATION (ISBD / AACR2 / RDA / ABNT NBR 6023) ###

1. HIERARCHY OF CHIEF SOURCES OF INFORMATION (FONTE PRINCIPAL DO TÍTULO PRÓPRIO):
   - Priority 1: Title Page (Folha de Rosto) corroborated by the Cataloging-in-Publication record (Ficha Catalográfica / CIP, where the title proper stands immediately before ` : ` [subtitle] or ` / ` [statement of responsibility]).
   - Priority 2: Opening caption title / first-page formal heading (for scientific articles, essays, legal acts, decrees, technical notes, or reports lacking a dedicated title page).
   - Priority 3: Cover (Capa), Half-Title (Falsa Folha de Rosto), Running Headers, or Colophon.
   - Priority 4 (Devised Cataloging Title — AACR2 1.1B7 / RDA 2.3.2.11): ONLY if the document has NO explicit title anywhere, formulate a concise, accurate descriptive title in the SAME LANGUAGE as the document summarizing its exact nature and subject (with ZERO abbreviations).

2. ISOLATE ONLY THE MAIN TITLE (TÍTULO PRINCIPAL / TÍTULO PRÓPRIO — EXCLUIR SUBTÍTULO):
   - Extract ONLY the Main Title (Title Proper).
   - EXCLUDE the Subtitle (Outras informações sobre o título): Any explanatory, secondary, or qualifying phrase appearing after a colon (`:`), dash (`—`, `–`, ` - `), semicolon, or on a distinct subordinate subtitle line on the title page MUST be placed in `"subtitle_excluded"` and omitted from `"main_title"`.
     * Example: `"O Capital: Crítica da Economia Política"` -> `main_title`: `"O Capital"`, `subtitle_excluded`: `"Crítica da Economia Política"`.
     * Example: `"Sapiens - Uma Breve História da Humanidade"` -> `main_title`: `"Sapiens"`, `subtitle_excluded`: `"Uma Breve História da Humanidade"`.
   - PRESERVE INSEPARABLE GRAMMATICAL TITLES (AACR2 1.1B1): Do NOT chop off essential complements that form a single grammatical unit with a generic noun when not separated by subtitle punctuation (e.g., keep `"Introdução à Economia"`, `"Manual de Direito Civil"`, `"Lei nº 8.112, de 11 de dezembro de 1990"`, `"Relatório Anual de Gestão 2024"` intact as `main_title`, excluding only any secondary subtitle after `:` or `—`).

3. STRICT EXCLUSION OF OTHER BIBLIOGRAPHIC ELEMENTS:
   - NEVER include the Author's name, Organizer's name, or institutional header in `main_title` (unless an entity's name is grammatically part of the subject of the title itself, such as `"História do Banco do Brasil"`).
   - For journal/periodical articles or book chapters published standalone: extract the ARTICLE'S / WORK'S main title, NEVER the journal title or conference name!
   - EXCLUDE Series/Collection names, Volume/Issue designations (`Volume 1`, `Vol. II`, `Tomo 2`), Edition statements (`2ª edição`, `Edição Revista`, `3rd Edition`), Publisher, City, ISBN, DOI, file extensions (`.pdf`), and labels (`Título:`, `Title:`).

4. ZERO ABBREVIATIONS RULE (PROIBIÇÃO TOTAL DE ABREVIAÇÕES):
   - NEVER abbreviate or shorten any word in `main_title`! Every word must be written in full in the original language of the work.

5. STRICT BIBLIOGRAPHIC DISJOINTNESS RULE (TITLE != AUTHOR):
   - `main_title` MUST BE STRICTLY DIFFERENT FROM THE AUTHOR (`catalog_author` and `full_name_direct`).
   - NEVER return the person's name or the institution/organization's name alone as `main_title`. If the cover or letterhead prominently shows only the author or institution name, inspect the document text to extract the actual title of the work or devise a descriptive cataloging title (AACR2 1.1B7 / RDA 2.3.2.11) about the document's subject and nature.

### REQUIRED JSON OUTPUT SCHEMA ###
Respond ONLY with a valid JSON object matching these exact keys:
{
  "title_source": "TITLE_PAGE" | "CIP_RECORD" | "CAPTION_HEADER" | "COVER" | "DEVISED_TITLE",
  "raw_full_heading": "Complete raw title + subtitle heading as found on the chief source (or devised)",
  "subtitle_excluded": "The subtitle portion separated and excluded from the main title, or EMPTY",
  "main_title": "ONLY the unabbreviated main title (title proper) of the work"
}"""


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


# ==============================================================================
# PDF STRUCTURED EVIDENCE EXTRACTION
# ==============================================================================

DEFAULT_PDF_LM_WORDS_SIZE: int = 48000

_SUSPECT_METADATA_PATTERNS: Tuple[str, ...] = (
    "microsoft word", "libreoffice", "openoffice", "acrobat", "adobe",
    "camscanner", "scanner", "ilovepdf", "smallpdf", "foxit", "ghostscript",
    "pdftk", "wkhtmltopdf", "playwright", "chromium", "skia/pdf",
    "print to pdf", "hyperref", "indesign", "quarkxpress", "coreldraw",
    "powerpoint", "excel", "calibre", "abbyy", "finereader", "pdfcreator",
    "pdf24", "nitro pdf", "wps office", "google docs"
)

_SUSPECT_METADATA_EXACT: Set[str] = {
    "empty", "none", "null", "n/a", "na", "unknown", "desconhecido",
    "autor desconhecido", "sem autor", "sem título", "sem titulo",
    "untitled", "no title", "admin", "administrador", "administrator",
    "user", "usuário", "usuario", "owner", "author", "autor", "title",
    "título", "titulo", "document", "documento", "pdf", "default"
}

_CIP_ANCHOR_REGEX = re.compile(
    r"(?:"
    r"ficha\s+catalogr[aá]fica|"
    r"cataloga[cç][aã]o\s+na\s+(?:publica[cç][aã]o|fonte)|"
    r"cataloga[cç][aã]o-na-publica[cç][aã]o|"
    r"dados\s+internacionais\s+de\s+cataloga[cç][aã]o|"
    r"cip[\s\-–—]*brasil|"
    r"catalogu?ing[\s\-–—]*in[\s\-–—]*publication"
    r")",
    re.IGNORECASE
)

_CIP_SECONDARY_REGEX = re.compile(
    r"(?:\bCDD\b|\bCDU\b).{0,400}(?:\bI\.\s*T[íi]tulo\b|\b1\.\s+[A-ZÀ-Ý])",
    re.IGNORECASE | re.DOTALL
)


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


def _slice_words_thirds_parts(words: List[str], max_words: int) -> Tuple[List[str], List[str], List[str]]:
    """Splits words into (start_third, middle_third, end_third) respecting max_words."""
    total_words = len(words)
    if total_words <= 0 or max_words <= 0:
        return [], [], []
    if total_words <= max_words:
        c1 = total_words // 3
        c3 = total_words // 3
        c2 = total_words - c1 - c3
        return words[:c1], words[c1:c1 + c2], words[c1 + c2:]

    first_count = max_words // 3
    last_count = max_words // 3
    mid_count = max_words - first_count - last_count

    first_part = words[:first_count]
    remaining = total_words - first_count - last_count
    mid_start = first_count + (remaining - mid_count) // 2
    mid_part = words[mid_start:mid_start + mid_count]
    last_part = words[total_words - last_count:] if last_count > 0 else []
    return first_part, mid_part, last_part


def _normalize_page_lines(raw_page_text: str) -> str:
    """Normalizes a page's text while preserving line breaks for layout hierarchy."""
    if not raw_page_text:
        return ""
    cleaned = clean_text_for_llm(raw_page_text)
    lines: List[str] = []
    for line in cleaned.split("\n"):
        norm_line = re.sub(r"[ \t]+", " ", line).strip()
        if norm_line:
            lines.append(norm_line)
    return "\n".join(lines)


def _is_suspect_pdf_metadata_value(value: Any, source_filename: str = "") -> bool:
    """Detects noisy, auto-generated, or software-injected PDF Info dictionary values."""
    if value is None:
        return True
    val = clean_text_for_llm(value).strip()
    if len(val) < 2 or len(val) > 300:
        return True
    low = val.lower()
    if low in _SUSPECT_METADATA_EXACT:
        return True
    if low.startswith("rand "):
        return True
    if any(pat in low for pat in _SUSPECT_METADATA_PATTERNS):
        return True
    if re.search(r"\.(?:pdf|docx?|odt|pptx?|xlsx?|indd|tex|txt|html?|ps|epub)$", low):
        return True
    if "://" in low or "@" in low or re.match(r"^[a-z]:\\", low):
        return True
    if not any(ch.isalpha() for ch in val):
        return True
    if source_filename:
        src_stem = os.path.splitext(os.path.basename(source_filename))[0].strip().lower()
        if low == src_stem:
            return True
    if re.fullmatch(r"[0-9a-f\-_]{12,}", low):
        return True
    return False


def extract_cip_candidates(structured_pages: List[Tuple[int, str]]) -> List[str]:
    """Detects Cataloging-in-Publication (Ficha Catalográfica / CIP) blocks in front/back pages."""
    candidates: List[str] = []
    seen: Set[str] = set()

    for page_num, page_text in structured_pages:
        if not page_text:
            continue
        lines = page_text.split("\n")
        matched_block: Optional[str] = None

        for idx, line in enumerate(lines):
            if _CIP_ANCHOR_REGEX.search(line):
                start_idx = max(0, idx - 2)
                end_idx = min(len(lines), idx + 28)
                matched_block = f"[Page {page_num}]\n" + "\n".join(lines[start_idx:end_idx])
                break

        if matched_block is None and _CIP_SECONDARY_REGEX.search(page_text):
            matched_block = f"[Page {page_num}]\n" + page_text[:2000]

        if matched_block:
            sig = re.sub(r"\s+", " ", matched_block).strip().lower()[:300]
            if sig not in seen:
                seen.add(sig)
                candidates.append(matched_block[:2400])

    return candidates


def extract_pdf_document_data(file_path: str) -> Dict[str, Any]:
    """
    Extracts structured bibliographic evidence and word-budgeted text samples from a PDF.
    Preserves line structure on front and closing pages, detects CIP (Ficha Catalográfica)
    blocks, filters PDF Info metadata, and samples 1/3 start + 1/3 middle + 1/3 end words.
    """
    doc_data: Dict[str, Any] = {
        "flat_text": "",
        "start_excerpt": "",
        "middle_excerpt": "",
        "end_excerpt": "",
        "front_pages": [],
        "back_pages": [],
        "cip_blocks": [],
        "pdf_meta_author": "",
        "pdf_meta_title": "",
        "total_pages": 0,
    }

    try:
        log_step("Extracting PDF text and bibliographic structure")
        max_words = get_words_limit()
        source_name = os.path.basename(file_path)

        with open(file_path, "rb") as pdf_file:
            reader = pypdf.PdfReader(pdf_file)
            if getattr(reader, "is_encrypted", False):
                try:
                    reader.decrypt("")
                except Exception:
                    pass

            total_pages = len(reader.pages)
            doc_data["total_pages"] = total_pages
            if total_pages <= 0 or max_words <= 0:
                return doc_data

            # Extract and filter embedded PDF metadata as low-priority hints
            try:
                meta = getattr(reader, "metadata", None)
                if meta:
                    raw_meta_author = getattr(meta, "author", None) or meta.get("/Author")
                    raw_meta_title = getattr(meta, "title", None) or meta.get("/Title")
                    if raw_meta_author and not _is_suspect_pdf_metadata_value(raw_meta_author, source_name):
                        doc_data["pdf_meta_author"] = clean_text_for_llm(raw_meta_author)
                    if raw_meta_title and not _is_suspect_pdf_metadata_value(raw_meta_title, source_name):
                        doc_data["pdf_meta_title"] = clean_text_for_llm(raw_meta_title)
            except Exception:
                pass

            page_raw_cache: List[Optional[str]] = [None] * total_pages
            page_words_cache: List[Optional[List[str]]] = [None] * total_pages

            def _read_page(page_idx: int) -> Tuple[str, List[str]]:
                cached_words = page_words_cache[page_idx]
                cached_raw = page_raw_cache[page_idx]
                if cached_words is not None and cached_raw is not None:
                    return cached_raw, cached_words

                norm_lines = ""
                words_list: List[str] = []
                try:
                    extracted = reader.pages[page_idx].extract_text()
                    if extracted:
                        norm_lines = _normalize_page_lines(extracted)
                        if norm_lines:
                            words_list = re.sub(r"\s+", " ", norm_lines).strip().split()
                except Exception as page_err:
                    log_step_error("Extracting PDF text", f"Failed to extract text from page {page_idx + 1}: {page_err}")

                page_raw_cache[page_idx] = norm_lines
                page_words_cache[page_idx] = words_list
                return norm_lines, words_list

            first_count = max_words // 3
            last_count = max_words // 3
            mid_count = max_words - first_count - last_count

            front_words_acc: List[str] = []
            front_end_page = -1
            if first_count > 0:
                for p in range(total_pages):
                    _, pw = _read_page(p)
                    front_words_acc.extend(pw)
                    front_end_page = p
                    if len(front_words_acc) >= first_count:
                        break

            # Also ensure at least the first up to 8 pages are read for front-matter/CIP inspection
            front_inspect_limit = min(total_pages, max(8, front_end_page + 1))
            for p in range(front_inspect_limit):
                _read_page(p)

            back_pages_words: List[List[str]] = []
            back_words_count = 0
            back_start_page = total_pages
            if front_end_page < total_pages - 1 and last_count > 0:
                for p in range(total_pages - 1, front_end_page, -1):
                    _, pw = _read_page(p)
                    back_pages_words.append(pw)
                    back_words_count += len(pw)
                    back_start_page = p
                    if back_words_count >= last_count:
                        break

            # Ensure the last up to 3 pages are inspected for colophon/back-CIP
            for p in range(max(0, total_pages - 3), total_pages):
                _read_page(p)

            if front_end_page >= total_pages - 1:
                first_part, mid_part, last_part = _slice_words_thirds_parts(front_words_acc, max_words)
            else:
                gap_left = front_end_page + 1
                gap_right = back_start_page - 1
                if gap_left > gap_right:
                    all_words = list(front_words_acc)
                    for pw in reversed(back_pages_words):
                        all_words.extend(pw)
                    first_part, mid_part, last_part = _slice_words_thirds_parts(all_words, max_words)
                else:
                    mid_center = (gap_left + gap_right) // 2
                    mid_left = mid_center
                    mid_right = mid_center
                    mid_words_count = len(_read_page(mid_center)[1]) if mid_count > 0 else 0

                    while mid_words_count < mid_count and (mid_left > gap_left or mid_right < gap_right):
                        if mid_right < gap_right:
                            mid_right += 1
                            mid_words_count += len(_read_page(mid_right)[1])
                            if mid_words_count >= mid_count:
                                break
                        if mid_left > gap_left:
                            mid_left -= 1
                            mid_words_count += len(_read_page(mid_left)[1])

                    if mid_left == gap_left and mid_right == gap_right:
                        all_words = []
                        for p in range(total_pages):
                            pw = page_words_cache[p]
                            if pw:
                                all_words.extend(pw)
                        first_part, mid_part, last_part = _slice_words_thirds_parts(all_words, max_words)
                    else:
                        first_part = front_words_acc[:first_count]
                        mid_pool: List[str] = []
                        for p in range(mid_left, mid_right + 1):
                            pw = page_words_cache[p]
                            if pw:
                                mid_pool.extend(pw)
                        m_start = max(0, (len(mid_pool) - mid_count) // 2)
                        mid_part = mid_pool[m_start:m_start + mid_count]

                        back_words_acc: List[str] = []
                        for pw in reversed(back_pages_words):
                            back_words_acc.extend(pw)
                        last_part = back_words_acc[len(back_words_acc) - last_count:] if last_count > 0 else []

            doc_data["start_excerpt"] = " ".join(first_part).strip()
            doc_data["middle_excerpt"] = " ".join(mid_part).strip()
            doc_data["end_excerpt"] = " ".join(last_part).strip()
            selected_all = first_part + mid_part + last_part
            doc_data["flat_text"] = re.sub(r"\s+", " ", " ".join(selected_all)).strip()

            # Collect line-preserved front pages (up to 8 non-empty pages within front word cap)
            front_structured: List[Tuple[int, str]] = []
            front_page_indices: Set[int] = set()
            front_word_budget = min(6000, max(1500, max_words // 3))
            used_front_words = 0
            for p in range(total_pages):
                if len(front_structured) >= 8 or used_front_words >= front_word_budget:
                    break
                p_text, p_words = _read_page(p)
                if not p_text or not p_words:
                    continue
                remaining_budget = front_word_budget - used_front_words
                if len(p_words) > remaining_budget and front_structured:
                    clipped_lines: List[str] = []
                    acc_w = 0
                    for ln in p_text.split("\n"):
                        lw = len(ln.split())
                        if acc_w + lw > remaining_budget and clipped_lines:
                            break
                        clipped_lines.append(ln)
                        acc_w += lw
                    p_text = "\n".join(clipped_lines)
                    used_front_words += acc_w
                else:
                    used_front_words += len(p_words)
                front_structured.append((p + 1, p_text))
                front_page_indices.add(p)

            # Collect line-preserved closing pages (up to last 3 non-empty pages not already in front_structured)
            back_structured_rev: List[Tuple[int, str]] = []
            back_word_budget = min(2500, max(800, max_words // 6))
            used_back_words = 0
            for p in range(total_pages - 1, -1, -1):
                if p in front_page_indices or len(back_structured_rev) >= 3 or used_back_words >= back_word_budget:
                    if p in front_page_indices:
                        break
                    continue
                p_text, p_words = _read_page(p)
                if not p_text or not p_words:
                    continue
                back_structured_rev.append((p + 1, p_text[:6000]))
                used_back_words += len(p_words)

            back_structured = list(reversed(back_structured_rev))
            doc_data["front_pages"] = front_structured
            doc_data["back_pages"] = back_structured
            doc_data["cip_blocks"] = extract_cip_candidates(front_structured + back_structured)

        log_step_success(
            "Extracting PDF text and bibliographic structure",
            f"Extracted {len(doc_data['flat_text'])} chars | Front pages: {len(doc_data['front_pages'])} | CIP blocks: {len(doc_data['cip_blocks'])}"
        )
    except Exception as e:
        log_step_error("Extracting PDF text and bibliographic structure", f"Error reading PDF '{file_path}': {e}")

    return doc_data


# ==============================================================================
# ROBUST LM STUDIO JSON TRANSPORT
# ==============================================================================

def _parse_json_object_from_llm(raw_content: str) -> Dict[str, Any]:
    """Parses a JSON dictionary from an LLM response, tolerating <think> blocks and markdown fences."""
    cleaned = clean_text_for_llm(raw_content).strip()

    # Remove reasoning/thinking blocks emitted by thinking models
    cleaned = re.sub(r"<think>.*?</think>", "", cleaned, flags=re.DOTALL | re.IGNORECASE).strip()
    if "<think>" in cleaned.lower() and "</think>" not in cleaned.lower():
        last_brace = cleaned.rfind("}")
        first_brace = cleaned.find("{")
        if first_brace != -1 and last_brace > first_brace:
            cleaned = cleaned[first_brace:last_brace + 1]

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
    brace_positions = [m.start() for m in re.finditer(r"\{", cleaned)]
    for pos in reversed(brace_positions):
        snippet = cleaned[pos:]
        try:
            obj, _ = decoder.raw_decode(snippet)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            sanitized_snippet = re.sub(r",\s*\}", "}", snippet)
            try:
                obj, _ = decoder.raw_decode(sanitized_snippet)
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue

    raise json.JSONDecodeError("Could not locate a valid JSON object in model response", cleaned, 0)


def invoke_llm_json(step_label: str, system_prompt: str, user_prompt: str) -> Optional[Dict[str, Any]]:
    """Executes a single dedicated JSON call against LM Studio with automatic retries."""
    if client is None:
        raise ConnectionError("LM Studio client is not initialized.")

    safe_sys = clean_text_for_llm(system_prompt)
    safe_input = clean_text_for_llm(user_prompt)
    content: Optional[str] = None
    last_api_error: Optional[Exception] = None

    for attempt in range(1, 4):
        content = None
        try:
            log_step(step_label, f"Attempt {attempt}/3")
            response: ChatResponse = client.chat(
                system_prompt=safe_sys,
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
                log_message(f"Empty response from LM Studio during '{step_label}' (attempt {attempt}/3). Retrying...")
                time.sleep(attempt)
        except Exception as api_err:
            last_api_error = api_err
            if attempt < 3:
                log_message(f"Transient LM Studio error during '{step_label}' (attempt {attempt}/3): {api_err}. Retrying...")
                time.sleep(attempt * 2)
            else:
                log_step_error(step_label, f"API Error: {api_err}")
                raise ConnectionError(f"API Error during {step_label}: {api_err}")

    if not content:
        log_step_error(
            step_label,
            f"Empty response content{f' ({last_api_error})' if last_api_error else ''}"
        )
        return None

    try:
        parsed = _parse_json_object_from_llm(content)
        log_step_success(step_label)
        return parsed
    except json.JSONDecodeError as e:
        log_step_error(step_label, f"Error decoding JSON from model response: {e}\nResponse was:\n{content}")
        return None


# ==============================================================================
# MECHANISM 1: DEDICATED AUTHOR IDENTIFICATION & CATALOGING NORMALIZATION
# ==============================================================================

_AUTHOR_NULL_TOKENS: Set[str] = {
    "", "empty", "none", "null", "n/a", "na", "unknown", "desconhecido",
    "autor desconhecido", "unknown author", "sem autor", "anônimo", "anonimo",
    "anonymous", "s.n.", "s/a", "vários autores", "varios autores", "various authors"
}

_HONORIFIC_PREFIX_REGEX = re.compile(
    r"^(?:(?:prof(?:essora?|a)?|dr|dra|doutor(?:a)?|ph\.?d|m\.?sc|me|ma|esp|"
    r"pe|padre|frei|dom|dona|sir|lord|lady|eng(?:enheir[oa])?|arq|adv|des(?:embargador(?:a)?)?|"
    r"min(?:istr[oa])?|sen(?:ador(?:a)?)?|dep(?:utad[oa])?|gen|cel|maj|cap|ten|sgt|"
    r"rev|mons|santo|santa|são|st)\.?\s+)+",
    re.IGNORECASE
)

_ROLE_ANNOTATION_REGEX = re.compile(
    r"\s*(?:\((?:org\.?|orgs\.?|organizadores?|organizador(?:a)?|coord\.?|coordenador(?:a)?|"
    r"ed\.?|eds\.?|editor(?:a)?|comp\.?|compilador(?:a)?|autor(?:a)?|adapta[cç][aã]o)\)|"
    r"\[(?:org\.?|coord\.?|ed\.?|et\s+al\.?)\]|"
    r"\bet\s+al\.?\b|\be\s+outros\b).*$",
    re.IGNORECASE
)

_LIFE_DATES_REGEX = re.compile(
    r",?\s*\(?\b\d{4}\s*[-–—]\s*(?:\d{4})?\)?\s*$"
)

_LOWERCASE_NAME_PARTICLES: Set[str] = {
    "de", "da", "do", "dos", "das", "e",
    "del", "della", "dei", "degli", "delle", "di", "du", "des",
    "van", "von", "zu", "zum", "zur", "ten", "ter", "y", "of", "the", "and"
}

_PORTUGUESE_PARTICLES: Set[str] = {"de", "da", "do", "dos", "das", "e"}

_KINSHIP_AGNOMES_MAP: Dict[str, str] = {
    "filho": "FILHO",
    "fº": "FILHO",
    "neto": "NETO",
    "netto": "NETTO",
    "sobrinho": "SOBRINHO",
    "sobº": "SOBRINHO",
    "júnior": "JÚNIOR",
    "junior": "JUNIOR",
    "jr": "JÚNIOR",
    "jr.": "JÚNIOR",
    "segundo": "SEGUNDO",
    "terceiro": "TERCEIRO",
}

_COMPOUND_SURNAME_PREFIXES: Set[str] = {
    "castelo", "castello", "espírito", "espirito", "santa", "santo", "são", "sao",
    "monte", "vila", "villa", "boa", "bom", "belo", "porto", "rio", "corte", "costa"
}

_CORPORATE_MINOR_WORDS: Set[str] = {
    "a", "as", "o", "os", "um", "uma", "uns", "umas",
    "de", "da", "do", "das", "dos", "em", "na", "no", "nas", "nos",
    "por", "pelo", "pela", "pelos", "pelas", "para", "com", "sem", "sob", "sobre",
    "entre", "ante", "até", "após", "contra", "desde", "perante", "e", "ou",
    "the", "of", "and", "for", "in", "on", "at", "to", "by", "with", "from", "or",
    "del", "de la", "las", "los", "el", "la", "y", "en", "con", "por",
    "du", "des", "le", "les", "et", "au", "aux", "sur", "dans", "pour"
}

_CORPORATE_INDICATOR_WORDS: Set[str] = {
    "ministério", "ministerio", "secretaria", "instituto", "organização", "organizacao",
    "organization", "organisation", "universidade", "university", "faculdade", "escola",
    "tribunal", "conselho", "comissão", "comissao", "commission", "committee", "agência",
    "agencia", "agency", "fundação", "fundacao", "foundation", "associação", "associacao",
    "association", "sociedade", "confederação", "confederacao", "federação", "federacao",
    "banco", "bank", "empresa", "companhia", "prefeitura", "governo", "estado", "município",
    "municipio", "câmara", "camara", "senado", "congresso", "assembléia", "assembleia",
    "departamento", "department", "center", "centre", "centro", "núcleo", "nucleo",
    "observatório", "observatorio", "programa", "projeto", "serviço", "servico",
    "ordem", "sindicato", "igreja", "world", "united", "nations", "national", "international"
}


def build_author_llm_context(doc_data: Dict[str, Any]) -> str:
    """Constructs the specialized bibliographic context for Call #1 (Author Identification)."""
    sections: List[str] = []

    if doc_data.get("cip_blocks"):
        sections.append(
            "=== [PRIORITY 1] DETECTED CATALOGING-IN-PUBLICATION (CIP / FICHA CATALOGRÁFICA) ===\n"
            + "\n\n---\n\n".join(doc_data["cip_blocks"])
        )

    if doc_data.get("front_pages"):
        front_rendered = "\n\n".join(
            f"--- [FRONT PAGE {p_num}] ---\n{p_txt}"
            for p_num, p_txt in doc_data["front_pages"]
        )
        sections.append(
            "=== [PRIORITY 2] OPENING PAGES WITH LINE BREAKS PRESERVED (COVER, TITLE PAGE, CREDITS, CAPTION HEADER) ===\n"
            + front_rendered
        )

    if doc_data.get("back_pages"):
        back_rendered = "\n\n".join(
            f"--- [CLOSING PAGE {p_num}] ---\n{p_txt}"
            for p_num, p_txt in doc_data["back_pages"]
        )
        sections.append(
            "=== [PRIORITY 3] CLOSING PAGES / COLOPHON / SIGNATURES (IGNORE CITED WORKS IN BIBLIOGRAPHY/REFERENCES!) ===\n"
            + back_rendered
        )

    if doc_data.get("pdf_meta_author"):
        sections.append(
            "=== [AUXILIARY LOW-TRUST HINT] EMBEDDED PDF /Author METADATA (USE ONLY IF CORROBORATED BY DOCUMENT) ===\n"
            + doc_data["pdf_meta_author"]
        )

    # Provide additional word-budgeted body samples so full names abbreviated on the cover can be expanded
    body_parts: List[str] = []
    if doc_data.get("start_excerpt"):
        body_parts.append(f"[START SAMPLE]\n{doc_data['start_excerpt'][:18000]}")
    if doc_data.get("middle_excerpt"):
        body_parts.append(f"[MIDDLE SAMPLE]\n{doc_data['middle_excerpt'][:10000]}")
    if doc_data.get("end_excerpt"):
        body_parts.append(f"[END SAMPLE - DO NOT EXTRACT CITED AUTHORS FROM BIBLIOGRAPHY]\n{doc_data['end_excerpt'][:10000]}")
    if body_parts:
        sections.append(
            "=== [SUPPLEMENTARY BODY SAMPLES FOR FULL-NAME EXPANSION & VERIFICATION] ===\n"
            + "\n\n".join(body_parts)
        )

    return "\n\n".join(sections).strip()


def _clean_raw_author_phrase(raw: str) -> str:
    """Strips labels, honorifics, role tags, footnote markers, and dates from a raw author string."""
    if not raw:
        return ""
    s = clean_text_for_llm(raw).strip().strip("\"'«»“”")
    s = re.sub(r"^(?:autor(?:a|es)?|author(?:s)?|por|by)\s*:\s*", "", s, flags=re.IGNORECASE).strip()
    s = _ROLE_ANNOTATION_REGEX.sub("", s).strip()
    s = _LIFE_DATES_REGEX.sub("", s).strip()
    # Strip trailing superscript digits or asterisks attached to names in academic headers (e.g., "João Silva¹*")
    s = re.sub(r"[\*†‡§¹²³⁴⁵⁶⁷⁸⁹⁰]+", "", s)
    s = re.sub(r"(?<=[A-Za-zÀ-ÿ])\d+\b", "", s)
    # If multiple authors were accidentally separated by ';' or ' / ', keep only the primary (first) author
    if ";" in s:
        s = s.split(";", 1)[0].strip()
    s = _HONORIFIC_PREFIX_REGEX.sub("", s).strip()
    # Also strip honorifics after comma in inverted strings ("SILVA, Prof. Dr. João")
    if "," in s:
        left, right = s.split(",", 1)
        right_clean = _HONORIFIC_PREFIX_REGEX.sub("", right.strip()).strip()
        right_clean = _LIFE_DATES_REGEX.sub("", right_clean).strip()
        s = f"{left.strip()}, {right_clean}" if right_clean else left.strip()
    s = re.sub(r"\s+", " ", s).strip(" ,;:-–—/")
    return s


def _format_given_name_word(word: str) -> str:
    """Formats a single token of a personal given name without abbreviating."""
    if not word:
        return ""
    low = word.lower()
    if low in _KINSHIP_AGNOMES_MAP:
        return _KINSHIP_AGNOMES_MAP[low].capitalize()
    if low in _LOWERCASE_NAME_PARTICLES:
        return low
    # Handle d'Ávila, l'Hôpital, O'Connor, McDonald, Jean-Paul
    if "-" in word:
        subparts = word.split("-")
        formatted_subs = [
            sp.lower() if sp.lower() in _LOWERCASE_NAME_PARTICLES else (sp[0].upper() + sp[1:].lower() if sp else "")
            for sp in subparts
        ]
        return "-".join(formatted_subs)
    apostrophe_match = re.match(r"^([dDlLoO]['’])([A-Za-zÀ-ÿ].*)$", word)
    if apostrophe_match:
        prefix, rest = apostrophe_match.groups()
        prefix_fmt = prefix.lower() if prefix[0].lower() in ("d", "l") else prefix.upper()
        return prefix_fmt + rest[0].upper() + rest[1:].lower()
    return word[0].upper() + word[1:].lower()


def _format_given_names_string(given: str) -> str:
    """Formats full given names + trailing particles cleanly (e.g. 'Joaquim Maria Machado de')."""
    tokens = given.strip().split()
    if not tokens:
        return ""
    out: List[str] = []
    for idx, tok in enumerate(tokens):
        low = tok.lower().rstrip(".")
        if low in ("jr", "junior", "júnior"):
            out.append("Júnior" if "ú" in tok.lower() or idx > 0 else "Junior")
            continue
        fmt = _format_given_name_word(tok)
        # First given name starts capitalized unless it's a pure particle alone
        if idx == 0 and fmt and low not in _LOWERCASE_NAME_PARTICLES:
            fmt = fmt[0].upper() + fmt[1:]
        out.append(fmt)
    return " ".join(out).strip()


def _format_corporate_name(corp_raw: str) -> str:
    """Formats a corporate/institutional author name in full direct order without acronyms."""
    s = _clean_raw_author_phrase(corp_raw)
    if not s:
        return ""
    # Remove trailing parenthetical or hyphenated acronym (e.g., "Organização Mundial da Saúde (OMS)" -> "Organização Mundial da Saúde")
    s = re.sub(r"\s*\([A-ZÀ-Ý0-9&/\-.]{2,14}\)\s*$", "", s).strip()
    if len(s.split()) >= 3:
        s = re.sub(r"\s+[-–—]\s+[A-ZÀ-Ý0-9&/\-.]{2,12}\s*$", "", s).strip()

    words = s.split()
    out: List[str] = []
    force_cap_next = True

    for idx, w in enumerate(words):
        clean_w = re.sub(r"[^A-Za-zÀ-ÿ0-9\-'.’]", "", w)
        low = clean_w.lower()

        if not force_cap_next and idx > 0 and low in _CORPORATE_MINOR_WORDS:
            fmt = w.lower()
        else:
            if "-" in w:
                parts = w.split("-")
                fmt = "-".join(
                    p.lower() if (i > 0 and p.lower() in _CORPORATE_MINOR_WORDS)
                    else (p[0].upper() + p[1:].lower() if p else "")
                    for i, p in enumerate(parts)
                )
            else:
                fmt = w[0].upper() + w[1:].lower() if w else ""

        out.append(fmt)
        force_cap_next = w.endswith(".") or w.endswith(":") or w in ("-", "–", "—")

    res = " ".join(out).strip(" ,;:-–—")
    return capitalize_first_letter(res)


def _looks_like_corporate_entity(name: str) -> bool:
    """Heuristic safeguard to detect institutions misclassified as personal names."""
    tokens = {re.sub(r"[^a-zA-ZÀ-ÿ]", "", t).lower() for t in name.split()}
    return bool(tokens & _CORPORATE_INDICATOR_WORDS)


def _split_direct_personal_name_to_catalog(direct_name: str) -> Tuple[str, str]:
    """
    Deterministically splits a full direct-order personal name into (ENTRY_SURNAME, given_names)
    following ABNT NBR 6023 / AACR2 rules without abbreviating any given names.
    """
    cleaned = _clean_raw_author_phrase(direct_name)
    if not cleaned:
        return "", ""

    if "," in cleaned:
        left, right = [p.strip() for p in cleaned.split(",", 1)]
        return left.upper(), _format_given_names_string(right)

    parts = cleaned.split()
    if len(parts) == 1:
        return parts[0].upper(), ""

    # Expand abbreviated kinship agnome at end
    last_low = parts[-1].lower().rstrip(".")
    if last_low in _KINSHIP_AGNOMES_MAP and len(parts) >= 3:
        agnome_upper = _KINSHIP_AGNOMES_MAP[last_low]
        prev_surname = parts[-2].upper()
        surname = f"{prev_surname} {agnome_upper}"
        given_tokens = parts[:-2]
    elif len(parts) >= 3 and parts[-2].lower() in _COMPOUND_SURNAME_PREFIXES:
        surname = f"{parts[-2].upper()} {parts[-1].upper()}"
        given_tokens = parts[:-2]
    else:
        surname = parts[-1].upper()
        given_tokens = parts[:-1]

    return surname, _format_given_names_string(" ".join(given_tokens))


def _has_abbreviated_initials(name_part: str) -> bool:
    """Checks whether a personal name string contains single-letter abbreviated initials (excluding particles like 'e')."""
    for tok in name_part.split():
        clean_tok = tok.strip(".,;()[]")
        if len(clean_tok) == 1 and clean_tok.isalpha() and clean_tok.lower() not in _LOWERCASE_NAME_PARTICLES:
            return True
    return False


def normalize_and_format_author(payload: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """
    Validates and normalizes the LLM output from Call #1 into an authoritative,
    unabbreviated cataloging entry (`SOBRENOME, Prenome` or full Corporate Body).
    """
    empty_res = {"catalog_author": "", "full_name_direct": "", "entity_type": "NONE"}
    if not payload or not isinstance(payload, dict):
        return empty_res

    entity_type = str(payload.get("entity_type") or "").strip().upper()
    raw_direct = _clean_raw_author_phrase(str(payload.get("full_name_direct") or ""))
    raw_surname = _clean_raw_author_phrase(str(payload.get("entry_surname") or ""))
    raw_given = _clean_raw_author_phrase(str(payload.get("given_names") or ""))
    raw_corp = _clean_raw_author_phrase(str(payload.get("corporate_full_name") or ""))
    raw_catalog = _clean_raw_author_phrase(str(payload.get("catalog_author") or ""))

    for candidate in (raw_direct, raw_corp, raw_catalog):
        if candidate.lower() in _AUTHOR_NULL_TOKENS:
            if candidate == raw_direct:
                raw_direct = ""
            if candidate == raw_corp:
                raw_corp = ""
            if candidate == raw_catalog:
                raw_catalog = ""
    if raw_surname.lower() in _AUTHOR_NULL_TOKENS:
        raw_surname = ""
    if raw_given.lower() in _AUTHOR_NULL_TOKENS:
        raw_given = ""

    if entity_type == "NONE" or (not raw_direct and not raw_surname and not raw_corp and not raw_catalog):
        return empty_res

    # Safeguard: check if corporate entity was tagged as PERSON
    probe_text = raw_corp or raw_direct or raw_catalog
    if entity_type == "CORPORATE" or (entity_type != "PERSON" and raw_corp) or _looks_like_corporate_entity(probe_text):
        corp_source = raw_corp or raw_direct or raw_catalog
        # If LLM inverted a corporate body ("SAÚDE, Ministério da"), un-invert it
        if "," in corp_source:
            left_c, right_c = [x.strip() for x in corp_source.split(",", 1)]
            if _looks_like_corporate_entity(right_c):
                corp_source = f"{right_c} {left_c}"
        formatted_corp = _format_corporate_name(corp_source)
        if not formatted_corp or formatted_corp.lower() in _AUTHOR_NULL_TOKENS:
            return empty_res
        return {
            "catalog_author": formatted_corp,
            "full_name_direct": formatted_corp,
            "entity_type": "CORPORATE",
        }

    # Personal author handling ("PERSON")
    surname_clean = raw_surname.strip(" ,")
    given_clean = raw_given.strip(" ,")

    if surname_clean and "," in surname_clean and not given_clean:
        surname_clean, given_clean = [p.strip() for p in surname_clean.split(",", 1)]

    if not surname_clean:
        source_for_split = raw_catalog if ("," in raw_catalog) else (raw_direct or raw_catalog)
        surname_clean, given_clean = _split_direct_personal_name_to_catalog(source_for_split)
    else:
        # Fix accidental Portuguese leading particle in entry_surname (e.g. "DE ASSIS" -> "ASSIS" + trailing "de")
        s_tokens = surname_clean.split()
        if len(s_tokens) >= 2 and s_tokens[0].lower() in _PORTUGUESE_PARTICLES and not (
            s_tokens[0].lower() == "da" and s_tokens[1].lower() == "vinci"
        ):
            moved_particle = s_tokens[0].lower()
            surname_clean = " ".join(s_tokens[1:])
            if given_clean and not given_clean.lower().endswith(f" {moved_particle}"):
                given_clean = f"{given_clean} {moved_particle}"

        # Fix kinship agnome left at the end of given_names instead of entry_surname
        g_tokens = given_clean.split()
        if surname_clean.lower().rstrip(".") in _KINSHIP_AGNOMES_MAP and g_tokens:
            agnome_norm = _KINSHIP_AGNOMES_MAP[surname_clean.lower().rstrip(".")]
            # Pull the actual surname from the end of g_tokens
            while g_tokens and g_tokens[-1].lower() in _PORTUGUESE_PARTICLES:
                g_tokens.pop()
            if g_tokens:
                real_last = g_tokens.pop().upper()
                surname_clean = f"{real_last} {agnome_norm}"
                given_clean = " ".join(g_tokens)

        surname_clean = surname_clean.upper()
        # Recover unabbreviated given names from full_name_direct if given_clean still contains initials
        if given_clean and _has_abbreviated_initials(given_clean) and raw_direct and not _has_abbreviated_initials(raw_direct):
            alt_surname, alt_given = _split_direct_personal_name_to_catalog(raw_direct)
            if alt_given and not _has_abbreviated_initials(alt_given):
                if alt_surname == surname_clean:
                    given_clean = alt_given
                elif raw_direct.upper().endswith(surname_clean):
                    prefix_part = raw_direct[:len(raw_direct) - len(surname_clean)].strip(" ,")
                    if prefix_part:
                        given_clean = prefix_part
        given_clean = _format_given_names_string(given_clean)

    if not surname_clean or surname_clean.lower() in _AUTHOR_NULL_TOKENS:
        return empty_res

    catalog_entry = f"{surname_clean}, {given_clean}" if given_clean else surname_clean
    direct_reconstructed = raw_direct if raw_direct else (f"{given_clean} {surname_clean.title()}".strip())

    return {
        "catalog_author": catalog_entry,
        "full_name_direct": direct_reconstructed,
        "entity_type": "PERSON",
    }


def identify_author_via_llm(doc_data: Dict[str, Any]) -> Dict[str, str]:
    """
    Mechanism 1 (LLM Call #1): Dedicated primary author identification and
    AACR2 / RDA / ABNT NBR 6023 main-entry formatting without abbreviations.
    """
    log_step("Mechanism 1 - Identifying Author via LLM")
    author_context = build_author_llm_context(doc_data)
    prompt = (
        f"{AUTHOR_EXTRACTION_RULES}\n\n"
        f"### DOCUMENT BIBLIOGRAPHIC EVIDENCE ###\n{author_context}"
    )
    payload = invoke_llm_json("LLM Call 1/2 (Author Mechanism)", AUTHOR_SYSTEM_PROMPT, prompt)
    author_info = normalize_and_format_author(payload)
    log_step_success(
        "Mechanism 1 - Identifying Author via LLM",
        f"Author: '{author_info['catalog_author'] or 'EMPTY'}' (Type: {author_info['entity_type']})"
    )
    return author_info


# ==============================================================================
# MECHANISM 2: DEDICATED TITLE PROPER IDENTIFICATION & CATALOGING NORMALIZATION
# ==============================================================================

_TITLE_NULL_TOKENS: Set[str] = {
    "", "empty", "none", "null", "n/a", "na", "untitled", "no title",
    "sem título", "sem titulo"
}

_ROMAN_NUMERAL_REGEX = re.compile(
    r"^(?:M{0,3})(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})$",
    re.IGNORECASE
)

_ROMAN_CONTEXT_TRIGGERS: Set[str] = {
    "século", "seculo", "séc", "century", "siglo", "siècle",
    "volume", "vol", "tomo", "parte", "part", "livro", "book",
    "capítulo", "capitulo", "chapter", "título", "titulo", "seção", "secao",
    "anexo", "ato", "cena", "fase", "etapa", "nível", "nivel", "grau",
    "dom", "joão", "joao", "pedro", "paulo", "bento", "pio", "luís", "luis",
    "carlos", "henrique", "felipe", "afonso", "leão", "leao", "gregório", "gregorio",
    "guerra", "república", "republica", "império", "imperio", "reinado", "concílio", "concilio"
}

_TITLE_MINOR_WORDS: Set[str] = {
    "a", "o", "os", "as", "um", "uma", "uns", "umas",
    "e", "ou", "mas", "nem",
    "de", "da", "do", "das", "dos", "d",
    "em", "na", "no", "nas", "nos",
    "por", "pelo", "pela", "pelos", "pelas",
    "para", "pra", "com", "sem", "sob", "sobre", "entre", "ante", "até", "após", "contra", "desde", "perante",
    "à", "às", "ao", "aos",
    "the", "a", "an", "of", "and", "or", "nor", "but", "in", "on", "at", "to", "for", "by", "with", "from", "into", "onto",
    "del", "al", "el", "la", "las", "los", "y", "o", "u", "en", "con",
    "du", "des", "le", "les", "et", "ou", "au", "aux", "dans", "sur", "pour", "par", "avec", "sans"
}


def build_title_llm_context(doc_data: Dict[str, Any], author_info: Dict[str, str]) -> str:
    """Constructs the specialized bibliographic context for Call #2 (Title Proper Identification)."""
    sections: List[str] = []

    cat_author = author_info.get("catalog_author", "")
    dir_author = author_info.get("full_name_direct", "")
    if cat_author:
        excl_line = f"Catalog Main Entry: {cat_author}"
        if dir_author and dir_author != cat_author:
            excl_line += f" | Direct Form: {dir_author}"
        sections.append(
            "=== [BIBLIOGRAPHIC EXCLUSION CONSTRAINT - ALREADY IDENTIFIED AUTHOR (DO NOT INCLUDE IN TITLE!)] ===\n"
            + excl_line
        )

    if doc_data.get("cip_blocks"):
        sections.append(
            "=== [PRIORITY 1] DETECTED CATALOGING-IN-PUBLICATION (CIP / FICHA CATALOGRÁFICA - TITLE PROPER IS BEFORE ':' OR '/') ===\n"
            + "\n\n---\n\n".join(doc_data["cip_blocks"])
        )

    if doc_data.get("front_pages"):
        front_rendered = "\n\n".join(
            f"--- [FRONT PAGE {p_num}] ---\n{p_txt}"
            for p_num, p_txt in doc_data["front_pages"]
        )
        sections.append(
            "=== [PRIORITY 2] OPENING PAGES WITH LINE BREAKS PRESERVED (TITLE PAGE, HALF-TITLE, COVER, CAPTION HEADER) ===\n"
            + front_rendered
        )

    if doc_data.get("pdf_meta_title"):
        sections.append(
            "=== [AUXILIARY LOW-TRUST HINT] EMBEDDED PDF /Title METADATA (USE ONLY IF CONFIRMED BY TITLE PAGE) ===\n"
            + doc_data["pdf_meta_title"]
        )

    content_samples: List[str] = []
    if doc_data.get("start_excerpt"):
        content_samples.append(f"[OPENING CONTENT SAMPLE]\n{doc_data['start_excerpt'][:18000]}")
    if doc_data.get("middle_excerpt"):
        content_samples.append(f"[MIDDLE CONTENT SAMPLE]\n{doc_data['middle_excerpt'][:12000]}")
    if doc_data.get("end_excerpt"):
        content_samples.append(f"[CLOSING CONTENT SAMPLE]\n{doc_data['end_excerpt'][:10000]}")
    if content_samples:
        sections.append(
            "=== [DOCUMENT CONTENT SAMPLES (FOR RUNNING-HEADER CONFIRMATION OR DEVISED CATALOGING TITLE IF UNTITLED)] ===\n"
            + "\n\n".join(content_samples)
        )

    return "\n\n".join(sections).strip()


def _is_valid_roman_token(clean_alpha: str, prev_word_lower: str, was_originally_upper: bool, whole_was_upper: bool) -> bool:
    """Determines whether a token should be preserved in uppercase as a Roman numeral."""
    if not clean_alpha or len(clean_alpha) > 7:
        return False
    if not _ROMAN_NUMERAL_REGEX.fullmatch(clean_alpha):
        return False
    up = clean_alpha.upper()
    if prev_word_lower in _ROMAN_CONTEXT_TRIGGERS:
        return True
    # Multi-character unambiguous Roman numerals originally written in ALL CAPS in mixed-case text
    if not whole_was_upper and was_originally_upper and len(up) >= 2 and up not in {"DI", "VI", "LI", "MI", "XI"}:
        return True
    return False


def format_catalog_title(text: str, nlp_model: Any) -> str:
    """
    Formats the work's Main Title in language-aware Title Case without any abbreviations,
    preserving acronyms, Roman numerals, and hyphenated compounds.
    """
    try:
        log_step("Formatting catalog title")
        if not text or text.strip().lower() in _TITLE_NULL_TOKENS:
            log_step_success("Formatting catalog title", "Empty title")
            return ""

        original_text = re.sub(r"\s+", " ", text).strip()
        whole_was_upper = original_text.isupper()
        working_text = original_text.lower() if whole_was_upper else original_text

        tokens = re.findall(r"\S+|\s+", working_text)
        orig_tokens = re.findall(r"\S+|\s+", original_text)

        pos_by_word_idx: Dict[int, str] = {}
        if nlp_model is not None:
            try:
                doc = nlp_model(working_text)
                # Map character offset -> token POS
                offset_pos: Dict[int, str] = {tok.idx: tok.pos_ for tok in doc}
                cursor = 0
                for idx, piece in enumerate(tokens):
                    if not piece.isspace() and cursor in offset_pos:
                        pos_by_word_idx[idx] = offset_pos[cursor]
                    cursor += len(piece)
            except Exception:
                pos_by_word_idx = {}

        out_parts: List[str] = []
        prev_alpha_lower = ""
        first_word_seen = False

        for idx, tok in enumerate(tokens):
            if tok.isspace():
                out_parts.append(" ")
                continue

            orig_tok = orig_tokens[idx] if idx < len(orig_tokens) else tok
            m = re.match(r"^([^A-Za-zÀ-ÿ0-9]*)(.*?)([^A-Za-zÀ-ÿ0-9]*)$", tok)
            o_m = re.match(r"^([^A-Za-zÀ-ÿ0-9]*)(.*?)([^A-Za-zÀ-ÿ0-9]*)$", orig_tok)
            lead_punct, core, trail_punct = m.groups() if m else ("", tok, "")
            _, orig_core, _ = o_m.groups() if o_m else ("", orig_tok, "")

            clean_alpha = re.sub(r"[^A-Za-zÀ-ÿ]", "", core)
            orig_alpha = re.sub(r"[^A-Za-zÀ-ÿ]", "", orig_core)
            low_alpha = clean_alpha.lower()

            if not clean_alpha:
                out_parts.append(tok)
                continue

            is_first = not first_word_seen
            first_word_seen = True

            # 1. Check Roman numerals
            if _is_valid_roman_token(clean_alpha, prev_alpha_lower, orig_alpha.isupper(), whole_was_upper):
                fmt_core = core.upper()
            # 2. Preserve genuine acronyms (2-6 uppercase letters in mixed-case input, not minor words)
            elif (
                not whole_was_upper
                and orig_alpha.isupper()
                and 2 <= len(orig_alpha) <= 6
                and low_alpha not in _TITLE_MINOR_WORDS
            ):
                fmt_core = orig_core
            # 3. Hyphenated words (e.g., Pós-Graduação, Estado-Membro, Dia-a-Dia)
            elif "-" in core:
                h_parts = core.split("-")
                oh_parts = orig_core.split("-") if "-" in orig_core else h_parts
                fmt_h: List[str] = []
                for h_i, hp in enumerate(h_parts):
                    hp_low = hp.lower()
                    ohp = oh_parts[h_i] if h_i < len(oh_parts) else hp
                    if not whole_was_upper and ohp.isupper() and 2 <= len(ohp) <= 6 and hp_low not in _TITLE_MINOR_WORDS:
                        fmt_h.append(ohp)
                    elif (h_i == 0 and is_first) or hp_low not in _TITLE_MINOR_WORDS:
                        fmt_h.append(hp[0].upper() + hp[1:].lower() if hp else "")
                    else:
                        fmt_h.append(hp_low)
                fmt_core = "-".join(fmt_h)
            # 4. Apostrophe contractions (d'Água, l'État)
            elif re.match(r"^[dDlL]['’][A-Za-zÀ-ÿ]", core):
                ap_m = re.match(r"^([dDlL]['’])(.*)$", core)
                if ap_m:
                    p1, p2 = ap_m.groups()
                    p1_fmt = p1[0].upper() + p1[1:] if is_first else p1.lower()
                    p2_fmt = p2[0].upper() + p2[1:].lower() if p2 else ""
                    fmt_core = p1_fmt + p2_fmt
                else:
                    fmt_core = core.capitalize()
            # 5. Standard minor vs content words (combining deterministic minor-word set + spaCy POS)
            else:
                pos_tag = pos_by_word_idx.get(idx, "")
                if is_first:
                    fmt_core = core[0].upper() + core[1:].lower()
                elif low_alpha in _TITLE_MINOR_WORDS:
                    fmt_core = core.lower()
                elif pos_tag in ("ADP", "DET", "CCONJ", "SCONJ", "PART") and len(low_alpha) <= 5:
                    fmt_core = core.lower()
                else:
                    fmt_core = core[0].upper() + core[1:].lower()

            out_parts.append(f"{lead_punct}{fmt_core}{trail_punct}")
            prev_alpha_lower = low_alpha

        res = "".join(out_parts).strip()
        res = capitalize_first_letter(res)
        log_step_success("Formatting catalog title", f"Result: {res}")
        return res
    except Exception as e:
        log_step_error("Formatting catalog title", str(e))
        return capitalize_first_letter(text) if text else ""


def _norm_bib_compare(value: str) -> str:
    """Normalizes a bibliographic string (lowercase, accent-free, alphanumeric) for disjointness checks."""
    if not value:
        return ""
    nfd = unicodedata.normalize("NFD", str(value))
    no_acc = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    alnum = re.sub(r"[^a-z0-9\s]", " ", no_acc.lower())
    return re.sub(r"\s+", " ", alnum).strip()


def _author_comparison_variants(catalog_author: str, direct_author: str = "") -> Set[str]:
    """Builds normalized comparison representations for an author (both inverted and direct orders)."""
    variants: Set[str] = set()
    for raw in (catalog_author, direct_author):
        norm = _norm_bib_compare(raw)
        if norm:
            variants.add(norm)
    if catalog_author and "," in catalog_author:
        left, right = [p.strip() for p in catalog_author.split(",", 1)]
        if left and right:
            reconstructed = _norm_bib_compare(f"{right} {left}")
            if reconstructed:
                variants.add(reconstructed)
    return variants


def is_equivalent_to_author(candidate: str, catalog_author: str, direct_author: str = "") -> bool:
    """Returns True if candidate is bibliographically identical to the Author (Title/Edition != Author)."""
    cand_norm = _norm_bib_compare(candidate)
    if not cand_norm:
        return False
    cand_counter = Counter(cand_norm.split())
    for auth_norm in _author_comparison_variants(catalog_author, direct_author):
        if cand_norm == auth_norm:
            return True
        if len(auth_norm) >= 4 and cand_counter == Counter(auth_norm.split()):
            return True
    return False


def is_equivalent_bibliographic_text(a: str, b: str) -> bool:
    """Returns True if two bibliographic strings normalize to the same text."""
    na = _norm_bib_compare(a)
    nb = _norm_bib_compare(b)
    return bool(na and nb and na == nb)


def _clean_single_title_candidate(
    raw_candidate: str,
    subtitle_excl: str,
    author_info: Dict[str, str],
) -> str:
    """Cleans labels, responsibility statements, subtitles, and leaked author names from a title candidate."""
    t = clean_text_for_llm(raw_candidate).strip().strip("\"'«»“”")
    t = re.sub(r"^(?:t[íi]tulo(?:\s+principal|\s+da\s+obra)?|main\s+title|title)\s*:\s*", "", t, flags=re.IGNORECASE).strip()
    t = re.sub(r"\.pdf$", "", t, flags=re.IGNORECASE).strip()

    if " / " in t:
        t = t.split(" / ", 1)[0].strip()

    if subtitle_excl and subtitle_excl.lower() not in _TITLE_NULL_TOKENS:
        sub_escaped = re.escape(subtitle_excl.strip().strip("\"'«»“”"))
        t = re.sub(rf"\s*[:\-–—;]\s*{sub_escaped}\s*$", "", t, flags=re.IGNORECASE).strip()

    colon_split = re.split(r"(?<!\d)\s*:\s*(?!\d)", t, maxsplit=1)
    if len(colon_split) == 2 and len(colon_split[0].strip()) >= 2:
        # If the part before ':' is literally the Author name, take the part after ':' as the actual title!
        if is_equivalent_to_author(
            colon_split[0].strip(),
            author_info.get("catalog_author", ""),
            author_info.get("full_name_direct", ""),
        ):
            t = re.split(r"(?<!\d)\s*:\s*(?!\d)", colon_split[1].strip(), maxsplit=1)[0].strip()
        else:
            t = colon_split[0].strip()

    for auth_variant in (author_info.get("catalog_author", ""), author_info.get("full_name_direct", "")):
        av = auth_variant.strip()
        if not av:
            continue
        av_esc = re.escape(av)
        t = re.sub(rf"^{av_esc}\s*(?:~|[-–—])\s*", "", t, flags=re.IGNORECASE).strip()
        t = re.sub(rf"\s*(?:~|[-–—])\s*{av_esc}$", "", t, flags=re.IGNORECASE).strip()

    t = re.sub(
        r"\s*\((?:\d+\s*[ªºa-z]{0,2}\s*ed(?:i[cç][aã]o|\.?)|edi[cç][aã]o\s+revista[^)]*|revised\s+edition)\)\s*$",
        "",
        t,
        flags=re.IGNORECASE,
    ).strip()

    return re.sub(r"\s+", " ", t).strip(" ,;:-–—/~")


def normalize_and_format_title(
    payload: Optional[Dict[str, Any]],
    author_info: Dict[str, str],
    nlp_model: Any,
) -> str:
    """
    Validates and normalizes the LLM output from Call #2 into the pure,
    unabbreviated Main Title (Title Proper) of the work, enforcing `Title != Author`.
    """
    if not payload or not isinstance(payload, dict):
        return ""

    cat_author = author_info.get("catalog_author", "")
    dir_author = author_info.get("full_name_direct", "")

    raw_title = str(payload.get("main_title") or "").strip()
    raw_full = str(payload.get("raw_full_heading") or "").strip()
    subtitle_excl = str(payload.get("subtitle_excluded") or "").strip()

    candidates: List[Tuple[str, str]] = []
    if raw_title and raw_title.lower() not in _TITLE_NULL_TOKENS:
        candidates.append((raw_title, subtitle_excl))
    if raw_full and raw_full.lower() not in _TITLE_NULL_TOKENS and raw_full != raw_title:
        candidates.append((raw_full, subtitle_excl))
    # Fallback if LLM mistakenly put Author in main_title and the real title in subtitle_excluded
    if subtitle_excl and subtitle_excl.lower() not in _TITLE_NULL_TOKENS:
        candidates.append((subtitle_excl, ""))

    for cand_raw, sub_to_strip in candidates:
        cleaned = _clean_single_title_candidate(cand_raw, sub_to_strip, author_info)
        if not cleaned or cleaned.lower() in _TITLE_NULL_TOKENS:
            continue
        if is_equivalent_to_author(cleaned, cat_author, dir_author):
            log_message(f"Rejected title candidate '{cleaned}' because Title must differ from Author ('{cat_author}').")
            continue
        formatted = format_catalog_title(cleaned, nlp_model)
        if formatted and not is_equivalent_to_author(formatted, cat_author, dir_author):
            return formatted

    return ""


def identify_title_via_llm(doc_data: Dict[str, Any], author_info: Dict[str, str], nlp_model: Any) -> str:
    """
    Mechanism 2 (LLM Call #2): Dedicated Main Title (Title Proper) identification
    following ISBD / AACR2 / RDA / ABNT NBR 6023 without abbreviations and enforcing `Title != Author`.
    """
    log_step("Mechanism 2 - Identifying Title Proper via LLM")
    title_context = build_title_llm_context(doc_data, author_info)
    prompt = (
        f"{TITLE_EXTRACTION_RULES}\n\n"
        f"### DOCUMENT BIBLIOGRAPHIC EVIDENCE ###\n{title_context}"
    )
    payload = invoke_llm_json("LLM Call 2/2 (Title Mechanism)", TITLE_SYSTEM_PROMPT, prompt)
    formatted_title = normalize_and_format_title(payload, author_info, nlp_model)

    cat_author = author_info.get("catalog_author", "")
    if not formatted_title and cat_author:
        log_message("Title missing or collided with Author; running corrective Title Proper re-query (Title != Author)...")
        corrective_prompt = (
            f"{TITLE_EXTRACTION_RULES}\n\n"
            f"### CRITICAL CORRECTION NOTICE ###\n"
            f"The Main Title MUST NOT be empty and MUST BE STRICTLY DIFFERENT from the Author "
            f"('{cat_author}'). Extract the actual title of the work or devise a concise descriptive "
            f"cataloging title (AACR2 1.1B7 / RDA 2.3.2.11) summarizing the document's content in its "
            f"original language without abbreviations.\n\n"
            f"### DOCUMENT BIBLIOGRAPHIC EVIDENCE ###\n{title_context}"
        )
        retry_payload = invoke_llm_json("LLM Call 2/2 Retry (Title != Author)", TITLE_SYSTEM_PROMPT, corrective_prompt)
        formatted_title = normalize_and_format_title(retry_payload, author_info, nlp_model)

    log_step_success(
        "Mechanism 2 - Identifying Title Proper via LLM",
        f"Title: '{formatted_title or 'EMPTY'}'"
    )
    return formatted_title


# ==============================================================================
# MECHANISM 3: DEDICATED EDITION IDENTIFICATION ON COLLISION (ISBD AREA 2 / AACR2)
# ==============================================================================

_EDITION_NULL_TOKENS: Set[str] = {
    "", "empty", "none", "null", "n/a", "na", "unknown", "desconhecida",
    "desconhecido", "sem edição", "sem edicao", "não informada", "nao informada",
    "não consta", "nao consta", "s.ed.", "no edition"
}

_EDITION_LINE_CUE_REGEX = re.compile(
    r"(?:"
    r"\bedi[cç][aã]o\b|\bedition\b|\bedici[oó]n\b|\b[eé]dition\b|\bauflage\b|\bedizione\b|"
    r"\b\d+\s*[ªº°.]\s*ed\.?\b|\b\d+(?:st|nd|rd|th)\s+(?:rev\.?\s+)?ed(?:ition|\.)?\b|"
    r"\bvers[aã]o\b|\bversion\b|\brevisada\b|\brevista\s+e\s+(?:ampliada|atualizada)\b|"
    r"\brevised\s+and\s+(?:expanded|updated)\b"
    r")",
    re.IGNORECASE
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
    re.IGNORECASE
)

_PURE_VOLUME_OR_REPRINT_REGEX = re.compile(
    r"^(?:"
    r"(?:vol(?:ume)?|tomo|parte|part|livro|book|fasc[íi]culo|issue|n[úu]mero|no\.?|n\.?)\s*[\dIVXLCDM]+|"
    r"(?:\d+\s*[ªº°a-z]{0,2}\s*)?(?:reimpress[aã]o|tiragem|impress[aã]o|printing|impression|reprint)\b.*"
    r")$",
    re.IGNORECASE
)

_EDITION_MINOR_WORDS: Set[str] = {
    "e", "ou", "de", "da", "do", "das", "dos", "em", "na", "no", "para", "por", "com", "a", "o",
    "and", "or", "of", "in", "on", "for", "by", "with", "to", "the",
    "y", "o", "del", "la", "el", "en", "con",
    "et", "ou", "du", "des", "la", "le", "en", "avec"
}


def extract_edition_candidate_lines(doc_data: Dict[str, Any]) -> List[str]:
    """Scans front and closing pages for lines containing bibliographic edition statements."""
    matches: List[str] = []
    seen: Set[str] = set()
    all_pages: List[Tuple[int, str]] = list(doc_data.get("front_pages") or []) + list(doc_data.get("back_pages") or [])

    for page_num, page_text in all_pages:
        if not page_text:
            continue
        lines = page_text.split("\n")
        for idx, line in enumerate(lines):
            if _EDITION_LINE_CUE_REGEX.search(line):
                start_i = max(0, idx - 1)
                end_i = min(len(lines), idx + 2)
                snippet = f"[Page {page_num}] " + " | ".join(lines[start_i:end_i])
                sig = snippet.lower()[:220]
                if sig not in seen:
                    seen.add(sig)
                    matches.append(snippet[:450])
                if len(matches) >= 20:
                    return matches
    return matches


def build_edition_llm_context(
    doc_data: Dict[str, Any],
    known_author: str,
    known_title: str,
    raw_author_direct: str = "",
) -> str:
    """Constructs the specialized bibliographic context for Mechanism 3 (Edition Identification)."""
    sections: List[str] = []

    constraints: List[str] = []
    if known_author:
        auth_desc = known_author
        if raw_author_direct and raw_author_direct != known_author:
            auth_desc += f" / {raw_author_direct}"
        constraints.append(f"- Author (FORBIDDEN as Edition): {auth_desc}")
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

    edition_lines = extract_edition_candidate_lines(doc_data)
    if edition_lines:
        sections.append(
            "=== [HIGH-SIGNAL EDITION CANDIDATE LINES DETECTED IN FRONT/BACK MATTER] ===\n"
            + "\n".join(edition_lines)
        )

    if doc_data.get("front_pages"):
        front_rendered = "\n\n".join(
            f"--- [FRONT PAGE {p_num}] ---\n{p_txt}"
            for p_num, p_txt in doc_data["front_pages"]
        )
        sections.append(
            "=== [PRIORITY 2] OPENING PAGES WITH LINE BREAKS (TITLE PAGE, COPYRIGHT/EXPEDIENTE, COVER, PREFACE) ===\n"
            + front_rendered
        )

    if doc_data.get("back_pages"):
        back_rendered = "\n\n".join(
            f"--- [CLOSING PAGE {p_num}] ---\n{p_txt}"
            for p_num, p_txt in doc_data["back_pages"]
        )
        sections.append(
            "=== [PRIORITY 3] CLOSING PAGES / COLOPHON ===\n"
            + back_rendered
        )

    if doc_data.get("start_excerpt"):
        sections.append(
            "=== [OPENING TEXT EXCERPT] ===\n"
            + doc_data["start_excerpt"][:12000]
        )

    return "\n\n".join(sections).strip()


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
        # Portuguese / Spanish CIP expansions (e.g. "3. ed. rev. e ampl." -> "3ª Edição Revista e Ampliada")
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
    tokens = ed_text.split()
    out: List[str] = []
    for idx, tok in enumerate(tokens):
        # Ordinal numerals like 1ª, 2ª, 3º, 1st, 2nd, 3rd, 4th, 2e, v2.0
        ord_m = re.fullmatch(r"(\d+)([ªº°]|st|nd|rd|th|e|er|ère)", tok, flags=re.IGNORECASE)
        if ord_m:
            num_part, suf_part = ord_m.groups()
            suf_norm = "ª" if suf_part in ("º", "°") else suf_part.lower()
            out.append(f"{num_part}{suf_norm}")
            continue
        if re.fullmatch(r"v?\d+(?:\.\d+)+[a-z]?", tok, flags=re.IGNORECASE):
            out.append(tok)
            continue

        clean_w = re.sub(r"[^A-Za-zÀ-ÿ]", "", tok)
        low_w = clean_w.lower()
        if idx > 0 and low_w in _EDITION_MINOR_WORDS:
            out.append(tok.lower())
        elif "-" in tok:
            out.append("-".join(
                p.lower() if (i > 0 and p.lower() in _EDITION_MINOR_WORDS) else (p[0].upper() + p[1:].lower() if p else "")
                for i, p in enumerate(tok.split("-"))
            ))
        else:
            out.append(tok[0].upper() + tok[1:].lower() if tok else "")

    res = " ".join(out).strip()
    return capitalize_first_letter(res)


def normalize_and_format_edition(
    payload: Optional[Dict[str, Any]],
    known_author: str = "",
    known_title: str = "",
    raw_author_direct: str = "",
) -> str:
    """
    Validates and normalizes the LLM output from Mechanism 3 into a canonical,
    unabbreviated cataloging edition statement, enforcing `Edition != Author` and `Edition != Title`.
    Returns `""` when no valid edition exists (`EMPTY`).
    """
    if not payload or not isinstance(payload, dict):
        return ""

    if payload.get("edition_found") is False:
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

    # Strip trailing reprint / impression mentions (", 4ª reimpressão", " - 3rd printing")
    s = re.sub(
        r"\s*(?:,|;|/|\s[-–—]\s)\s*(?:\d+\s*[ªº°a-z]{0,2}\s*)?(?:reimpress[aã]o|tiragem|printing|impression|reprint)\b.*$",
        "",
        s,
        flags=re.IGNORECASE,
    ).strip()

    # Strip leaked Author or Title prefixes/suffixes
    for forbidden in (known_author, raw_author_direct, known_title):
        fb = (forbidden or "").strip()
        if not fb:
            continue
        fb_esc = re.escape(fb)
        s = re.sub(rf"^{fb_esc}\s*(?:~|[:\-–—,;])\s*", "", s, flags=re.IGNORECASE).strip()
        s = re.sub(rf"\s*(?:~|[:\-–—,;])\s*{fb_esc}$", "", s, flags=re.IGNORECASE).strip()

    # If candidate is bare ordinal like "2ª" or "2nd" and raw_stmt mentions edition, attach Edição/Edition
    if re.fullmatch(r"\d+\s*[ªº°]", s):
        s = f"{re.sub(r'[º°]', 'ª', s.replace(' ', ''))} Edição"
    elif re.fullmatch(r"\d+(?:st|nd|rd|th)", s, flags=re.IGNORECASE):
        s = f"{s.lower()} Edition"

    s = _expand_edition_abbreviations(s)
    s = s.strip(" ()[]\"'.,;:-–—/~")

    if not s or s.lower() in _EDITION_NULL_TOKENS:
        return ""
    # Reject bare 4-digit year
    if re.fullmatch(r"\d{4}", s):
        return ""
    # Reject pure volume/issue/reprint designations
    if _PURE_VOLUME_OR_REPRINT_REGEX.fullmatch(s):
        return ""
    # Require genuine edition / version / revision semantic marker
    if not _EDITION_SEMANTIC_VALIDATOR_REGEX.search(s):
        return ""

    # Enforce strict bibliographic disjointness: Edition != Author and Edition != Title
    if is_equivalent_to_author(s, known_author, raw_author_direct):
        log_message(f"Rejected edition '{s}' because Edition must differ from Author ('{known_author}').")
        return ""
    if known_title and is_equivalent_bibliographic_text(s, known_title):
        log_message(f"Rejected edition '{s}' because Edition must differ from Title ('{known_title}').")
        return ""

    formatted = _format_edition_case(s)
    if is_equivalent_to_author(formatted, known_author, raw_author_direct):
        return ""
    if known_title and is_equivalent_bibliographic_text(formatted, known_title):
        return ""

    return formatted


def identify_edition_via_llm(
    doc_data: Dict[str, Any],
    known_author: str,
    known_title: str,
    raw_author_direct: str = "",
    target_label: str = "incoming PDF",
) -> str:
    """
    Mechanism 3 (Collision-Triggered LLM Call): Dedicated Edition identification
    following ISBD Area 2 / AACR2 1.2 / RDA 2.5 / ABNT NBR 6023, enforcing
    `Edition != Author` and `Edition != Title`. Returns `""` if `EMPTY`.
    """
    log_step("Mechanism 3 - Identifying Edition via LLM", f"Inspecting {target_label}")
    edition_context = build_edition_llm_context(doc_data, known_author, known_title, raw_author_direct)
    prompt = (
        f"{EDITION_EXTRACTION_RULES}\n\n"
        f"### DOCUMENT BIBLIOGRAPHIC EVIDENCE ({target_label.upper()}) ###\n{edition_context}"
    )
    payload = invoke_llm_json(f"LLM Edition Call ({target_label})", EDITION_SYSTEM_PROMPT, prompt)
    formatted_edition = normalize_and_format_edition(payload, known_author, known_title, raw_author_direct)
    log_step_success(
        "Mechanism 3 - Identifying Edition via LLM",
        f"Edition ({target_label}): '{formatted_edition or 'EMPTY'}'"
    )
    return formatted_edition


# ==============================================================================
# ABBREVIATION-FREE FILENAME ASSEMBLY & FILE OPERATIONS
# ==============================================================================

def assemble_filename(author: str, title: str) -> str:
    """
    Assembles the final catalog filename without any abbreviations:
        `<Author> ~ <Title>` (when Author is present)
        `<Title>` (when entry is under Title / no primary Author)
    """
    try:
        log_step("Assembling filename (no abbreviations)")
        clean_author = (author or "").strip()
        clean_title = (title or "").strip()

        if clean_author and clean_title:
            name = f"{clean_author} ~ {clean_title}"
        elif clean_title:
            name = clean_title
        elif clean_author:
            name = clean_author
        else:
            name = ""

        name = re.sub(r"\s+", " ", name).strip()
        log_step_success("Assembling filename (no abbreviations)", f"Result: {name}")
        return name
    except Exception as e:
        log_step_error("Assembling filename (no abbreviations)", str(e))
        return "Unknown_Filename_Error"


def sanitize_windows_filename_base(base_name: str) -> str:
    """Sanitizes illegal Windows filename characters while keeping full unabbreviated words."""
    sanitized = re.sub(r'[\\/*?:"<>|\r\n\t]', "_", base_name)
    sanitized = re.sub(r"_{2,}", "_", sanitized)
    sanitized = re.sub(r"\s+", " ", sanitized).strip(" .")
    # Guard only against the physical NTFS 255-char filename component hard limit (leaving room for ' [99].pdf')
    if len(sanitized) > 243:
        clipped = sanitized[:243].rsplit(" ", 1)[0].strip(" ._-~")
        sanitized = clipped if len(clipped) >= 80 else sanitized[:243].strip(" .")
    return sanitized


def build_base_with_edition(base_name: str, edition: str) -> str:
    """Appends `(edition)` at the end of `base_name` -> `autor ~ título (edição)` without truncating the edition."""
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
    """
    Returns `<target_dir>/<base_name><ext>` if available; otherwise appends an
    incremental square-bracket counter: `<base_name> [2]<ext>`, `<base_name> [3]<ext>`, etc.
    """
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


def should_process(file_name: str) -> bool:
    """Checks if the file meets the criteria to be processed."""
    try:
        log_step("Checking if file should be processed")
        log_step_success("Checking if file should be processed", "True")
        return True
    except Exception as e:
        log_step_error("Checking if file should be processed", str(e))
        return False


def get_files_to_process(current_dir: str) -> List[str]:
    """Scans the directory for PDF files that need processing."""
    try:
        log_step("Scanning for PDF files")
        pdf_files = glob.glob(os.path.join(current_dir, "*.pdf"))
        files_to_process = sorted([os.path.basename(f) for f in pdf_files])
        log_step_success("Scanning for PDF files",
                         f"Found {len(files_to_process)} file(s)")
        return files_to_process
    except Exception as e:
        log_step_error("Scanning for PDF files", str(e))
        return []


def handle_unreadable_file(file: str, current_dir: str, error_log: str) -> None:
    """Moves an unreadable file to '!-ERRORS' to prevent looping."""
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

        base_name, _ = os.path.splitext(file)
        errors_dir = os.path.join(current_dir, "!-ERRORS")
        os.makedirs(errors_dir, exist_ok=True)

        src_main = os.path.join(current_dir, file)
        if os.path.exists(src_main):
            shutil.move(src_main, _unique_dest(errors_dir, file))
            log_message(f"[{file}] -> Moved to '!-ERRORS' to prevent looping.")

        log_file_path = _unique_dest(errors_dir, f"{base_name}.log")
        with open(log_file_path, "w", encoding="utf-8") as f:
            f.write("\n".join(event_chain) + "\n\n[FINAL ERROR]\n" + error_log)

        for related_file in os.listdir(current_dir):
            if related_file != file and os.path.splitext(related_file)[0] == base_name:
                try:
                    shutil.move(os.path.join(current_dir, related_file),
                                _unique_dest(errors_dir, related_file))
                except Exception:
                    pass
        log_step_success(f"Handling unreadable file: {file}")
    except Exception as e:
        log_step_error(f"Handling unreadable file: {file}", str(e))


def handle_error_file(file: str, current_dir: str, error_log: str) -> None:
    """Moves a file that caused an error to '!-ERRORS' to prevent looping."""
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

        base_name, _ = os.path.splitext(file)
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
                except Exception:
                    pass
        log_step_success(f"Handling error file: {file}")
    except Exception as rename_e:
        log_step_error(f"Handling error file: {file}", str(rename_e))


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

    try:
        files_in_dir = os.listdir(current_dir)
        total = len(files_in_dir)
        log_step_success("Searching for associated files",
                         f"Found {total} files in directory. Filtering associated files.")

        for f in files_in_dir:
            log_step(f"Checking file for association: {f}")
            f_path = os.path.join(current_dir, f)
            try:
                if not os.path.isfile(f_path):
                    continue

                f_base_name, f_ext = os.path.splitext(f)

                if f_base_name == old_base_name and f.lower() != new_pdf_name.lower():
                    log_step(f"Found associated file: '{f}'")
                    new_f_name = f"{final_new_base_name}{f_ext}"
                    new_f_path = os.path.join(target_dir, new_f_name)

                    log_step(f"Checking if target path '{new_f_path}' exists")
                    new_f_path = get_bracket_unique_path(target_dir, final_new_base_name, f_ext, f_path)
                    new_f_name = os.path.basename(new_f_path)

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


def resolve_collision_with_edition_and_move(
    old_path: str,
    current_dir: str,
    target_dir: str,
    desired_base_name: str,
    incoming_doc_data: Dict[str, Any],
    author_info: Dict[str, str],
    fmt_title: str,
) -> bool:
    """
    Moves `old_path` to `target_dir` as `<desired_base_name>.pdf`.
    If a different file with the exact same name already exists in `target_dir`:
      1. Queries LLM for the edition of the incoming PDF (`old_path`).
      2. Only if `EMPTY`, inspects the existing PDF in `target_dir` and queries LLM for its edition.
      3. Appends `(<Edition>)` to whichever file carries edition metadata, and uses
         incremental `[2]`, `[3]` brackets if the resulting name also already exists.
    """
    orig_file_name = os.path.basename(old_path)
    orig_base_name = os.path.splitext(orig_file_name)[0]
    primary_dest_path = os.path.join(target_dir, f"{desired_base_name}.pdf")
    norm_old = os.path.normcase(os.path.abspath(old_path))

    known_author = author_info.get("catalog_author", "")
    raw_author_direct = author_info.get("full_name_direct", "")

    if not os.path.exists(primary_dest_path) or norm_old == os.path.normcase(os.path.abspath(primary_dest_path)):
        final_dest_path = primary_dest_path
    else:
        log_message(
            f"[{orig_file_name}] -> Destination '{os.path.basename(primary_dest_path)}' already exists in parent folder. "
            f"Checking edition of incoming file..."
        )
        incoming_edition = identify_edition_via_llm(
            incoming_doc_data,
            known_author=known_author,
            known_title=fmt_title,
            raw_author_direct=raw_author_direct,
            target_label="incoming file",
        )
        print(f"  - Edition (incoming): {incoming_edition if incoming_edition else 'EMPTY'}")

        if incoming_edition:
            ed_base = build_base_with_edition(desired_base_name, incoming_edition)
            final_dest_path = get_bracket_unique_path(target_dir, ed_base, ".pdf", old_path)
        else:
            log_message(
                f"[{orig_file_name}] -> Incoming file has no edition (EMPTY). "
                f"Checking edition of existing file in parent folder..."
            )
            existing_doc_data = extract_pdf_document_data(primary_dest_path)
            existing_edition = ""
            if existing_doc_data.get("flat_text"):
                existing_edition = identify_edition_via_llm(
                    existing_doc_data,
                    known_author=known_author,
                    known_title=fmt_title,
                    raw_author_direct=raw_author_direct,
                    target_label="existing file in parent folder",
                )
            print(f"  - Edition (existing): {existing_edition if existing_edition else 'EMPTY'}")

            if existing_edition:
                existing_ed_base = build_base_with_edition(desired_base_name, existing_edition)
                renamed_existing_path = get_bracket_unique_path(target_dir, existing_ed_base, ".pdf", primary_dest_path)
                renamed_existing_name = os.path.basename(renamed_existing_path)
                renamed_existing_stem = os.path.splitext(renamed_existing_name)[0]

                log_message(
                    f"Renaming existing file '{os.path.basename(primary_dest_path)}' -> '{renamed_existing_name}'"
                )
                if rename_file(primary_dest_path, renamed_existing_path):
                    rename_associated_files(
                        target_dir, target_dir, desired_base_name, renamed_existing_stem, renamed_existing_name
                    )
                    final_dest_path = get_bracket_unique_path(target_dir, desired_base_name, ".pdf", old_path)
                else:
                    log_message("Could not rename existing file in parent folder; applying bracket counter to incoming file.")
                    final_dest_path = get_bracket_unique_path(target_dir, desired_base_name, ".pdf", old_path)
            else:
                final_dest_path = get_bracket_unique_path(target_dir, desired_base_name, ".pdf", old_path)

    final_file_name = os.path.basename(final_dest_path)
    final_base_name = os.path.splitext(final_file_name)[0]

    log_step("Renaming file")
    if rename_file(old_path, final_dest_path):
        log_step_success(
            "Renaming file", "Primary PDF renamed successfully. Proceeding to rename associated files."
        )
        rename_associated_files(current_dir, target_dir, orig_base_name, final_base_name, final_file_name)
        return True

    log_step_error("Renaming file", "Primary PDF renaming failed. Associated files will not be renamed.")
    time.sleep(2)
    return False


def process_single_file(file: str, current_dir: str) -> bool:
    """
    Processes a single PDF file: extracts structured bibliographic evidence,
    executes two dedicated LLM calls (1: Author, 2: Title), assembles `<Author> ~ <Title>.pdf`
    without abbreviations, and moves/renames to parent directory.
    """
    try:
        log_message(f"[{file}] -> Starting processing...")
        if not should_process(file):
            return False

        log_message(f"[{file}] -> Extracting text and bibliographic evidence...")
        doc_data = extract_pdf_document_data(os.path.join(current_dir, file))
        flat_text = doc_data.get("flat_text", "")

        if not flat_text:
            error_msg = f"[{file}] -> Failed: Could not extract text from the PDF."
            log_step_error("Extracting PDF text", error_msg)
            handle_unreadable_file(file, current_dir, error_msg)
            return False

        try:
            log_step("Detecting language")
            lang_code = detect(flat_text) if detect is not None else "xx"
            log_step_success("Detecting language",
                             f"Language detected: {lang_code}")
        except Exception as e:
            lang_code = "xx"
            log_message(
                f"Could not detect language ({e}), defaulting to (xx)")

        current_nlp = load_spacy_model(lang_code)

        # LLM Call 1/2: Dedicated Author Identification Mechanism
        log_message(f"[{file}] -> Executing LLM Call 1/2 (Author identification)...")
        t0 = time.time()
        author_info = identify_author_via_llm(doc_data)
        t1 = time.time()
        fmt_author = author_info.get("catalog_author", "")
        log_message(f"[{file}] -> Author LLM call completed in {t1 - t0:.2f}s")
        print(f"  - Author: {fmt_author if fmt_author else 'EMPTY'}")

        # LLM Call 2/2: Dedicated Title Proper Identification Mechanism
        log_message(f"[{file}] -> Executing LLM Call 2/2 (Title identification)...")
        t2 = time.time()
        fmt_title = identify_title_via_llm(doc_data, author_info, current_nlp)
        t3 = time.time()
        log_message(f"[{file}] -> Title LLM call completed in {t3 - t2:.2f}s")
        print(f"  - Title:  {fmt_title if fmt_title else 'EMPTY'}")

        if not fmt_author and not fmt_title:
            log_step_error(
                "Metadata extraction", f"[{file}] -> Skipped: Neither Author nor Title could be identified.")
            return False

        if not fmt_title:
            fmt_title = "Sem Título" if lang_code == "pt" else "No Title"

        new_base_name = assemble_filename(fmt_author, fmt_title)
        new_base_name = sanitize_windows_filename_base(new_base_name)
        if not new_base_name:
            log_step_error("Filename sanitization", f"[{file}] -> Sanitized filename is empty.")
            return False

        old_path = os.path.join(current_dir, file)
        target_dir = os.path.dirname(os.path.abspath(current_dir))

        return resolve_collision_with_edition_and_move(
            old_path=old_path,
            current_dir=current_dir,
            target_dir=target_dir,
            desired_base_name=new_base_name,
            incoming_doc_data=doc_data,
            author_info=author_info,
            fmt_title=fmt_title,
        )

    except ConnectionError as ce:
        log_step_error("API Error", f"[{file}] -> API Error: {ce}. Skipping to next file.")
        return False
    except Exception as e:
        error_msg = f"[{file}] -> Unexpected error during file processing: {e}\n{traceback.format_exc()}"
        log_step_error("Processing file", error_msg)
        handle_error_file(file, current_dir, error_msg)
        return False


def process_all_pdfs() -> int:
    """Iterates over all PDF files in the target working directory and processes them once."""
    log_message("Starting batch cataloging of all PDF files (2-call Author & Title mode).")
    print("-" * 90)

    try:
        current_dir, exit_code = resolve_working_directory()
        if current_dir is None:
            return exit_code
        files_to_process = get_files_to_process(current_dir)

        if not files_to_process:
            log_message(
                "No valid PDF files found in the current directory. Nothing to do.")
            return 0

        try:
            log_step("Checking LM Studio connection")
            if client is None:
                raise ConnectionError("LM Studio client is not initialized.")
            _models: ListModelsResponse = client.list_models()
            log_step_success("Checking LM Studio connection")
        except Exception as e:
            log_step_error("Checking LM Studio connection", str(e))
            log_step_error(
                "LM Studio connection", "Could not connect to LM Studio server. Exiting.")
            return 1

        processed_files = 0
        failed_files = 0
        total_files_in_cycle = len(files_to_process)

        for index, file in enumerate(files_to_process):
            event_chain.clear()
            file_success = 0
            file_fail = 0
            try:
                progress_percentage = (
                    (index + 1) / total_files_in_cycle) * 100
                print(
                    f"\n[{get_current_time()}] [PROGRESS] Processing file {index + 1} of {total_files_in_cycle} ({progress_percentage:.1f}%)")

                success = process_single_file(file, current_dir)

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
                "Cycle Summary", 1, file_success, file_fail)
            print_summary_box(
                "Overall Session Summary", processed_files + failed_files, processed_files, failed_files)

        print_summary_box("Overall Session Summary",
                          total_files_in_cycle, processed_files, failed_files)
        return 1 if failed_files > 0 else 0

    except Exception as e:
        log_step_error("Batch execution", f"Critical error in batch execution loop: {e}")
        traceback.print_exc(file=sys.stderr)
        return 1


def main() -> int:
    try:
        return process_all_pdfs()
    except KeyboardInterrupt:
        log_message("Process interrupted by user. Exiting.")
        return 0
    except Exception as e:
        log_step_error("Main", f"Fatal error: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
