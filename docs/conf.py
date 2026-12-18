"""Sphinx-Konfiguration für die Amplex-Hilfe.

Quellen sind MyST-Markdown (`.md`); Diagramme kommen aus ```` ```mermaid ````
-Blöcken (sphinxcontrib-mermaid), das Layout aus dem Read-the-Docs-Theme.
`syntax`-Blöcke mit ```` ```txidl ```` werden über einen eigenen Pygments-Lexer
hervorgehoben.

Build (aus dem Repo-Wurzelverzeichnis):
    .venv/bin/sphinx-build -b html docs docs/_build/html -W
"""
from __future__ import annotations

from pygments.lexer import RegexLexer
from pygments.token import (
    Comment,
    Keyword,
    Name,
    Number,
    Operator,
    Punctuation,
    String,
    Text,
)
from sphinx.highlighting import lexers

__version__ = "0.1"

project = "Amplex"
copyright = "Amplex"
author = "Amplex"

extensions = [
    "myst_parser",
    "sphinxcontrib.mermaid",
]

# MyST: Markdown als Quelle. `colon_fence` erlaubt `:::`-Blöcke, `deflist`
# Definitionslisten, `tasklist` Checkboxen.
myst_enable_extensions = [
    "colon_fence",
    "deflist",
    "tasklist",
]
# ```` ```mermaid ````-Blöcke als Direktive an sphinxcontrib-mermaid reichen.
myst_fence_as_directive = ["mermaid"]
myst_heading_anchors = 3

source_suffix = {".md": "markdown"}
root_doc = "index"
language = "de"

exclude_patterns = [
    "_build",
    "Thumbs.db",
    ".DS_Store",
    "requirements.txt",
    "Makefile",
]


class _TxlIdlLexer(RegexLexer):
    """Minimaler Lexer für die `.txidl`-Vertragssprache."""

    name = "txidl"
    aliases = ["txidl"]
    filenames: list[str] = []

    _KEYWORDS = (
        r"\b(?:system|operation|state|message|sync|mode|timeout|compensate|"
        r"INT|STRING|DECIMAL|BOOL|FLOAT|NONE|CONFIRM|2PC)\b"
    )

    tokens = {
        "root": [
            (r"//[^\n]*", Comment.Single),
            (r"\{", Punctuation, "body"),
            (r"\s+", Text),
            (r"[A-Za-z_]\w*", Name),
            (r"[0-9]+", Number),
            (r".", Text),
        ],
        "body": [
            (r"\}", Punctuation, "#pop"),
            (r"//[^\n]*", Comment.Single),
            (r'"[^"]*"', String),
            (_KEYWORDS, Keyword),
            (r"[A-Za-z_]\w*", Name),
            (r"[0-9]+", Number),
            (r"->|=", Operator),
            (r"[(){},:.;]", Punctuation),
            (r"\s+", Text),
            (r".", Text),
        ],
    }


lexers["txidl"] = _TxlIdlLexer()

# Ausgabe
html_theme = "sphinx_rtd_theme"
html_static_path = ["_static"]
html_logo = "_static/amplex.svg"
html_favicon = "_static/amplex-favicon.svg"
html_theme_options = {
    "logo_only": False,
    "navigation_depth": 3,
}
