"""
!-RUN-LH2MM.py - Convert Numbered Hierarchical Outlines (.lh) to Freeplane Mind Maps (.mm)

Overview:
    Scans the target directory (non-recursively) for `.lh` text files containing
    dot-numbered hierarchical outlines (e.g., `1 Root`, `1.1 Topic`, `1.1.1 Subtopic`,
    ignoring blank lines and `#` comments), builds a styled Freeplane 1.12.15 XML
    mind map with automatic alternating left/right first-level branches and a sober
    color palette per depth level, and saves `<stem>.mm` in UTF-8 encoding. Reads
    source files with automatic encoding fallbacks (`utf-8`, `utf-8-sig`, `cp1252`,
    `latin-1`) and optionally deletes converted `.lh` files according to
    `DELETE_ORIGIN_FILES`.

Parameters:
    Command-Line Arguments:
        --ask-dir: Optional flag. Prompts interactively on stdin for the target
            directory to process instead of using the current working directory.
    Interactive Prompts:
        - Target directory path (only when `--ask-dir` is passed).
        - Confirmation (`Y/N`) to delete converted source `.lh` files (when
          `DELETE_ORIGIN_FILES` is `None`).
    Configuration Constants:
        DELETE_ORIGIN_FILES (Optional[bool]): `True` deletes converted `.lh` files
            automatically, `False` keeps them, `None` prompts (`default: None`).

Environment Variables:
    None directly read by the script. Standard OS environment variables referenced
    inside a path entered at the `--ask-dir` prompt are expanded via
    `os.path.expandvars()`.
"""

import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from xml.dom import minidom
from datetime import datetime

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


def sanitize_xml_text(text: str) -> str:
    """Strips XML 1.0 illegal control characters so XML serialization never fails."""
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)

# ==============================================================================
# GLOBAL CONFIGURATION
# ==============================================================================
# Determines whether to delete origin files after processing.
# True  -> Deletes the files automatically without asking.
# False -> Keeps the files without asking.
# None  -> Prompts the user to decide.
DELETE_ORIGIN_FILES = None
# ==============================================================================

def get_current_time():
    """
    Returns the current time formatted as [HH:MM:SS] for logging purposes.
    
    Returns:
        str: Current time in string format [HH:MM:SS].
    """
    return datetime.now().strftime("[%H:%M:%S]")

def get_sober_colors():
    """
    Returns a predefined list of sober colors in hexadecimal format.
    These colors are used for styling edges in the generated Freeplane XML.
    
    Returns:
        list of str: A list of hexadecimal color strings.
    """
    return [
        '#FFB4A2', # Pêssego suave
        '#DDBEA9', # Areia escuro
        '#B7B7A4', # Bege esverdeado
        '#E5989B', # Salmão suave
        '#CB997E', # Terracota suave
        '#A5A58D', # Verde caqui
        '#B5838D', # Rosa desbotado
        '#9D8189', # Rosa envelhecido escuro
        '#8A817C', # Marrom acinzentado
        '#718355', # Verde oliva desbotado
        '#6B705C', # Verde musgo acinzentado
        '#6D6875', # Roxo acinzentado
        '#5C6B73', # Azul petróleo suave
        '#3D5A80', # Azul marinho sóbrio
        '#4A4E69', # Azul acinzentado escuro
        '#85182A'  # Vermelho escuro (Bordô intenso)
    ]

def _get_freeplane_hooks_xml():
    """Returns the static XML string for Freeplane styles and hooks."""
    return '''<hooks>
<hook NAME="MapStyle">
    <properties edgeColorConfiguration="#808080ff,#ff0000ff,#0000ffff,#00ff00ff,#ff00ffff,#00ffffff,#7c0000ff,#00007cff,#007c00ff,#7c007cff,#007c7cff,#7c7c00ff" auto_compact_layout="true" fit_to_viewport="false" show_icons="BESIDE_NODES" associatedTemplateLocation="template:/essay.mm" show_tags="UNDER_NODES" show_icon_for_attributes="true" show_note_icons="true" showTagCategories="false"/>
    <tags category_separator="::"/>
<map_styles>
<stylenode LOCALIZED_TEXT="styles.root_node" STYLE="oval" UNIFORM_SHAPE="true" VGAP_QUANTITY="24 pt">
<font SIZE="24"/>
<stylenode LOCALIZED_TEXT="styles.predefined" POSITION="bottom_or_right" STYLE="bubble">
<stylenode LOCALIZED_TEXT="default" ID="ID_1190209345" ICON_SIZE="12 pt" COLOR="#000000" STYLE="fork">
<arrowlink SHAPE="CUBIC_CURVE" COLOR="#000000" WIDTH="2" TRANSPARENCY="200" DASH="" FONT_SIZE="9" FONT_FAMILY="SansSerif" DESTINATION="ID_1190209345" STARTARROW="NONE" ENDARROW="DEFAULT"/>
<font NAME="SansSerif" SIZE="10" BOLD="false" ITALIC="false"/>
<richcontent TYPE="DETAILS" CONTENT-TYPE="plain/auto"/>
<richcontent TYPE="NOTE" CONTENT-TYPE="plain/auto"/>
</stylenode>
<stylenode LOCALIZED_TEXT="defaultstyle.details"/>
<stylenode LOCALIZED_TEXT="defaultstyle.tags">
<font SIZE="10"/>
</stylenode>
<stylenode LOCALIZED_TEXT="defaultstyle.attributes">
<font SIZE="9"/>
</stylenode>
<stylenode LOCALIZED_TEXT="defaultstyle.note" COLOR="#000000" BACKGROUND_COLOR="#ffffff" TEXT_ALIGN="LEFT"/>
<stylenode LOCALIZED_TEXT="defaultstyle.floating">
<edge STYLE="hide_edge"/>
<cloud COLOR="#f0f0f0" SHAPE="ROUND_RECT"/>
</stylenode>
<stylenode LOCALIZED_TEXT="defaultstyle.selection" BACKGROUND_COLOR="#afd3f7" BORDER_COLOR_LIKE_EDGE="false" BORDER_COLOR="#afd3f7"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.user-defined" POSITION="bottom_or_right" STYLE="bubble">
<stylenode LOCALIZED_TEXT="styles.ok">
<icon BUILTIN="button_ok"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.needs_action">
<icon BUILTIN="messagebox_warning"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.floating_node">
<cloud COLOR="#ffffff" SHAPE="ARC"/>
<edge STYLE="hide_edge"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.topic" COLOR="#18898b" STYLE="fork">
<font NAME="Liberation Sans" SIZE="10" BOLD="true"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.subtopic" COLOR="#cc3300" STYLE="fork">
<font NAME="Liberation Sans" SIZE="10" BOLD="true"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.subsubtopic" COLOR="#669900">
<font NAME="Liberation Sans" SIZE="10" BOLD="true"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.connection" COLOR="#606060" STYLE="fork">
<font NAME="Arial" SIZE="10" BOLD="false"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.important" ID="ID_75090151" COLOR="#ff0000">
<icon BUILTIN="yes"/>
<arrowlink COLOR="#ff3333" TRANSPARENCY="255" DESTINATION="ID_75090151"/>
<font NAME="Liberation Sans" SIZE="10"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.question">
<icon BUILTIN="help"/>
<font NAME="Aharoni" SIZE="10"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.key" COLOR="#996600">
<icon BUILTIN="password"/>
<font NAME="Liberation Sans" SIZE="10" BOLD="false"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.idea">
<icon BUILTIN="idea"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.note" COLOR="#990000">
<font NAME="Liberation Sans" SIZE="10"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.date" COLOR="#0033ff">
<icon BUILTIN="calendar"/>
<font NAME="Liberation Sans" SIZE="10"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.website" COLOR="#006633">
<font NAME="Liberation Sans" SIZE="10"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.list" COLOR="#cc6600">
<icon BUILTIN="list"/>
<font NAME="Liberation Sans" SIZE="10" BOLD="true"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.quotation" COLOR="#338800" STYLE="fork">
<font NAME="Liberation Sans" SIZE="10" BOLD="false" ITALIC="false"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.definition" COLOR="#666600">
<font NAME="Liberation Sans" SIZE="10" BOLD="false"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.description" COLOR="#996600">
<font NAME="Liberation Sans" SIZE="10" BOLD="false"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.pending" COLOR="#b3b95c">
<font NAME="Liberation Sans" SIZE="10"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.flower" COLOR="#ffffff" BACKGROUND_COLOR="#255aba" STYLE="oval" TEXT_ALIGN="CENTER" BORDER_WIDTH_LIKE_EDGE="false" BORDER_WIDTH="22 pt" BORDER_COLOR_LIKE_EDGE="false" BORDER_COLOR="#f9d71c" BORDER_DASH_LIKE_EDGE="false" BORDER_DASH="CLOSE_DOTS" MAX_WIDTH="6 cm" MIN_WIDTH="3 cm"/>
</stylenode>
<stylenode LOCALIZED_TEXT="styles.AutomaticLayout" POSITION="bottom_or_right" STYLE="bubble">
<stylenode LOCALIZED_TEXT="AutomaticLayout.level.root" COLOR="#000000" STYLE="oval">
<font SIZE="18"/>
</stylenode>
<stylenode LOCALIZED_TEXT="AutomaticLayout.level,1" COLOR="#0033ff">
<font SIZE="16"/>
</stylenode>
<stylenode LOCALIZED_TEXT="AutomaticLayout.level,2" COLOR="#00b439">
<font SIZE="14"/>
</stylenode>
<stylenode LOCALIZED_TEXT="AutomaticLayout.level,3" COLOR="#990000">
<font SIZE="12"/>
</stylenode>
<stylenode LOCALIZED_TEXT="AutomaticLayout.level,4" COLOR="#111111">
<font SIZE="10"/>
</stylenode>
</stylenode>
</stylenode>
</map_styles>
</hook>
<hook NAME="AutomaticEdgeColor" COUNTER="4" RULE="ON_BRANCH_CREATION"/>
</hooks>'''

def _parse_line(line):
    """
    Extracts the numbering prefix and text content from a given line.
    
    Args:
        line (str): The raw text line to parse.
        
    Returns:
        tuple: A tuple containing the numbering string and the text content,
            or (None, None) if the line does not match the expected pattern.
    """
    match = re.match(r'^([\d\.]+)\s+(.*)', line)
    if not match:
        return None, None
    return match.group(1), match.group(2)

def _create_node_attributes(text_node):
    """
    Creates base XML attributes for a Freeplane node.
    
    Args:
        text_node (str): The text content to be set as the node's TEXT attribute.
        
    Returns:
        dict: A dictionary of attributes including TEXT, ID, CREATED, and MODIFIED.
    """
    current_time_ms = str(int(time.time() * 1000))
    node_id = f"ID_{current_time_ms}_{hash(text_node) % 100000}"
    return {
        'TEXT': text_node,
        'ID': node_id,
        'CREATED': current_time_ms,
        'MODIFIED': current_time_ms
    }

def _add_root_node(map_root, node_attribs, node_stack, level):
    """
    Adds the root node to the XML map and updates the node stack.
    
    Args:
        map_root (xml.etree.ElementTree.Element): The root XML element of the map.
        node_attribs (dict): Attributes for the new root node.
        node_stack (dict): Dictionary tracking the current node at each hierarchy level.
        level (int): The hierarchy level (should be 0 for root).
    """
    node_attribs['STYLE'] = 'oval'
    node_attribs['FOLDED'] = 'false'
    node_elem = ET.SubElement(map_root, 'node', node_attribs)
    
    hooks_root = ET.fromstring(_get_freeplane_hooks_xml())
    for hook in hooks_root:
        node_elem.append(hook)
        
    node_stack[level] = node_elem

def _add_child_node(node_attribs, node_stack, level, color_index, sober_colors):
    """
    Adds a child node to its appropriate parent in the hierarchy and applies styling.
    Falls back to the nearest existing ancestor level if an intermediate level is missing.
    """
    if level == 1:
        node_attribs['POSITION'] = "bottom_or_right" if color_index % 2 == 0 else "top_or_left"
    
    parent_level = level - 1
    while parent_level >= 0 and parent_level not in node_stack:
        parent_level -= 1

    if parent_level < 0:
        return color_index
        
    parent_node = node_stack[parent_level]
    node_elem = ET.SubElement(parent_node, 'node', node_attribs)
    
    if level >= 1:
        color = sober_colors[(level - 1) % len(sober_colors)]
        ET.SubElement(node_elem, 'edge', {'COLOR': color})
        
    if level == 1:
        color_index += 1
        
    node_stack[level] = node_elem
    return color_index

def convert_text_to_freeplane_xml(text_content):
    """
    Converts hierarchical text content into a well-formatted Freeplane XML string.
    
    Args:
        text_content (str): The raw hierarchical text to parse and convert.
        
    Returns:
        str: A pretty-printed XML string compatible with Freeplane.
    """
    print(f"{get_current_time()} 🔹 [STEP] convert_text_to_freeplane_xml Starting text conversion")
    text_content = sanitize_xml_text(text_content)
    lines = text_content.strip().split('\n')
    
    map_root = ET.Element('map', {'version': 'freeplane 1.12.15'})
    map_root.append(ET.Comment('To view this file, download free mind mapping software Freeplane from https://www.freeplane.org '))
    ET.SubElement(map_root, 'bookmarks')
    
    sober_colors = get_sober_colors()
    color_index = 0
    node_stack = {}
    
    for line in lines:
        line = line.strip()
        if not line or line.startswith('#'):
            continue
            
        numbering, text_node = _parse_line(line)
        if not numbering:
            continue
            
        level = numbering.count('.')
        node_attribs = _create_node_attributes(text_node)
        
        if level == 0:
            _add_root_node(map_root, node_attribs, node_stack, level)
        else:
            if 0 not in node_stack:
                _add_root_node(map_root, _create_node_attributes("Root"), node_stack, 0)
            color_index = _add_child_node(node_attribs, node_stack, level, color_index, sober_colors)
            
    raw_xml = ET.tostring(map_root, 'utf-8')
    try:
        reparsed = minidom.parseString(raw_xml)
        pretty = '\n'.join([line for line in reparsed.toprettyxml(indent="  ").split('\n') if line.strip()])
    except Exception:
        pretty = raw_xml.decode('utf-8', errors='replace')
    print(f"{get_current_time()} ✅ [SUCCESS] convert_text_to_freeplane_xml Completed XML tree building")
    return pretty

def _read_text_with_fallback(filename):
    """Reads text file trying utf-8, utf-8-sig, cp1252, and latin-1 encodings."""
    for enc in ('utf-8', 'utf-8-sig', 'cp1252', 'latin-1'):
        try:
            with open(filename, 'r', encoding=enc) as f:
                return f.read()
        except UnicodeDecodeError:
            continue
    with open(filename, 'r', encoding='utf-8', errors='replace') as f:
        return f.read()

def process_file(filename):
    """
    Reads a single .lh file, converts its content to Freeplane XML format, and saves it as a .mm file.
    
    Args:
        filename (str): The path to the .lh file to be processed.
        
    Returns:
        bool: True if the file was processed successfully, False otherwise.
    """
    print(f"{get_current_time()} 🔹 [STEP] process_file Starting with filename={filename}")
    try:
        content = _read_text_with_fallback(filename)
            
        xml_content = convert_text_to_freeplane_xml(content)
        
        base_name = os.path.splitext(filename)[0]
        mm_filename = f"{base_name}.mm"
        
        with open(mm_filename, 'w', encoding='utf-8') as f:
            f.write(xml_content)
            
        print(f"{get_current_time()} ✅ [SUCCESS] process_file {filename} convertido para {mm_filename}")
        return True
    except Exception as e:
        print_error(f"{get_current_time()} 🔴 [ERROR] process_file Failed to process {filename}: {str(e)}")
        print_error(f"{get_current_time()} 🔴 [ERROR] process_file Please check file encoding, permissions or format for {filename}")
        return False

def print_summary_box(total, successes, failures):
    """
    Prints a formatted visual summary box showing processing statistics.
    
    Args:
        total (int): The total number of processed items.
        successes (int): The number of successfully processed items.
        failures (int): The number of failed items.
    """
    print("╔═══════════════════════════════════════════════╗")
    print("║          Processing Summary                   ║")
    print("╠═══════════════════════════════════════════════╣")
    print(f"║ Total Processed: {total:<29}║")
    print(f"║ Successes:       {successes:<29}║")
    print(f"║ Failures:        {failures:<29}║")
    print("╚═══════════════════════════════════════════════╝")

def main():
    """
    Scans the current directory for .lh files and converts each into a Freeplane .mm file,
    logging progress, handling errors, and displaying a summary box upon completion.
    
    Returns:
        int: 0 if all processing succeeded (or no files found), 1 if any failures occurred.
    """
    print(f"{get_current_time()} 🔹 [STEP] main Starting process for current directory")
    
    cwd, exit_code = resolve_working_directory()
    if cwd is None:
        return exit_code
    print(f"{get_current_time()} ℹ️ [LOG] main Resolving runtime context: {cwd}")
    
    try:
        lh_files = [f for f in os.listdir(cwd) if f.lower().endswith('.lh')]
    except OSError as e:
        print_error(f"{get_current_time()} 🔴 [ERROR] main Failed to list directory '{cwd}': {e}")
        return 1
    
    if not lh_files:
        print(f"{get_current_time()} ℹ️ [LOG] main Nenhum arquivo .lh encontrado na pasta atual.")
        return 0
        
    total_files = len(lh_files)
    print(f"{get_current_time()} ℹ️ [LOG] main Encontrados {total_files} arquivos .lh para processamento.")
    
    success_count = 0
    failure_count = 0
    processed_files = []
    
    for i, filename in enumerate(lh_files, 1):
        print(f"{get_current_time()} 🔹 [STEP] main Processing item {i} of {total_files}")
        print(f"{get_current_time()} ℹ️ [LOG] main Processing: {filename} with default parameters")
        
        success = process_file(filename)
        
        if success:
            success_count += 1
            processed_files.append(filename)
            print(f"{get_current_time()} ✅ [SUCCESS] main File {filename} successfully converted")
        else:
            failure_count += 1
            print_error(f"{get_current_time()} 🔴 [ERROR] main File {filename} conversion failed")
            
    print_summary_box(total_files, success_count, failure_count)
    print(f"{get_current_time()} ✅ [SUCCESS] main Completed directory processing")
    
    if processed_files:
        if DELETE_ORIGIN_FILES is True:
            ans = 'y'
        elif DELETE_ORIGIN_FILES is False:
            ans = 'n'
        else:
            try:
                ans = read_input("\nDo you want to delete the origin files? (Y/N): ")
            except (EOFError, KeyboardInterrupt):
                ans = 'n'
            
        if ans.strip().lower() == 'y':
            for fp in processed_files:
                deleted = False
                last_err = None
                for attempt in range(1, 4):
                    try:
                        os.remove(fp)
                        print(f"[+] Arquivo de origem excluído: {fp}")
                        deleted = True
                        break
                    except Exception as e:
                        last_err = e
                        if attempt < 3:
                            time.sleep(0.4 * attempt)
                if not deleted:
                    failure_count += 1
                    print_error(f"[-] Erro ao excluir {fp}: {last_err}")

    return 1 if failure_count > 0 else 0

if __name__ == '__main__':
    try:
        exit_code = main()
        sys.exit(exit_code)
    except KeyboardInterrupt:
        print("\n[*] Process interrupted by user.")
        sys.exit(0)
    except Exception as e:
        print_error(f"[-] Fatal error: {e}")
        sys.exit(1)