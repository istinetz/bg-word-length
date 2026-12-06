"""Build data/lexicon.tsv.gz: every inflected Bulgarian word form with its lemma.

Source: the public database dump of rechnik.chitanka.info ("Речко"), whose
word-form table (`derivative_form`) was generated from IDI Spell Checker data,
which in turn is based on the bgOffice project (GPL). Paradigm rules
(`word_type.rules`, bgOffice-style) are used only to fill in the few inflecting
lemmas that have no stored forms (e.g. "съм").

Usage (from the project root):
    python -I pipeline/lexicon/build_lexicon.py

Downloads the dump to work/lexicon_src/rechnik/ if missing, verifies its sha256,
and writes data/lexicon.tsv.gz and data/lexicon_stats.json.
"""
import collections
import gzip
import hashlib
import json
import os
import re
import sys
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from sqldump import iter_tables, table_columns  # noqa: E402

ROOT = HERE.parent.parent
SRC_DIR = ROOT / "work" / "lexicon_src" / "rechnik"
DUMP = SRC_DIR / "db.sql.gz"
DUMP_URL = "https://rechnik.chitanka.info/db.sql.gz"
DUMP_SHA256 = "83e588c8fdf06e86ac7346afeb52682eb16ec599944162d7212594fe1987eeda"
OUT_TSV = ROOT / "data" / "lexicon.tsv.gz"
OUT_STATS = ROOT / "data" / "lexicon_stats.json"

BG_LETTERS = "абвгдежзийклмнопрстуфхцчшщъьюя"
VALID = re.compile(f"^[{BG_LETTERS}]+$")
# Latin letters that occur inside otherwise-Cyrillic forms in the source (typos).
HOMOGLYPHS = str.maketrans({"o": "о", "a": "а", "e": "е", "p": "р", "c": "с",
                            "x": "х", "y": "у", "k": "к", "m": "м", "t": "т"})

POS_MAP = {
    "noun_male": "noun", "noun_female": "noun", "noun_neutral": "noun",
    "noun_plurale-tantum": "noun",
    "verb": "verb", "verb_transitive_imperfective": "verb",
    "verb_transitive_terminative": "verb", "verb_intransitive_imperfective": "verb",
    "verb_intransitive_terminative": "verb",
    "adjective": "adj", "adverb": "adv",
    "numeral_cardinal": "num", "numeral_ordinal": "num",
    "preposition": "prep", "conjunction": "conj", "particle": "part",
    "interjection": "interj",
    "other": "other", "phrase": "other", "abbreviation": "other",
}
# pronominal_* -> pron (handled by prefix); name_* -> excluded (proper nouns);
# prefix / suffix -> excluded (bound morphemes, not words).
BOUND = {"prefix", "suffix"}

# Usage labels found in the dictionary definitions ("+Остар." etc.).
USAGE = {"остар": "obsolete", "диал": "dialect", "разг": "colloquial",
         "жарг": "slang", "грубо": "vulgar", "вулг": "vulgar",
         "пренебр": "pejorative", "книж": "bookish", "простонар": "vernacular",
         "рядко": "rare"}
USAGE_RE = re.compile(r"\+(" + "|".join(w.capitalize() for w in USAGE) + r")\.")
SENSE_RE = re.compile(r"^#\d+", re.M)


def ensure_dump():
    if not DUMP.exists():
        SRC_DIR.mkdir(parents=True, exist_ok=True)
        print(f"downloading {DUMP_URL} ...", flush=True)
        tmp = DUMP.with_suffix(".part")
        # downloaded with curl (as originally fetched); if this fails, fetch
        # DUMP_URL manually into work/lexicon_src/rechnik/db.sql.gz
        subprocess.run(["curl", "-sSfL", "-o", str(tmp), DUMP_URL], check=True)
        os.replace(tmp, DUMP)
    h = hashlib.sha256()
    with open(DUMP, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    digest = h.hexdigest()
    if digest != DUMP_SHA256:
        print(f"WARNING: dump sha256 {digest} differs from the pinned {DUMP_SHA256}",
              file=sys.stderr)
    return digest


def map_pos(speech_part):
    if speech_part.startswith("pronominal"):
        return "pron"
    return POS_MAP.get(speech_part, "other")


def usage_tags(meaning):
    """Usage labels that apply to *every* sense of every homonym entry.

    Definitions mark individual senses ("#2 +Остар. ..."); a label counts for the
    word only if each sense carries it. Only capitalised labels are used: the
    lower-case ones ("+дат. +остар. нему") qualify a single grammatical form.
    Idiom lines ("* ...") and derived-word lines ("+прил. [[...]]") are ignored.
    """
    if not meaning:
        return set()
    common = None
    for entry in re.split(r"\n-{3,}\n", meaning):
        lines = [ln.strip() for ln in entry.split("\n")]
        lines = [ln for ln in lines if ln and not ln.startswith("*")
                 and not (ln.startswith("+") and "[[" in ln[:40])]
        if not lines:
            continue
        senses = [ln for ln in lines if SENSE_RE.match(ln)]
        if not senses:
            senses = [lines[0]]
        entry_tags = None
        for s in senses:
            t = {USAGE[m.lower()] for m in USAGE_RE.findall(s)}
            entry_tags = t if entry_tags is None else entry_tags & t
        common = entry_tags if common is None else common & entry_tags
    return common or set()


def expand_rules(lemma, rules):
    """Generate forms from a bgOffice-style rule block (simple cases only)."""
    if not rules:
        return None
    lines = rules.replace("\r", "").split("\n")
    head = [p.strip() for p in lines[0].split(",", 1)]
    suffix = "" if head[0] == "0" else head[0]
    cond = head[1] if len(head) > 1 else None
    if any(c in suffix for c in "[?(|") or not lemma.endswith(suffix):
        return None
    if cond and not re.search(f"(?:{cond})$", lemma):
        return None
    stem = lemma[: len(lemma) - len(suffix)]
    out = []
    for ln in lines[1:]:
        for alt in ln.split(","):
            alt = alt.strip()
            if not alt or alt == "-":
                continue
            if alt == "0":
                alt = ""
            if any(c in alt for c in "[?(|"):
                return None
            out.append(stem + alt)
    return out


def classify_form(raw, drops):
    """Return a cleaned form or None (recording the drop reason)."""
    f = (raw or "").strip().lower()
    if not f or f in {"—", "-", "–"}:
        drops["placeholder"] += 1
        return None
    if " " in f:
        drops["multiword (analytic tense / clitic)"] += 1
        return None
    if "-" in f:
        drops["hyphen"] += 1
        return None
    if not VALID.match(f):
        fixed = f.translate(HOMOGLYPHS)
        if VALID.match(fixed) and re.search(f"[{BG_LETTERS}]", f):
            drops["_fixed_latin_homoglyph (kept)"] += 1
            return fixed
        if re.search(r"[0-9]", f):
            drops["digits"] += 1
        elif re.search(r"[a-z]", f):
            drops["latin letters"] += 1
        else:
            drops["other non-Bulgarian chars"] += 1
        return None
    return f


def main():
    sha = ensure_dump()
    wcols = table_columns(DUMP, "word")
    tcols = table_columns(DUMP, "word_type")
    fcols = table_columns(DUMP, "derivative_form")
    wi = {c: i for i, c in enumerate(wcols)}
    ti = {c: i for i, c in enumerate(tcols)}
    fi = {c: i for i, c in enumerate(fcols)}

    types, words = {}, {}
    forms = collections.defaultdict(list)
    n_form_rows = 0
    print("parsing dump ...", flush=True)
    for table, r in iter_tables(DUMP, ["word", "word_type", "derivative_form"]):
        if table == "derivative_form":
            n_form_rows += 1
            forms[r[fi["base_word_id"]]].append(r[fi["name"]])
        elif table == "word":
            words[r[wi["id"]]] = {
                "name": r[wi["name"]], "type_id": r[wi["type_id"]],
                "source": r[wi["source"]], "deleted": r[wi["deleted_at"]] is not None,
                "meaning": r[wi["meaning"]],
            }
        else:
            types[r[ti["id"]]] = {"speech_part": r[ti["speech_part"]],
                                  "rules": r[ti["rules"]], "name": r[ti["name"]]}
    print(f"  {len(words)} words, {len(types)} types, {n_form_rows} form rows", flush=True)

    lemma_drops = collections.Counter()
    form_drops = collections.Counter()
    rows = {}  # (form, lemma, pos) -> tags set ; dict keeps insertion order
    lemma_keys = set()
    pos_lemmas = collections.Counter()
    gen_from_rules, base_only = [], 0
    source_counter = collections.Counter()

    for wid in sorted(words, key=lambda k: (words[k]["name"] or "", k)):
        w = words[wid]
        name = (w["name"] or "").strip()
        sp = types[w["type_id"]]["speech_part"] if w["type_id"] in types else "other"
        n_src_forms = len(forms.get(wid, ())) or 1
        if w["deleted"]:
            lemma_drops["deleted in source"] += 1
            form_drops["lemma deleted in source"] += n_src_forms
            continue
        if sp.startswith("name"):
            lemma_drops["proper noun (name_* type)"] += 1
            form_drops["proper noun (name_* type)"] += n_src_forms
            continue
        if name[:1].isupper():
            lemma_drops["proper noun (capitalised headword)"] += 1
            form_drops["proper noun (capitalised headword)"] += n_src_forms
            continue
        if sp in BOUND:
            lemma_drops["bound morpheme (prefix/suffix)"] += 1
            form_drops["bound morpheme (prefix/suffix)"] += n_src_forms
            continue
        pos = map_pos(sp)
        tags = usage_tags(w["meaning"])
        lemma = name.lower()
        m = re.fullmatch(r"(.+?) (се|си)", lemma)
        if m and pos in ("verb", "other", "adj", "noun"):
            lemma = m.group(1)
            tags = tags | {"refl"}

        src_forms = forms.get(wid)
        if not src_forms:
            gen = None
            if pos not in ("other", "adv", "prep", "conj", "part", "interj"):
                gen = expand_rules(lemma, types[w["type_id"]]["rules"])
            if gen:
                gen_from_rules.append(name)
                src_forms = gen
            else:
                base_only += 1
                src_forms = [lemma]

        kept_any = False
        for raw in src_forms:
            f = classify_form(raw, form_drops)
            if f is None:
                continue
            key = (f, lemma, pos)
            if key in rows:
                rows[key] |= tags
                form_drops["_duplicate (form, lemma, pos) merged"] += 1
            else:
                rows[key] = set(tags)
            kept_any = True
        if kept_any:
            if (lemma, pos) not in lemma_keys:
                lemma_keys.add((lemma, pos))
                pos_lemmas[pos] += 1
            source_counter[w["source"]] += 1
        else:
            lemma_drops["no valid single-word form (hyphenated / multiword headword)"] += 1

    # sort: lemma, pos, then keep paradigm order within a lemma
    order = {k: i for i, k in enumerate(rows)}
    keys = sorted(rows, key=lambda k: (k[1], k[2], order[k]))
    OUT_TSV.parent.mkdir(parents=True, exist_ok=True)
    pos_forms = collections.Counter()
    tag_counter = collections.Counter()
    with gzip.open(OUT_TSV, "wt", encoding="utf-8", newline="\n", compresslevel=9) as out:
        out.write("form\tlemma\tpos\tis_base\ttags\n")
        for k in keys:
            f, lemma, pos = k
            tags = ",".join(sorted(rows[k]))
            for t in rows[k]:
                tag_counter[t] += 1
            pos_forms[pos] += 1
            out.write(f"{f}\t{lemma}\t{pos}\t{int(f == lemma)}\t{tags}\n")

    distinct_forms = len({k[0] for k in keys})
    stats = {
        "source": {
            "name": "rechnik.chitanka.info database dump (Речко) - word forms generated "
                    "from IDI Spell Checker / bgOffice data",
            "url": DUMP_URL,
            "dump_last_modified": "2013-10-22",
            "dump_sha256": sha,
            "upstream": "bgOffice project, http://bgoffice.sourceforge.net/ "
                        "(word data under GNU GPL v2 or later)",
            "license": "GPL (bgOffice-derived word data); the dump itself carries no "
                       "separate license statement",
            "code": "https://github.com/chitanka/rechko",
        },
        "rows": len(keys),
        "lemmas": len(lemma_keys),
        "distinct_lemma_strings": len({k[0] for k in lemma_keys}),
        "distinct_forms": distinct_forms,
        "rows_by_pos": dict(pos_forms.most_common()),
        "lemmas_by_pos": dict(pos_lemmas.most_common()),
        "rows_by_tag": dict(tag_counter.most_common()),
        "kept_lemmas_by_source_origin": dict(source_counter.most_common()),
        "source_counts": {"words": len(words), "word_types": len(types),
                          "derivative_form_rows": n_form_rows},
        "lemmas_without_stored_forms_generated_from_rules": gen_from_rules,
        "lemmas_without_stored_forms_kept_as_base_only": base_only,
        "dropped_lemmas_by_reason": dict(lemma_drops.most_common()),
        "dropped_form_rows_by_reason": dict(form_drops.most_common()),
        "notes": [
            "Key is (form, lemma, pos): homographic lemmas with different POS "
            "(e.g. чета noun / чета verb) give separate rows.",
            "Reflexive headwords 'X се' / 'X си' are stored with lemma X and tag 'refl'.",
            "Usage tags (obsolete, colloquial, ...) are derived heuristically from the "
            "definition text and only cover headwords that have a definition.",
            "Comparative/superlative forms (по-/най-) are not in the source.",
            "Rows whose key starts with '_' in dropped_form_rows_by_reason are "
            "informational (not dropped).",
        ],
    }
    with open(OUT_STATS, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, ensure_ascii=False, indent=2)
    print(json.dumps({k: stats[k] for k in ("rows", "lemmas", "distinct_forms",
                                             "rows_by_pos", "lemmas_by_pos")},
                     ensure_ascii=False, indent=1))
    print(f"wrote {OUT_TSV} and {OUT_STATS}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
