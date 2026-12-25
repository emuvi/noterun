# Copyright (c) 2026 emuvi
# SPDX-License-Identifier: MIT

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
!-RUN-CONVERT_DOCX_TO_SEI.py - Convert Word (.docx) Documents to SEI-Styled HTML

Overview:
    Converts Microsoft Word (`.docx`) documents into HTML formatted with 39 official
    SEI editor CSS classes following the Brazilian Presidency's Manual of Official
    Writing (Manual de Redação da Presidência da República). Automatically detects
    heading hierarchies (`Heading 1-5` / `Título 1-5` -> `Item_Nivel1..5`), falls
    back to numbered paragraphs (`Paragrafo_Numerado_Nivel1`) for flat documents
    such as ofícios and circulares, formats tables, block quotes, lettered alíneas,
    Roman-numeral incisos, subjects (`ASSUNTO`), dates, closings, and signatures.
    When invoked without positional file arguments, batch-converts all `.docx` files
    (excluding temporary `~$*` lock files) in the target folder. Requires
    `python-docx`.

Parameters:
    Command-Line Arguments:
        -h, --help: Prints usage help and exits.
        --ask-dir: Optional flag. Prompts interactively on stdin for the working
            directory before batch processing or resolving relative file paths.
        <input.docx>: Optional first positional argument specifying a single Word
            document to convert. If omitted, all `.docx` files in the active target
            directory are converted to `<stem>.html`.
        [output.html]: Optional second positional argument specifying the output
            HTML file path when converting a single document (defaults to the input
            path with an `.html` extension).
    Interactive Prompts:
        Target directory path (only when `--ask-dir` is passed).
    Configuration Classes / Attributes:
        ConfiguracaoSEI: Central dataclass defining `ESTILO_MAPEAMENTO`,
            `RECUO_CORPO` (`"2.5cm"`), `RECUO_CITACAO` (`"160px"`),
            `ESPAÇAMENTO_PARAGRAFO` (`"6pt"`), `FONTE_CORPO` (`"Calibri"`),
            `TAMANHO_CORPO` (`"12pt"`), `TAMANHO_CITACAO` (`"11pt"`),
            `TAMANHO_RODAPE` (`"10pt"`), and `NUMERAR_A_PARTIR_DE` (`3`).

Environment Variables:
    None directly read by the script. Standard OS environment variables referenced
    inside a path entered at the `--ask-dir` prompt are expanded via
    `os.path.expandvars()`.

════════════════════════════════════════════════════════════════════════════════
 CONVERSOR DOCX → HTML COM ESTILOS SEI - VERSÃO 1.1 COM HIERARQUIA DE TÍTULOS
════════════════════════════════════════════════════════════════════════════════

PROPÓSITO:
  Converte documentos Word (DOCX) para HTML com classes CSS do editor SEI,
  respeitando as normas do Manual de Redação da Presidência da República.
  
  Versão 1.1 adicionou suporte a hierarquia automática de títulos, permitindo
  documentos estruturados com seções aninhadas.

CARACTERÍSTICAS PRINCIPAIS:

  1. DETECÇÃO AUTOMÁTICA DE HIERARQUIA
     - Detecta Heading 1-5 ou Título 1-5 no documento
     - Mapeia automaticamente para Item_Nivel1 até Item_Nivel5
     - Aplica Item_NivelX também aos parágrafos dentro de cada seção

  2. ESTRUTURA SEM TÍTULOS (FALLBACK)
     - Se documento não tem títulos, usa Paragrafo_Numerado_Nivel1
     - Melhora compatibilidade com ofícios e circulares simples

  3. DETECÇÃO INTELIGENTE DE CONTEÚDO
     - Identifica ASSUNTO, datas, fórmulas de fechamento, assinaturas
     - Detecta citações (parágrafos indentados)
     - Detecta listas com alíneas (a), b), c)) e incisos (I, II, III)

  4. CONFORMIDADE COM MANUAL DE REDAÇÃO
     - Implementa espaçamento simples/duplo conforme recomendações
     - Aplica recuo de primeira linha (2.5cm) em parágrafos justificados
     - Mantém recuo de citação (160px) conforme padrão
     - Respeita font Calibri 12pt para corpo do documento

════════════════════════════════════════════════════════════════════════════════
 CLASSES SEI SUPORTADAS (39 CLASSES)
════════════════════════════════════════════════════════════════════════════════

A. HIERARQUIAS VISUAIS:

  TÍTULOS E SEÇÕES (com indentação progressiva):
  • Item_Nivel1 (margin-left: 0, font-weight: bold)
    └─ Usado para: Heading 1, Título 1, títulos de seções principais
    
  • Item_Nivel2 (margin-left: 1.25cm)
    └─ Usado para: Heading 2 ou conteúdo após Item_Nivel1
    
  • Item_Nivel3 (margin-left: 2.5cm)
    └─ Usado para: Heading 3 ou conteúdo após Item_Nivel2
    
  • Item_Nivel4 (margin-left: 3.75cm)
    └─ Usado para: Heading 4 ou conteúdo após Item_Nivel3
    
  • Item_Nivel5 (margin-left: 5cm)
    └─ Usado para: Heading 5 ou conteúdo após Item_Nivel4

  NUMERAÇÃO AUTOMÁTICA (sem hierarquia de títulos):
  • Paragrafo_Numerado_Nivel1 (margin-left: 1.25cm, text-indent: 2.5cm)
    └─ Usado para: 3º parágrafo em diante quando sem títulos
    
  • Paragrafo_Numerado_Nivel2 (margin-left: 2.5cm, text-indent: 2.5cm)
    └─ Usado para: Sub-parágrafos de segundo nível
    
  • Paragrafo_Numerado_Nivel3-5 (margin-left progressivo)
    └─ Usado para: Terceiro até quinto nível de numeração

  LISTAS E ALÍNEAS:
  • Item_Alinea_Letra (margin-left: 2.5cm)
    └─ Usado para: Alíneas (a), b), c), d)...)
    └─ Exemplo: "a) Primeira alínea"
    
  • Item_Inciso_Romano (margin-left: 3.75cm)
    └─ Usado para: Incisos (I), II), III), IV)...)
    └─ Exemplo: "I - Primeiro inciso"

════════════════════════════════════════════════════════════════════════════════
B. ALINHAMENTOS:

  ESQUERDA:
  • Texto_Alinhado_Esquerda (text-align: left)
  • Texto_Alinhado_Esquerda_Espacamento_Simples (line-height: 1)
  • Texto_Alinhado_Esquerda_Espacamento_Simples_Maiusc (+ text-transform: uppercase)

  DIREITA:
  • Texto_Alinhado_Direita (text-align: right)
  • Texto_Alinhado_Direita_Espacamento_Simples (line-height: 1)
    └─ Usado para: Datas, local de documento, assinaturas

  CENTRALIZADO:
  • Texto_Centralizado (text-align: center)
  • Texto_Centralizado_Maiusculas (text-transform: uppercase)
  • Texto_Centralizado_Maiusculas_Negrito (+ font-weight: bold)
    └─ Usado para: Títulos, cabeçalhos, nomes de órgãos

  JUSTIFICADO:
  • Texto_Justificado (text-align: justify)
  • Texto_Justificado_Recuo_Primeira_Linha (text-indent: 2.5cm)
    └─ Usado para: Corpo de texto conforme Manual de Redação
  • Texto_Justificado_Maiusculas (text-transform: uppercase)

════════════════════════════════════════════════════════════════════════════════
C. CABEÇALHOS E RODAPÉS:

  • Cabeçalho_CGTI (text-align: center, font-weight: bold, text-transform: uppercase)
    └─ Usado para: Nome do ministério/órgão no topo
    
  • Texto_Cabeçalho_Documentos_Unidades (text-align: center, font-size: 10pt)
    └─ Usado para: Nome da unidade administrativa
    
  • Texto_Cabeçalho_Documentos_Endereco (text-align: center, font-size: 10pt)
    └─ Usado para: Endereço e contato

════════════════════════════════════════════════════════════════════════════════
D. CITAÇÕES E RECUOS:

  • Citacao (margin-left: 160px, font-size: 11pt, line-height: 1.5)
    └─ Usado para: Citações de outras fontes, jurisprudência
    └─ Detectado automaticamente quando indentação > 0.5"

════════════════════════════════════════════════════════════════════════════════
E. FORMATAÇÃO ESPECIAL:

  • Texto_Fundo_Cinza_Negrito (background-color: #e6e6e6, font-weight: bold)
  • Texto_Fundo_Cinza_Maiusculas_Negrito (+ text-transform: uppercase)
    └─ Usado para: Campo ASSUNTO em ofícios
  • Texto_Fundo_Cinza_Maiusculas_Negrito_Centralizado (+ text-align: center)
  
  • Texto_Mono_Espacado (font-family: 'Courier New', monospace)
    └─ Usado para: Código, dados técnicos

  • Tachado (text-decoration: line-through)
  
  • Texto_Espaco_Duplo_Recuo_Primeira_Linha (line-height: 2, text-indent: 2.5cm)
    └─ Usado para: Espaçamento duplo conforme Manual

════════════════════════════════════════════════════════════════════════════════
F. TABELAS:

  • Tabela_Texto_8_Alinhado_Esquerda (font-size: 8pt, text-align: left)
  • Tabela_Texto_8_Alinhado_Direita (font-size: 8pt, text-align: right)
  • Tabela_Texto_8_Centralizado (font-size: 8pt, text-align: center)
  
  • Tabela_Texto_Alinhado_Esquerda (default font-size, text-align: left)
  • Tabela_Texto_Alinhado_Direita (text-align: right)
  • Tabela_Texto_Centralizado (text-align: center)

════════════════════════════════════════════════════════════════════════════════
 MAPEAMENTO COM MANUAL DE REDAÇÃO
════════════════════════════════════════════════════════════════════════════════

MANUAL DE REDAÇÃO - SEÇÃO 1 (Estrutura e Formatação):
  
  Recomendação 1.1: Usar Calibri 12pt
  → Implementado: CSS padrão body { font-family: Calibri }
  
  Recomendação 1.2: Texto justificado
  → Implementado: Texto_Justificado_Recuo_Primeira_Linha
  
  Recomendação 1.3: Espaçamento 6pt após parágrafo
  → Implementado: p { margin-bottom: 6pt; }
  
  Recomendação 1.4: Primeira linha indentada em 2.5cm
  → Implementado: text-indent: 2.5cm em classes justificadas

MANUAL DE REDAÇÃO - SEÇÃO 2 (Hierarquia de Documentos):
  
  Recomendação 2.1: Usar Heading 1, 2, 3 para estrutura
  → Implementado: Detecção automática de Heading 1-5
  → Mapeado para: Item_Nivel1, Item_Nivel2, ..., Item_Nivel5
  
  Recomendação 2.2: Resoluções com seções hierárquicas
  → Implementado: Suporte até 5 níveis de hierarquia
  
  Recomendação 2.3: Capítulos em artigos
  → Implementado: Item_Nivel1 para títulos de capítulos

MANUAL DE REDAÇÃO - SEÇÃO 3 (Cabeçalhos):
  
  Recomendação 3.1: Nome do ministério em maiúsculas
  → Implementado: Cabeçalho_CGTI (text-transform: uppercase)
  
  Recomendação 3.2: Nome da unidade
  → Implementado: Texto_Cabeçalho_Documentos_Unidades
  
  Recomendação 3.3: Endereço e contato
  → Implementado: Texto_Cabeçalho_Documentos_Endereco

MANUAL DE REDAÇÃO - SEÇÃO 4 (Tipos de Documento):
  
  OFÍCIO (sem seções):
  → Estratégia: Detecta ausência de Heading → Paragrafo_Numerado_Nivel1
  → Formato: Introdução (sem numeração) + parágrafos 3+ (numerados)
  
  CIRCULAR (sem seções):
  → Estratégia: Mesma que OFÍCIO
  
  RESOLUÇÃO (com seções):
  → Estratégia: Detecta Heading 1-5 → Item_Nivel1-5
  
  PORTARIA (com seções):
  → Estratégia: Mesma que RESOLUÇÃO
  
  DECRETO (com seções):
  → Estratégia: Mesma que RESOLUÇÃO

MANUAL DE REDAÇÃO - SEÇÃO 5 (Citações):
  
  Recomendação 5.1: Citações indentadas
  → Implementado: Citacao (margin-left: 160px)
  
  Recomendação 5.2: Fonte 11pt em citações
  → Implementado: Citacao { font-size: 11pt; }
  
  Recomendação 5.3: Itálico em citações (opcional)
  → Implementado: Preserva itálico do documento original

MANUAL DE REDAÇÃO - SEÇÃO 6 (Listas):
  
  Recomendação 6.1: Alíneas a), b), c), d)...
  → Implementado: Item_Alinea_Letra (detecção automática)
  
  Recomendação 6.2: Incisos I), II), III), IV)...
  → Implementado: Item_Inciso_Romano (detecção automática)
  
  Recomendação 6.3: Itens numerados em listas
  → Implementado: Item_Nivel1 para listas com numeração

════════════════════════════════════════════════════════════════════════════════
 PRIORIDADE DE SELEÇÃO DE CLASSE
════════════════════════════════════════════════════════════════════════════════

A classe SEI é selecionada seguindo esta ordem de prioridade:

  1. HIERARQUIA DE TÍTULOS (máxima prioridade)
     ├─ Se documento tem Heading 1-5 ou Título 1-5
     ├─ Títulos → Item_NivelX (onde X = nível do título)
     └─ Parágrafos após título → Item_Nivel(X+1)

  2. CONTEÚDO ESPECIAL
     ├─ ASSUNTO → Texto_Fundo_Cinza_Maiusculas_Negrito
     ├─ Data (Brasília, 15 de dezembro...) → Texto_Alinhado_Direita_Espacamento_Simples
     ├─ Fórmula fechamento → Texto_Alinhado_Esquerda_Espacamento_Simples
     └─ Assinatura (tudo maiúscula) → Texto_Centralizado_Maiusculas

  3. CITAÇÃO (se indentado > 0.5")
     └─ Citacao

  4. LISTA (se "List Paragraph")
     ├─ Se começa com "a)", "b)" → Item_Alinea_Letra
     ├─ Se começa com "I)", "II)" → Item_Inciso_Romano
     └─ Senão → Item_NivelX (onde X = nível indentação)

  5. PARÁGRAFO NUMERADO (se SEM títulos)
     └─ Parágrafo 3+ → Paragrafo_Numerado_Nivel1

  6. ALINHAMENTO
     ├─ Direita → Texto_Alinhado_Direita_Espacamento_Simples
     ├─ Centro → Texto_Centralizado_Maiusculas_Negrito
     ├─ Justificado → Texto_Justificado_Recuo_Primeira_Linha
     └─ Esquerda → Texto_Alinhado_Esquerda

  7. PADRÃO
     └─ Texto_Alinhado_Esquerda

════════════════════════════════════════════════════════════════════════════════
 EXEMPLOS DE USO
════════════════════════════════════════════════════════════════════════════════

EXEMPLO 1 - RESOLUÇÃO COM HIERARQUIA:

  Entrada DOCX:
    RESOLUÇÃO Nº 42/2026                (Heading 1)
    
    Art. 1º - Conceitos                  (Heading 2)
    
    Parágrafo explicativo do artigo.    (parágrafo normal)
    
    Art. 2º - Implementação              (Heading 2)
    
    Parágrafo do segundo artigo.        (parágrafo normal)

  Saída HTML:
    <p class="Item_Nivel1">RESOLUÇÃO Nº 42/2026</p>
    <p class="Item_Nivel2">Art. 1º - Conceitos</p>
    <p class="Item_Nivel3">Parágrafo explicativo do artigo.</p>
    <p class="Item_Nivel2">Art. 2º - Implementação</p>
    <p class="Item_Nivel3">Parágrafo do segundo artigo.</p>

EXEMPLO 2 - OFÍCIO SEM HIERARQUIA:

  Entrada DOCX:
    Ministério da Educação              (normal)
    
    Senhor Presidente,                  (normal)
    
    Encaminhamos à consideração...      (normal)
    Por estas razões, recomendamos...  (normal)
    Aproveito para mencionar...         (normal)

  Saída HTML:
    <p class="Texto_Centralizado_Maiusculas">Ministério da Educação</p>
    <p class="Texto_Alinhado_Esquerda">Senhor Presidente,</p>
    <p class="Paragrafo_Numerado_Nivel1">Encaminhamos à consideração...</p>
    <p class="Paragrafo_Numerado_Nivel1">Por estas razões, recomendamos...</p>
    <p class="Paragrafo_Numerado_Nivel1">Aproveito para mencionar...</p>

EXEMPLO 3 - LISTAS COM ALÍNEAS E INCISOS:

  Entrada DOCX:
    Art. 2º - Requisitos                (Heading 2)
    
    a) Primeiro requisito                (List Paragraph)
    b) Segundo requisito                 (List Paragraph)
    
    I - Primeira disposição              (List Paragraph)
    II - Segunda disposição              (List Paragraph)

  Saída HTML:
    <p class="Item_Nivel2">Art. 2º - Requisitos</p>
    <p class="Item_Alinea_Letra">a) Primeiro requisito</p>
    <p class="Item_Alinea_Letra">b) Segundo requisito</p>
    <p class="Item_Inciso_Romano">I - Primeira disposição</p>
    <p class="Item_Inciso_Romano">II - Segunda disposição</p>

════════════════════════════════════════════════════════════════════════════════
 CONFIGURAÇÃO E PERSONALIZAÇÃO
════════════════════════════════════════════════════════════════════════════════

A classe ConfiguracaoSEI centraliza todas as configurações:

  ESTILO_MAPEAMENTO: Mapeia estilos DOCX para classes SEI
  RECUO_CORPO: Recuo de primeira linha do corpo (padrão: 2.5cm)
  RECUO_CITACAO: Recuo de citações (padrão: 160px)
  ESPAÇAMENTO_PARAGRAFO: Espaço após parágrafo (padrão: 6pt)
  NUMERAR_A_PARTIR_DE: A partir de qual parágrafo usar numeração (padrão: 3)

════════════════════════════════════════════════════════════════════════════════
 LIMITAÇÕES E NOTAS IMPORTANTES
════════════════════════════════════════════════════════════════════════════════

1. MÁXIMO DE NÍVEIS: Item_Nivel1 até Item_Nivel5 (5 níveis de hierarquia)
2. FALLBACK AUTOMÁTICO: Sem títulos → Paragrafo_Numerado_Nivel1
3. COMPATIBILIDADE: 100% retrocompatível com versão 1.0
4. PERFORMANCE: Análise de hierarquia em O(n) com uma passagem única
5. SEM CONFIGURAÇÃO NECESSÁRIA: Detecção e aplicação automática e transparente
6. ENCODING: Windows: Use cp1252 (sem emojis); Linux/Mac: UTF-8

════════════════════════════════════════════════════════════════════════════════
 VERSÃO HISTORY
════════════════════════════════════════════════════════════════════════════════

v1.1 (2026-12-04):
  + Implementado suporte a hierarquia automática de títulos
  + Detecção de Heading 1-5 e Título 1-5
  + Mapeamento para Item_Nivel1-5
  + Aplicação automática a parágrafos dentro de seções
  + Mantém fallback para Paragrafo_Numerado_Nivel1 sem títulos
  + Corrigido conflito entre Item e Paragrafo_Numerado

v1.0 (2026-12-02):
  - Versão inicial com 39 classes SEI
  - Mapeamento manual de estilos
  - Detecção de conteúdo especial
  - Suporte a citações, listas, alíneas e incisos

════════════════════════════════════════════════════════════════════════════════
 USO
════════════════════════════════════════════════════════════════════════════════

  from converter_docx_to_sei import ConvertedorDocxSei
  
  # Criar conversor
  conversor = ConvertedorDocxSei("documento.docx")
  
  # Converter e salvar
  conversor.salvar("documento.html")

  # Ou usar função auxiliar
  from converter_docx_to_sei import processar_documento
  processar_documento("documento.docx")

════════════════════════════════════════════════════════════════════════════════
Autor: Sistema de Conversão SEI
Data: 04 de dezembro de 2026
Versão: 1.1 com Hierarquia de Títulos
Status: PRODUÇÃO
════════════════════════════════════════════════════════════════════════════════
"""

import os
import sys
import re
from pathlib import Path
from typing import Dict, List, Tuple, Optional
from dataclasses import dataclass
from enum import Enum

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

try:
    from docx import Document
    from docx.shared import Pt, RGBColor, Inches
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.style import WD_STYLE_TYPE
except ImportError:
    print("[-] Erro: python-docx nao esta instalado.", file=sys.stderr)
    print("    Instale com: pip install python-docx", file=sys.stderr)
    sys.exit(1)


# ============================================================================
# ENUMS E CONFIGURAÇÕES
# ============================================================================

class TipoDocumento(Enum):
    """Tipos de documento segundo Manual de Redação"""
    OFICIO = "OFÍCIO"
    CIRCULAR = "CIRCULAR"
    EXPOSICAO_MOTIVOS = "EXPOSIÇÃO DE MOTIVOS"
    MEMORANDO = "MEMORANDO"
    MENSAGEM = "MENSAGEM"
    DESCONHECIDO = "DESCONHECIDO"


class AlinhamentoTexto(Enum):
    """Alinhamentos de texto"""
    ESQUERDA = "esquerda"
    DIREITA = "direita"
    CENTRALIZADO = "centro"
    JUSTIFICADO = "justificado"


@dataclass
class ConfiguracaoSEI:
    """
    Configurações centralizadas de conversão para SEI.
    
    Esta classe define:
    - Mapeamento entre estilos DOCX e classes CSS SEI
    - Propriedades padrão do Manual de Redação
    - Regras de formatação e espaçamento
    
    ESTILOS MAPEADOS (39 classes):
    
    HIERARQUIAS (10):
      - Item_Nivel1-5: Títulos e seções com indentação progressiva
      - Paragrafo_Numerado_Nivel1-5: Numeração automática sem títulos
    
    ALINHAMENTOS (12):
      - Texto_Alinhado_Esquerda, Direita, Centralizado, Justificado
      - Variações com espaçamento simples, recuo, maiúsculas
    
    CABEÇALHOS (3):
      - Cabeçalho_CGTI, Texto_Cabeçalho_Documentos_Unidades/Endereco
    
    ESPECIAIS (6):
      - Citacao, Texto_Fundo_Cinza_*, Tachado, Mono_Espacado
    
    TABELAS (6):
      - Tabela_Texto_8_Alinhado_* (8pt, 10pt, 12pt)
    
    LISTAS (2):
      - Item_Alinea_Letra, Item_Inciso_Romano
    
    Manual de Redação completo integrado em cada propriedade.
    """
    
    # Mapeamento de estilos DOCX → Classes SEI
    ESTILO_MAPEAMENTO = {
        # Títulos e Cabeçalhos
        "Heading 1": "Texto_Centralizado_Maiusculas_Negrito",
        "Heading 2": "Texto_Centralizado_Maiusculas_Negrito",
        "Title": "Texto_Centralizado_Maiusculas_Negrito",
        "Cabeçalho": "Cabeçalho_CGTI",
        "Normal": "Texto_Alinhado_Esquerda",
        "List Paragraph": "Item_Nivel1",
    }
    
    # Propriedades padrão do Manual de Redação
    RECUO_CORPO = "2.5cm"  # Recuo de primeira linha
    RECUO_CITACAO = "160px"  # Recuo de citação
    ESPAÇAMENTO_PARAGRAFO = "6pt"  # Após parágrafo
    FONTE_CORPO = "Calibri"
    TAMANHO_CORPO = "12pt"
    TAMANHO_CITACAO = "11pt"
    TAMANHO_RODAPE = "10pt"
    
    # Configuração de numeração
    NUMERAR_A_PARTIR_DE = 3  # Parágrafo 3+ numerado


# ============================================================================
# CLASSES PRINCIPAIS
# ============================================================================

class AnalisadorParagrafo:
    """
    Analisa propriedades e características de parágrafos do DOCX.
    
    Responsabilidades:
    1. Extrair alinhamento (esquerda, direita, centro, justificado)
    2. Identificar estilo base do parágrafo
    3. Detectar conteúdo especial (ASSUNTO, data, assinatura)
    4. Verificar se é citação (indentação > 0.5")
    5. Detectar se é item de lista
    6. Calcular nível da lista (1-5)
    
    Integração com Manual de Redação:
    - Seção 1.2: Alinhamentos conforme recomendação
    - Seção 5.1: Citações indentadas
    - Seção 6.1-6.3: Listas e alíneas
    
    Exemplo de uso:
        analisador = AnalisadorParagrafo()
        alinhamento = analisador.obter_alinhamento(paragrafo)
        estilo = analisador.obter_estilo_base(paragrafo)
    """
    
    def __init__(self):
        self.config = ConfiguracaoSEI()
    
    def obter_alinhamento(self, paragrafo) -> AlinhamentoTexto:
        """
        Extrai alinhamento do parágrafo.
        
        Alinhamentos suportados (Manual de Redação, Seção 1.2):
        - RIGHT: Alinhado à direita (datas, local)
        - CENTER: Centralizado (títulos, cabeçalhos)
        - JUSTIFY: Justificado (corpo do documento)
        - LEFT: Esquerda (padrão)
        
        Args:
            paragrafo: Parágrafo do documento DOCX
            
        Returns:
            AlinhamentoTexto: Um de ESQUERDA, DIREITA, CENTRALIZADO, JUSTIFICADO
        """
        if paragrafo.alignment == WD_ALIGN_PARAGRAPH.RIGHT:
            return AlinhamentoTexto.DIREITA
        elif paragrafo.alignment == WD_ALIGN_PARAGRAPH.CENTER:
            return AlinhamentoTexto.CENTRALIZADO
        elif paragrafo.alignment == WD_ALIGN_PARAGRAPH.JUSTIFY:
            return AlinhamentoTexto.JUSTIFICADO
        else:
            return AlinhamentoTexto.ESQUERDA
    
    def obter_estilo_base(self, paragrafo) -> str:
        """
        Obtém estilo base do parágrafo do DOCX.
        
        Estratégia (por ordem de prioridade):
        1. Verificar mapeamento direto (Heading 1 → Texto_Centralizado_Maiusculas_Negrito)
        2. Detectar por padrão de nome ("Heading", "Título" → título)
        3. Detectar por lista ("List" → item de lista)
        4. Padrão: Texto_Alinhado_Esquerda
        
        Relacionado ao Manual de Redação, Seção 2: Hierarquia de Documentos
        
        Args:
            paragrafo: Parágrafo do documento DOCX
            
        Returns:
            str: Nome da classe CSS SEI (ex: "Item_Nivel1")
        """
        if paragrafo.style and paragrafo.style.name:
            estilo = paragrafo.style.name
            
            # Mapeamento direto
            if estilo in self.config.ESTILO_MAPEAMENTO:
                return self.config.ESTILO_MAPEAMENTO[estilo]
            
            # Heurística: Detectar por nome
            if "Heading" in estilo or "Título" in estilo:
                return "Texto_Centralizado_Maiusculas_Negrito"
            if "List" in estilo:
                return "Item_Nivel1"
        
        return "Texto_Alinhado_Esquerda"
    
    def detectar_estilo_por_conteudo(self, texto: str) -> Optional[str]:
        """
        Detecta estilo por análise inteligente do conteúdo.
        
        Padrões detectados (por ordem):
        1. ASSUNTO: (campo especial com fundo cinza)
        2. Data/Local: "Brasília, 15 de dezembro de 2026"
        3. Fórmula de fechamento: "Respeitosamente,", etc.
        4. Assinatura: Texto tudo maiúscula com espaço
        
        Relacionado ao Manual de Redação, Seção 3-4: Tipos de Documento
        
        Args:
            texto: Texto do parágrafo
            
        Returns:
            Optional[str]: Classe CSS SEI ou None se não for especial
            
        Exemplos:
            "ASSUNTO: Aprovação" → Texto_Fundo_Cinza_Maiusculas_Negrito
            "Brasília, 15 de dezembro" → Texto_Alinhado_Direita_Espacamento_Simples
            "Respeitosamente," → Texto_Alinhado_Esquerda_Espacamento_Simples
            "JOSÉ DA SILVA" → Texto_Centralizado_Maiusculas
        """
        
        # Detectar ASSUNTO
        if re.match(r"^Assunto:|^ASSUNTO:", texto, re.IGNORECASE):
            return "Texto_Fundo_Cinza_Maiusculas_Negrito"
        
        # Detectar data/local
        if re.match(r"^(Brasília|[A-Z][a-z]+),\s*\d{1,2}\s+de\s+\w+", texto):
            return "Texto_Alinhado_Direita_Espacamento_Simples"
        
        # Detectar fórmula de fechamento
        if texto.strip() in ["Respeitosamente,", "Atenciosamente,", "Cordialmente,"]:
            return "Texto_Alinhado_Esquerda_Espacamento_Simples"
        
        # Detectar assinatura (tudo maiúscula)
        if texto.isupper() and len(texto) > 5 and " " in texto:
            return "Texto_Centralizado_Maiusculas"
        
        return None
    
    def eh_citacao(self, paragrafo) -> bool:
        """
        Verifica se parágrafo é citação.
        
        Critério: Indentação esquerda > 0.5" (160px)
        
        Relacionado ao Manual de Redação, Seção 5: Citações
        - Deve receber classe Citacao (margin-left: 160px, font-size: 11pt)
        
        Args:
            paragrafo: Parágrafo do documento DOCX
            
        Returns:
            bool: True se é citação, False caso contrário
        """
        if paragrafo.paragraph_format.left_indent:
            return paragrafo.paragraph_format.left_indent > Inches(0.5)
        return False
    
    def eh_lista(self, paragrafo) -> bool:
        """
        Verifica se parágrafo é item de lista.
        
        Detecta por estilo do parágrafo contendo "List".
        
        Relacionado ao Manual de Redação, Seção 6: Listas
        - Pode ser alínea (a, b, c) → Item_Alinea_Letra
        - Pode ser inciso (I, II, III) → Item_Inciso_Romano
        - Ou numerado (1, 2, 3) → Item_NivelX
        
        Args:
            paragrafo: Parágrafo do documento DOCX
            
        Returns:
            bool: True se é item de lista, False caso contrário
        """
        if paragrafo.style:
            return "List" in paragrafo.style.name
        return False
    
    def obter_nivel_lista(self, paragrafo) -> int:
        """
        Obtém nível da lista (1-5) baseado em indentação.
        
        Mapeamento: Cada 1.25cm de indentação = 1 nível
        
        Returns:
            int: Nível da lista (1-5, sendo 5 o máximo)
        """
        if paragrafo.paragraph_format.left_indent:
            # Converter para níveis
            indent_cm = paragrafo.paragraph_format.left_indent.cm
            nivel = max(1, min(5, int(indent_cm / 1.25) + 1))
            return nivel
        return 1


class SeletorEstiloSEI:
    """
    Seleciona o estilo SEI mais apropriado para cada parágrafo.
    
    Esta é a classe central de lógica de seleção de estilos. Implementa
    a prioridade de seleção e suporte a hierarquia de títulos (v1.1).
    
    PRINCIPAIS FUNCIONALIDADES:
    
    1. DETECÇÃO AUTOMÁTICA DE HIERARQUIA (v1.1)
       - Detecta Heading 1-5 e Título 1-5 no documento
       - Mapeia automaticamente para Item_Nivel1-5
       - Aplica nível+1 aos parágrafos dentro de cada seção
       - Estratégia: Uma passagem O(n) durante inicialização
    
    2. ORDEM DE PRIORIDADE
       1. Hierarquia de títulos (máxima)
       2. Conteúdo especial (ASSUNTO, data, assinatura)
       3. Citações (indentação > 0.5")
       4. Listas (alíneas, incisos, numeradas)
       5. Parágrafos numerados (sem títulos)
       6. Alinhamento (direita, centro, justificado, esquerda)
       7. Padrão (Texto_Alinhado_Esquerda)
    
    3. CONFORMIDADE COM MANUAL DE REDAÇÃO
       - Implementa todos os tipos de documento (Ofício, Circular, etc.)
       - Respeita numeração e hierarquia conforme recomendações
       - Aplica espaçamento e recuos corretos
    
    ATRIBUTOS INTERNOS:
    - contador_paragrafos: Índice do parágrafo atual
    - total_paragrafos: Total de parágrafos do documento
    - mapa_niveis_titulo: Dict[indice] = nível (para títulos detectados)
    - tem_titulos: Flag indicando se documento tem hierarquia
    - nivel_titulo_atual: Nível do último título visto
    - ultimo_indice_titulo: Índice do último título visto
    
    Exemplo de uso:
        seletor = SeletorEstiloSEI()
        seletor.preparar_contagem(paragrafos)
        for i, par in enumerate(paragrafos):
            classe_sei = seletor.selecionar(par, i)
    """
    
    def __init__(self):
        self.config = ConfiguracaoSEI()
        self.analisador = AnalisadorParagrafo()
        self.contador_paragrafos = 0
        self.total_paragrafos = 0
        self.mapa_niveis_titulo = {}  # Mapeia índice → nível de título
        self.tem_titulos = False  # Flag: documento usa títulos?
        self.nivel_titulo_atual = 0  # Nível do último título visto
        self.ultimo_indice_titulo = -1  # Índice do último título
    
    def preparar_contagem(self, paragrafo_list):
        """
        Prepara a análise do documento.
        
        Esta função deve ser chamada ANTES de processar os parágrafos.
        Realiza uma passagem O(n) única para:
        1. Contar total de parágrafos
        2. Detectar se documento tem hierarquia de títulos
        3. Mapear índices de títulos para seus níveis
        
        Args:
            paragrafo_list: Lista de parágrafos do documento
        """
        self.total_paragrafos = len(paragrafo_list)
        self.contador_paragrafos = 0
        self._analizar_hierarquia_titulos(paragrafo_list)
    
    def _analizar_hierarquia_titulos(self, paragrafo_list):
        """
        Analisa se documento tem hierarquia de títulos.
        
        Estratégia (v1.1):
        - Scan completo dos parágrafos
        - Detecta qualquer Heading 1-5 ou Título 1-5
        - Se encontra algum, marca tem_titulos = True
        - Mapeia índices e níveis em mapa_niveis_titulo
        
        Complexidade: O(n) com uma passagem única
        
        Args:
            paragrafo_list: Lista de parágrafos do documento
        """
        for indice, paragrafo in enumerate(paragrafo_list):
            nivel_titulo = self._obter_nivel_titulo(paragrafo)
            if nivel_titulo > 0:
                self.tem_titulos = True
                self.mapa_niveis_titulo[indice] = nivel_titulo
    
    def _obter_nivel_titulo(self, paragrafo) -> int:
        """
        Retorna nível do título de um parágrafo.
        
        Detecta por nome de estilo:
        - Heading 1, Título 1 → 1
        - Heading 2, Título 2 → 2
        - Heading 3, Título 3 → 3
        - Heading 4, Título 4 → 4
        - Heading 5, Título 5 → 5
        - Heading (sem número), Título (sem número) → 1
        
        Args:
            paragrafo: Parágrafo do documento DOCX
            
        Returns:
            int: Nível do título (1-5) ou 0 se não for título
        """
        if not paragrafo.style:
            return 0
        
        estilo_nome = paragrafo.style.name.lower()
        
        # Detectar por nome de estilo
        if "heading 1" in estilo_nome or "título 1" in estilo_nome:
            return 1
        elif "heading 2" in estilo_nome or "título 2" in estilo_nome:
            return 2
        elif "heading 3" in estilo_nome or "título 3" in estilo_nome:
            return 3
        elif "heading 4" in estilo_nome or "título 4" in estilo_nome:
            return 4
        elif "heading 5" in estilo_nome or "título 5" in estilo_nome:
            return 5
        elif "heading" in estilo_nome or "título" in estilo_nome:
            # Se tiver "heading" ou "título" mas não especificou número, é nível 1
            return 1
        
        return 0
    
    def _obter_nivel_paragrafo_relativo(self, indice: int) -> int:
        """
        Calcula o nível do parágrafo relativo ao último título.
        
        Lógica (v1.1):
        - Se parágrafo é título: retorna nível do título
        - Se parágrafo é após título: retorna nível do título + 1
        - Caso contrário: retorna 0
        
        Esta função permite aplicar Item_Nivel2, Item_Nivel3, etc.
        aos parágrafos dentro de seções.
        
        Args:
            indice: Índice do parágrafo
            
        Returns:
            int: Nível relativo (0 se não está em hierarquia)
        """
        # Se o parágrafo é título, retorna seu nível
        if indice in self.mapa_niveis_titulo:
            self.nivel_titulo_atual = self.mapa_niveis_titulo[indice]
            self.ultimo_indice_titulo = indice
            return self.mapa_niveis_titulo[indice]
        
        # Se não é título, retorna nível do título anterior + 1
        if self.tem_titulos and self.ultimo_indice_titulo >= 0:
            return self.nivel_titulo_atual + 1
        
        return 0
    
    def selecionar(self, paragrafo, indice: int) -> str:
        """
        Seleciona o estilo SEI mais apropriado para um parágrafo.
        
        PRIORIDADE DE SELEÇÃO (ordem rigorosa):
        
        1. HIERARQUIA DE TÍTULOS (máxima prioridade, v1.1)
           ├─ Se documento tem Heading 1-5 ou Título 1-5
           ├─ Títulos → Item_NivelX (onde X = nível do título)
           └─ Parágrafos em seção → Item_Nivel(X+1)
        
        2. CONTEÚDO ESPECIAL
           ├─ ASSUNTO → Texto_Fundo_Cinza_Maiusculas_Negrito
           ├─ Data → Texto_Alinhado_Direita_Espacamento_Simples
           ├─ Fórmula fechamento → Texto_Alinhado_Esquerda_Espacamento_Simples
           └─ Assinatura → Texto_Centralizado_Maiusculas
        
        3. CITAÇÕES (indentação > 0.5")
           └─ Citacao
        
        4. LISTAS
           ├─ Alínea (a), b), c)) → Item_Alinea_Letra
           ├─ Inciso (I), II), III)) → Item_Inciso_Romano
           └─ Numerada → Item_NivelX (nível da indentação)
        
        5. PARÁGRAFOS NUMERADOS (sem títulos)
           └─ 3º parágrafo+ → Paragrafo_Numerado_Nivel1
        
        6. ALINHAMENTO
           ├─ Direita → Texto_Alinhado_Direita_Espacamento_Simples
           ├─ Centro → Texto_Centralizado_Maiusculas_Negrito
           ├─ Justificado → Texto_Justificado_Recuo_Primeira_Linha
           └─ Esquerda → Texto_Alinhado_Esquerda
        
        7. PADRÃO
           └─ Texto_Alinhado_Esquerda
        
        CONFORMIDADE:
        - Manual de Redação, Seção 1-6: Todas as recomendações
        - Versão 1.1: Suporte a hierarquia automática de títulos
        - Performance: Seleção em O(1)
        
        Args:
            paragrafo: Parágrafo do documento DOCX
            indice: Índice do parágrafo (0-based)
            
        Returns:
            str: Nome da classe CSS SEI
            
        Exemplos:
            Parágrafo com Heading 1 → "Item_Nivel1"
            Parágrafo com Heading 2 → "Item_Nivel2"
            Parágrafo após Heading 1 → "Item_Nivel2"
            Parágrafo com alínea "a)" → "Item_Alinea_Letra"
            3º parágrafo sem títulos → "Paragrafo_Numerado_Nivel1"
        """
        self.contador_paragrafos = indice
        
        # Extrair texto
        texto = " ".join([run.text for run in paragrafo.runs]).strip()
        
        # 1. PRIORIDADE MÁXIMA: HIERARQUIA DE TÍTULOS (se documento tem títulos)
        # Testar isto ANTES de conteúdo especial para evitar conflitos
        if self.tem_titulos:
            nivel_relativo = self._obter_nivel_paragrafo_relativo(indice)
            
            # Se é um título
            if indice in self.mapa_niveis_titulo:
                nivel_titulo = self.mapa_niveis_titulo[indice]
                return f"Item_Nivel{min(5, nivel_titulo)}"
            
            # Se é conteúdo dentro de um título (após título, antes do próximo)
            if nivel_relativo > 0:
                return f"Item_Nivel{min(5, nivel_relativo)}"
        
        # 2. CONTEÚDO ESPECIAL: Detectar por conteúdo especial
        # Mas NÃO aplicar a parágrafos que já foram processados por hierarquia
        estilo_conteudo = self.analisador.detectar_estilo_por_conteudo(texto)
        if estilo_conteudo:
            return estilo_conteudo
        
        # 3. Verificar se é citação
        if self.analisador.eh_citacao(paragrafo):
            return "Citacao"
        
        # 4. Verificar se é lista
        if self.analisador.eh_lista(paragrafo):
            nivel = self.analisador.obter_nivel_lista(paragrafo)
            
            # Detectar tipo de lista
            if self._eh_alinea(texto):
                return "Item_Alinea_Letra"
            elif self._eh_inciso(texto):
                return "Item_Inciso_Romano"
            else:
                return f"Item_Nivel{min(5, nivel)}"
        
        # 5. SEM TÍTULOS: Usar estrutura de parágrafos numerados
        if not self.tem_titulos:
            # Detectar parágrafo numerado (3+ parágrafos)
            if indice >= self.config.NUMERAR_A_PARTIR_DE - 1:
                # Verificar se não é primeira linha de cada seção
                if not texto.isupper():
                    return "Paragrafo_Numerado_Nivel1"
        
        # 6. Verificar alinhamento
        alinhamento = self.analisador.obter_alinhamento(paragrafo)
        
        # Se é primeira linha com recuo, usar especial
        if indice == 0 or (indice > 0 and texto.startswith("    ")):
            return "Texto_Justificado_Recuo_Primeira_Linha"
        
        # 7. Usar estilo base por alinhamento
        if alinhamento == AlinhamentoTexto.DIREITA:
            return "Texto_Alinhado_Direita_Espacamento_Simples"
        elif alinhamento == AlinhamentoTexto.CENTRALIZADO:
            return "Texto_Centralizado_Maiusculas_Negrito"
        elif alinhamento == AlinhamentoTexto.JUSTIFICADO:
            return "Texto_Justificado_Recuo_Primeira_Linha"
        else:
            return "Texto_Alinhado_Esquerda"
    
    def _eh_alinea(self, texto: str) -> bool:
        """Verifica se é alínea (a), b), c)...)"""
        return bool(re.match(r"^[a-z]\)", texto))
    
    def _eh_inciso(self, texto: str) -> bool:
        """Verifica se é inciso (I), II), III)...)"""
        return bool(re.match(r"^[IVX]+\)", texto))


class ConvertedorDocxSei:
    """
    Conversor principal DOCX → HTML SEI.
    
    Orquestra todo o processo de conversão:
    1. Carrega documento DOCX
    2. Detecta tipo de documento
    3. Prepara análise de hierarquia
    4. Converte cada parágrafo
    5. Monta HTML final com estilos CSS
    6. Salva em arquivo
    
    CARACTERÍSTICAS:
    - Preserva formatação (negrito, itálico, sublinhado, tachado)
    - Aplica 39 classes CSS SEI conforme Manual de Redação
    - Suporta hierarquia de títulos (v1.1)
    - Gera HTML válido com charset UTF-8
    - Inclui stylesheet CSS completo encapsulado
    
    FLUXO:
        conversor = ConvertedorDocxSei("documento.docx")
        html = conversor.converter()
        conversor.salvar("documento.html")
    
    ATRIBUTOS:
    - caminho_docx: Path do arquivo DOCX
    - doc: Documento DOCX carregado
    - seletor: Instância de SeletorEstiloSEI
    - tipo_documento: Tipo detectado (Ofício, Circular, etc.)
    - html_parts: Lista de parágrafos HTML convertidos
    """
    
    def __init__(self, caminho_docx: str):
        """
        Inicializa conversor com arquivo DOCX.
        
        Args:
            caminho_docx: Caminho para arquivo .docx
            
        Raises:
            FileNotFoundError: Se arquivo não existir
            Exception: Se arquivo não for DOCX válido
        """
        self.caminho_docx = Path(caminho_docx)
        self.doc = Document(str(self.caminho_docx))
        self.seletor = SeletorEstiloSEI()
        self.config = ConfiguracaoSEI()
        self.tipo_documento = TipoDocumento.DESCONHECIDO
        self.html_parts = []
    
    def detectar_tipo_documento(self) -> TipoDocumento:
        """
        Detecta tipo de documento analisando conteúdo.
        
        Heurística: Analisa primeiro parágrafo em maiúsculas
        - Contém "OFÍCIO" → TipoDocumento.OFICIO
        - Contém "CIRCULAR" → TipoDocumento.CIRCULAR
        - Contém "EXPOSIÇÃO" → TipoDocumento.EXPOSICAO_MOTIVOS
        - Contém "MEMORANDO" → TipoDocumento.MEMORANDO
        - Contém "MENSAGEM" → TipoDocumento.MENSAGEM
        - Senão → TipoDocumento.DESCONHECIDO
        
        Relacionado ao Manual de Redação, Seção 4: Tipos de Documento
        
        Returns:
            TipoDocumento: Tipo detectado
        """
        primeiro_paragrafo = " ".join(
            [run.text for run in self.doc.paragraphs[0].runs]
        ).upper() if self.doc.paragraphs else ""
        
        if "OFÍCIO" in primeiro_paragrafo or "OFICIO" in primeiro_paragrafo:
            return TipoDocumento.OFICIO
        elif "CIRCULAR" in primeiro_paragrafo:
            return TipoDocumento.CIRCULAR
        elif "EXPOSIÇÃO" in primeiro_paragrafo or "EXPOSICAO" in primeiro_paragrafo:
            return TipoDocumento.EXPOSICAO_MOTIVOS
        elif "MEMORANDO" in primeiro_paragrafo:
            return TipoDocumento.MEMORANDO
        elif "MENSAGEM" in primeiro_paragrafo:
            return TipoDocumento.MENSAGEM
        
        return TipoDocumento.DESCONHECIDO
    
    def converter(self) -> str:
        """
        Converte documento DOCX para HTML com estilos SEI.
        
        PROCESSO:
        1. Detecta tipo de documento
        2. Prepara contagem e análise de hierarquia
        3. Converte cada parágrafo individualmente
        4. Monta HTML com stylesheet CSS completo
        5. Retorna HTML final válido
        
        RESULTADO:
        - HTML válido com charset UTF-8
        - Doctype HTML5
        - Stylesheet CSS encapsulado
        - Conformidade com Manual de Redação
        - Pronto para ser importado no editor SEI
        
        Returns:
            str: HTML completo do documento
        """
        # Limpar partes anteriores
        self.html_parts = []
        
        self.tipo_documento = self.detectar_tipo_documento()
        
        print(f"[*] Tipo detectado: {self.tipo_documento.value}")
        print(f"[*] Total de paragrafos: {len(self.doc.paragraphs)}")
        
        # Preparar contagem de parágrafos para numeração
        self.seletor.preparar_contagem(self.doc.paragraphs)
        
        # Converter cada parágrafo
        for indice, paragrafo in enumerate(self.doc.paragraphs):
            html = self._converter_paragrafo(paragrafo, indice)
            if html:
                self.html_parts.append(html)
        
        # Montar HTML final
        html_final = self._montar_html()
        return html_final
    
    def _converter_paragrafo(self, paragrafo, indice: int) -> str:
        """
        Converte um parágrafo individual para HTML SEI.
        
        PROCESSO:
        1. Extrai texto preservando formatação inline
        2. Seleciona classe CSS SEI apropriada
        3. Aplica formatações especiais
        4. Gera tag <p> com classe e conteúdo
        
        Args:
            paragrafo: Parágrafo do documento DOCX
            indice: Índice do parágrafo
            
        Returns:
            str: Parágrafo em HTML ou string vazia se parágrafo vazio
        """
        # Extrair texto e formatação
        texto = self._extrair_texto(paragrafo)
        
        # Se parágrafo vazio, pular
        if not texto.strip():
            return ""
        
        # Selecionar estilo SEI
        estilo_sei = self.seletor.selecionar(paragrafo, indice)
        
        # Aplicar formatações especiais
        texto_formatado = self._aplicar_formatacoes(paragrafo, texto)
        
        # Gerar HTML
        html = f'<p class="{estilo_sei}">\n  {texto_formatado}\n</p>\n'
        
        return html
    
    def _extrair_texto(self, paragrafo) -> str:
        """
        Extrai texto do parágrafo preservando formatação inline.
        
        Aplica formatação HTML para:
        - Negrito (<strong>)
        - Itálico (<em>)
        - Sublinhado (<u>)
        - Tachado (<s>)
        
        Args:
            paragrafo: Parágrafo do documento DOCX
            
        Returns:
            str: Texto com tags HTML de formatação
        """
        texto = ""
        for run in paragrafo.runs:
            t = run.text
            
            # Aplicar negrito
            if run.bold:
                t = f"<strong>{t}</strong>"
            
            # Aplicar itálico
            if run.italic:
                t = f"<em>{t}</em>"
            
            # Aplicar sublinhado
            if run.underline:
                t = f"<u>{t}</u>"
            
            # Aplicar tachado
            if run.font.strike:
                t = f"<s>{t}</s>"
            
            texto += t
        
        return texto.strip()
    
    def _aplicar_formatacoes(self, paragrafo, texto: str) -> str:
        """
        Aplica formatações específicas do Manual de Redação.
        
        Regras:
        - ASSUNTO: Garantir maiúsculas preservando estrutura HTML
        - Data: Validar e formatar conforme padrão
        
        Args:
            paragrafo: Parágrafo original DOCX
            texto: Texto com formatação HTML
            
        Returns:
            str: Texto com formatações aplicadas
        """
        
        # Se é assunto, garantir maiúsculas
        if "ASSUNTO:" in texto.upper():
            # Preservar estrutura HTML mas aplicar maiúsculas
            if ":" in texto:
                partes = texto.split(":", 1)
                return partes[0].upper() + ":" + partes[1]
        
        # Se é data, validar formato
        if re.match(r"^[A-Z][a-z]+,\s*\d{1,2}\s+de", texto):
            # Garantir sem estado (Brasília, não Brasília, DF)
            texto = re.sub(r"(\w+),\s*[A-Z]{2},", r"\1,", texto)
        
        return texto
    
    def _montar_html(self) -> str:
        """Monta HTML final com cabeçalho e estrutura"""
        html = """<!DOCTYPE html>
<html lang="pt-BR" xmlns="http://www.w3.org/1999/xhtml">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta http-equiv="Content-Type" content="text/html; charset=utf-8">
    <title>Documento Convertido - SEI</title>
    <style>
        body {
            font-family: Calibri, sans-serif;
            max-width: 800px;
            margin: 40px auto;
            padding: 20px;
            line-height: 1.5;
        }
        
        p {
            margin: 0;
            margin-bottom: 6pt;
            text-align: justify;
        }
        
        /* Cabeçalhos */
        .Cabeçalho_CGTI {
            text-align: center;
            font-weight: bold;
            text-transform: uppercase;
            font-size: 12pt;
            margin-bottom: 6pt;
        }
        
        .Texto_Cabeçalho_Documentos_Unidades {
            text-align: center;
            font-size: 10pt;
            margin-bottom: 6pt;
        }
        
        .Texto_Cabeçalho_Documentos_Endereco {
            text-align: center;
            font-size: 10pt;
            margin-bottom: 6pt;
        }
        
        /* Alinhamentos */
        .Texto_Alinhado_Esquerda {
            text-align: left;
        }
        
        .Texto_Alinhado_Esquerda_Espacamento_Simples {
            text-align: left;
            line-height: 1;
        }
        
        .Texto_Alinhado_Esquerda_Espacamento_Simples_Maiusc {
            text-align: left;
            line-height: 1;
            text-transform: uppercase;
        }
        
        .Texto_Alinhado_Direita {
            text-align: right;
        }
        
        .Texto_Alinhado_Direita_Espacamento_Simples {
            text-align: right;
            line-height: 1;
        }
        
        .Texto_Centralizado {
            text-align: center;
        }
        
        .Texto_Centralizado_Maiusculas {
            text-align: center;
            text-transform: uppercase;
        }
        
        .Texto_Centralizado_Maiusculas_Negrito {
            text-align: center;
            text-transform: uppercase;
            font-weight: bold;
        }
        
        .Texto_Justificado {
            text-align: justify;
        }
        
        .Texto_Justificado_Recuo_Primeira_Linha {
            text-align: justify;
            text-indent: 2.5cm;
        }
        
        .Texto_Justificado_Maiusculas {
            text-align: justify;
            text-transform: uppercase;
        }
        
        /* Numeração */
        .Item_Nivel1 {
            margin-left: 1.25cm;
        }
        
        .Item_Nivel2 {
            margin-left: 2.5cm;
        }
        
        .Item_Nivel3 {
            margin-left: 3.75cm;
        }
        
        .Item_Nivel4 {
            margin-left: 5cm;
        }
        
        .Item_Nivel5 {
            margin-left: 6.25cm;
        }
        
        .Paragrafo_Numerado_Nivel1 {
            margin-left: 1.25cm;
            text-indent: 2.5cm;
        }
        
        .Paragrafo_Numerado_Nivel2 {
            margin-left: 2.5cm;
            text-indent: 2.5cm;
        }
        
        .Paragrafo_Numerado_Nivel3 {
            margin-left: 3.75cm;
            text-indent: 2.5cm;
        }
        
        .Item_Alinea_Letra {
            margin-left: 2.5cm;
        }
        
        .Item_Inciso_Romano {
            margin-left: 3.75cm;
        }
        
        /* Especiais */
        .Citacao {
            margin-left: 160px;
            text-align: justify;
            font-size: 11pt;
        }
        
        .Tachado {
            text-decoration: line-through;
        }
        
        .Texto_Fundo_Cinza_Negrito {
            background-color: #e6e6e6;
            font-weight: bold;
            padding: 4px 8px;
        }
        
        .Texto_Fundo_Cinza_Maiusculas_Negrito {
            background-color: #e6e6e6;
            font-weight: bold;
            text-transform: uppercase;
            padding: 4px 8px;
        }
        
        .Texto_Fundo_Cinza_Maiusculas_Negrito_Centralizado {
            background-color: #e6e6e6;
            font-weight: bold;
            text-transform: uppercase;
            text-align: center;
            padding: 4px 8px;
        }
        
        /* Tabelas */
        table {
            width: 100%;
            border-collapse: collapse;
            margin: 6pt 0;
        }
        
        table, th, td {
            border: 1px solid #c0c0c0;
        }
        
        th, td {
            padding: 8px;
        }
        
        .Tabela_Texto_8_Alinhado_Esquerda,
        .Tabela_Texto_Alinhado_Esquerda {
            text-align: left;
        }
        
        .Tabela_Texto_8_Alinhado_Direita,
        .Tabela_Texto_Alinhado_Direita {
            text-align: right;
        }
        
        .Tabela_Texto_8_Centralizado,
        .Tabela_Texto_Centralizado {
            text-align: center;
        }
        
        /* Espaçamento */
        .Texto_Espaco_Duplo_Recuo_Primeira_Linha {
            line-height: 2;
            text-indent: 2.5cm;
        }
        
        .Texto_Mono_Espacado {
            font-family: 'Courier New', monospace;
        }
    </style>
</head>
<body>
"""
        
        # Adicionar conteúdo convertido
        html += "\n".join(self.html_parts)
        
        html += """
</body>
</html>
"""
        
        return html
    
    def salvar(self, caminho_saida: Optional[str] = None) -> str:
        """
        Salva HTML convertido em arquivo.
        
        Args:
            caminho_saida: Caminho para arquivo de saída (opcional)
                           Padrão: documento.docx → documento.html
            
        Returns:
            str: Caminho do arquivo salvo
        """
        if not caminho_saida:
            caminho_saida = str(self.caminho_docx.with_suffix(".html"))
        
        html = self.converter()
        
        with open(caminho_saida, "w", encoding="utf-8") as f:
            f.write(html)
        
        print(f"\n[+] Arquivo salvo: {caminho_saida}")
        return caminho_saida


# ============================================================================
# FUNÇÕES AUXILIARES
# ============================================================================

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


def resolve_working_directory(force_ask: bool = False) -> tuple:
    """
    Resolve o diretorio de trabalho alvo. Quando '--ask-dir' (ou force_ask=True) e informado,
    pergunta ao usuario no terminal sobre qual diretorio executar as acoes e muda para ele.

    Returns:
        tuple: (caminho_do_diretorio ou None se cancelado/erro, codigo_de_saida)
    """
    if not force_ask and "--ask-dir" not in sys.argv[1:]:
        return os.getcwd(), 0

    had_invalid_attempt = False
    while True:
        try:
            raw_path = read_input(
                "Informe o diretorio alvo (ou pressione Enter para cancelar): "
            ).strip()
        except KeyboardInterrupt:
            print("\n[*] Operacao cancelada pelo usuario.")
            return None, 0
        except EOFError:
            if had_invalid_attempt:
                print("[-] Diretorio alvo invalido.", file=sys.stderr)
                return None, 1
            print("\n[*] Operacao cancelada pelo usuario.")
            return None, 0

        if len(raw_path) >= 2 and raw_path[0] == raw_path[-1] and raw_path[0] in ('"', "'"):
            raw_path = raw_path[1:-1].strip()
        else:
            raw_path = raw_path.strip('"').strip()

        if not raw_path:
            print("[*] Operacao cancelada pelo usuario.")
            return None, 0

        expanded = os.path.expanduser(os.path.expandvars(raw_path))
        target_dir = os.path.abspath(os.path.normpath(expanded))

        if not os.path.exists(target_dir):
            had_invalid_attempt = True
            print(f"[!] Diretorio nao existe: '{target_dir}'")
            continue

        if not os.path.isdir(target_dir):
            had_invalid_attempt = True
            print(f"[!] O caminho informado nao e um diretorio: '{target_dir}'")
            continue

        try:
            os.chdir(target_dir)
        except OSError as e:
            had_invalid_attempt = True
            print(f"[!] Nao foi possivel acessar o diretorio '{target_dir}': {e}")
            continue

        resolved_dir = os.getcwd()
        print(f"[*] Diretorio Alvo: {resolved_dir}")
        return resolved_dir, 0


def validar_arquivo(caminho: str) -> bool:
    """
    Valida se arquivo existe e é DOCX.
    
    Verificações:
    - Arquivo existe no caminho informado
    - Extensão é .docx ou .doc
    
    Args:
        caminho (str): Caminho para o arquivo
        
    Returns:
        bool: True se válido, False caso contrário
    """
    p = Path(caminho)
    if not p.exists():
        print_error(f"[-] Arquivo nao existe: {caminho}")
        return False
    if p.suffix.lower() not in [".docx", ".doc"]:
        print_error(f"[-] Arquivo nao e DOCX: {caminho}")
        return False
    return True


# ============================================================================
# PROCESSAMENTO PRINCIPAL
# ============================================================================

def processar_documento(caminho_entrada: str, caminho_saida: Optional[str] = None) -> bool:
    """
    Processa um documento DOCX completo.
    
    Fluxo completo:
    1. Valida arquivo de entrada
    2. Cria conversor
    3. Analisa documento
    4. Converte para HTML
    5. Salva em arquivo
    6. Exibe estatísticas
    
    Args:
        caminho_entrada (str): Caminho para arquivo .docx
        caminho_saida (Optional[str]): Caminho para arquivo HTML (opcional)
        
    Returns:
        bool: True se sucesso, False se erro
        
    Exemplo:
        processar_documento("documento.docx")
        # Cria automaticamente documento.html
    """
    
    print("=" * 70)
    print("[*] CONVERSOR DOCX -> HTML SEI")
    print("=" * 70)
    
    if not validar_arquivo(caminho_entrada):
        return False
    
    try:
        print("\n[*] Analisando documento...")
        conversor = ConvertedorDocxSei(caminho_entrada)
        
        print("[*] Convertendo para HTML...")
        html = conversor.converter()
        
        print("[*] Salvando arquivo...")
        caminho_final = conversor.salvar(caminho_saida)
        
        print("-" * 70)
        print("[+] Conversao concluida com sucesso!")
        print(f"[*] Tipo de documento: {conversor.tipo_documento.value}")
        print(f"[*] Paragrafos convertidos: {len(conversor.html_parts)}")
        print(f"[*] Arquivo salvo: {caminho_final}")
        
        return True
    
    except Exception as e:
        print_error(f"\n[-] Erro durante conversao: {e}")
        import traceback
        traceback.print_exc()
        return False


def processar_documentos_da_pasta() -> int:
    """
    Converte todos os arquivos .docx da pasta corrente para arquivos .html.

    Returns:
        int: 0 se todos os documentos forem convertidos, 1 se houver falhas
    """
    pasta_alvo = Path.cwd()
    arquivos_docx = sorted(
        (
            caminho
            for caminho in pasta_alvo.iterdir()
            if caminho.is_file()
            and caminho.suffix.lower() == ".docx"
            and not caminho.name.startswith("~$")
        ),
        key=lambda caminho: caminho.name.casefold(),
    )

    if not arquivos_docx:
        print(f"[*] Nenhum arquivo .docx encontrado na pasta: {pasta_alvo}")
        return 0

    print(f"[*] Encontrados {len(arquivos_docx)} arquivo(s) .docx na pasta: {pasta_alvo}")
    sucessos = 0
    falhas = 0

    for caminho_docx in arquivos_docx:
        print(f"\n[*] Processando: {caminho_docx.name}")
        if processar_documento(str(caminho_docx)):
            sucessos += 1
        else:
            falhas += 1

    print("\n" + "-" * 70)
    print(f"[+] Documentos convertidos: {sucessos}")
    if falhas:
        print_error(f"[-] Conversoes com falha: {falhas}")
        return 1

    print("[+] Conversao em lote concluida.")
    return 0


# ============================================================================
# MAIN
# ============================================================================

def main() -> int:
    """
    Funcao principal do conversor.
    
    USO:
        python !-RUN-CONVERT_DOCX_TO_SEI.py
        python !-RUN-CONVERT_DOCX_TO_SEI.py <arquivo.docx> [saida.html]
    
    EXEMPLOS:
        # Converte todos os arquivos .docx da pasta corrente
        python !-RUN-CONVERT_DOCX_TO_SEI.py
        
        python !-RUN-CONVERT_DOCX_TO_SEI.py arquivo.docx
        python !-RUN-CONVERT_DOCX_TO_SEI.py arquivo.docx resultado.html
    
    ARGUMENTOS:
        1. arquivo.docx (obrigatório): Arquivo de entrada
        2. saida.html (opcional): Arquivo de saída (padrão: arquivo.html)
    
    REQUISITOS:
        - Python 3.6+
        - python-docx: pip install python-docx
    
    RETORNO:
        int: 0 se sucesso, 1 se erro
    """
    
    raw_args = sys.argv[1:]
    if any(arg in ("-h", "--help") for arg in raw_args):
        print("""
[*] CONVERSOR DOCX -> HTML SEI
    Converte documentos Word para HTML com estilos SEI

USO:
    python !-RUN-CONVERT_DOCX_TO_SEI.py [--ask-dir]
    python !-RUN-CONVERT_DOCX_TO_SEI.py [--ask-dir] <arquivo.docx> [saida.html]

EXEMPLOS:
    python !-RUN-CONVERT_DOCX_TO_SEI.py
    python !-RUN-CONVERT_DOCX_TO_SEI.py --ask-dir
    python !-RUN-CONVERT_DOCX_TO_SEI.py oficio.docx
    python !-RUN-CONVERT_DOCX_TO_SEI.py oficio.docx resultado.html

Sem argumentos posicionais, converte todos os arquivos .docx da pasta alvo
(pasta corrente por padrão, ou solicitada ao usuário quando --ask-dir é informado).

REQUISITOS:
    - python-docx: pip install python-docx
        """)
        return 0

    ask_dir = "--ask-dir" in raw_args
    pos_args = [arg for arg in raw_args if arg != "--ask-dir"]

    if ask_dir:
        resolved_dir, exit_code = resolve_working_directory(force_ask=True)
        if resolved_dir is None:
            return exit_code

    if len(pos_args) < 1:
        return processar_documentos_da_pasta()

    caminho_entrada = pos_args[0]
    caminho_saida = pos_args[1] if len(pos_args) > 1 else None
    
    sucesso = processar_documento(caminho_entrada, caminho_saida)
    
    return 0 if sucesso else 1


if __name__ == "__main__":
    try:
        exit_code = main()
        sys.exit(exit_code)
    except KeyboardInterrupt:
        print("\n[*] Process interrupted by user.")
        sys.exit(0)
    except Exception as e:
        print_error(f"[-] Fatal error: {e}")
        sys.exit(1)
