"""Deterministic manuscript parsing, 10-dimension editorial assessment, and scientific preservation checks."""
from __future__ import annotations

from collections import Counter
import difflib
import hashlib
import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .editorial_state import EDITORIAL_PASS_TYPES
from .store import ResearchError


DIAGNOSTIC_DISCLAIMER = (
    "Diagnostic indicators only; never optimize readability scores or notation counts "
    "at the expense of scientific clarity or rigor."
)

AI_CLICHE_PATTERNS: tuple[str, ...] = (
    "delve into",
    "shed light on",
    "pivotal",
    "multifaceted",
    "intricate interplay",
    "transformative",
    "rapidly evolving landscape",
    "bridge the gap",
    "bridges the gap",
    "fill this gap",
    "play a crucial role",
    "underscore the importance",
)

FORMAL_ENVIRONMENTS: tuple[str, ...] = (
    "theorem",
    "proposition",
    "lemma",
    "corollary",
    "definition",
    "assumption",
    "remark",
    "example",
    "proof",
    "equation",
    "align",
    "align*",
)

CRITICAL_MATH_ENVIRONMENTS: frozenset[str] = frozenset({
    "theorem",
    "proposition",
    "lemma",
    "corollary",
    "assumption",
    "proof",
    "definition",
})

INTERNAL_JARGON_PATTERNS: tuple[str, ...] = (
    "saved solution",
    "previous run",
    "exhibited calendar",
    "verification checkpoint",
    "state.sqlite3",
    "handoff_id",
)


def detect_format(text: str, path: Path | None = None) -> str:
    if path is not None:
        suf = path.suffix.casefold()
        if suf in (".tex", ".ltx"):
            return "latex"
        if suf in (".md", ".markdown"):
            return "markdown"
    if "\\begin{document}" in text or "\\section{" in text or "\\begin{theorem}" in text:
        return "latex"
    return "markdown"


def _extract_braced_title(line: str, brace_pos: int) -> str:
    depth = 0
    chars: list[str] = []
    for ch in line[brace_pos:]:
        if ch == "{":
            depth += 1
            if depth > 1:
                chars.append(ch)
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return "".join(chars).strip()
            chars.append(ch)
        else:
            chars.append(ch)
    return "".join(chars).strip()


def _build_hierarchical_sections(headings: list[tuple[int, int, str]], lines: list[str]) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    for i, (start, lvl, title) in enumerate(headings):
        end = len(lines)
        for next_start, next_lvl, _ in headings[i + 1 :]:
            if next_lvl <= lvl:
                end = next_start - 1
                break
        chunk = "\n".join(lines[start - 1 : end])
        sections.append({
            "title": title,
            "level": lvl,
            "start_line": start,
            "end_line": end,
            "text": chunk,
            "word_count": len(re.findall(r"\b\w+\b", chunk)),
        })
    return sections


def parse_manuscript_sections(text: str, fmt: str | None = None) -> list[dict[str, Any]]:
    """Extract ordered abstract/sections/subsections from LaTeX or Markdown manuscripts."""
    kind = fmt or detect_format(text)
    lines = text.splitlines()
    sections: list[dict[str, Any]] = []

    if kind == "latex":
        abs_match = re.search(r"\\begin\{abstract\}(.*?)\\end\{abstract\}", text, re.DOTALL)
        if abs_match:
            start_line = text[: abs_match.start()].count("\n") + 1
            end_line = text[: abs_match.end()].count("\n") + 1
            body = abs_match.group(1).strip()
            sections.append({
                "title": "Abstract",
                "level": 0,
                "start_line": start_line,
                "end_line": end_line,
                "text": abs_match.group(0),
                "word_count": len(re.findall(r"\b\w+\b", body)),
            })
        heading_re = re.compile(r"^\s*\\(section|subsection|subsubsection)\*?\s*\{")
        headings: list[tuple[int, int, str]] = []
        for idx, ln in enumerate(lines, 1):
            m = heading_re.match(ln)
            if m:
                lvl = {"section": 1, "subsection": 2, "subsubsection": 3}[m.group(1)]
                title = _extract_braced_title(ln, m.end() - 1)
                headings.append((idx, lvl, title))
        sections.extend(_build_hierarchical_sections(headings, lines))
    else:
        heading_re = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
        headings = []
        in_fence = False
        for idx, ln in enumerate(lines, 1):
            if ln.strip().startswith("```"):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            m = heading_re.match(ln)
            if m:
                headings.append((idx, len(m.group(1)), m.group(2).strip()))
        sections.extend(_build_hierarchical_sections(headings, lines))
    return sections


def extract_section_slice(
    text: str,
    requested_sections: list[str] | None,
    fmt: str | None = None,
) -> dict[str, Any]:
    """Return token-efficient section-scoped manuscript context."""
    if not requested_sections:
        return {
            "scoped": False,
            "matched_sections": [],
            "text": text,
        }
    parsed = parse_manuscript_sections(text, fmt=fmt)
    wanted = [s.strip().casefold() for s in requested_sections if s and s.strip()]
    matched = [
        sec for sec in parsed
        if any(w == sec["title"].casefold() or w in sec["title"].casefold() for w in wanted)
    ]
    if not matched:
        available = ", ".join(s["title"] for s in parsed) or "(no headings detected)"
        raise ResearchError(
            f"None of the requested sections ({', '.join(requested_sections)}) matched. Available: {available}"
        )
    lines = text.splitlines()
    first_heading_line = min(s["start_line"] for s in parsed) if parsed else 1
    preamble = "\n".join(lines[: max(0, first_heading_line - 1)])
    parts = []
    if preamble.strip():
        parts.append("% --- Manuscript Preamble / Context ---\n" + preamble[:2500])
    for sec in matched:
        parts.append(f"% --- Section: {sec['title']} (lines {sec['start_line']}-{sec['end_line']}) ---\n{sec['text']}")
    return {
        "scoped": True,
        "matched_sections": [s["title"] for s in matched],
        "text": "\n\n".join(parts),
    }


def _normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _extract_formal_environments(text: str) -> list[dict[str, Any]]:
    envs_pattern = "|".join(re.escape(e) for e in FORMAL_ENVIRONMENTS)
    pat = re.compile(rf"\\begin\{{({envs_pattern})\}}(?:\[([^\]]*)\])?(.*?)\\end\{{\1\}}", re.DOTALL)
    items: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for m in pat.finditer(text):
        env = m.group(1)
        counts[env] = counts.get(env, 0) + 1
        body = m.group(3)
        lbl_match = re.search(r"\\label\{([^}]+)\}", body)
        norm = _normalize_whitespace(body)
        items.append({
            "env": env,
            "index": counts[env],
            "title": (m.group(2) or "").strip(),
            "label": lbl_match.group(1).strip() if lbl_match else None,
            "sha256": hashlib.sha256(norm.encode("utf-8")).hexdigest(),
            "excerpt": norm[:160],
        })
    return items


def _extract_citations(text: str) -> list[str]:
    keys: list[str] = []
    for m in re.finditer(r"\\cite[a-zA-Z*]*\{([^}]+)\}", text):
        for k in m.group(1).split(","):
            clean = k.strip()
            if clean:
                keys.append(clean)
    return sorted(set(keys))


def _extract_labels_and_refs(text: str) -> tuple[list[str], list[str]]:
    labels = sorted({m.group(1).strip() for m in re.finditer(r"\\label\{([^}]+)\}", text) if m.group(1).strip()})
    refs = sorted({m.group(1).strip() for m in re.finditer(r"\\(?:eq|page|c|C)?ref\{([^}]+)\}", text) if m.group(1).strip()})
    return labels, refs


def _strip_latex_comments(text: str) -> str:
    return "\n".join(re.sub(r"(?<!\\)%.*$", "", ln) for ln in text.splitlines())


def _extract_numeric_tokens(text: str) -> dict[str, int]:
    """Count salient numeric values (decimals and percentages) in text/tables."""
    uncommented = _strip_latex_comments(text)
    tokens = re.findall(r"(?<![A-Za-z0-9_.])(?:\d+\.\d+(?:\s*\\%|\s*%)?|\d+(?:\s*\\%|\s*%))", uncommented)
    normalized = [re.sub(r"\s+", "", t).replace("\\%", "%") for t in tokens]
    return dict(sorted(Counter(normalized).items()))


def _extract_math_complexity(text: str) -> dict[str, Any]:
    math_blocks = re.findall(
        r"\$\$(.+?)\$\$|\$([^$\n]+?)\$|\\\[(.+?)\\\]|\\begin\{(?:equation|align\*?)\}(.*?)\\end\{(?:equation|align\*?)\}",
        text,
        re.DOTALL,
    )
    snippets = [next(g for g in grp if g) for grp in math_blocks if any(grp)]
    macros: set[str] = set()
    vars_used: set[str] = set()
    max_script_depth = 0
    for snip in snippets:
        macros.update(re.findall(r"\\[A-Za-z]+", snip))
        vars_used.update(re.findall(r"\b[A-Za-z](?:_\{?[A-Za-z0-9,]+\}?)?", snip))
        # Estimate subscript/superscript nesting
        depth = 0
        for i, ch in enumerate(snip):
            if ch in ("_", "^"):
                depth = max(depth, 1)
                tail = snip[i + 1 : i + 25]
                if tail.startswith("{") and ("_" in tail[1:] or "^" in tail[1:]):
                    depth = max(depth, 2)
        max_script_depth = max(max_script_depth, depth)
    return {
        "math_segment_count": len(snippets),
        "distinct_math_macros": len(macros),
        "distinct_symbol_tokens": len(vars_used),
        "max_script_depth": max_script_depth,
        "sample_macros": sorted(macros)[:25],
    }


def extract_scientific_inventory(text: str, companion_text: str | None = None) -> dict[str, Any]:
    """Build deterministic inventory of formal claims, citations, numbers, labels, and companion links."""
    envs = _extract_formal_environments(text)
    citations = _extract_citations(text)
    labels_main, refs_main = _extract_labels_and_refs(text)
    nums_main = _extract_numeric_tokens(text)
    math_info = _extract_math_complexity(text)

    labels_comp: list[str] = []
    refs_comp: list[str] = []
    envs_comp: list[dict[str, Any]] = []
    nums_comp: dict[str, int] = {}
    if companion_text is not None:
        labels_comp, refs_comp = _extract_labels_and_refs(companion_text)
        envs_comp = _extract_formal_environments(companion_text)
        nums_comp = _extract_numeric_tokens(companion_text)

    all_labels = set(labels_main) | set(labels_comp)
    unresolved_main = sorted(r for r in refs_main if r not in all_labels)
    unresolved_comp = sorted(r for r in refs_comp if r not in all_labels)
    cross_refs_main_to_comp = sorted(r for r in refs_main if r in set(labels_comp) and r not in set(labels_main))

    return {
        "formal_environments": envs,
        "companion_formal_environments": envs_comp,
        "citations": citations,
        "labels_main": labels_main,
        "refs_main": refs_main,
        "labels_companion": labels_comp,
        "refs_companion": refs_comp,
        "unresolved_refs_main": unresolved_main,
        "unresolved_refs_companion": unresolved_comp,
        "cross_refs_main_to_companion": cross_refs_main_to_comp,
        "numeric_tokens_main": nums_main,
        "numeric_tokens_companion": nums_comp,
        "math_complexity": math_info,
    }


def compute_writing_diagnostics(text: str, fmt: str | None = None) -> dict[str, Any]:
    """Compute diagnostic prose, formatting, and complexity indicators (never optimization targets)."""
    kind = fmt or detect_format(text)
    # Strip math blocks and LaTeX comments for prose sentence analysis
    prose = _strip_latex_comments(text) if kind == "latex" else text
    prose_no_math = re.sub(r"\$\$.*?\$\$|\$[^$\n]+\$|\\begin\{(?:equation|align\*?)\}.*?\\end\{(?:equation|align\*?)\}", " MATH ", prose, flags=re.DOTALL)
    prose_clean = re.sub(r"\\[A-Za-z]+\*?(?:\[[^\]]*\])?(?:\{[^}]*\})?", " ", prose_no_math)
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", prose_clean) if len(re.findall(r"\b\w+\b", s)) >= 2]
    lengths = [len(re.findall(r"\b\w+\b", s)) for s in sentences]
    word_count = sum(lengths)
    avg_len = round(word_count / len(lengths), 2) if lengths else 0.0
    if len(lengths) > 1:
        mean = word_count / len(lengths)
        std_len = round(math.sqrt(sum((x - mean) ** 2 for x in lengths) / len(lengths)), 2)
    else:
        std_len = 0.0

    short_bursts = 0
    streak = 0
    for ln in lengths:
        if ln <= 9:
            streak += 1
            if streak == 3:
                short_bursts += 1
        else:
            streak = 0

    low_text = text.casefold()
    cliche_hits = {p: low_text.count(p) for p in AI_CLICHE_PATTERNS if p in low_text}
    jargon_hits = {p: low_text.count(p) for p in INTERNAL_JARGON_PATTERNS if p in low_text}

    em_dashes = text.count("—") + text.count("---")
    parentheticals = len(re.findall(r"\([^()\n]{4,}\)", prose_no_math))

    multi_sentence_lines = 0
    if kind == "latex":
        for raw_ln in text.splitlines():
            stripped = re.sub(r"(?<!\\)%.*$", "", raw_ln).strip()
            if not stripped or stripped.startswith("\\"):
                continue
            cleaned_ln = re.sub(r"\$[^$]*\$", "X", stripped)
            if len(re.findall(r"[.!?]\s+[A-Z]", cleaned_ln)) >= 1:
                multi_sentence_lines += 1

    envs = _extract_formal_environments(text)
    sections = parse_manuscript_sections(text, fmt=kind)
    subsec_count = sum(1 for s in sections if s["level"] >= 2)
    frag_ratio = round((subsec_count + len(envs)) / max(1.0, word_count / 1000.0), 2)

    return {
        "format": kind,
        "word_count": word_count,
        "sentence_count": len(lengths),
        "avg_sentence_words": avg_len,
        "sentence_length_std_words": std_len,
        "short_sentence_bursts": short_bursts,
        "em_dash_count": em_dashes,
        "parenthetical_count": parentheticals,
        "ai_cliche_hits": cliche_hits,
        "ai_cliche_total": sum(cliche_hits.values()),
        "internal_jargon_hits": jargon_hits,
        "latex_multi_sentence_lines": multi_sentence_lines,
        "subsection_count": subsec_count,
        "formal_environment_count": len(envs),
        "fragmentation_per_1k_words": frag_ratio,
        "math_complexity": _extract_math_complexity(text),
        "disclaimer": DIAGNOSTIC_DISCLAIMER,
    }


def _dim(
    status: str,
    findings: list[str],
    evidence: dict[str, Any],
    recommended_pass: str,
) -> dict[str, Any]:
    return {
        "status": status,
        "findings": findings,
        "evidence": evidence,
        "recommended_pass": recommended_pass,
    }


def assess_manuscript(
    manuscript_path: Path,
    companion_path: Path | None = None,
    sections: list[str] | None = None,
) -> dict[str, Any]:
    """Perform an independent 10-dimension editorial assessment before modifying any files."""
    ms_path = Path(manuscript_path)
    if ms_path.is_symlink() or not ms_path.is_file():
        raise ResearchError(f"Manuscript must be a regular file: {manuscript_path}")
    full_text = ms_path.read_text(encoding="utf-8")
    fmt = detect_format(full_text, ms_path)
    sliced = extract_section_slice(full_text, sections, fmt=fmt)
    text = sliced["text"]

    comp_text: str | None = None
    if companion_path is not None:
        cp = Path(companion_path)
        if cp.is_symlink() or not cp.is_file():
            raise ResearchError(f"Companion manuscript must be a regular file: {companion_path}")
        comp_text = cp.read_text(encoding="utf-8")

    parsed_sections = parse_manuscript_sections(full_text, fmt=fmt)
    inv = extract_scientific_inventory(full_text, comp_text)
    diag = compute_writing_diagnostics(text, fmt=fmt)

    # Identify key sections for targeted checks
    intro_sec = next((s for s in parsed_sections if "intro" in s["title"].casefold()), None)
    lit_sec = next((s for s in parsed_sections if "literature" in s["title"].casefold() or "related" in s["title"].casefold()), None)
    num_sec = next((s for s in parsed_sections if any(k in s["title"].casefold() for k in ("numer", "empir", "experiment", "comput"))), None)
    conc_sec = next((s for s in parsed_sections if "conclu" in s["title"].casefold()), None)
    abs_sec = next((s for s in parsed_sections if s["title"].casefold() == "abstract"), None)

    dimensions: dict[str, dict[str, Any]] = {}

    # 1. Research narrative and contribution structure
    narr_findings: list[str] = []
    if not abs_sec:
        narr_findings.append("No explicit abstract detected.")
    if not intro_sec:
        narr_findings.append("No explicit introduction section detected.")
    elif not re.search(r"\\begin\{enumerate\}|^\s*1\.", intro_sec["text"], re.MULTILINE):
        narr_findings.append("Introduction lacks an explicit numbered contribution list.")
    if not conc_sec:
        narr_findings.append("No explicit conclusion section detected.")
    dimensions["narrative_and_contribution"] = _dim(
        "priority_revision" if len(narr_findings) >= 2 else ("needs_attention" if narr_findings else "strong"),
        narr_findings or ["Abstract, introduction, and conclusion framing are present."],
        {"has_abstract": bool(abs_sec), "has_introduction": bool(intro_sec), "has_conclusion": bool(conc_sec)},
        "narrative",
    )

    # 2. Natural academic writing
    prose_findings: list[str] = []
    if diag["ai_cliche_total"] > 0:
        prose_findings.append(
            f"Detected {diag['ai_cliche_total']} generic/AI-cliché phrase(s): {', '.join(sorted(diag['ai_cliche_hits']))}."
        )
    if diag["short_sentence_bursts"] > 0:
        prose_findings.append(f"Detected {diag['short_sentence_bursts']} burst(s) of short disconnected sentences.")
    if diag["em_dash_count"] > max(4, diag["sentence_count"] // 6):
        prose_findings.append(f"High em-dash frequency ({diag['em_dash_count']}).")
    if diag["latex_multi_sentence_lines"] > 0:
        prose_findings.append(
            f"{diag['latex_multi_sentence_lines']} LaTeX prose line(s) contain multiple sentences on one line."
        )
    dimensions["natural_academic_writing"] = _dim(
        "priority_revision" if diag["ai_cliche_total"] >= 2 else ("needs_attention" if prose_findings else "strong"),
        prose_findings or ["Prose cadence and phrasing show no obvious mechanical patterns."],
        {
            "ai_cliche_hits": diag["ai_cliche_hits"],
            "short_sentence_bursts": diag["short_sentence_bursts"],
            "em_dash_count": diag["em_dash_count"],
            "latex_multi_sentence_lines": diag["latex_multi_sentence_lines"],
        },
        "prose",
    )

    # 3. Redundancy and unnecessary fragmentation
    frag_findings: list[str] = []
    tiny_sections = [s["title"] for s in parsed_sections if s["level"] >= 2 and s["word_count"] < 90]
    if tiny_sections:
        frag_findings.append(f"Short fragmented subsection(s) (<90 words): {', '.join(tiny_sections[:5])}.")
    if diag["fragmentation_per_1k_words"] > 8.0:
        frag_findings.append(f"High structural fragmentation density ({diag['fragmentation_per_1k_words']} per 1k words).")
    dimensions["redundancy_and_fragmentation"] = _dim(
        "priority_revision" if len(tiny_sections) >= 2 else ("needs_attention" if frag_findings else "strong"),
        frag_findings or ["Section and formal environment granularity appears balanced."],
        {"tiny_subsections": tiny_sections, "fragmentation_per_1k_words": diag["fragmentation_per_1k_words"]},
        "organization",
    )

    # 4. Mathematical notation complexity
    mc = inv["math_complexity"]
    not_findings: list[str] = []
    if mc["distinct_symbol_tokens"] > 45:
        not_findings.append(f"Large distinct mathematical symbol count ({mc['distinct_symbol_tokens']}); check for notation overload.")
    if mc["max_script_depth"] >= 2:
        not_findings.append("Nested subscripts/superscripts detected; evaluate whether notation can be simplified without losing rigor.")
    dimensions["mathematical_notation_complexity"] = _dim(
        "needs_attention" if not_findings else "strong",
        not_findings or ["Notation density appears manageable."],
        mc,
        "notation",
    )

    # 5. Accessibility of the model presentation
    acc_findings: list[str] = []
    if intro_sec and len(re.findall(r"\$[^$]+\$", intro_sec["text"])) > 8:
        acc_findings.append("Introduction contains heavy inline mathematical notation before formal model development.")
    model_sec = next((s for s in parsed_sections if any(k in s["title"].casefold() for k in ("model", "formulat", "problem"))), None)
    if not model_sec:
        acc_findings.append("No dedicated model/problem formulation section detected.")
    dimensions["model_presentation_accessibility"] = _dim(
        "needs_attention" if acc_findings else "strong",
        acc_findings or ["Model framing appears accessible prior to formal details."],
        {"has_model_section": bool(model_sec)},
        "math_exposition",
    )

    # 6. Motivation and interpretation of theoretical results
    theorems = [e for e in inv["formal_environments"] if e["env"] in ("theorem", "proposition", "lemma", "corollary")]
    mot_findings: list[str] = []
    if theorems and not re.search(r"(intuit|interpret|insight|implication|econom|operationally)", full_text, re.IGNORECASE):
        mot_findings.append("Theoretical results present, but explicit intuition/operational interpretation cues are sparse.")
    dimensions["theoretical_motivation_and_interpretation"] = _dim(
        "needs_attention" if mot_findings else "strong",
        mot_findings or [f"Found {len(theorems)} formal theorem/proposition/lemma/corollary environment(s) with interpretive framing."],
        {"theoretical_environment_count": len(theorems)},
        "math_exposition",
    )

    # 7. Literature positioning
    lit_findings: list[str] = []
    if not inv["citations"]:
        lit_findings.append("No \\cite citations detected in the manuscript.")
    if intro_sec and not re.search(r"\\cite", intro_sec["text"]):
        lit_findings.append("Introduction lacks early citation of closest relevant literature.")
    if not lit_sec:
        lit_findings.append("No dedicated literature review / related work section detected.")
    dimensions["literature_positioning"] = _dim(
        "priority_revision" if not inv["citations"] else ("needs_attention" if lit_findings else "strong"),
        lit_findings or [f"Found {len(inv['citations'])} distinct citation key(s) with early introduction positioning."],
        {"citation_count": len(inv["citations"]), "has_literature_section": bool(lit_sec)},
        "literature",
    )

    # 8. Numerical and empirical exposition
    num_findings: list[str] = []
    if diag["internal_jargon_hits"]:
        num_findings.append(
            f"Internal development terminology detected: {', '.join(sorted(diag['internal_jargon_hits']))}."
        )
    if num_sec and "%" in num_sec["text"] and not re.search(r"(benchmark|baseline|relative to|gap|exact|optimal|heuristic)", num_sec["text"], re.IGNORECASE):
        num_findings.append("Numerical section reports percentages without clear benchmark/solution-type qualifiers.")
    dimensions["numerical_and_empirical_exposition"] = _dim(
        "priority_revision" if diag["internal_jargon_hits"] else ("needs_attention" if num_findings else "strong"),
        num_findings or ["Numerical/empirical exposition shows no internal jargon or missing benchmark cues."],
        {"has_numerical_section": bool(num_sec), "internal_jargon_hits": diag["internal_jargon_hits"]},
        "numerical",
    )

    # 9. Tables, figures and formatting
    tbl_count = len(re.findall(r"\\begin\{table", full_text))
    fig_count = len(re.findall(r"\\begin\{figure", full_text))
    cap_count = len(re.findall(r"\\caption\{", full_text))
    vis_findings: list[str] = []
    if (tbl_count + fig_count) > cap_count:
        vis_findings.append("One or more table/figure environments appear to lack a \\caption{...}.")
    dimensions["tables_figures_and_formatting"] = _dim(
        "needs_attention" if vis_findings else "strong",
        vis_findings or [f"Detected {tbl_count} table(s) and {fig_count} figure(s) with matching captions."],
        {"tables": tbl_count, "figures": fig_count, "captions": cap_count},
        "tables_figures",
    )

    # 10. Consistency between main manuscript and electronic companion
    comp_findings: list[str] = []
    if inv["unresolved_refs_main"]:
        comp_findings.append(f"Unresolved reference(s) in main manuscript: {', '.join(inv['unresolved_refs_main'][:10])}.")
    if inv["unresolved_refs_companion"]:
        comp_findings.append(f"Unresolved reference(s) in companion: {', '.join(inv['unresolved_refs_companion'][:10])}.")
    if comp_text is None and re.search(r"e-companion|electronic companion|online appendix", full_text, re.IGNORECASE):
        comp_findings.append("Manuscript mentions an electronic companion, but no companion path was configured.")
    dimensions["main_vs_companion_consistency"] = _dim(
        "priority_revision" if (inv["unresolved_refs_main"] or inv["unresolved_refs_companion"]) else ("needs_attention" if comp_findings else "strong"),
        comp_findings or ["Cross-references between main manuscript and companion are consistent."],
        {
            "companion_provided": comp_text is not None,
            "unresolved_refs_main": inv["unresolved_refs_main"],
            "unresolved_refs_companion": inv["unresolved_refs_companion"],
            "cross_refs_main_to_companion": inv["cross_refs_main_to_companion"],
        },
        "journal_formatting",
    )

    # Build prioritized revision plan
    severity_rank = {"priority_revision": 0, "needs_attention": 1, "strong": 2}
    plan: list[dict[str, Any]] = []
    seen_passes: set[str] = set()
    for dim_name, info in sorted(dimensions.items(), key=lambda kv: severity_rank.get(kv[1]["status"], 9)):
        if info["status"] == "strong":
            continue
        p_type = info["recommended_pass"]
        if p_type in seen_passes:
            continue
        seen_passes.add(p_type)
        p_meta = EDITORIAL_PASS_TYPES[p_type]
        plan.append({
            "priority": len(plan) + 1,
            "dimension": dim_name,
            "status": info["status"],
            "recommended_pass": p_type,
            "capability_tier": "mathematical_rigor" if p_meta["math_sensitive"] else "economical_prose",
            "findings": info["findings"],
        })

    return {
        "manuscript_path": str(ms_path),
        "companion_path": str(companion_path) if companion_path else None,
        "scoped_sections": sliced["matched_sections"],
        "sections_detected": [
            {"title": s["title"], "level": s["level"], "word_count": s["word_count"], "start_line": s["start_line"], "end_line": s["end_line"]}
            for s in parsed_sections
        ],
        "diagnostics": diag,
        "scientific_inventory_summary": {
            "formal_environments": len(inv["formal_environments"]),
            "citations": len(inv["citations"]),
            "labels_main": len(inv["labels_main"]),
            "labels_companion": len(inv["labels_companion"]),
        },
        "dimensions": dimensions,
        "revision_plan": plan,
        "disclaimer": DIAGNOSTIC_DISCLAIMER,
    }


def _env_key(item: dict[str, Any]) -> str:
    if item.get("label"):
        return f"{item['env']}:{item['label']}"
    return f"{item['env']}#{item['index']}"


def compare_baseline_vs_revised(
    baseline_snapshot: dict[str, Any],
    baseline_text: str,
    revised_text: str,
    *,
    baseline_companion_text: str | None = None,
    revised_companion_text: str | None = None,
    notation_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Deterministically compare baseline vs revised scientific surface; never proves equivalence by text similarity."""
    if notation_map is not None and not isinstance(notation_map, dict):
        raise ResearchError("notation_map must be a JSON object mapping old symbols to new symbols")
    diff_lines = list(
        difflib.unified_diff(
            baseline_text.splitlines(),
            revised_text.splitlines(),
            fromfile="baseline",
            tofile="revised",
            lineterm="",
        )
    )
    added_lines = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
    removed_lines = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))

    comp_diff_lines: list[str] = []
    if baseline_companion_text is not None or revised_companion_text is not None:
        comp_diff_lines = list(
            difflib.unified_diff(
                (baseline_companion_text or "").splitlines(),
                (revised_companion_text or "").splitlines(),
                fromfile="baseline_companion",
                tofile="revised_companion",
                lineterm="",
            )
        )
    comp_added_lines = sum(1 for ln in comp_diff_lines if ln.startswith("+") and not ln.startswith("+++"))
    comp_removed_lines = sum(1 for ln in comp_diff_lines if ln.startswith("-") and not ln.startswith("---"))

    revised_inv = extract_scientific_inventory(revised_text, revised_companion_text)
    base_envs = {_env_key(e): e for e in baseline_snapshot.get("formal_environments", [])}
    rev_envs = {_env_key(e): e for e in revised_inv.get("formal_environments", [])}

    removed_envs = sorted(set(base_envs) - set(rev_envs))
    added_envs = sorted(set(rev_envs) - set(base_envs))
    modified_envs = sorted(
        k for k in (set(base_envs) & set(rev_envs))
        if base_envs[k]["sha256"] != rev_envs[k]["sha256"]
    )
    modified_critical_math = [
        k for k in (removed_envs + modified_envs)
        if k.split(":", 1)[0].split("#", 1)[0] in CRITICAL_MATH_ENVIRONMENTS
    ]

    base_comp_envs = {_env_key(e): e for e in baseline_snapshot.get("companion_formal_environments", [])}
    rev_comp_envs = {_env_key(e): e for e in revised_inv.get("companion_formal_environments", [])}
    comp_removed_envs = sorted(set(base_comp_envs) - set(rev_comp_envs))
    comp_added_envs = sorted(set(rev_comp_envs) - set(base_comp_envs))
    comp_modified_envs = sorted(
        k for k in (set(base_comp_envs) & set(rev_comp_envs))
        if base_comp_envs[k]["sha256"] != rev_comp_envs[k]["sha256"]
    )
    comp_modified_critical_math = [
        k for k in (comp_removed_envs + comp_modified_envs)
        if k.split(":", 1)[0].split("#", 1)[0] in CRITICAL_MATH_ENVIRONMENTS
    ]

    base_nums = Counter(baseline_snapshot.get("numeric_tokens_main", {}))
    rev_nums = Counter(revised_inv.get("numeric_tokens_main", {}))
    removed_numbers = dict(sorted((base_nums - rev_nums).items()))
    added_numbers = dict(sorted((rev_nums - base_nums).items()))

    base_comp_nums = Counter(baseline_snapshot.get("numeric_tokens_companion", {}))
    rev_comp_nums = Counter(revised_inv.get("numeric_tokens_companion", {}))
    comp_removed_numbers = dict(sorted((base_comp_nums - rev_comp_nums).items()))
    comp_added_numbers = dict(sorted((rev_comp_nums - base_comp_nums).items()))

    base_cites = set(baseline_snapshot.get("citations", []))
    rev_cites = set(revised_inv.get("citations", []))
    dropped_citations = sorted(base_cites - rev_cites)
    added_citations = sorted(rev_cites - base_cites)

    combined_revised = revised_text + ("\n" + revised_companion_text if revised_companion_text else "")
    notation_checks: dict[str, Any] = {"provided": notation_map is not None, "mappings": notation_map or {}, "unmapped_old_symbols": []}
    if notation_map:
        for old_sym, new_sym in notation_map.items():
            if old_sym and old_sym in combined_revised and old_sym != new_sym:
                notation_checks["unmapped_old_symbols"].append({"old": old_sym, "new": new_sym})

    math_or_scientific_changed = bool(
        removed_envs
        or added_envs
        or modified_critical_math
        or comp_removed_envs
        or comp_added_envs
        or comp_modified_critical_math
        or removed_numbers
        or added_numbers
        or comp_removed_numbers
        or comp_added_numbers
        or dropped_citations
        or revised_inv["unresolved_refs_main"]
        or revised_inv["unresolved_refs_companion"]
    )

    status = (
        "scientific_or_math_surface_changed_requires_independent_math_review"
        if math_or_scientific_changed
        else "no_scientific_surface_change_detected_review_still_required"
    )

    return {
        "diff_text": "\n".join(diff_lines),
        "diff_stats": {"added_lines": added_lines, "removed_lines": removed_lines},
        "companion_diff_text": "\n".join(comp_diff_lines),
        "companion_diff_stats": {"added_lines": comp_added_lines, "removed_lines": comp_removed_lines},
        "formal_environments": {
            "removed": removed_envs,
            "added": added_envs,
            "modified": modified_envs,
            "modified_critical_math": modified_critical_math,
            "companion_removed": comp_removed_envs,
            "companion_added": comp_added_envs,
            "companion_modified": comp_modified_envs,
            "companion_modified_critical_math": comp_modified_critical_math,
        },
        "numeric_changes": {
            "removed_or_decreased": removed_numbers,
            "added_or_increased": added_numbers,
            "companion_removed_or_decreased": comp_removed_numbers,
            "companion_added_or_increased": comp_added_numbers,
        },
        "citations": {
            "dropped": dropped_citations,
            "added": added_citations,
        },
        "unresolved_refs_main": revised_inv["unresolved_refs_main"],
        "unresolved_refs_companion": revised_inv["unresolved_refs_companion"],
        "notation_checks": notation_checks,
        "math_or_scientific_content_changed": math_or_scientific_changed,
        "requires_fresh_independent_review": True,
        "proof_by_text_similarity_prohibited": True,
        "scientific_equivalence_status": status,
    }


def check_manuscript_build(manuscript_path: Path, *, build_pdf: bool = False) -> dict[str, Any]:
    """Optionally compile a LaTeX manuscript in an isolated temp directory without mutating the repo."""
    if not build_pdf:
        return {"status": "not_requested"}
    ms = Path(manuscript_path)
    if ms.is_symlink() or not ms.is_file():
        raise ResearchError(f"Manuscript must be a regular file (symlinks disallowed): {manuscript_path}")
    if ms.suffix.casefold() not in (".tex", ".ltx"):
        return {"status": "skipped", "reason": "PDF build check only applies to LaTeX (.tex) manuscripts"}
    compiler = shutil.which("latexmk") or shutil.which("pdflatex")
    if not compiler:
        return {"status": "skipped", "reason": "No LaTeX compiler (latexmk/pdflatex) found in PATH"}
    with tempfile.TemporaryDirectory(prefix="aro-latex-check-") as tmp:
        tmp_dir = Path(tmp)
        target = tmp_dir / ms.name
        shutil.copy2(ms, target)
        # Copy non-symlink sibling .tex/.bib/.cls/.sty files so multi-file projects can compile cleanly
        for sibling in ms.parent.iterdir():
            if sibling == ms or sibling.is_symlink() or not sibling.is_file():
                continue
            if sibling.suffix.casefold() in (".tex", ".bib", ".cls", ".sty"):
                shutil.copy2(sibling, tmp_dir / sibling.name)
        cmd = (
            [compiler, "-pdf", "-interaction=nonstopmode", "-halt-on-error", target.name]
            if Path(compiler).name == "latexmk"
            else [compiler, "-interaction=nonstopmode", "-halt-on-error", target.name]
        )
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(tmp_dir),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=60,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {"status": "failed", "compiler": compiler, "reason": "LaTeX build timed out after 60s"}
        pdf_path = tmp_dir / f"{ms.stem}.pdf"
        if proc.returncode != 0 or not pdf_path.is_file():
            return {
                "status": "failed",
                "compiler": compiler,
                "returncode": proc.returncode,
                "reason": (proc.stderr or proc.stdout)[-800:],
            }
        return {
            "status": "passed",
            "compiler": compiler,
            "pdf_bytes": pdf_path.stat().st_size,
            "note": "Compiled cleanly; visually inspect rendered pages before submission.",
        }
