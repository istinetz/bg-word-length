"""Build data/article_map.tsv.gz: each definite (article) form -> its form without the article.

Bulgarian writes the definite article as a suffix ("къщата" = "the house"), where English
writes a separate word. combine.py folds the article forms into their article-free forms so
"ветеринарномедицинската" is counted as "ветеринарномедицинска", like "the veterinary" in
English counts toward "veterinary".

The mapping is exact, from the dictionary's own form labels (`derivative_form.description`
in the Речко dump: "ед.ч. пълен член", "мн.ч. членувано", "мин.страд.прич. ж.р. членувано",
...): the target is the form of the same headword whose label is the same minus the article
("ед.ч.", "мн.ч.", "мин.страд.прич. ж.р."). A masculine noun's short article form is spelled
like its count form ("града": "на града" / "два града"); both belong to the singular, so the
string still folds into it.

A string is folded only when every reading the dictionary gives it is an article (or count)
form with the same target. A string that is also an ordinary form of some word ("моя" = "my
(m., the)" and "my (f.)"; "мента" = "mint", not "мен" + "та") keeps its own counts, since
the corpus counts cannot be split between its readings.

The hand-added supplement (data/lexicon_supplement.tsv) has no labels; for its nouns and
adjectives a form is taken as an article form of another form of the same headword when it
adds a regular article ending (-ът/-ят/-а/-я after a consonant, -та after -а/-я, -то after a
vowel other than -а/-я, -те after -и/-е).

Usage (from the project root):
    python -I pipeline/lexicon/build_article_map.py
"""
import collections
import gzip
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from sqldump import iter_tables, table_columns  # noqa: E402
from build_lexicon import DUMP, ROOT, BOUND, classify_form, map_pos, ensure_dump  # noqa: E402

OUT = ROOT / "data" / "article_map.tsv.gz"
OUT_STATS = ROOT / "data" / "article_map_stats.json"
SUPPLEMENT = ROOT / "data" / "lexicon_supplement.tsv"
ARTICLE = re.compile(r",? *(?:непълен член|пълен член|членувано)$")
COUNT_FORM = "бройна форма"
VOWELS = "аъоуеиюя"


def main():
    ensure_dump()
    wcols = table_columns(DUMP, "word")
    tcols = table_columns(DUMP, "word_type")
    fcols = table_columns(DUMP, "derivative_form")
    wi = {c: i for i, c in enumerate(wcols)}
    ti = {c: i for i, c in enumerate(tcols)}
    fi = {c: i for i, c in enumerate(fcols)}

    types, words = {}, {}
    forms = collections.defaultdict(list)     # word id -> [(form, description)]
    for table, r in iter_tables(DUMP, ["word", "word_type", "derivative_form"]):
        if table == "derivative_form":
            forms[r[fi["base_word_id"]]].append((r[fi["name"]], (r[fi["description"]] or "").strip()))
        elif table == "word":
            words[r[wi["id"]]] = (r[wi["name"]] or "").strip(), r[wi["type_id"]], r[wi["deleted_at"]] is not None
        else:
            types[r[ti["id"]]] = r[ti["speech_part"]]

    drops = collections.Counter()
    # string -> list of readings: (headword, label, target or None); target None = ordinary form
    readings = collections.defaultdict(list)
    no_target = collections.Counter()
    for wid, (name, type_id, deleted) in words.items():
        sp = types.get(type_id, "other")
        # the same headwords build_lexicon.py keeps
        if deleted or sp.startswith("name") or name[:1].isupper() or sp in BOUND:
            continue
        lemma = re.sub(r" (се|си)$", "", name.lower())
        by_label = collections.defaultdict(list)
        clean = []
        for raw, label in forms.get(wid, ()):
            f = classify_form(raw, drops)
            if f is None:
                continue
            clean.append((f, label))
            by_label[label].append(f)
        for f, label in clean:
            base_label = None
            if ARTICLE.search(label):
                base_label = ARTICLE.sub("", label)
            elif label == COUNT_FORM:
                base_label = "ед.ч."
            if base_label is None:
                readings[f].append((lemma, label, None))
                continue
            cands = by_label.get(base_label, [])
            if not cands:
                no_target[label] += 1          # a gap in the paradigm, not an ordinary form
                readings[f].append((lemma, label, "?"))
                continue
            # variants: take the one sharing the longest beginning with the article form
            tgt = max(cands, key=lambda c: (len(_common(c, f)), -len(c)))
            readings[f].append((lemma, label, tgt))
        if not forms.get(wid):
            readings[lemma].append((lemma, "", None))

    # supplement (no labels): regular article endings within a headword's forms
    supp = collections.defaultdict(set)
    with open(SUPPLEMENT, encoding="utf-8") as fh:
        hdr = next(fh).rstrip("\n").split("\t")
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            row = dict(zip(hdr, line.rstrip("\n").split("\t")))
            supp[(row["lemma"], row["pos"])].add(row["form"])
    for (lemma, pos), fs in supp.items():
        for f in fs:
            tgt = None
            if pos in ("noun", "adj"):
                for g in fs:
                    if g != f and f.startswith(g) and _article_ending(g, f[len(g):]):
                        tgt = g if tgt is None or len(g) > len(tgt) else tgt
            readings[f].append((lemma, "supplement", tgt))

    out_rows, kept_ambiguous = [], []
    for f, rs in readings.items():
        tgts = {t for _, _, t in rs}
        if len(tgts) > 1:
            tgts.discard("?")
        if tgts == {"?"}:
            continue
        if None in tgts:
            if len(tgts) > 1:
                kept_ambiguous.append(f)
            continue
        if len(tgts) != 1:
            kept_ambiguous.append(f)
            continue
        tgt = tgts.pop()
        if tgt == f:
            continue
        out_rows.append((f, tgt, ",".join(sorted({l for l, _, _ in rs})),
                         "; ".join(sorted({lab for _, lab, _ in rs}))))
    # a target that is itself folded (should not happen) would chain; resolve to be safe
    m = {f: t for f, t, _, _ in out_rows}
    out_rows = [(f, _resolve(m, t), l, lab) for f, t, l, lab in out_rows]
    out_rows.sort()
    with gzip.open(OUT, "wt", encoding="utf-8", newline="\n", compresslevel=9) as out:
        out.write("form\ttarget\tlemma\tlabels\n")
        for r in out_rows:
            out.write("\t".join(r) + "\n")
    stats = {
        "folded_forms": len(out_rows),
        "kept_ambiguous": len(kept_ambiguous),
        "kept_ambiguous_forms": sorted(kept_ambiguous),
        "article_labels_without_target": dict(no_target.most_common()),
    }
    with open(OUT_STATS, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, ensure_ascii=False, indent=2)
    print(f"wrote {OUT}: {len(out_rows):,} article forms folded; "
          f"{len(kept_ambiguous):,} kept as they are (also an ordinary form)")
    print("labels without a target:", dict(no_target.most_common(10)))


def _common(a, b):
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return a[:n]


def _article_ending(g, suf):
    last = g[-1]
    if suf in ("ът", "ят", "а", "я"):
        return last not in VOWELS and last != "й" or (suf == "ят" and last == "й")
    if suf == "та":
        return last in "ая"
    if suf == "то":
        return last in "оеиую"
    if suf == "те":
        return last in "ие"
    return False


def _resolve(m, t, depth=0):
    while t in m and depth < 5:
        t, depth = m[t], depth + 1
    return t


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
