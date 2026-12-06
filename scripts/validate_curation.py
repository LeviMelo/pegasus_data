"""Check one curation file: does it load, and does it contradict the data?

Two different questions, and both have to be asked. The loader answers the first
— a bad ``source``, a ``multi_valued`` without a ``token_rule``, an ``inferred``
description with no reasoning — and refuses the file rather than applying half of
it.

The second is the one that matters more and nothing else asks it: a description
can be perfectly well-formed and still be wrong about the column. A field
described as a date whose values are all single characters, a field described as
a free-text name that is bound to a codelist, a field said to hold CID-10 whose
observed values are numeric — these are the failures that survive a review
because they read plausibly. So the observed evidence is checked against the
claim, and disagreements are reported as warnings for a person to settle.

Usage::

    python scripts/validate_curation.py CATALOG curation/variables/sinan_core.yml
    python scripts/validate_curation.py --schema     # every curation file against its declared keys (semantics/schema.py)
"""

from __future__ import annotations

import argparse
import io
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pegasus_data.semantics.curation import CurationError, load_yaml_text, parse_variable_file  # noqa: E402

#: Words that make a claim about shape, and what the data would have to look like
#: for the claim to hold.
_DATEISH = ("date", "data ", "dt_", "when the", "day ", "timestamp")
#: Words meaning the description claims a magnitude. Matched on WORD BOUNDARIES:
#: a substring test fires "count" inside "counterpart", "country" and
#: "encounter", which flagged eight correct descriptions on the polio form as
#: contradicting their own codelist.
_NUMERIC = ("count", "counts", "quantity", "amount", "amounts", "número de", "quantidade")
_NUMERIC_RE = re.compile(
    r"\b(?:" + "|".join(_NUMERIC) + r")\b|value in"
)

#: A description is for the reader of the data, not a review of DATASUS's
#: paperwork. These phrases mean the writer has started describing the
#: *document* instead of the *column* — "the source layout gives this exact
#: generic label for every one of QTINST01 through QTINST37 with no
#: field-specific wording; it does not identify, in this document, which
#: installation type each position counts". That is ninety words about what a
#: PDF fails to say, in place of finding out what the column counts. The layout
#: is one source among several, and its silence is a reason to keep looking, not
#: a finding to publish.
_AUDITING = re.compile(
    r"this (pdf|document|layout)\b|the source layout|not reproduced|is not asserted|"
    r"no .{0,40} is asserted (here|in this)|(layout|document|pdf|dictionary) does not identify|the layout (does not|gives)|"
    r"not stated in (this|the) (pdf|document)|the document does not|no field-specific|"
    r"not carried in (this|the)",
    re.I,
)

#: Past this a description has stopped being one. Measured across the curation
#: that reads well: median 27 words, 90th percentile 45. The batch that went
#: wrong had a median of 97.
_TOO_LONG = 70

#: An enumerated value — `1 Domicílio`, `2- Trabalho`, `01 Sim`. These do not
#: count toward the word budget.
#:
#: The cap is there to catch PROSE that has become an essay, and a description
#: that spends its length listing the codes it decodes is doing the opposite of
#: rambling. SINAN's CS_LOCAL was flagged at 84 words while being 9 words of
#: prose and 9 enumerated locations; trimming it would have deleted the codes
#: and left the flag standing. Counting only prose measures the thing the rule
#: is actually about.
_ENUMERATED = re.compile(r"\d{1,3}\s*[-–—.:)]?\s*[A-Za-zÀ-ÿ][^,;0-9]{0,40}")


#: A description is read alone, on one column's page: one that hands its meaning to another entry ("Same culture test
#: as LAB_CTESCA", "see that entry for the reasoning") or speaks of how the curation was written ("not in this batch",
#: "at this fixed grid position") is not a description. Thirty-seven CNES QTINST columns read "count of ... at this fixed
#: grid position" and no page said what the grid was; 2026-12-06, about a thousand such descriptions were rewritten.
#: A pointer to another column after the meaning has been stated ("the coded result is HEMO_R1") is fine.
_DEPENDENT = re.compile(
    r"^(?:same\b|idem\b|ditto\b|as above\b|see\s)|\bsee (?:that|the above|above) entry\b|\bdescribed under [A-Z]|"
    r"\bsame (?:caveat|reasoning|confidence caveat) as\b|\bas (?:above|below)\b|"
    r"\b(?:in|not in|outside|of|covering|from) this (?:batch|extract)\b|\bthis batch's\b|\bgrid position\b|"
    r"\bat this fixed\b|\blayout excerpt\b|\bin this layout\b",
    re.I,
)


def self_contained_failures(described: list[tuple[str, str, str]]) -> list[str]:
    """The (system, column, description) whose description does not stand on its own (`_DEPENDENT`)."""
    return [f"{system}.{name}: {' '.join(text.split())[:140]}" for system, name, text in described
            if text and _DEPENDENT.search(" ".join(text.split()))]


def check_self_contained() -> int:
    """Every column description of the current map against `_DEPENDENT`; returns how many fail."""
    from pegasus_data import _compendium

    conn = sqlite3.connect(f"file:{_compendium.current(wait=True)}?mode=ro", uri=True)
    try:
        failures = self_contained_failures(list(conn.execute("SELECT system, name, description FROM variables")))
    finally:
        conn.close()
    for line in failures:
        print(line)
    print(f"{len(failures)} descriptions do not stand on their own")
    return len(failures)


def _prose_words(text: str) -> int:
    """Words that are not part of an enumerated code list."""
    return len(_ENUMERATED.sub(" ", text).split())


def _evidence(conn: sqlite3.Connection, system: str) -> dict[str, dict[str, object]]:
    out: dict[str, dict[str, object]] = {}
    for row in conn.execute(
        """
        SELECT h.field_name AS field_name, MAX(h.type_code) AS type_code,
               MAX(h.width) AS width
          FROM schema_header_facts h
          JOIN strata s ON s.schema_signature = h.schema_signature
         WHERE s.system = ?
         GROUP BY h.field_name
        """,
        (system,),
    ):
        out[str(row["field_name"])] = {
            "type": row["type_code"],
            "width": row["width"],
            "codelists": [],
            "values": [],
        }
    for row in conn.execute(
        "SELECT field_name, codelist FROM field_codelists WHERE system = ?", (system,)
    ):
        out.setdefault(str(row["field_name"]), {"codelists": [], "values": []}).setdefault(
            "codelists", []
        ).append(str(row["codelist"]))
    for row in conn.execute(
        """
        SELECT vf.field_name AS field_name, vf.value AS value, SUM(vf.count) AS n
          FROM value_frequencies vf JOIN families f ON f.family_id = vf.family_id
         WHERE f.system = ?
         GROUP BY vf.field_name, vf.value ORDER BY n DESC
        """,
        (system,),
    ):
        entry = out.setdefault(str(row["field_name"]), {"codelists": [], "values": []})
        values = entry.setdefault("values", [])
        if len(values) < 8:
            values.append(str(row["value"]))
    return out


def check(catalog_path: str, file_path: Path) -> dict[str, object]:
    raw = load_yaml_text(file_path.read_text(encoding="utf-8"))
    try:
        docs = parse_variable_file(file_path, raw)
    except CurationError as exc:
        return {"file": str(file_path), "loads": False, "error": str(exc)}

    conn = sqlite3.connect(f"file:{catalog_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        system = docs[0].system if docs else str(raw.get("system", "")).upper()
        evidence = _evidence(conn, system)
    finally:
        conn.close()

    warnings: list[str] = []
    unknown: list[str] = []
    prose: list[str] = []
    lengths: list[int] = []
    openings: dict[str, list[str]] = {}
    _by_name: dict[str, str] = {}
    for doc in docs:
        text_desc = " ".join(str(doc.description or "").split())
        if text_desc:
            _by_name[doc.field_name] = text_desc
            lengths.append(len(text_desc.split()))
            openings.setdefault(" ".join(text_desc.split()[:12]).lower(), []).append(
                doc.field_name
            )
            if _prose_words(text_desc) > _TOO_LONG:
                prose.append(
                    f"{doc.field_name}: {_prose_words(text_desc)} words of prose — a "
                    "description, not an essay"
                )
            if _DEPENDENT.search(text_desc):
                prose.append(
                    f"{doc.field_name}: does not stand on its own — it hands its meaning to another "
                    "entry or speaks of how the curation was written; say what the column holds"
                )
            if _AUDITING.search(text_desc):
                prose.append(
                    f"{doc.field_name}: describes the DATASUS documentation rather than "
                    "the column. Its silence is a reason to keep looking, not a finding "
                    "to publish — say what the column holds, or leave it out"
                )
    for fields in openings.values():
        if len(fields) < 3:
            continue
        # A SHARED OPENING IS NOT THE DEFECT. Parallel columns should read in
        # parallel: CNES has thirty-seven installation flags that all begin
        # "Flag (1-sim, 0-nao) for whether the establishment has a ..." and then
        # each names its own — surgical centre, neonatal unit, obstetric centre.
        # That is what a described set of parallel columns looks like, and
        # forcing artificial variation onto it would make it worse.
        #
        # The defect is descriptions that do not DISTINGUISH themselves. So
        # compare what is left after the shared opening: if the remainders are
        # near-identical too, nothing has been said about the individual column.
        # Only EXACT repetition is the defect, and the threshold has to be exact
        # because near-identical is how a correctly described parallel set reads.
        # CNES's dialysis flags differ by two words — "water softener", "sand
        # filter", "deionizer" — and those two words are the entire content;
        # any similarity threshold loose enough to spare them would also spare
        # descriptions that say nothing. Text that differs at all differs for a
        # reason; text that does not differ has not described the column.
        groups: dict[str, list[str]] = {}
        for name in fields:
            key = " ".join(_by_name[name].lower().split())
            groups.setdefault(key, []).append(name)
        same = max(groups.values(), key=len)
        if len(same) >= 3:
            prose.append(
                f"{len(same)} descriptions are effectively identical "
                f"({', '.join(same[:4])}…): they share an opening AND say the same thing "
                "after it, so nothing distinguishes the columns"
            )
    for doc in docs:
        seen = evidence.get(doc.field_name)
        if seen is None:
            # Not fatal — the column may exist in a stratum whose header was
            # never read — but a description for a column nothing has observed
            # is worth surfacing rather than accepting silently.
            unknown.append(doc.field_name)
            continue
        text = " ".join(filter(None, [doc.description, doc.official_name])).lower()
        values = [v for v in (seen.get("values") or []) if v]
        width = seen.get("width") or 0

        if any(w in text for w in _DATEISH) and values and all(
            len(v.strip()) <= 2 for v in values
        ):
            warnings.append(
                f"{doc.field_name}: described as a date, but every observed value is "
                f"1-2 characters ({values[:4]})"
            )
        if _NUMERIC_RE.search(text) and seen.get("codelists"):
            warnings.append(
                f"{doc.field_name}: described as a count or amount, but it is bound to "
                f"codelist(s) {seen['codelists'][:2]} — one of the two is wrong"
            )
        if doc.code_system == "none" and seen.get("codelists"):
            # Usually the *binding* is what is wrong here, not the curation.
            # TabNet declares tabulation axes derived from a column — "Ano/mês de
            # internação" from DT_INTER — and the binder attaches that axis to
            # the raw column, so a date ends up bound to ANO and ANOMES. A date
            # is not a coded value; the curation saying so is correct and the
            # binding is spurious. Reported as a finding about the catalog.
            warnings.append(
                f"SPURIOUS-BINDING? {doc.field_name}: curation says code_system 'none' "
                f"but the catalog binds it to {seen['codelists'][:3]}. If this column is "
                "a date, an identifier or free text, the binding is the error — leave the "
                "curation alone and report it."
            )
        if doc.code_system in {"internal", "external"} and not seen.get("codelists"):
            # Also a finding about the catalog rather than an error in the file.
            # Saying a column is coded when nothing decodes it is not a mistake —
            # it is the most useful thing a describer can record about it, because
            # it names a gap that only a binding can close. ATD_HIV holds a
            # serology result and no codelist in the catalog covers it; the
            # description is right and the dictionary is short.
            warnings.append(
                f"UNBOUND-CODELIST? {doc.field_name}: described as '{doc.code_system}' "
                "coded, but no codelist is bound to it. If the description is right "
                "this is a gap in the dictionary, not in the curation — report it."
            )
        rule = doc.token_rule or {}
        if rule.get("width") and width and int(rule["width"]) > int(width):
            warnings.append(
                f"{doc.field_name}: token_rule width {rule['width']} exceeds the column's "
                f"declared width {width}"
            )

    return {
        "file": str(file_path),
        "loads": True,
        "variables": len(docs),
        "sources": sorted({d.source for d in docs}),
        "described": sum(1 for d in docs if d.description),
        "columns_not_in_catalog": unknown[:20],
        "columns_not_in_catalog_count": len(unknown),
        "median_words": sorted(lengths)[len(lengths) // 2] if lengths else 0,
        "prose_problems": prose,
        # Split apart: a contradiction is an error in the FILE, a finding is a
        # gap in the CATALOG that the file happens to reveal. Conflating them
        # meant an honest description of a coded column with no codelist read as
        # a failure, and there is no edit to the file that would fix it.
        "contradictions": [
            w for w in warnings
            if not w.startswith(("SPURIOUS-BINDING?", "UNBOUND-CODELIST?"))
        ],
        "catalog_findings": [
            w for w in warnings
            if w.startswith(("SPURIOUS-BINDING?", "UNBOUND-CODELIST?"))
        ],
    }


def check_schemas() -> int:
    """Every curation file against its declared schema (`semantics/schema.py`): all violations of all files are
    printed, with the number of files checked per kind. Returns the number of files that violate theirs."""
    import collections

    from pegasus_data.config import curation_root
    from pegasus_data.semantics import schema

    root = curation_root()
    per_kind: collections.Counter[str] = collections.Counter()
    bad = 0
    for path in sorted(root.rglob("*.yml")):
        relative = path.relative_to(root).as_posix()
        kind = next((p for p, _ in schema.KINDS if schema.fnmatchcase(relative, p)), "NO KIND")
        per_kind[kind] += 1
        try:
            schema.check(relative, load_yaml_text(path.read_text(encoding="utf-8")) or {})
        except schema.DeclarationError as error:
            bad += 1
            print(error)
    for kind, count in per_kind.items():
        print(f"{count:4d}  {kind}")
    print(f"{sum(per_kind.values())} files checked, {bad} violating")
    return bad


def main() -> None:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema", action="store_true",
                        help="check every curation file against its declared schema and exit (no catalog needed)")
    parser.add_argument("catalog", nargs="?")
    parser.add_argument("files", nargs="*")
    parser.add_argument("--self-contained", action="store_true",
                        help="check every column description of the current map stands on its own and exit")
    args = parser.parse_args()
    if args.self_contained:
        sys.exit(1 if check_self_contained() else 0)
    if args.schema:
        sys.exit(1 if check_schemas() else 0)
    if not args.catalog or not args.files:
        parser.error("a catalog and at least one file (or --schema)")
    results = [check(args.catalog, Path(f)) for f in args.files]
    print(json.dumps(results, indent=2, ensure_ascii=False))
    if any(
        not r["loads"] or r.get("contradictions") or r.get("prose_problems")
        for r in results
    ):
        sys.exit(1)


if __name__ == "__main__":
    main()
