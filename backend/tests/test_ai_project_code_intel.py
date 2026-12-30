# -*- coding: utf-8 -*-
"""Tests fuer Coding-Navigation (`file_outline`, `search_files`, `patch_file`, Code-Redaction)."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from services import ai_embedding_service
from services.ai_project_code_intel import (
    apply_smart_patch,
    extract_file_outline,
    format_numbered_lines,
    search_project_files_exact,
    search_project_files_semantic,
)
from services.ai_redaction import redact_code_secrets_only


def test_extract_file_outline_fuer_python_js_css_html_und_markdown():
    py_code = "class Shop:\n    def price(self):\n        return 42\n\ndef helper():\n    pass\n"
    py_out = extract_file_outline("src/shop.py", py_code)
    assert [(s["kind"], s["name"]) for s in py_out["symbols"]] == [
        ("class", "Shop"),
        ("function", "price"),
        ("function", "helper"),
    ]

    js_code = "export function openModal() {\n  return true;\n}\nexport const closeModal = () => {\n  return false;\n}\n"
    js_out = extract_file_outline("src/ui.js", js_code)
    assert [s["name"] for s in js_out["symbols"]] == ["openModal", "closeModal"]

    css_code = ":root {\n  --gold: #c9a227;\n}\n@media (max-width: 768px) {\n  body { padding: 0; }\n}\n"
    css_out = extract_file_outline("src/main.css", css_code)
    assert [s["kind"] for s in css_out["symbols"]] == ["rule", "media"]

    html_code = '<header id="top">\n<section id="galerie">\n<div id="bookingModal"></div>\n</section>\n</header>'
    html_out = extract_file_outline("index.html", html_code)
    assert any(s["name"] == '<section id="galerie">' for s in html_out["symbols"])
    assert any(s["name"] == "#bookingModal" for s in html_out["symbols"])

    md_code = "# Titel\nText\n## Installation\nSteps\n"
    md_out = extract_file_outline("README.md", md_code)
    assert [s["name"] for s in md_out["symbols"]] == ["# Titel", "## Installation"]


def test_format_numbered_lines_mit_bereich_und_truncation():
    content = "\n".join(f"Zeile {i}" for i in range(1, 21))
    res = format_numbered_lines(content, start_line=5, end_line=8)
    assert res["start_line"] == 5
    assert res["end_line"] == 8
    assert res["total_lines"] == 20
    assert res["truncated"] is False
    assert res["content"] == "5: Zeile 5\n6: Zeile 6\n7: Zeile 7\n8: Zeile 8"

    trunc = format_numbered_lines(content, max_lines=5)
    assert trunc["truncated"] is True
    assert trunc["end_line"] == 5


def test_search_project_files_exact_und_semantic_inkl_fallback():
    files = [
        ("src/booking.js", "function submitBooking(date) {\n  return validateDate(date);\n}\n"),
        ("src/hours.js", "function isOpenNow(hours) {\n  return true;\n}\n"),
    ]
    hits = search_project_files_exact(files, "validateDate")
    assert hits == [
        {"path": "src/booking.js", "line": 2, "text": "return validateDate(date);"}
    ]

    # Semantisch mit Mock-Embedding
    fake_kod = ai_embedding_service.Kodierung(
        vektoren=[[1.0, 0.0], [0.95, 0.05], [0.1, 0.99]],
        modell="test:embed",
    )
    with patch.object(ai_embedding_service, "encode", return_value=fake_kod):
        sem_hits, mode = search_project_files_semantic(None, files, "Terminbuchung validieren")
    assert mode == "semantic"
    assert sem_hits[0]["path"] == "src/booking.js"

    # Lexikalischer Fallback ohne Embedding-Modell
    with patch.object(ai_embedding_service, "encode", return_value=None):
        lex_hits, lex_mode = search_project_files_semantic(None, files, "submitBooking")
    assert lex_mode == "lexical_fallback"
    assert lex_hits[0]["path"] == "src/booking.js"


def test_apply_smart_patch_exakt_whitespace_zeilenbereich_und_fehlerhinweis():
    src = "function greet(name) {\n    const msg = 'Hi ' + name;\n    return msg;\n}\n"

    # 1. Exakt
    out1, n1 = apply_smart_patch(src, [{"find": "return msg;", "replace": "return msg + '!';"}], "a.js")
    assert n1 == 1 and "return msg + '!';" in out1

    # 2. Einrueckungs-tolerant (2 statt 4 Leerzeichen)
    out2, n2 = apply_smart_patch(
        src,
        [{"find": "  const msg = 'Hi ' + name;\n  return msg;", "replace": "  const msg = 'Hallo ' + name;\n  return msg;"}],
        "a.js",
    )
    assert n2 == 1
    assert "    const msg = 'Hallo ' + name;" in out2

    # 3. Direkter Zeilenbereich
    out3, n3 = apply_smart_patch(
        src,
        [{"start_line": 2, "end_line": 2, "replace": "    const msg = 'Moin ' + name;"}],
        "a.js",
    )
    assert n3 == 1
    assert "    const msg = 'Moin ' + name;" in out3

    # 4. Fehlerhinweis nennt naechstpassende Zeile
    with pytest.raises(ValueError, match="Zeile 2"):
        apply_smart_patch(src, [{"find": "const msg = 'NICHT_DA' + name;", "replace": "x"}], "a.js")


def test_redact_code_secrets_only_schuetzt_keys_aber_laesst_code_heil():
    code = (
        '<a href="mailto:info@kronen-klinge.example">Mail</a>\n'
        '--token-accent: #c9a227;\n'
        'const leaked = "sk-1234567890abcdef123456";\n'
    )
    cleaned = redact_code_secrets_only(code)
    assert "mailto:info@kronen-klinge.example" in cleaned
    assert "--token-accent: #c9a227;" in cleaned
    assert "sk-1234567890abcdef123456" not in cleaned
    assert "[REDACTED_TOKEN]" in cleaned
