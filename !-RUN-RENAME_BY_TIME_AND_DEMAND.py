"""
!-RUN-RENAME_BY_TIME_AND_DEMAND.py - Standardize Timestamps and Extract Demand IDs/Titles from PDFs

Overview:
    Scans the target directory (non-recursively, skipping `!-` and `_` prefixed
    files and `.py`/`.url`/`.lnk` files) and processes each file according to its
    type and content:
      - Non-PDF files and PDFs that are not recognized as demand/work-item documents
        are renamed with a standardized leading `YYYY.MM.DD-HH.MM.SS` timestamp
        (parsed from numeric or English/Portuguese month-name prefixes or file
        modification metadata, preserving any `[ Prefix ] - ` tag).
      - Demand / ALM / EWM work-item PDFs (including printed web work items and
        notification emails) are parsed via `pypdf` to extract the demand number
        (e.g., 5-to-8-digit ID) and summary/title, cleaned with `langdetect` +
        `spaCy` title-casing (when all-uppercase) and POS-based abbreviation (when
        exceeding path/filename limits), and renamed to:
            `[ <Prefix> ] - YYYY.MM.DD-HH.MM.SS - <DemandNumber> - <Title>.pdf`
        (without the `[ <Prefix> ] - ` segment when none was present).
    Writes a detailed `<stem>.log` error report for any demand PDF whose ID or title
    could not be extracted completely.

Parameters:
    Command-Line Arguments:
        --ask-dir: Optional flag. Prompts interactively on stdin for the target
            directory to process instead of using the current working directory.
    Interactive Prompts:
        Target directory path (only when `--ask-dir` is passed).
    Configuration Constants:
        COLON_FIELD_MARKERS, SECTION_MARKERS, FIELD_MARKERS (Tuple[str, ...]):
            Field and section boundary labels used to isolate demand IDs and
            summaries from ALM/EWM/demand PDF layouts.

Environment Variables:
    None directly read by the script. Standard OS environment variables referenced
    inside a path entered at the `--ask-dir` prompt are expanded via
    `os.path.expandvars()`.
"""

import calendar
import os
import io
import logging
import re
import sys
import time
import unicodedata
import warnings
from pathlib import Path
from datetime import datetime
import importlib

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
    from pypdf import PdfReader
except ImportError as e:
    print(f"🔴 [ERROR] Required library 'pypdf' is not installed: {e}. Install with: pip install pypdf", file=sys.stderr)
    sys.exit(1)

try:
    import spacy
except ImportError:
    spacy = None

try:
    from langdetect import detect
except ImportError:
    detect = None


def log_error_line(message: str) -> None:
    """Prints an error line to stderr and also records it in stdout capture when active."""
    print(message, file=sys.stderr)
    if isinstance(sys.stdout, io.StringIO):
        print(message)


def _safe_rename(src, dst) -> None:
    """Renames a file with brief retries on transient Windows file locks."""
    last_err = None
    for attempt in range(1, 4):
        try:
            os.rename(src, dst)
            return
        except OSError as e:
            last_err = e
            if attempt < 3:
                time.sleep(0.4 * attempt)
    raise last_err


COLON_FIELD_MARKERS = (
    "Status",
    "Resolução",
    "Sistema de Origem",
    "Identificador de Origem",
    "Tipo",
    "Tipo da Demanda",
    "Solicitante",
    "Lotação Solicitante",
    "Equipe",
    "Acesso Restrito",
    "Prioridade",
    "Responsável",
    "Proprietário",
    "Criado Por",
    "Data de Criação",
    "Data da Solicitação",
    "Arquivado em",
    "Planejado para",
    "Severidade",
    "ID",
    "Id",
    "Resumo",
    "Summary",
    "Área da Equipe",
    "Area da Equipe",
    "Team Area",
    "Arquivado com Relação a",
    "Arquivado com relação a",
    "Arquivado com Relacao a",
    "Filed Against",
    "UI da web",
    "UI da Web",
    "Web UI",
    "Criador",
    "Criado por",
    "Creator",
    "Created By",
    "Modificado Por",
    "Modificado por",
    "Modified By",
    "Estado",
    "State",
    "Assinantes",
    "Subscribers",
    "Categoria",
    "Category",
    "Planejado Para",
    "Planned For",
    "Owner",
    "Priority",
    "Severity",
    "Type",
    "Resolution",
    "Descrição",
    "Tags",
    "Sumarização",
    "Sumarizacao",
    "Sumário",
    "Sumario",
    "Área da equipe",
    "Area da equipe",
    "IU da web",
    "IU da Web",
    "Comentários",
    "Comentarios",
    "Alterações",
    "Alteracoes",
    "Link de Filhos",
    "Link de Mencionado por",
    "Data de Entrega/Atendimento",
    "Lotação Gestor",
    "Gestor",
    "Código de Serviço",
    "Sistema Principal",
    "Código Cliente",
    "Nome Cliente",
    "Faturável",
    "Justificativa para Não Faturável",
)

_SINGLE_WORD_COLON_LABELS_FOLDED = frozenset({
    "status", "resolucao", "resolution", "tipo", "type", "solicitante",
    "equipe", "prioridade", "priority", "responsavel", "proprietario", "owner",
    "severidade", "severity", "id", "resumo", "sumarizacao", "sumario",
    "summary", "criador", "creator", "estado", "state", "assinantes",
    "subscribers", "categoria", "category", "descricao", "description", "tags",
    "comentarios", "comments", "alteracoes", "changes", "gestor", "faturavel",
})

_MULTI_WORD_COLON_LABELS_FOLDED = frozenset({
    "sistema de origem", "identificador de origem", "tipo da demanda",
    "lotacao solicitante", "acesso restrito", "criado por", "created by",
    "data de criacao", "data da solicitacao", "arquivado em",
    "arquivado com relacao a", "filed against", "planejado para", "planned for",
    "area da equipe", "team area", "ui da web", "iu da web", "web ui",
    "modificado por", "modified by", "lotacao gestor", "codigo de servico",
    "sistema principal", "codigo cliente", "nome cliente", "link de filhos",
    "link de mencionado por", "data de entrega/atendimento",
    "justificativa para nao faturavel",
})

_EWM_SUMMARY_LABELS_FOLDED = frozenset({
    "sumarizacao", "sumario", "resumo", "summary",
})

_EWM_SIBLING_LABELS_FOLDED = frozenset({
    "tipo", "type", "area da equipe", "team area", "arquivado com relacao a",
    "filed against", "ui da web", "iu da web", "web ui", "status", "estado",
    "state", "proprietario", "owner", "prioridade", "priority", "severidade",
    "severity", "planejado para", "planned for", "criador", "criado por",
    "created by",
})

SECTION_MARKERS = (
    "Origem",
    "Detalhes",
    "Descrição",
    "Sistema e Contrato",
    "Previsibilidade de Atendimento",
    "Cronograma de Compromissos",
    "Discussão",
    "Visão Geral",
    "Faturamento",
    "ESG",
    "Links",
    "Histórico",
    "Informação de Faturamento",
    "Tags",
    "Tags Cliente",
    "Meio Ambiente, Social e Governança",
)

FIELD_MARKERS = (
    "Status", "Resolução", "Origem", "Detalhes", "Descrição", "Sistema e Contrato",
    "Previsibilidade de Atendimento", "Cronograma de Compromissos", "Discussão",
    "Visão Geral", "Faturamento", "ESG", "Links", "Histórico", "Informação de Faturamento"
)

_COLON_MARKERS_VARIANTS = tuple(dict.fromkeys(
    variant for m in COLON_FIELD_MARKERS for variant in (m, m.upper())
))
_SECTION_MARKERS_VARIANTS = tuple(dict.fromkeys(
    variant for m in SECTION_MARKERS for variant in (m, m.upper())
))

_COLON_LINE_RE = re.compile(
    r"^(?:" + "|".join(map(re.escape, _COLON_MARKERS_VARIANTS)) + r")\s*:"
)
_SECTION_LINE_RE = re.compile(
    r"^(?:" + "|".join(map(re.escape, _SECTION_MARKERS_VARIANTS)) + r")(?:\s*\([^)]*\))?\s*$"
)
_TAB_BAR_LINE_RE = re.compile(
    r"^(?:(?:" + "|".join(map(re.escape, _SECTION_MARKERS_VARIANTS)) + r")(?:\s+|$)){2,}$"
)
_PRINT_META_LINE_RE = re.compile(
    r"^(?:https?://|alm\.serpro/|\d{2}/\d{2}/\d{4},?\s+\d{2}:\d{2}\b)",
    re.IGNORECASE,
)
_STATUS_BOUNDARY_RE = re.compile(r"^(?:Status|STATUS)\s*:")
_INLINE_STATUS_RE = re.compile(r"\s+(?:Status|STATUS)\s*:")
_INLINE_COLON_MARKERS_RE = re.compile(
    r"\s+(?:" + "|".join(map(re.escape, _COLON_MARKERS_VARIANTS)) + r")\s*:"
)
_EMAIL_HEADER_LINE_RE = re.compile(
    r"^(?:"
    r"(?:De|From)\s*:\s*.+(?:@|<|ALM\s+SERPRO)"
    r"|(?:Para|To|Cc)\s*:\s*.+(?:@|<)"
    r"|(?:Data|Date|Enviad[ao]\s+em|Sent)\s*:\s*(?:\d{2}/\d{2}/\d{4}|\w+,\s+\d{1,2}\b)"
    r"|(?:Assunto|Subject|Anexos|Attachments)\s*:"
    r"|CUIDADO\s*:\s*E-mail\s+externo"
    r"|(?:(?:UI|IU)\s+da\s+web|Web\s+UI)\s*:"
    r")",
    re.IGNORECASE,
)
_EWM_EVENT_LINE_RE = re.compile(
    r"^(?:"
    r".{2,80}\b(?:mencionou\s+voc[eê]|mentioned\s+you)\b"
    r"|.{2,100}<[^>\s]+@[^>\s]+>\s+(?:alterad[oa]|criad[oa]|comentou|changed|created|modified|commented|updated)\b"
    r"|(?:Voc[eê]\s+est[áa]\s+recebendo\s+este\s+e-?mail\s+porque|You\s+are\s+receiving\s+this\s+e-?mail\s+because)\b"
    r")",
    re.IGNORECASE,
)
_EWM_EMAIL_INLINE_MARKERS_RE = re.compile(
    r"\s+(?:"
    r"(?i:[ÁA]rea\s+da\s+equipe|Team\s+Area|Arquivado\s+com\s+rela[çc][ãa]o\s+a|Filed\s+Against|(?:UI|IU)\s+da\s+web|Web\s+UI|Planejado\s+para|Planned\s+For|Criado\s+por|Created\s+By|Modificado\s+por|Modified\s+By|Link\s+de\s+Filhos|Link\s+de\s+Mencionado\s+por|Data\s+de\s+Entrega/Atendimento)"
    r"|Status|STATUS|Estado|ESTADO|State|STATE|Tipo|TIPO|Type|TYPE"
    r"|Proprietário|PROPRIETÁRIO|Owner|OWNER|Prioridade|PRIORIDADE|Priority|PRIORITY"
    r"|Severidade|SEVERIDADE|Severity|SEVERITY|Criador|CRIADOR|Assinantes|ASSINANTES|Subscribers|SUBSCRIBERS"
    r"|Comentários|COMENTÁRIOS|Comments|COMMENTS|Resolução|RESOLUÇÃO|Resolution|RESOLUTION"
    r")\s*:"
)
_WORKITEM_FILENAME_RE = re.compile(
    r"(?:item\s+de\s+trabalho|work\s+item|demanda)\s+(['\"‘“])\s*(\d{5,8})\s*[:_]\s*(.+)",
    re.IGNORECASE,
)
_BRACKETED_WORKITEM_FILENAME_RE = re.compile(
    r"\[(?:item\s+de\s+trabalho|work\s+item|demanda|defeito|tarefa|hist[óo]ria|bug|task|story|defect)\s+(\d{5,8})\]\s*(.+)",
    re.IGNORECASE,
)

# Global cache for loaded Spacy models
nlp_models_cache = {}


def get_current_time():
    """
    Returns the current timestamp in [HH:MM:SS] format.
    
    Returns:
        str: Current time formatted as [HH:MM:SS].
    """
    return f"[{datetime.now().strftime('%H:%M:%S')}]"


def _fold_text(text):
    """Normalizes NFKD and strips combining diacritics for accent-insensitive checks."""
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(ch)
    )


def _parse_colon_field_line(line):
    """Splits a colon-delimited field line into (label_raw, label_folded_lower, value)."""
    if ":" not in line:
        return None, None, None
    raw_label, raw_value = line.split(":", 1)
    label_clean = re.sub(r"\s+", " ", raw_label).strip()
    if not label_clean or len(label_clean) > 60:
        return None, None, None
    return label_clean, _fold_text(label_clean).lower(), raw_value.strip()


def _strip_ewm_subject_role_suffix(text, allow_copy_num=False):
    """Strips trailing EWM single-letter role tags (e.g. [s], [c]) from email subjects."""
    if allow_copy_num:
        return re.sub(r"\s*\[[a-z](?:\s*,\s*[a-z])*\]\s*(?:\(\d+\)|\d+)?\s*$", "", text, flags=re.IGNORECASE)
    return re.sub(r"\s*\[[a-z](?:\s*,\s*[a-z])*\]\s*$", "", text, flags=re.IGNORECASE)


def _collapse_split_demand_number(text):
    """
    Reúne dígitos de números de demanda de 7 dígitos separados por espaços na extração do PDF.
    """
    def replacer(match):
        s = match.group(0)
        num_part = match.group(2)
        clean_num = re.sub(r"\s+", "", num_part)
        if len(clean_num) == 7:
            return match.group(1) + clean_num + match.group(3)
        return s

    return re.sub(
        r"(^|\bDemanda\s+|\bItem\s+de\s+Trabalho\s+['\"‘’“”#]?|\bWork\s+Item\s+['\"‘’“”#]?|\bId\s*:\s*)(\d[\d\s]{5,13}\d)(\s*:|\b)",
        replacer,
        text,
        flags=re.IGNORECASE,
    )


def normalize_pdf_lines(text):
    """
    Normaliza o texto do PDF preservando quebras de linha para identificar
    com precisão limites de campos e cabeçalhos de seção.

    Parameters:
        text (str): The raw text extracted from the PDF.

    Returns:
        list[str]: Non-empty normalized lines.
    """
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\u00ad", "").replace("\u200b", "").replace("\ufeff", "").replace("\ufffd", " ")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    normalized_lines = []
    for raw_line in text.split("\n"):
        line = re.sub(r"[\x00-\x1f\x7f]", " ", raw_line)
        line = re.sub(r"\s+", " ", line).strip()
        if line:
            line = _collapse_split_demand_number(line)
            normalized_lines.append(line)
    return normalized_lines


def normalize_pdf_text(text):
    """
    Converte quebras e caracteres invisíveis em espaços previsíveis.

    Parameters:
        text (str): The raw text extracted from the PDF.

    Returns:
        str: The normalized text with standard spaces.
    """
    print(f"{get_current_time()} 🔹 [STEP] [normalize_pdf_text] Starting with text length: {len(text)}")
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\u00ad", "").replace("\u200b", "").replace("\ufeff", "").replace("\ufffd", " ")
    text = re.sub(r"[\x00-\x1f\x7f]", " ", text)
    result = re.sub(r"\s+", " ", text).strip()
    result = _collapse_split_demand_number(result)

    print(f"{get_current_time()} ✅ [SUCCESS] [normalize_pdf_text] Completed normalisation. New length: {len(result)}")
    return result


def clean_title(title):
    """
    Remove rótulos e pontuação residual sem destruir o título.

    Parameters:
        title (str): The extracted raw title.

    Returns:
        str: The cleaned title.
    """
    print(f"{get_current_time()} 🔹 [STEP] [clean_title] Starting with title: '{title}'")
    title = re.sub(r"^Título\s*:\s*", "", title, flags=re.IGNORECASE)
    title = re.sub(r"^\*\s*", "", title).strip(" -:;")
    result = re.sub(r"\s+", " ", title).strip()
    print(f"{get_current_time()} ✅ [SUCCESS] [clean_title] Completed. Cleaned title: '{result}'")
    return result


def _is_field_boundary_line(line):
    """
    Retorna True se a linha representar o início de um campo ou seção do formulário
    ALM/EWM (e não uma continuação do título da demanda).
    """
    stripped = line.strip()
    if not stripped:
        return False
    if _COLON_LINE_RE.match(stripped):
        return True
    if _SECTION_LINE_RE.match(stripped):
        return True
    if _TAB_BAR_LINE_RE.match(stripped):
        return True
    if _PRINT_META_LINE_RE.match(stripped):
        return True
    if _EMAIL_HEADER_LINE_RE.match(stripped):
        return True
    label_raw, label_folded, _ = _parse_colon_field_line(stripped)
    if label_folded:
        if label_folded in _MULTI_WORD_COLON_LABELS_FOLDED:
            return True
        if label_folded in _SINGLE_WORD_COLON_LABELS_FOLDED and label_raw[0].isupper():
            return True
    return False


def _collect_title_from_line_match(lines, start_idx, first_part, email_mode=False):
    """
    Coleta o título a partir de uma linha inicial até encontrar uma linha de fronteira
    (campo ou seção do formulário ALM/EWM).
    """
    parts = [first_part.strip()] if first_part and first_part.strip() else []
    boundary_line = None
    max_extra_lines = 6
    max_chars = 500

    for next_idx in range(start_idx + 1, min(len(lines), start_idx + 1 + max_extra_lines)):
        candidate_line = lines[next_idx]
        if _is_field_boundary_line(candidate_line) or (email_mode and _EWM_EVENT_LINE_RE.match(candidate_line)):
            boundary_line = candidate_line
            break
        parts.append(candidate_line)
        if sum(len(p) for p in parts) > max_chars:
            break

    if not parts:
        return None

    joined = " ".join(parts)
    if email_mode:
        m_ewm = _EWM_EMAIL_INLINE_MARKERS_RE.search(joined)
        if m_ewm:
            joined = joined[:m_ewm.start()]
    if boundary_line is None:
        m_inline = _INLINE_COLON_MARKERS_RE.search(joined)
        if m_inline:
            joined = joined[:m_inline.start()]
        elif len(parts) > 1:
            joined = parts[0]
    elif not _STATUS_BOUNDARY_RE.match(boundary_line):
        m_status = _INLINE_STATUS_RE.search(joined)
        if m_status:
            joined = joined[:m_status.start()]

    cleaned = clean_title(joined)
    return cleaned or None


def is_ewm_email_pdf(text):
    """
    Verifica se o texto extraído corresponde a uma notificação por e-mail de item de trabalho ALM/EWM.
    """
    if not text:
        return False

    text_norm = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).strip()
    text_folded = _fold_text(text_norm).lower()

    if "com.ibm.team.workitem.workitem/" in text_folded:
        return True

    if re.search(r"\b(?:item\s+de\s+trabalho|work\s+item)\s*['\"‘’“”]\s*\d{5,8}\s*[:_]", text_folded):
        return True

    if re.search(r"\[(?:item\s+de\s+trabalho|work\s+item|demanda)\s+\d{5,8}\]", text_folded):
        return True

    ewm_indicators = (
        "ui da web:",
        "iu da web:",
        "web ui:",
        "area da equipe:",
        "team area:",
        "arquivado com relacao a:",
        "filed against:",
        "alm@serpro.gov.br",
        "alm.serpro/ccm/",
        "gestao de demandas",
        "demandas (siged)",
        "item de trabalho",
        "work item",
        "deste item de trabalho",
        "this work item",
    )

    if re.search(r"\bid\s*:\s*\d{5,8}\b", text_folded):
        has_indicator = any(ind in text_folded for ind in ewm_indicators)
        has_attr = bool(re.search(r"\b(?:sumarizacao|sumario|resumo|summary|tipo|type|status|estado|state)\s*:", text_folded))
        if has_indicator and has_attr:
            return True

    if "alm@serpro.gov.br" in text_folded or "alm.serpro/ccm/" in text_folded:
        if (
            "item de trabalho" in text_folded
            or "work item" in text_folded
            or (
                re.search(r"\b(?:sumarizacao|sumario|resumo|summary)\s*:", text_folded)
                and re.search(r"\b(?:tipo|type)\s*:", text_folded)
            )
        ):
            return True

    return False


def _closing_quote_chars_for(open_quote):
    """Returns candidate closing quote characters corresponding to an opening quote."""
    return {
        "'": "'’",
        '"': '"”',
        "‘": "’'",
        "“": '”"',
    }.get(open_quote, open_quote)


def _iter_valid_closing_quotes(text, open_quote):
    """Yields regex matches for closing quotes not embedded inside a word (e.g. d'água)."""
    close_chars = _closing_quote_chars_for(open_quote)
    for m in re.finditer(f"[{re.escape(close_chars)}]", text):
        pos = m.start()
        prev_is_alpha = pos > 0 and text[pos - 1].isalpha()
        next_is_alpha = pos + 1 < len(text) and text[pos + 1].isalpha()
        if prev_is_alpha and next_is_alpha:
            continue
        yield m


def _strip_at_closing_quote(text, open_quote):
    """Truncates text at the last valid closing quote matching open_quote, preserving inner quotes."""
    last_match = None
    for m in _iter_valid_closing_quotes(text, open_quote):
        last_match = m
    if last_match is not None:
        return text[:last_match.start()]
    return text


def _ends_with_closing_quote_suffix(text, open_quote):
    """Checks whether text ends with a matching closing quote plus optional subject tag/suffix."""
    suffix_re = re.compile(
        r"^\s*(?:(?:\[[^\]]*\]|\([^)]*\)|(?:foi|was|has\s+been|alterad|atribuíd|atribuid|criad|changed)\b.*)\s*)*$",
        re.IGNORECASE,
    )
    for m in _iter_valid_closing_quotes(text, open_quote):
        if suffix_re.match(text[m.end():]):
            return True
    return False


def _find_ewm_email_summary_from_lines(lines, number):
    """
    Extrai o resumo (título) do bloco de metadados de e-mails de notificação ALM/EWM,
    ancorando em 'Id: <numero>' ou 'UI/IU da web: .../WorkItem/<numero>'.
    """
    print(f"{get_current_time()} 🔹 [STEP] [_find_ewm_email_summary_from_lines] Starting for number: {number}")
    if not lines:
        return None

    sibling_folded_inline_re = re.compile(
        r"(?:^|\s)(?:tipo|type|area da equipe|team area|arquivado com relacao a|filed against|ui da web|iu da web|web ui|status|estado|state)\s*:"
    )
    id_inline_re = re.compile(rf"(?:^|\s)(?i:Id)\s*:\s*{re.escape(number)}\b")
    num_start_re = re.compile(rf"^{re.escape(number)}\b")
    web_ui_re = re.compile(
        rf"(?:^|\s)(?i:(?:UI|IU)\s+da\s+web|Web\s+UI)\s*:\s*https?://[^\s]*/com\.ibm\.team\.workitem\.WorkItem/{re.escape(number)}\b"
    )
    resumo_re = re.compile(r"(?:^|\s)(?i:Sumariza[çc][ãa]o|Sum[áa]rio|Resumo|Summary)\s*:\s*(.*)$")

    primary_anchors = []
    secondary_anchors = []

    for idx, line in enumerate(lines):
        _, lbl_folded, val = _parse_colon_field_line(line)
        is_id_anchor = False
        if lbl_folded == "id":
            if num_start_re.match(val):
                is_id_anchor = True
            elif not val and idx + 1 < len(lines) and num_start_re.match(lines[idx + 1]):
                is_id_anchor = True
        if not is_id_anchor and id_inline_re.search(line):
            is_id_anchor = True

        if is_id_anchor:
            win_start = max(0, idx - 4)
            win_end = min(len(lines), idx + 12)
            has_sibling = False
            for j in range(win_start, win_end):
                _, sib_folded, _ = _parse_colon_field_line(lines[j])
                if sib_folded in _EWM_SIBLING_LABELS_FOLDED or sibling_folded_inline_re.search(_fold_text(lines[j]).lower()):
                    has_sibling = True
                    break
            if has_sibling:
                primary_anchors.append(idx)
                continue

        if web_ui_re.search(line):
            secondary_anchors.append(idx)

    for anchor_idx in primary_anchors + secondary_anchors:
        win_start = max(0, anchor_idx - 2)
        win_end = min(len(lines), anchor_idx + 12)
        for scan_range in (range(anchor_idx, win_end), range(anchor_idx - 1, win_start - 1, -1)):
            for idx in scan_range:
                if idx != anchor_idx and (
                    _fold_text(lines[idx]).strip().lower() in ("descricao", "description", "discussao", "discussion")
                    or _EWM_EVENT_LINE_RE.match(lines[idx])
                ):
                    break
                _, lbl_folded, val = _parse_colon_field_line(lines[idx])
                first_part = None
                if lbl_folded in _EWM_SUMMARY_LABELS_FOLDED:
                    first_part = val
                else:
                    match = resumo_re.search(lines[idx])
                    if match:
                        first_part = match.group(1)
                if first_part is not None:
                    result = _collect_title_from_line_match(lines, idx, first_part, email_mode=True)
                    if result:
                        print(f"{get_current_time()} ✅ [SUCCESS] [_find_ewm_email_summary_from_lines] Completed. Found: '{result}'")
                        return result

    print(f"{get_current_time()} ℹ️ [LOG] [_find_ewm_email_summary_from_lines] No match found.")
    return None


def _find_bracketed_subject_from_lines(lines, number):
    """
    Extrai o título de assuntos de notificação com ID entre colchetes,
    como '[Item de Trabalho 4313065] <título> [s]'.
    """
    print(f"{get_current_time()} 🔹 [STEP] [_find_bracketed_subject_from_lines] Starting for number: {number}")
    if not lines:
        return None

    subject_re = re.compile(
        rf"\[(?:item\s+de\s+trabalho|work\s+item|demanda|defeito|tarefa|hist[óo]ria|bug|task|story|defect)\s+{re.escape(number)}\]\s*(.*)$",
        re.IGNORECASE,
    )
    max_extra_lines = 4
    max_chars = 500

    for idx, line in enumerate(lines):
        match = subject_re.search(line)
        if not match:
            continue
        first_part = match.group(1).strip()
        parts = [first_part] if first_part else []

        for next_idx in range(idx + 1, min(len(lines), idx + 1 + max_extra_lines)):
            candidate_line = lines[next_idx]
            if _is_field_boundary_line(candidate_line) or _EWM_EVENT_LINE_RE.match(candidate_line):
                break
            parts.append(candidate_line)
            if sum(len(p) for p in parts) > max_chars:
                break

        if not parts:
            continue
        joined = " ".join(parts)
        stripped = _strip_ewm_subject_role_suffix(joined, allow_copy_num=False)
        cleaned = clean_title(stripped)
        if cleaned:
            print(f"{get_current_time()} ✅ [SUCCESS] [_find_bracketed_subject_from_lines] Completed. Found: '{cleaned}'")
            return cleaned

    print(f"{get_current_time()} ℹ️ [LOG] [_find_bracketed_subject_from_lines] No match found.")
    return None


def _find_quoted_subject_from_lines(lines, number):
    """
    Extrai o título de linhas de assunto de e-mail entre aspas quando não há bloco 'Resumo:'.
    """
    print(f"{get_current_time()} 🔹 [STEP] [_find_quoted_subject_from_lines] Starting for number: {number}")
    if not lines:
        return None

    subject_re = re.compile(
        rf"(?:item\s+de\s+trabalho|work\s+item|demanda)\s*(['\"‘“])\s*{re.escape(number)}\s*:\s*(.*)$",
        re.IGNORECASE,
    )
    max_extra_lines = 4
    max_chars = 500

    for idx, line in enumerate(lines):
        match = subject_re.search(line)
        if not match:
            continue
        open_quote = match.group(1)
        first_part = match.group(2).strip()
        parts = [first_part] if first_part else []

        if not (first_part and _ends_with_closing_quote_suffix(first_part, open_quote)):
            for next_idx in range(idx + 1, min(len(lines), idx + 1 + max_extra_lines)):
                candidate_line = lines[next_idx]
                if _is_field_boundary_line(candidate_line) or _EWM_EVENT_LINE_RE.match(candidate_line):
                    break
                parts.append(candidate_line)
                if _ends_with_closing_quote_suffix(candidate_line, open_quote) or sum(len(p) for p in parts) > max_chars:
                    break

        if not parts:
            continue
        joined = " ".join(parts)
        stripped = _strip_at_closing_quote(joined, open_quote)
        cleaned = clean_title(stripped)
        if cleaned:
            print(f"{get_current_time()} ✅ [SUCCESS] [_find_quoted_subject_from_lines] Completed. Found: '{cleaned}'")
            return cleaned

    print(f"{get_current_time()} ℹ️ [LOG] [_find_quoted_subject_from_lines] No match found.")
    return None


def _find_title_from_lines(raw_text, number):
    """
    Busca o título preservando quebras de linha do PDF para evitar cortes em palavras
    comuns dentro do título (como 'status', 'resolução', 'origem', 'detalhes').
    """
    print(f"{get_current_time()} 🔹 [STEP] [_find_title_from_lines] Starting for number: {number}")
    lines = normalize_pdf_lines(raw_text)
    if not lines:
        return None

    summary_result = _find_ewm_email_summary_from_lines(lines, number)
    if summary_result:
        print(f"{get_current_time()} ✅ [SUCCESS] [_find_title_from_lines] Completed (EWM email summary). Found: '{summary_result}'")
        return summary_result

    bracketed_result = _find_bracketed_subject_from_lines(lines, number)
    if bracketed_result:
        print(f"{get_current_time()} ✅ [SUCCESS] [_find_title_from_lines] Completed (bracketed subject). Found: '{bracketed_result}'")
        return bracketed_result

    header_re = re.compile(
        rf"(?:^|\s)(?i:(?:Demanda|Item\s+de\s+Trabalho)\s+)?{re.escape(number)}\s*:\s*(.*)$"
    )
    for idx, line in enumerate(lines):
        match = header_re.search(line)
        if match:
            result = _collect_title_from_line_match(lines, idx, match.group(1))
            if result:
                print(f"{get_current_time()} ✅ [SUCCESS] [_find_title_from_lines] Completed (header). Found: '{result}'")
                return result

    ewm_re = re.compile(r"(?:^|\s)(?i:T[íi]tulo)\s*:\s*\*?\s*(.*)$")
    for idx, line in enumerate(lines):
        match = ewm_re.search(line)
        if match:
            result = _collect_title_from_line_match(lines, idx, match.group(1))
            if result:
                print(f"{get_current_time()} ✅ [SUCCESS] [_find_title_from_lines] Completed (EWM). Found: '{result}'")
                return result

    quoted_result = _find_quoted_subject_from_lines(lines, number)
    if quoted_result:
        print(f"{get_current_time()} ✅ [SUCCESS] [_find_title_from_lines] Completed (quoted subject). Found: '{quoted_result}'")
        return quoted_result

    print(f"{get_current_time()} ℹ️ [LOG] [_find_title_from_lines] No match found.")
    return None


def _find_title_by_header(text, number, marker_end):
    """
    Busca o título usando o padrão de cabeçalho padrão.

    Parameters:
        text (str): The parsed text from the PDF.
        number (str): The demand number to anchor the search.
        marker_end (str): Regex pattern for the end of the field.

    Returns:
        str or None: The matched title, if found.
    """
    print(f"{get_current_time()} 🔹 [STEP] [_find_title_by_header] Starting for number: {number}")
    match = re.search(
        rf"(?i:(?:Demanda|Item\s+de\s+Trabalho)\s+)?{re.escape(number)}\s*:\s*(.+?){marker_end}",
        text,
    )
    if match:
        result = clean_title(match.group(1))
        print(f"{get_current_time()} ✅ [SUCCESS] [_find_title_by_header] Completed. Found: '{result}'")
        return result
    print(f"{get_current_time()} ℹ️ [LOG] [_find_title_by_header] No match found.")
    return None


def _find_title_by_id_only(text, number):
    """
    Busca o título considerando apenas o ID da demanda no texto.

    Parameters:
        text (str): The parsed text from the PDF.
        number (str): The demand number to anchor the search.

    Returns:
        str or None: The matched title, if found.
    """
    print(f"{get_current_time()} 🔹 [STEP] [_find_title_by_id_only] Starting for number: {number}")
    match = re.search(rf"\b{re.escape(number)}\s*:\s*(.{{1,300}})", text)
    if match:
        colon_split = r"\s+(?:Status|STATUS|Resolução|RESOLUÇÃO|Sistema de Origem|Tipo|Solicitante)\s*:"
        section_split = r"\s+(?:Origem|Detalhes|Descrição|Sistema e Contrato|Visão Geral)\b"
        candidate = re.split(
            rf"(?:{colon_split}|{section_split})",
            match.group(1),
            maxsplit=1,
        )
        result = clean_title(candidate[0])
        print(f"{get_current_time()} ✅ [SUCCESS] [_find_title_by_id_only] Completed. Found: '{result}'")
        return result
    print(f"{get_current_time()} ℹ️ [LOG] [_find_title_by_id_only] No match found.")
    return None


def _find_title_by_ewm_format(text, marker_end):
    """
    Busca o título utilizando formato específico de exportações EWM.

    Parameters:
        text (str): The parsed text from the PDF.
        marker_end (str): Regex pattern for the end of the field.

    Returns:
        str or None: The matched title, if found.
    """
    print(f"{get_current_time()} 🔹 [STEP] [_find_title_by_ewm_format] Starting search")
    match = re.search(r"(?i:Título)\s*:\s*\*?\s*(.+?)" + marker_end, text)
    if match:
        result = clean_title(match.group(1))
        print(f"{get_current_time()} ✅ [SUCCESS] [_find_title_by_ewm_format] Completed. Found: '{result}'")
        return result
    print(f"{get_current_time()} ℹ️ [LOG] [_find_title_by_ewm_format] No match found.")
    return None


def _strip_trailing_ewm_event(text):
    """Removes a trailing EWM change/mention event header (including author name) from linearized text."""
    m_email_ev = re.search(
        r"\s*<([^>\s]+)@[^>\s]+>\s+(?:alterad[oa]|criad[oa]|comentou|changed|created|modified|commented|updated)\b",
        text,
        re.IGNORECASE,
    )
    if m_email_ev:
        before = text[:m_email_ev.start()].rstrip()
        first_tok = re.split(r"[._-]", _fold_text(m_email_ev.group(1)).lower())[0]
        if len(first_tok) >= 3:
            words = list(re.finditer(r"\S+", before))
            for wm in reversed(words[-8:]):
                if _fold_text(wm.group(0)).lower() == first_tok:
                    return before[:wm.start()].rstrip()
        return re.sub(
            r"\s+(?:[A-ZÀ-Ý][a-zà-ÿ'-]+(?:\s+(?:de|da|do|das|dos|e|[A-ZÀ-Ý][a-zà-ÿ'-]+)){0,4})$",
            "",
            before,
        ).rstrip()

    m_mention_ev = re.search(r"\b(?:mencionou\s+voc[eê]|mentioned\s+you)\b", text, re.IGNORECASE)
    if m_mention_ev:
        before = text[:m_mention_ev.start()].rstrip()
        return re.sub(
            r"\s+(?:[A-ZÀ-Ý][a-zà-ÿ'-]+(?:\s+(?:de|da|do|das|dos|e|[A-ZÀ-Ý][a-zà-ÿ'-]+)){0,4})$",
            "",
            before,
        ).rstrip()

    return text


def _find_title_by_ewm_email_summary(text, number, colon_markers_group):
    """
    Fallback em texto linearizado para extrair o campo Sumarização/Resumo/Summary de e-mails ALM/EWM.
    """
    print(f"{get_current_time()} 🔹 [STEP] [_find_title_by_ewm_email_summary] Starting for number: {number}")
    if not is_ewm_email_pdf(text):
        return None

    anchor_re = re.compile(
        rf"(?:(?:(?:UI|IU)\s+da\s+web|Web\s+UI)\s*:\s*https?://[^\s]*/com\.ibm\.team\.workitem\.WorkItem/{re.escape(number)}\b|\bId\s*:\s*{re.escape(number)}\b)",
        re.IGNORECASE,
    )
    strict_end = rf"(?:(?={_EWM_EMAIL_INLINE_MARKERS_RE.pattern})|(?=\s+{colon_markers_group}))"
    summary_re_strict = re.compile(r"\b(?i:Sumariza[çc][ãa]o|Sum[áa]rio|Resumo|Summary)\s*:\s*(.+?)" + strict_end)
    summary_re_tail = re.compile(r"\b(?i:Sumariza[çc][ãa]o|Sum[áa]rio|Resumo|Summary)\s*:\s*(.+)$")

    section_stop_re = re.compile(r"\b(?:Descri[çc][ãa]o|Description|Discuss[ãa]o|Discussion)\b", re.IGNORECASE)

    for anchor in anchor_re.finditer(text):
        forward_slice = text[anchor.start() : anchor.end() + 600]
        backward_slice = text[max(0, anchor.start() - 300) : anchor.start()]
        slice_pairs = ((forward_slice, True), (backward_slice, False))
        for summary_re, strip_event in ((summary_re_strict, False), (summary_re_tail, True)):
            for text_slice, is_forward in slice_pairs:
                match = summary_re.search(text_slice)
                if not match:
                    continue
                between = text_slice[:match.start()] if is_forward else text_slice[match.end():]
                if section_stop_re.search(between):
                    continue
                raw_val = _strip_trailing_ewm_event(match.group(1)) if strip_event else match.group(1)
                result = clean_title(raw_val)
                if result:
                    print(f"{get_current_time()} ✅ [SUCCESS] [_find_title_by_ewm_email_summary] Completed. Found: '{result}'")
                    return result

    print(f"{get_current_time()} ℹ️ [LOG] [_find_title_by_ewm_email_summary] No match found.")
    return None


def _find_title_by_bracketed_subject(text, number):
    """
    Fallback em texto linearizado para extrair o título de assuntos com ID entre colchetes,
    como '[Item de Trabalho 4313065] <título> [s]'.
    """
    print(f"{get_current_time()} 🔹 [STEP] [_find_title_by_bracketed_subject] Starting for number: {number}")
    pattern = (
        rf"\[(?:item\s+de\s+trabalho|work\s+item|demanda|defeito|tarefa|hist[óo]ria|bug|task|story|defect)\s+{re.escape(number)}\]\s*(.+?)"
        rf"(?=\s+(?:De|From|Para|To|Cc|Data|Date|Enviad[ao]\s+em|Sent|Assunto|Subject|Anexos|Attachments|CUIDADO|(?:UI|IU)\s+da\s+web|Web\s+UI)\s*:|$)"
    )
    match = re.search(pattern, text, re.IGNORECASE)
    if match:
        raw_title = _strip_ewm_subject_role_suffix(match.group(1), allow_copy_num=False)
        result = clean_title(raw_title)
        if result:
            print(f"{get_current_time()} ✅ [SUCCESS] [_find_title_by_bracketed_subject] Completed. Found: '{result}'")
            return result
    print(f"{get_current_time()} ℹ️ [LOG] [_find_title_by_bracketed_subject] No match found.")
    return None


def _find_title_by_quoted_subject(text, number):
    """
    Fallback em texto linearizado para extrair o título de assuntos citados entre aspas,
    como "item de trabalho '5490782: <título>' [s]".
    """
    print(f"{get_current_time()} 🔹 [STEP] [_find_title_by_quoted_subject] Starting for number: {number}")
    pattern = (
        rf"(?:item\s+de\s+trabalho|work\s+item|demanda)\s*(['\"‘“])\s*{re.escape(number)}\s*:\s*(.+?)"
        rf"(?=\s+(?:De|From|Para|To|Cc|Data|Date|Enviad[ao]\s+em|Sent|Assunto|Subject|Anexos|Attachments|CUIDADO|(?:UI|IU)\s+da\s+web|Web\s+UI)\s*:|$)"
    )
    match = re.search(pattern, text, re.IGNORECASE)
    if match:
        raw_title = _strip_at_closing_quote(match.group(2), match.group(1))
        result = clean_title(raw_title)
        if result:
            print(f"{get_current_time()} ✅ [SUCCESS] [_find_title_by_quoted_subject] Completed. Found: '{result}'")
            return result
    print(f"{get_current_time()} ℹ️ [LOG] [_find_title_by_quoted_subject] No match found.")
    return None


def find_title(text, number, raw_text=None):
    """
    Procura o título tanto no cabeçalho com ':' quanto no campo Título.

    Parameters:
        text (str): The complete parsed text from the PDF.
        number (str): The identified demand number.
        raw_text (str, optional): Raw extracted PDF text with line breaks preserved.

    Returns:
        str or None: The title, if any strategy successfully extracts it.
    """
    print(f"{get_current_time()} 🔹 [STEP] [find_title] Starting execution for number: {number}")
    source_for_lines = raw_text if raw_text is not None else (text if "\n" in text else None)
    if source_for_lines is not None:
        line_result = _find_title_from_lines(source_for_lines, number)
        if line_result:
            print(f"{get_current_time()} ✅ [SUCCESS] [find_title] Completed. Found title: '{line_result}'")
            return line_result

    colon_markers_group = "(?:" + "|".join(map(re.escape, _COLON_MARKERS_VARIANTS)) + r")\s*:"
    section_markers_group = "(?:" + "|".join(map(re.escape, _SECTION_MARKERS_VARIANTS)) + r")\b"
    marker_end = rf"(?=\s+(?:{colon_markers_group}|{section_markers_group})|$)"
    result = (
        _find_title_by_ewm_email_summary(text, number, colon_markers_group) or
        _find_title_by_bracketed_subject(text, number) or
        _find_title_by_quoted_subject(text, number) or
        _find_title_by_header(text, number, marker_end) or
        _find_title_by_id_only(text, number) or
        _find_title_by_ewm_format(text, marker_end)
    )
    if result:
        print(f"{get_current_time()} ✅ [SUCCESS] [find_title] Completed. Found title: '{result}'")
    else:
        print(f"{get_current_time()} ℹ️ [LOG] [find_title] No title pattern matched.")
    return result


def _find_number_by_pattern(text):
    """
    Tenta localizar o número usando padrões específicos de expressões regulares.

    Parameters:
        text (str): The PDF text to search.

    Returns:
        str or None: The matched demand number, if found.
    """
    print(f"{get_current_time()} 🔹 [STEP] [_find_number_by_pattern] Starting search")
    patterns = (
        r"^\s*(\d{5,8})\s*:",
        r"(?:(?:UI|IU)\s+da\s+web|Web\s+UI)\s*:\s*https?://[^\s]*/com\.ibm\.team\.workitem\.WorkItem/(\d{5,8})\b",
        r"\bId\s*:\s*(\d{5,8})\b(?=\s+(?:Tipo|Type|Sumariza[çc][ãa]o|Sum[áa]rio|Resumo|Summary|T[íi]tulo|Title|[ÁA]rea\s+da\s+[Ee]quipe|Team\s+Area|Arquivado|Filed\s+Against|Status|Estado|State)\s*:)",
        r"\[(?:Item\s+de\s+Trabalho|Work\s+Item|Demanda|Defeito|Tarefa|Hist[óo]ria|Bug|Task|Story|Defect)\s+(\d{5,8})\]",
        r"(?:Demanda|Item\s+de\s+Trabalho|Work\s+Item)\s*['\"‘’“”#]?\s*(\d{6,8})\b",
        r"com\.ibm\.team\.workitem\.WorkItem/(\d{5,8})\b",
    )
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            result = match.group(1)
            print(f"{get_current_time()} ✅ [SUCCESS] [_find_number_by_pattern] Completed. Found: {result}")
            return result
    print(f"{get_current_time()} ℹ️ [LOG] [_find_number_by_pattern] No match found.")
    return None


def _find_number_by_fallback(text):
    """
    Fallback para PDFs que removem o rótulo, mas deixam o ID no cabeçalho.

    Parameters:
        text (str): The PDF text to search.

    Returns:
        str or None: The matched demand number, if found.
    """
    print(f"{get_current_time()} 🔹 [STEP] [_find_number_by_fallback] Starting search")
    for match in re.finditer(r"\b(\d{7})\b", text):
        value = match.group(1)
        context = text[max(0, match.start() - 20):match.start()].lower()
        if not re.search(r"(?:data|cpf|cnpj|processo|id)\s*$", context):
            print(f"{get_current_time()} ✅ [SUCCESS] [_find_number_by_fallback] Completed. Found: {value}")
            return value
    print(f"{get_current_time()} ℹ️ [LOG] [_find_number_by_fallback] No match found.")
    return None


def find_number(text):
    """
    Prioriza números no cabeçalho e evita confundir datas/IDs com a demanda.

    Parameters:
        text (str): The PDF text content.

    Returns:
        str or None: The extracted number, if found.
    """
    print(f"{get_current_time()} 🔹 [STEP] [find_number] Starting search")
    result = _find_number_by_pattern(text) or _find_number_by_fallback(text)
    if result:
        print(f"{get_current_time()} ✅ [SUCCESS] [find_number] Completed. Found number: {result}")
    else:
        print(f"{get_current_time()} ℹ️ [LOG] [find_number] No demand number pattern matched.")
    return result


def extract_text_from_pdf(pdf_path):
    """
    Lê o conteúdo do PDF, limitado às primeiras 3 páginas.
    """
    print(f"{get_current_time()} 🔹 [STEP] [extract_text_from_pdf] Starting reading: {pdf_path.name}")
    try:
        reader = PdfReader(pdf_path)
        if getattr(reader, "is_encrypted", False):
            try:
                reader.decrypt("")
            except Exception:
                pass
        pages_text = []
        for idx, page in enumerate(reader.pages[:3]):
            try:
                extracted = page.extract_text()
                if extracted:
                    pages_text.append(extracted)
            except Exception as page_err:
                log_error_line(f"{get_current_time()} 🔴 [ERROR] [extract_text_from_pdf] Failed page {idx + 1} of {pdf_path.name}: {page_err}")
        result = "\n".join(pages_text)
        print(f"{get_current_time()} ✅ [SUCCESS] [extract_text_from_pdf] Completed text extraction.")
        return result
    except Exception as e:
        log_error_line(f"{get_current_time()} 🔴 [ERROR] [extract_text_from_pdf] Failed to read PDF {pdf_path.name}: {e}")
        raise


def is_demanda_pdf(text):
    """
    Verifica se o texto do PDF possui indícios fortes de ser um documento de demanda.
    
    Parameters:
        text (str): Texto extraído do PDF.
        
    Returns:
        bool: True se parecer uma demanda, False caso contrário.
    """
    print(f"{get_current_time()} 🔹 [STEP] [is_demanda_pdf] Checking if PDF is a demand.")
    if not text:
        return False
        
    text_folded = _fold_text(text).lower()
    
    strong_terms = [
        "gestao de demandas",
        "demandas (siged)",
        "ibm engineering workflow management",
        "com.ibm.team.workitem.workitem",
    ]
    
    if any(term in text_folded for term in strong_terms):
        print(f"{get_current_time()} ✅ [SUCCESS] [is_demanda_pdf] Strong term found. It is a demand.")
        return True

    if is_ewm_email_pdf(text):
        print(f"{get_current_time()} ✅ [SUCCESS] [is_demanda_pdf] EWM email notification identified. It is a demand.")
        return True
        
    has_demanda = "demanda" in text_folded
    has_tipo_demanda = bool(re.search(r"\btipo\s*:\s*demanda\b", text_folded))
    
    form_fields = [
        "detalhes", "origem", "status:", "solicitante:", "titulo:",
        "sumarizacao:", "sumario:", "resumo:", "area da equipe:",
        "arquivado com relacao a:", "ui da web:", "iu da web:",
    ]
    found_fields = sum(1 for field in form_fields if field in text_folded)
    
    if has_tipo_demanda or (has_demanda and found_fields >= 2):
        print(f"{get_current_time()} ✅ [SUCCESS] [is_demanda_pdf] Conjunction of terms found. It is a demand.")
        return True
        
    print(f"{get_current_time()} ℹ️ [LOG] [is_demanda_pdf] Not identified as a demand.")
    return False


def extract_info_from_filename(filename):
    """
    Extrai número e título de nomes de arquivo no formato de notificação de item de trabalho EWM
    como fallback quando a extração do conteúdo do PDF não encontra ambos.
    """
    if not filename:
        return None, None
    normalized = unicodedata.normalize("NFKC", filename)
    stem = normalized[:-4] if normalized.lower().endswith(".pdf") else normalized

    match = _WORKITEM_FILENAME_RE.search(stem)
    if match:
        open_quote, numero, raw_rest = match.groups()
        raw_title = _strip_at_closing_quote(raw_rest, open_quote)
        titulo = clean_title(raw_title)
        if titulo:
            return numero, titulo

    bracket_match = _BRACKETED_WORKITEM_FILENAME_RE.search(stem)
    if bracket_match:
        numero, raw_rest = bracket_match.groups()
        raw_title = _strip_ewm_subject_role_suffix(raw_rest, allow_copy_num=True)
        titulo = clean_title(raw_title)
        if titulo:
            return numero, titulo

    return None, None


def extract_info_from_pdf(pdf_path):
    """
    Lê o PDF e tenta extrair o número da demanda e o título com base em padrões resilientes.

    Parameters:
        pdf_path (Path): Path object to the PDF file.

    Returns:
        tuple: (numero, titulo, text) strings, or (None, None, "") if extraction fails.
    """
    print(f"{get_current_time()} 🔹 [STEP] [extract_info_from_pdf] Starting analysis on: {pdf_path.name}")
    try:
        raw_text = extract_text_from_pdf(pdf_path)
        text = normalize_pdf_text(raw_text)
        numero = find_number(text)
        titulo = find_title(text, numero, raw_text=raw_text) if numero else None

        if not (numero and titulo):
            fn_numero, fn_titulo = extract_info_from_filename(pdf_path.name)
            if fn_numero and fn_titulo:
                if not numero or (not titulo and (numero == fn_numero or not is_demanda_pdf(text))):
                    numero, titulo = fn_numero, fn_titulo
                    print(f"{get_current_time()} ℹ️ [LOG] [extract_info_from_pdf] Fallback pelo nome do arquivo aplicado. Numero: {numero}, Titulo: {titulo}")

        print(f"{get_current_time()} ✅ [SUCCESS] [extract_info_from_pdf] Completed extraction for {pdf_path.name}. Numero: {numero}, Titulo: {titulo}")
        return numero, titulo, text
    except Exception as e:
        log_error_line(f"{get_current_time()} 🔴 [ERROR] [extract_info_from_pdf] Erro ao processar o arquivo {pdf_path.name}: {e}")
        log_error_line(f"{get_current_time()} 🔴 [ERROR] [extract_info_from_pdf] How to fix: Ensure the file is a valid, readable PDF document.")
        return None, None, ""


def sanitize_filename(filename):
    """
    Remove caracteres inválidos para nomes de arquivos no sistema operacional.

    Parameters:
        filename (str): The base filename string.

    Returns:
        str: A clean, sanitized string suitable for file naming.
    """
    print(f"{get_current_time()} 🔹 [STEP] [sanitize_filename] Starting with filename: '{filename}'")
    clean = re.sub(r'[\\/*?:"<>|\n\r]', "", filename)
    clean = re.sub(r"\s+", " ", clean).strip().rstrip(".")
    
    # Limita o tamanho do título para evitar erros do sistema operacional (WinError 123)
    if len(clean) > 255:
        clean = clean[:255].strip()
        
    result = clean or "SEM_TITULO"
    print(f"{get_current_time()} ✅ [SUCCESS] [sanitize_filename] Completed. Final name: '{result}'")
    return result


def unique_path(path):
    """
    Evita colisões também em sistemas com comparação de nomes sem distinção de caixa.

    Parameters:
        path (Path): The desired file Path object.

    Returns:
        Path: A path guaranteed to not exist yet.
    """
    print(f"{get_current_time()} 🔹 [STEP] [unique_path] Starting check for path: {path.name}")
    if not path.exists():
        print(f"{get_current_time()} ✅ [SUCCESS] [unique_path] Completed. Path is unique.")
        return path
    for suffix in range(2, 10000):
        candidate = path.with_name(f"{path.stem} ({suffix}){path.suffix}")
        if not candidate.exists():
            print(f"{get_current_time()} ✅ [SUCCESS] [unique_path] Completed. Found unique suffix: {suffix}")
            return candidate
    log_error_line(f"{get_current_time()} 🔴 [ERROR] [unique_path] Não foi possível encontrar nome livre para '{path.name}'")
    raise OSError(f"Não foi possível encontrar nome livre para '{path.name}'")


def get_file_time(filepath):
    """
    Retrieves the file's modification time, falling back safely if timestamps are invalid.
    """
    print(f"{get_current_time()} 🔹 [STEP] [get_file_time] Starting extraction for: {filepath.name}")
    try:
        stat = os.stat(filepath)
    except OSError as e:
        log_error_line(f"{get_current_time()} 🔴 [ERROR] [get_file_time] OS Error getting file time for '{filepath.name}': {e}")
        return None
    except Exception as e:
        log_error_line(f"{get_current_time()} 🔴 [ERROR] [get_file_time] Unexpected error getting file time for '{filepath.name}': {e}")
        return None

    for ts_attr in ("st_mtime", "st_ctime"):
        ts = getattr(stat, ts_attr, None)
        if ts is not None:
            try:
                result = datetime.fromtimestamp(ts)
                print(f"{get_current_time()} ✅ [SUCCESS] [get_file_time] Completed. Time: {result}")
                return result
            except (OSError, OverflowError, ValueError):
                continue

    result = datetime.now()
    print(f"{get_current_time()} ✅ [SUCCESS] [get_file_time] Completed with current time fallback: {result}")
    return result


def _extract_rest_if_valid_boundary(filename, length, fmt):
    """
    Verifies that filename[:length] ends on a valid separator or extension boundary
    and returns the remaining filename with any leading separator stripped.
    """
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


def needs_datetime_completion(fmt):
    """Returns True if any date/time component (month, day, hour, minute, second) is missing from fmt."""
    if not fmt:
        return True
    has_month = any(tok in fmt for tok in ("%m", "%B", "%b"))
    has_hour = any(tok in fmt for tok in ("%H", "%I"))
    return not (has_month and "%d" in fmt and has_hour and "%M" in fmt and "%S" in fmt)


def complete_datetime_from_file(dt, fmt, file_dt):
    """
    Completes only the missing date/time components in `dt` (according to `fmt`)
    using the file's modification timestamp `file_dt`.
    """
    if not fmt:
        return file_dt

    year = dt.year
    has_month = any(tok in fmt for tok in ("%m", "%B", "%b"))
    month = dt.month if has_month else file_dt.month

    if "%d" in fmt:
        day = dt.day
    else:
        max_day = calendar.monthrange(year, month)[1]
        day = min(file_dt.day, max_day)

    has_hour = any(tok in fmt for tok in ("%H", "%I"))
    hour = dt.hour if has_hour else file_dt.hour
    minute = dt.minute if "%M" in fmt else file_dt.minute
    second = dt.second if "%S" in fmt else file_dt.second

    return datetime(year, month, day, hour, minute, second)


def parse_date_prefix(filename):
    """
    Attempts to parse date/time prefix from the filename based on known full and partial formats.
    
    Args:
        filename (str): The name of the file to parse.
        
    Returns:
        tuple: (parsed_datetime, remaining_filename, matched_format_string)
               Returns (None, filename, None) if parsing fails.
    """
    print(f"{get_current_time()} 🔹 [STEP] [parse_date_prefix] Starting parsing for: '{filename}'")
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
                print(f"{get_current_time()} ✅ [SUCCESS] [parse_date_prefix] Completed. Found: {dt}")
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
        "%Y",
    ]
    
    for length in range(25, 3, -1):
        if length > len(filename):
            continue
        prefix = filename[:length]
        for fmt in formats:
            if fmt == "%Y" and not (length == 4 and prefix.isdigit()):
                continue
            try:
                dt = datetime.strptime(prefix, fmt)
                if not (1900 <= dt.year <= 2100):
                    continue
                if any(c in fmt for c in ("%Y%m", "%y%m", "%m%d", "%H%M", "%M%S")) and dt.strftime(fmt) != prefix:
                    continue
                rest_candidate = _extract_rest_if_valid_boundary(filename, length, fmt)
                if rest_candidate is not None:
                    print(f"{get_current_time()} ✅ [SUCCESS] [parse_date_prefix] Completed. Found: {dt}")
                    return dt, rest_candidate, fmt
            except ValueError:
                continue
    print(f"{get_current_time()} ℹ️ [LOG] [parse_date_prefix] No date prefix found.")
    return None, filename, None


def generate_new_filename(filename, filepath):
    """
    Generates the targeted standard filename using parsed or file system dates.
    """
    print(f"{get_current_time()} 🔹 [STEP] [generate_new_filename] Starting for: '{filename}'")
    prefix_match = re.match(r"^(\[ .*? \] - )(.*)$", filename)
    if prefix_match:
        existing_prefix = prefix_match.group(1)
        name_to_parse = prefix_match.group(2)
    else:
        existing_prefix = ""
        name_to_parse = filename

    dt, rest_of_name, fmt = parse_date_prefix(name_to_parse)
    target_fmt = "%Y.%m.%d-%H.%M.%S"
    suffix = filepath.suffix
    has_real_ext = bool(suffix and re.match(r"^\.[A-Za-z0-9]{1,10}$", suffix) and not suffix[1:].isdigit())

    if dt:
        formatted_existing = dt.strftime(target_fmt)
        if fmt == target_fmt and (
            name_to_parse.startswith(formatted_existing + " - ")
            or (has_real_ext and name_to_parse == formatted_existing + suffix)
            or name_to_parse == formatted_existing
        ):
            print(f"{get_current_time()} ✅ [SUCCESS] [generate_new_filename] Already perfectly formatted.")
            return None, "Already perfectly formatted with date prefix"
            
        if needs_datetime_completion(fmt):
            file_dt = get_file_time(filepath)
            if not file_dt:
                log_error_line(f"{get_current_time()} 🔴 [ERROR] [generate_new_filename] Cannot process without a valid date.")
                return None, "Cannot process without a valid date in file metadata"
            dt = complete_datetime_from_file(dt, fmt, file_dt)
    else:
        dt = get_file_time(filepath)
        if not dt:
            log_error_line(f"{get_current_time()} 🔴 [ERROR] [generate_new_filename] Cannot process without a valid date.")
            return None, "Cannot process without a valid date in file metadata"
            
        rest_of_name = name_to_parse
        
        if rest_of_name.startswith(' - '):
            rest_of_name = rest_of_name[3:]
        elif rest_of_name.startswith('- ') or rest_of_name.startswith(' -'):
            rest_of_name = rest_of_name[2:]

    formatted_dt = dt.strftime(target_fmt)
    
    if dt and ((has_real_ext and rest_of_name == suffix) or rest_of_name == ""):
        new_name = f"{existing_prefix}{formatted_dt}{rest_of_name}"
    else:
        prefix = f"{existing_prefix}{formatted_dt} - "
        if suffix and rest_of_name.endswith(suffix):
            rest_of_name_stem = rest_of_name[:-len(suffix)]
        else:
            rest_of_name_stem = rest_of_name
            
        max_allowed = min(255, 258 - len(str(filepath.parent)))
        available_for_stem = max_allowed - len(prefix) - len(suffix)
        if available_for_stem < 10:
            available_for_stem = 10
            
        if len(rest_of_name_stem) > available_for_stem:
            rest_of_name_stem = rest_of_name_stem[:available_for_stem].strip().rstrip(".")
            
        new_name = f"{prefix}{rest_of_name_stem}{suffix}"
    
    if new_name == filename:
        print(f"{get_current_time()} ✅ [SUCCESS] [generate_new_filename] Already perfectly formatted.")
        return None, "Already perfectly formatted with date prefix"
        
    print(f"{get_current_time()} ✅ [SUCCESS] [generate_new_filename] Generated new name: '{new_name}'")
    return new_name, None


def process_and_rename_by_time(filepath):
    """
    Handles the date extraction and renaming operation for a file.
    """
    print(f"{get_current_time()} 🔹 [STEP] [process_and_rename_by_time] Starting for: {filepath.name}")
    
    new_name, skip_reason = generate_new_filename(filepath.name, filepath)
    if not new_name:
        print(f"{get_current_time()} ℹ️ [LOG] [process_and_rename_by_time] Skipping '{filepath.name}': {skip_reason}")
        return "IGNORED"
        
    try:
        if filepath.name.lower() == new_name.lower():
            if filepath.name != new_name:
                temp_path = filepath.with_name(new_name + ".tmp")
                _safe_rename(filepath, temp_path)
                _safe_rename(temp_path, filepath.with_name(new_name))
                print(f"{get_current_time()} ✅ [SUCCESS] [process_and_rename_by_time] Renamed (case adjustment): '{filepath.name}' -> '{new_name}'")
                return "SUCCESS"
            return "IGNORED"
            
        new_filepath = unique_path(filepath.with_name(new_name))
        _safe_rename(filepath, new_filepath)
        print(f"{get_current_time()} ✅ [SUCCESS] [process_and_rename_by_time] Renamed: '{filepath.name}' -> '{new_filepath.name}'")
        return "SUCCESS"
    except Exception as e:
        log_error_line(f"{get_current_time()} 🔴 [ERROR] [process_and_rename_by_time] Falha ao renomear '{filepath.name}': {e}")
        return "ERROR"


def load_spacy_model(lang_code):
    """
    Loads spacy and the appropriate NLP model based on language.
    Falls back to other installed models or None (rule-based fallback) if unavailable.
    """
    func_name = "load_spacy_model"
    print(f"{get_current_time()} 🔹 [STEP] [{func_name}] Starting - Parameters: lang_code={lang_code}")
    if spacy is None:
        print(f"{get_current_time()} ℹ️ [LOG] [{func_name}] Spacy not available; using rule-based fallback.")
        return None

    spacy_models_map = {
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
    primary = spacy_models_map.get(lang_code, "xx_ent_wiki_sm")
    candidates = [primary] + [m for m in ("xx_ent_wiki_sm", "pt_core_news_sm", "en_core_web_sm") if m != primary]

    for model_name in candidates:
        if model_name in nlp_models_cache:
            print(f"{get_current_time()} ✅ [SUCCESS] [{func_name}] Found in cache: {model_name}")
            return nlp_models_cache[model_name]
        try:
            try:
                model_module = importlib.import_module(model_name)
                model = model_module.load()
            except (ImportError, AttributeError):
                model = spacy.load(model_name)
            nlp_models_cache[model_name] = model
            print(f"{get_current_time()} ✅ [SUCCESS] [{func_name}] Loaded: {model_name}")
            return model
        except Exception:
            continue

    print(f"{get_current_time()} ℹ️ [LOG] [{func_name}] No Spacy model could be loaded for '{lang_code}'; using rule-based fallback.")
    return None


def abbreviate_words(text, nlp_model, target_pos, preserve_first=True, protect_first_n=100):
    """
    Abbreviates words in text matching specific POS tags.
    """
    func_name = "abbreviate_words"
    print(f"{get_current_time()} 🔹 [STEP] [{func_name}] Starting - Parameters: target_pos={target_pos}, preserve_first={preserve_first}")
    try:
        print(f"{get_current_time()} 🔹 [STEP] [{func_name}] Abbreviating words based on POS tags.")
        if not text or text.upper() == "EMPTY":
            print(f"{get_current_time()} ✅ [SUCCESS] [{func_name}] Empty text, nothing to abbreviate.")
            return ""

        if nlp_model is None:
            words = text.split()
            pos = 0
            out_words = []
            for idx, word in enumerate(words):
                has_alpha = any(c.isalpha() for c in word)
                if pos >= protect_first_n and has_alpha and len(word) > 4 and not (preserve_first and idx == 0):
                    out_words.append(word[:3] + ".")
                else:
                    out_words.append(word)
                pos += len(word) + 1
            return " ".join(out_words).strip()

        doc = nlp_model(text)
        out = ""
        first_alpha_seen = False

        for token in doc:
            word = token.text
            has_alpha = any(c.isalpha() for c in word)

            is_candidate = token.pos_ in target_pos and has_alpha and len(word) > 4

            if has_alpha and preserve_first and not first_alpha_seen:
                is_candidate = False
                first_alpha_seen = True

            if token.idx < protect_first_n:
                is_candidate = False

            if is_candidate:
                out += word[:3] + "." + token.whitespace_
            else:
                out += word + token.whitespace_

        res = out.strip()
        print(f"{get_current_time()} ✅ [SUCCESS] [{func_name}] Abbreviated result length: {len(res)}")
        return res
    except Exception as e:
        log_error_line(f"{get_current_time()} 🔴 [ERROR] [{func_name}] Failed to abbreviate words: {e}")
        return text


def apply_abbreviation_phases(summary, nlp_model):
    """
    Applies progressive abbreviation rules to the summary if it exceeds 255 chars.
    """
    func_name = "apply_abbreviation_phases"
    print(f"{get_current_time()} 🔹 [STEP] [{func_name}] Starting - Parameters: summary evaluation")
    if len(summary) <= 255:
        print(f"{get_current_time()} ✅ [SUCCESS] [{func_name}] Summary is within limit, no abbreviation needed.")
        return summary

    print(f"{get_current_time()} 🔹 [STEP] [{func_name}] Summary > 255 chars. Applying NLP abbreviation phases.")

    # Phase 1: Abbreviate Adverbs (ADV)
    adv_pos = ["ADV"]
    summary = abbreviate_words(summary, nlp_model, adv_pos)
    if len(summary) <= 255:
        print(f"{get_current_time()} ✅ [SUCCESS] [{func_name}] Completed at Phase 1.")
        return summary

    # Phase 2: Abbreviate Adjectives and Verbs (ADJ, VERB)
    adj_verb_pos = ["ADJ", "VERB"]
    summary = abbreviate_words(summary, nlp_model, adj_verb_pos)
    if len(summary) <= 255:
        print(f"{get_current_time()} ✅ [SUCCESS] [{func_name}] Completed at Phase 2.")
        return summary

    # Phase 3: Abbreviate Nouns and Proper Nouns (NOUN, PROPN)
    noun_pos = ["NOUN", "PROPN"]
    summary = abbreviate_words(summary, nlp_model, noun_pos)
    if len(summary) <= 255:
        print(f"{get_current_time()} ✅ [SUCCESS] [{func_name}] Completed at Phase 3.")
        return summary

    # Phase 4: Abbreviate all
    all_pos = ["ADV", "ADJ", "VERB", "NOUN", "PROPN"]
    summary = abbreviate_words(summary, nlp_model, all_pos)

    if len(summary) > 255:
        if nlp_model is not None:
            doc = nlp_model(summary)
            truncated = ""
            for token in doc:
                if len(truncated) + len(token.text) + 3 > 255:
                    break
                truncated += token.text + token.whitespace_
            summary = truncated.strip() + "..."
        else:
            summary = summary[:252].rstrip() + "..."

    print(f"{get_current_time()} ✅ [SUCCESS] [{func_name}] Completed NLP abbreviation phases (all phases).")
    return summary


def is_all_uppercase_title(title: str) -> bool:
    """
    Retorna True se o título estiver inteiramente em letras maiúsculas.
    """
    return sum(c.isalpha() for c in title) > 4 and title.isupper()


def prettify_name_logic(name: str, nlp_model) -> str:
    """
    Applies the prettification logic to a filename string.
    """
    func_name = "prettify_name_logic"
    print(f"{get_current_time()} 🔹 [STEP] [{func_name}] Starting - Applying prettify name logic")
    
    # 1. CamelCase splitting: add space between lowercase/number and uppercase
    name = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', name)
    # Add space between uppercase and uppercase followed by lowercase (e.g., XMLParser -> XML Parser)
    name = re.sub(r'([A-Z])([A-Z][a-z])', r'\1 \2', name)
    
    # 2. Replace underscores with spaces while preserving hyphens
    name = name.replace('_', ' ')
    name = " ".join(name.split())
    
    if not name:
        return name

    was_all_upper = name.isupper()

    if nlp_model is None:
        minor_words = {"a", "o", "as", "os", "e", "de", "da", "do", "das", "dos", "em", "no", "na", "nos", "nas",
                       "por", "para", "com", "sem", "um", "uma", "the", "of", "and", "in", "on", "to", "for", "at", "by"}
        words = name.split()
        formatted = []
        for idx, w in enumerate(words):
            core = re.sub(r"^[^A-Za-zÀ-ÖØ-öø-ÿ]+|[^A-Za-zÀ-ÖØ-öø-ÿ]+$", "", w)
            if not was_all_upper and 2 <= len(core) <= 4 and core.isupper():
                formatted.append(w)
            elif idx == 0 or core.lower() not in minor_words:
                formatted.append(re.sub(r"[A-Za-zÀ-ÖØ-öø-ÿ]", lambda m: m.group(0).upper(), w.lower(), count=1))
            else:
                formatted.append(w.lower())
        result = " ".join(formatted).strip()
        if result:
            result = result[0].upper() + result[1:]
        print(f"{get_current_time()} ✅ [SUCCESS] [{func_name}] Completed prettify name logic (rule-based fallback)")
        return result

    original_text = name
    text_for_nlp = name.lower() if was_all_upper else name
        
    doc = nlp_model(text_for_nlp)
    
    result = ""
    for token in doc:
        word = token.text
        original_word = original_text[token.idx : token.idx + len(word)]
        has_alpha = any(c.isalpha() for c in word)

        if has_alpha:
            if not was_all_upper and 2 <= len(word) <= 4 and original_word.isupper():
                word_fmt = original_word
            elif was_all_upper and token.pos_ == "PROPN" and 2 <= len(word) <= 4 and original_word.isupper():
                word_fmt = original_word
            elif token.pos_ in ["NOUN", "PROPN", "VERB", "AUX", "ADJ", "ADV"]:
                word_fmt = word.capitalize()
            else:
                word_fmt = word.lower()
        else:
            word_fmt = word.lower()

        result += word_fmt + token.whitespace_
        
    result = result.strip()
    
    if result:
        # 4. The first letter of the full filename must be capitalized.
        result = result[0].upper() + result[1:]
        
    print(f"{get_current_time()} ✅ [SUCCESS] [{func_name}] Completed prettify name logic")
    return result


def process_file(filepath):
    """
    Processa um arquivo, sendo ele PDF (extraindo demanda) ou outro formato (apenas data).
    """
    print(f"{get_current_time()} 🔹 [STEP] [process_file] Starting processing for: {filepath.name}")
    
    if filepath.suffix.lower() != ".pdf":
        print(f"{get_current_time()} ℹ️ [LOG] [process_file] O arquivo '{filepath.name}' não é PDF. Aplicando lógica de data-hora.")
        return process_and_rename_by_time(filepath)
        
    # Processamento de PDF
    if re.match(r"^(?:\[ .*? \] - )?\d{4}\.\d{2}\.\d{2}-\d{2}\.\d{2}\.\d{2}(?: - |\.pdf$)", filepath.name, re.IGNORECASE):
        print(f"{get_current_time()} ℹ️ [LOG] [process_file] PDF '{filepath.name}' já começa com data e hora completas. Pulando extração.")
        return "IGNORED"

    if re.match(r"^(?:\[ .*? \] - )?\d{4}\.\d{2}\.\d{2}-\d{2}(?:\.\d{2})?(?: - |\.pdf$)", filepath.name, re.IGNORECASE):
        print(f"{get_current_time()} ℹ️ [LOG] [process_file] PDF '{filepath.name}' está com data/hora parcial. Mantendo nome atual e completando apenas o restante do horário.")
        return process_and_rename_by_time(filepath)

    _pref_match = re.match(r"^(?:\[ .*? \] - )?(.*)$", filepath.name)
    _dt_check, _rest_check, _ = parse_date_prefix(_pref_match.group(1) if _pref_match else filepath.name)
    if _dt_check and re.match(r"^\d{5,8} - .+\.pdf$", _rest_check, re.IGNORECASE):
        print(f"{get_current_time()} ℹ️ [LOG] [process_file] PDF '{filepath.name}' já possui demanda extraída e data parcial. Completando apenas o restante da data/hora.")
        return process_and_rename_by_time(filepath)

    numero, titulo, text = extract_info_from_pdf(filepath)
    
    if not (numero and titulo):
        if not is_demanda_pdf(text):
            print(f"{get_current_time()} ℹ️ [LOG] [process_file] O PDF '{filepath.name}' não é uma demanda. Será renomeado com data-hora.")
            return process_and_rename_by_time(filepath)

        log_error_line(f"{get_current_time()} 🔴 [ERROR] [process_file] Não foi possível extrair número ou título completo de: {filepath.name}")
        return "ERROR"
        
    needs_prettify = is_all_uppercase_title(titulo)
    needs_abbreviation = len(titulo) > 255
    current_nlp = None

    if needs_prettify or needs_abbreviation:
        try:
            lang_code = detect(titulo) if detect is not None else "xx"
        except Exception:
            lang_code = "xx"
        current_nlp = load_spacy_model(lang_code)

    if needs_prettify:
        titulo = prettify_name_logic(titulo, current_nlp)
        # Capitalize contents within square brackets after Title Case conversion
        titulo = re.sub(r'\[(.*?)\]', lambda m: f"[{m.group(1).upper()}]", titulo)

    if needs_abbreviation or len(titulo) > 255:
        titulo = apply_abbreviation_phases(titulo, current_nlp)

    sanitized_titulo = sanitize_filename(titulo)
    
    _pref_match2 = re.match(r"^(\[ .*? \] - )(.*)$", filepath.name)
    _existing_pref2 = _pref_match2.group(1) if _pref_match2 else ""
    _name_for_dt = _pref_match2.group(2) if _pref_match2 else filepath.name
    dt, _, fmt = parse_date_prefix(_name_for_dt)
    
    if dt:
        if needs_datetime_completion(fmt):
            file_dt = get_file_time(filepath)
            if file_dt:
                dt = complete_datetime_from_file(dt, fmt, file_dt)
    else:
        dt = get_file_time(filepath)
        
    if dt:
        formatted_dt = dt.strftime("%Y.%m.%d-%H.%M.%S")
        prefix = f"{_existing_pref2}{formatted_dt} - {numero} - "
    else:
        prefix = f"{_existing_pref2}{numero} - "
        
    suffix = ".pdf"
    max_allowed = min(255, 258 - len(str(filepath.parent)))
    available_for_title = max_allowed - len(prefix) - len(suffix)
    
    if available_for_title < 10:
        available_for_title = 10
        
    if len(sanitized_titulo) > available_for_title:
        sanitized_titulo = sanitized_titulo[:available_for_title].strip().rstrip(".")
        
    new_filename = f"{prefix}{sanitized_titulo}{suffix}"
    
    if filepath.name.lower() == new_filename.lower():
        print(f"{get_current_time()} ℹ️ [LOG] [process_file] Arquivo '{filepath.name}' já possui o nome base correto.")
        if filepath.name != new_filename:
            try:
                temp_path = filepath.with_name(new_filename + ".tmp")
                _safe_rename(filepath, temp_path)
                _safe_rename(temp_path, filepath.with_name(new_filename))
                print(f"{get_current_time()} ✅ [SUCCESS] [process_file] Renomeado (ajuste de caixa): '{filepath.name}' -> '{new_filename}'")
                return "SUCCESS"
            except Exception as e:
                log_error_line(f"{get_current_time()} 🔴 [ERROR] [process_file] Falha ao ajustar caixa de '{filepath.name}': {e}")
                return "ERROR"
        return "IGNORED"
        
    try:
        new_filepath = unique_path(filepath.with_name(new_filename))
        _safe_rename(filepath, new_filepath)
        print(f"{get_current_time()} ✅ [SUCCESS] [process_file] Renomeado: '{filepath.name}' -> '{new_filepath.name}'")
        return "SUCCESS"
    except Exception as e:
        log_error_line(f"{get_current_time()} 🔴 [ERROR] [process_file] Falha ao renomear '{filepath.name}': {e}")
        log_error_line(f"{get_current_time()} 🔴 [ERROR] [process_file] How to fix: Check file permissions.")
        return "ERROR"


def filter_eligible_files(directory):
    """
    Filtra os arquivos elegíveis no diretório.
    """
    eligible = []
    self_name = os.path.basename(__file__)
    self_bat = os.path.splitext(self_name)[0] + ".bat"
    try:
        entries = sorted(directory.iterdir())
    except OSError as e:
        log_error_line(f"{get_current_time()} 🔴 [ERROR] [filter_eligible_files] Erro ao listar diretório '{directory}': {e}")
        return [], False

    for f in entries:
        try:
            if not f.is_file():
                continue
        except OSError:
            continue
        filename = f.name
        if filename.startswith('!-') or filename.startswith('_') or filename in (self_name, self_bat) or filename.lower().endswith(('.py', '.url', '.lnk')):
            continue
        eligible.append(f)
    return eligible, True


def main():
    """
    Main function to orchestrate the scanning and renaming process.

    Returns:
        int: 0 on success or if no items to process, 1 if failures occurred.
    """
    print(f"{get_current_time()} 🔹 [STEP] [main] Starting process")
    resolved_dir, exit_code = resolve_working_directory()
    if resolved_dir is None:
        return exit_code
    current_dir = Path(resolved_dir)
    print(f"{get_current_time()} ℹ️ [LOG] [main] Iniciando o mapeamento de arquivos no diretório corrente: {current_dir}")

    files_to_process, scan_ok = filter_eligible_files(current_dir)
    if not scan_ok:
        return 1
    total_files = len(files_to_process)

    if total_files == 0:
        print(f"{get_current_time()} ℹ️ [LOG] [main] Nenhum arquivo elegível encontrado para processar no diretório.")
        return 0

    print(f"{get_current_time()} 🔹 [STEP] [main_cycle] Found {total_files} files to process.")

    renamed_count = 0
    ignored_count = 0
    failed_count = 0
    error_reports = []

    for i, filepath in enumerate(files_to_process, 1):
        print(f"\n{get_current_time()} 🔹 [STEP] [main_cycle] Processing item {i} of {total_files}")
        print(f"{get_current_time()} ℹ️ [LOG] Processing: {filepath.name}")

        old_stdout = sys.stdout
        sys.stdout = capture_out = io.StringIO()
        
        try:
            status = process_file(filepath)
        except Exception as exc:
            log_error_line(f"{get_current_time()} 🔴 [ERROR] [process_file] Unexpected error processing '{filepath.name}': {exc}")
            status = "ERROR"
        finally:
            sys.stdout = old_stdout
            
        output = capture_out.getvalue()
        print(output, end="")
        
        if status == "SUCCESS":
            print(f"{get_current_time()} ✅ [SUCCESS] [process_item] Successfully renamed {filepath.name}")
            renamed_count += 1
        elif status == "IGNORED":
            print(f"{get_current_time()} ℹ️ [IGNORED] [process_item] File {filepath.name} was ignored.")
            ignored_count += 1
        else:
            log_error_line(f"{get_current_time()} 🔴 [ERROR] [process_item] File {filepath.name} failed.")
            failed_count += 1
            error_reports.append((filepath.name, output))

    print(f"\n{get_current_time()} ✅ [SUCCESS] [main_cycle] Completed directory mapping.")

    summary = f"""
╔═══════════════════════════════════════════════╗
║          Processing Summary                   ║
╠═══════════════════════════════════════════════╣
║ Total Processed: {str(total_files).ljust(29)}║
║ Successes:       {str(renamed_count).ljust(29)}║
║ Ignored:         {str(ignored_count).ljust(29)}║
║ Failed:          {str(failed_count).ljust(29)}║
╚═══════════════════════════════════════════════╝
"""
    print(summary)
    
    if error_reports:
        for fname, out in error_reports:
            log_filename = current_dir / Path(fname).with_suffix('.log').name
            try:
                with open(log_filename, "w", encoding="utf-8") as f:
                    f.write("═"*80 + "\n")
                    f.write(" " * 28 + "DETAILED ERROR REPORT\n")
                    f.write("═"*80 + "\n")
                    f.write(f"\n[FILE]: {fname}\n")
                    f.write("-" * 80 + "\n")
                    f.write(out.strip() + "\n")
                    f.write("-" * 80 + "\n")
                    f.write("═"*80 + "\n")
                print(f"\n{get_current_time()} ℹ️ [LOG] Relatório de erros salvo em: {log_filename.name}")
            except Exception as e:
                log_error_line(f"\n{get_current_time()} 🔴 [ERROR] Falha ao salvar o relatório de erros para {fname}: {e}")
        
    return 1 if failed_count > 0 else 0


if __name__ == "__main__":
    try:
        exit_code = main()
        sys.exit(exit_code)
    except KeyboardInterrupt:
        print("\n[*] Process interrupted by user.")
        sys.exit(0)
    except Exception as e:
        log_error_line(f"{get_current_time()} 🔴 [ERROR] [main] Fatal error: {e}")
        sys.exit(1)