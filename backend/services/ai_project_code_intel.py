# -*- coding: utf-8 -*-
"""Struktur-Navigation, Hybrid-Suche und fehlertolerantes Patching fuer KI-Projekte.

Folgt bewährten Coding-Agent-Standards (Repo-Map/Outline -> gezielter
Zeilen-Read -> toleranter Block- oder Zeilenbereichs-Patch) und nutzt fuer
semantische Suchen direkt das konfigurierte `ai_embedding_service.encode()`.
"""

from __future__ import annotations

import ast
import re
from pathlib import PurePosixPath
from typing import Any

from sqlalchemy.orm import Session

MAX_OUTLINE_SYMBOLS = 120
MAX_SEARCH_RESULTS = 25
MAX_SEARCH_RESULTS_HARD = 40
MAX_SEMANTIC_RESULTS = 8
MAX_SEMANTIC_CHUNKS = 80
MAX_LINE_PREVIEW = 160
MAX_READ_LINES = 400

_JS_TS_EXTS = frozenset({".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx"})
_CSS_EXTS = frozenset({".css", ".scss", ".less"})
_HTML_EXTS = frozenset({".html", ".htm"})
_MD_EXTS = frozenset({".md", ".markdown"})

_JS_FUNC_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\("
)
_JS_CLASS_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)\b"
)
_JS_CONST_RE = re.compile(
    r"^\s*(?:export\s+)?const\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>"
)
_JS_TYPE_RE = re.compile(
    r"^\s*(?:export\s+)?(?:interface|type)\s+([A-Za-z_$][\w$]*)\b"
)
_CSS_SEL_RE = re.compile(r"^\s*([^{}/][^{}]*?)\s*\{")
_HTML_SECTION_RE = re.compile(
    r"<(header|nav|main|section|article|aside|footer|form|dialog)\b([^>]*)>",
    re.IGNORECASE,
)
_HTML_ID_RE = re.compile(r'\bid\s*=\s*["\']([^"\']+)["\']', re.IGNORECASE)
_MD_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$")
_WORD_RE = re.compile(r"[A-Za-z0-9ÄÖÜäöüß_-]{2,}")


def _find_brace_end(lines: list[str], start_idx: int) -> int:
    depth = 0
    seen_open = False
    for idx in range(start_idx, len(lines)):
        line = lines[idx]
        opens = line.count("{")
        closes = line.count("}")
        if opens:
            seen_open = True
        depth += opens - closes
        if seen_open and depth <= 0:
            return idx + 1
    return start_idx + 1


def extract_file_outline(rel_path: str, content: str) -> dict[str, Any]:
    """Extrahiert eine kompakte Symbol- und Strukturuebersicht mit Zeilennummern."""
    lines = (content or "").splitlines()
    total = len(lines)
    ext = PurePosixPath(rel_path.lower()).suffix
    symbols: list[dict[str, Any]] = []

    if ext == ".py":
        try:
            tree = ast.parse(content or "")
            for node in ast.walk(tree):
                if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    kind = "class" if isinstance(node, ast.ClassDef) else "function"
                    symbols.append({
                        "kind": kind,
                        "name": node.name,
                        "start_line": int(getattr(node, "lineno", 1)),
                        "end_line": int(getattr(node, "end_lineno", getattr(node, "lineno", 1)) or 1),
                    })
            symbols.sort(key=lambda s: (s["start_line"], s["name"]))
        except SyntaxError:
            pass
    elif ext in _JS_TS_EXTS:
        for idx, line in enumerate(lines):
            for kind, regex in (
                ("class", _JS_CLASS_RE),
                ("function", _JS_FUNC_RE),
                ("function", _JS_CONST_RE),
                ("type", _JS_TYPE_RE),
            ):
                match = regex.match(line)
                if match:
                    end_line = _find_brace_end(lines, idx) if "{" in line or kind in ("class", "function") else idx + 1
                    symbols.append({
                        "kind": kind,
                        "name": match.group(1),
                        "start_line": idx + 1,
                        "end_line": max(idx + 1, end_line),
                    })
                    break
    elif ext in _CSS_EXTS:
        depth = 0
        for idx, line in enumerate(lines):
            if depth == 0:
                match = _CSS_SEL_RE.match(line)
                if match:
                    name = " ".join(match.group(1).split())[:80]
                    if name and not name.startswith("/*"):
                        end_line = _find_brace_end(lines, idx)
                        kind = "media" if name.startswith("@media") else "rule"
                        symbols.append({
                            "kind": kind,
                            "name": name,
                            "start_line": idx + 1,
                            "end_line": max(idx + 1, end_line),
                        })
            depth = max(0, depth + line.count("{") - line.count("}"))
    elif ext in _HTML_EXTS:
        for idx, line in enumerate(lines):
            match = _HTML_SECTION_RE.search(line)
            if match:
                tag = match.group(1).lower()
                attrs = match.group(2)
                id_match = _HTML_ID_RE.search(attrs)
                name = f"<{tag} id=\"{id_match.group(1)}\">" if id_match else f"<{tag}>"
                symbols.append({
                    "kind": "section",
                    "name": name,
                    "start_line": idx + 1,
                    "end_line": idx + 1,
                })
            else:
                id_match = _HTML_ID_RE.search(line)
                if id_match:
                    symbols.append({
                        "kind": "id",
                        "name": f"#{id_match.group(1)}",
                        "start_line": idx + 1,
                        "end_line": idx + 1,
                    })
    elif ext in _MD_EXTS:
        headings: list[tuple[int, str]] = []
        for idx, line in enumerate(lines):
            match = _MD_HEADING_RE.match(line)
            if match:
                headings.append((idx + 1, f"{match.group(1)} {match.group(2)[:80]}"))
        for pos, (start, name) in enumerate(headings):
            end = headings[pos + 1][0] - 1 if pos + 1 < len(headings) else total
            symbols.append({
                "kind": "heading",
                "name": name,
                "start_line": start,
                "end_line": max(start, end),
            })

    truncated = len(symbols) > MAX_OUTLINE_SYMBOLS
    return {
        "total_lines": total,
        "symbols": symbols[:MAX_OUTLINE_SYMBOLS],
        "truncated": truncated,
    }


def format_numbered_lines(
    content: str,
    *,
    start_line: int | None = None,
    end_line: int | None = None,
    max_lines: int = MAX_READ_LINES,
) -> dict[str, Any]:
    """Formatiert eine Datei oder einen Zeilenbereich mit 1-basierten Zeilennummern."""
    lines = (content or "").splitlines()
    total = len(lines)
    if total == 0:
        return {
            "content": "",
            "start_line": 1,
            "end_line": 0,
            "total_lines": 0,
            "truncated": False,
        }

    s = max(1, int(start_line)) if start_line is not None else 1
    if s > total:
        return {
            "content": "",
            "start_line": s,
            "end_line": total,
            "total_lines": total,
            "truncated": False,
        }
    e = min(total, int(end_line)) if end_line is not None else total
    if e < s:
        e = s
    truncated = False
    if (e - s + 1) > max_lines:
        e = s + max_lines - 1
        truncated = True

    width = len(str(e))
    rendered = "\n".join(f"{idx:>{width}}: {lines[idx - 1]}" for idx in range(s, e + 1))
    return {
        "content": rendered,
        "start_line": s,
        "end_line": e,
        "total_lines": total,
        "truncated": truncated,
    }


def search_project_files_exact(
    files: list[tuple[str, str]],
    query: str,
    *,
    is_regex: bool = False,
    path_prefix: str | None = None,
    max_results: int = MAX_SEARCH_RESULTS,
) -> list[dict[str, Any]]:
    """Kompakte Text- oder Regex-Suche ueber Projektdateien (nur Trefferzeilen)."""
    clean_q = (query or "").strip()
    if not clean_q:
        return []
    limit = max(1, min(int(max_results or MAX_SEARCH_RESULTS), MAX_SEARCH_RESULTS_HARD))
    prefix = (path_prefix or "").strip().lstrip("/").replace("\\", "/")

    pattern: re.Pattern[str] | None = None
    if is_regex:
        pattern = re.compile(clean_q, re.IGNORECASE)
    needle = clean_q.lower()

    hits: list[dict[str, Any]] = []
    for rel_path, content in files:
        if prefix and not rel_path.startswith(prefix):
            continue
        for idx, line in enumerate((content or "").splitlines(), 1):
            matched = bool(pattern.search(line)) if pattern is not None else (needle in line.lower())
            if matched:
                snippet = line.strip()
                if len(snippet) > MAX_LINE_PREVIEW:
                    snippet = snippet[: MAX_LINE_PREVIEW - 1].rstrip() + "…"
                hits.append({
                    "path": rel_path,
                    "line": idx,
                    "text": snippet,
                })
                if len(hits) >= limit:
                    return hits
    return hits


def _chunk_file_for_semantic(rel_path: str, content: str) -> list[dict[str, Any]]:
    lines = (content or "").splitlines()
    if not lines:
        return []
    outline = extract_file_outline(rel_path, content)
    chunks: list[dict[str, Any]] = []
    for sym in outline["symbols"][:20]:
        s = max(1, sym["start_line"])
        e = min(len(lines), max(s, min(sym["end_line"], s + 45)))
        body = "\n".join(lines[s - 1 : e]).strip()
        if not body:
            continue
        chunks.append({
            "path": rel_path,
            "symbol": sym["name"],
            "start_line": s,
            "end_line": e,
            "text": f"{rel_path} {sym['name']}\n{body[:900]}",
            "preview": "\n".join(lines[s - 1 : min(e, s + 3)])[:200],
        })
    if chunks:
        return chunks
    step = 40
    for start in range(1, len(lines) + 1, step):
        end = min(len(lines), start + step - 1)
        body = "\n".join(lines[start - 1 : end]).strip()
        if not body:
            continue
        chunks.append({
            "path": rel_path,
            "symbol": None,
            "start_line": start,
            "end_line": end,
            "text": f"{rel_path}\n{body[:900]}",
            "preview": "\n".join(lines[start - 1 : min(end, start + 3)])[:200],
        })
    return chunks


def search_project_files_semantic(
    db: Session | None,
    files: list[tuple[str, str]],
    query: str,
    *,
    path_prefix: str | None = None,
    max_results: int = MAX_SEMANTIC_RESULTS,
) -> tuple[list[dict[str, Any]], str]:
    """Semantische Code-Suche ueber das konfigurierte `ai_embedding_service`-Modell."""
    from services import ai_embedding_service

    clean_q = (query or "").strip()
    if not clean_q:
        return [], "semantic"
    limit = max(1, min(int(max_results or MAX_SEMANTIC_RESULTS), 20))
    prefix = (path_prefix or "").strip().lstrip("/").replace("\\", "/")

    chunks: list[dict[str, Any]] = []
    for rel_path, content in files:
        if prefix and not rel_path.startswith(prefix):
            continue
        chunks.extend(_chunk_file_for_semantic(rel_path, content))
        if len(chunks) >= MAX_SEMANTIC_CHUNKS:
            break
    chunks = chunks[:MAX_SEMANTIC_CHUNKS]
    if not chunks:
        return [], "semantic"

    kodierung = ai_embedding_service.encode(
        [clean_q[:1000], *(c["text"] for c in chunks)],
        db=db,
    )
    if kodierung is not None and len(kodierung.vektoren) == len(chunks) + 1:
        q_vec = kodierung.vektoren[0]
        scored = []
        for idx, chunk in enumerate(chunks):
            score = ai_embedding_service.similarity(q_vec, kodierung.vektoren[idx + 1])
            scored.append((score, chunk))
        scored.sort(key=lambda item: item[0], reverse=True)
        return (
            [
                {
                    "path": chunk["path"],
                    "symbol": chunk["symbol"],
                    "start_line": chunk["start_line"],
                    "end_line": chunk["end_line"],
                    "score": round(float(score), 4),
                    "preview": chunk["preview"],
                }
                for score, chunk in scored[:limit]
            ],
            "semantic",
        )

    # Lexikalischer Fallback, wenn kein Embedding-Modell verfuegbar ist.
    q_words = {w.lower() for w in _WORD_RE.findall(clean_q)}
    if not q_words:
        return [], "lexical_fallback"
    scored_lex: list[tuple[float, dict[str, Any]]] = []
    for chunk in chunks:
        c_words = {w.lower() for w in _WORD_RE.findall(chunk["text"])}
        overlap = len(q_words & c_words)
        if overlap > 0:
            scored_lex.append((overlap / len(q_words), chunk))
    scored_lex.sort(key=lambda item: item[0], reverse=True)
    return (
        [
            {
                "path": chunk["path"],
                "symbol": chunk["symbol"],
                "start_line": chunk["start_line"],
                "end_line": chunk["end_line"],
                "score": round(float(score), 4),
                "preview": chunk["preview"],
            }
            for score, chunk in scored_lex[:limit]
        ],
        "lexical_fallback",
    )


def _find_closest_line_hint(content: str, needle: str) -> str:
    target_lines = content.splitlines()
    needle_words = {w.lower() for w in _WORD_RE.findall(needle)}
    if not target_lines or not needle_words:
        return ""
    best_score = 0.0
    best_idx = 0
    for idx, line in enumerate(target_lines):
        line_words = {w.lower() for w in _WORD_RE.findall(line)}
        if not line_words:
            continue
        score = len(needle_words & line_words) / len(needle_words)
        if score > best_score:
            best_score = score
            best_idx = idx
    if best_score < 0.25:
        return ""
    preview = target_lines[best_idx].strip()[:100]
    return f" Naechste aehnliche Stelle: Zeile {best_idx + 1} (`{preview}`)."


def _reindent_block(replace_text: str, target_indent: str) -> str:
    rep_lines = replace_text.replace("\r\n", "\n").splitlines()
    non_empty = [ln for ln in rep_lines if ln.strip()]
    if not non_empty:
        return replace_text
    min_indent = min(len(ln) - len(ln.lstrip(" \t")) for ln in non_empty)
    return "\n".join(
        f"{target_indent}{ln[min_indent:]}" if ln.strip() else ""
        for ln in rep_lines
    )


def _whitespace_tolerant_replace(
    content: str, find_text: str, replace_text: str, rel_path: str, error_cls: type[Exception]
) -> str | None:
    content_lines = content.replace("\r\n", "\n").split("\n")
    find_lines = find_text.replace("\r\n", "\n").split("\n")
    stripped_find = [ln.strip() for ln in find_lines]
    if not stripped_find or all(s == "" for s in stripped_find):
        return None
    n = len(stripped_find)
    matches: list[int] = []
    for idx in range(0, len(content_lines) - n + 1):
        if all(content_lines[idx + j].strip() == stripped_find[j] for j in range(n)):
            matches.append(idx)
    if len(matches) == 0:
        return None
    if len(matches) > 1:
        raise error_cls(
            f"Der Suchtext in '{rel_path}' kommt {len(matches)}-mal vor (auch ohne Einrueckung). "
            "Bitte mehr Zeilen Kontext oder start_line/end_line angeben."
        )
    start = matches[0]
    first_non_empty = next(
        (content_lines[start + j] for j in range(n) if content_lines[start + j].strip()),
        content_lines[start],
    )
    base_indent = first_non_empty[: len(first_non_empty) - len(first_non_empty.lstrip(" \t"))]
    reindented = _reindent_block(replace_text, base_indent).split("\n")
    updated_lines = [*content_lines[:start], *reindented, *content_lines[start + n :]]
    return "\n".join(updated_lines)


def apply_smart_patch(
    old_content: str,
    edits: list[dict[str, Any]],
    rel_path: str,
    *,
    error_cls: type[Exception] = ValueError,
) -> tuple[str, int]:
    """Wendet exakte, einrueckungstolerante und zeilenbasierte Edits an."""
    if not edits:
        raise error_cls("Es wurden keine Ersetzungen angegeben")

    line_edits: list[dict[str, Any]] = []
    text_edits: list[dict[str, Any]] = []
    for idx, edit in enumerate(edits, 1):
        if edit.get("start_line") is not None and edit.get("end_line") is not None:
            line_edits.append(edit)
        else:
            if edit.get("find") is None or edit.get("replace") is None:
                raise error_cls(
                    f"Ersetzung #{idx} muss entweder 'find' und 'replace' oder 'start_line', 'end_line' und 'replace' enthalten"
                )
            text_edits.append(edit)

    new_content = old_content
    applied = 0

    # Zeilenbereichs-Edits von unten nach oben anwenden, damit Zeilennummern stabil bleiben.
    if line_edits:
        eol = "\r\n" if "\r\n" in new_content else "\n"
        lines = new_content.replace("\r\n", "\n").split("\n")
        for edit in sorted(line_edits, key=lambda e: int(e["start_line"]), reverse=True):
            s = int(edit["start_line"])
            e = int(edit["end_line"])
            if s < 1 or e < s or s > len(lines):
                raise error_cls(
                    f"Ungueltiger Zeilenbereich {s}-{e} fuer '{rel_path}' ({len(lines)} Zeilen)."
                )
            e = min(e, len(lines))
            rep = str(edit.get("replace") or "").replace("\r\n", "\n").split("\n")
            lines = [*lines[: s - 1], *rep, *lines[e:]]
            applied += 1
        new_content = eol.join(lines)

    for idx, edit in enumerate(text_edits, 1):
        find_text = str(edit["find"])
        replace_text = str(edit["replace"])
        if not find_text:
            raise error_cls(f"Suchtext in Ersetzung #{idx} darf nicht leer sein")

        count = new_content.count(find_text)
        if count == 1:
            new_content = new_content.replace(find_text, replace_text, 1)
            applied += 1
            continue
        if count > 1:
            raise error_cls(
                f"Der Suchtext in '{rel_path}' kommt {count}-mal vor. "
                "Bitte mehr Zeilen Kontext oder start_line/end_line angeben."
            )

        # Fallback 1: Zeilenenden normalisieren
        find_norm = find_text.replace("\r\n", "\n")
        content_norm = new_content.replace("\r\n", "\n")
        count_norm = content_norm.count(find_norm)
        if count_norm == 1:
            new_content = content_norm.replace(find_norm, replace_text.replace("\r\n", "\n"), 1)
            applied += 1
            continue
        if count_norm > 1:
            raise error_cls(
                f"Der Suchtext in '{rel_path}' kommt {count_norm}-mal vor. "
                "Bitte mehr Zeilen Kontext oder start_line/end_line angeben."
            )

        # Fallback 2: Einrueckungs-/Whitespace-tolerantes Block-Matching
        tolerant = _whitespace_tolerant_replace(
            new_content, find_text, replace_text, rel_path, error_cls
        )
        if tolerant is not None:
            new_content = tolerant
            applied += 1
            continue

        hint = _find_closest_line_hint(new_content, find_text)
        raise error_cls(
            f"Der Suchtext in '{rel_path}' wurde nicht gefunden.{hint} "
            "Nutze file_outline oder read_file(start_line, end_line) fuer die exakte Stelle."
        )

    return new_content, applied
