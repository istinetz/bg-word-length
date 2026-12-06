"""Spot-check data/lexicon.tsv.gz: print paradigms of test lemmas and presence of words.

Usage: python -I pipeline/lexicon/verify_lexicon.py
"""
import collections
import gzip
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
TSV = ROOT / "data" / "lexicon.tsv.gz"

LEMMAS = ["къща", "град", "човек", "дете", "добър", "хубав", "чета", "пиша", "съм",
          "ходя", "той", "мой", "един", "две", "много", "вода", "ден", "нощ"]
MUST = {
    "къща": ["къщата", "къщи", "къщите"],
    "град": ["града", "градът", "градове", "градовете"],
    "добър": ["добра", "добро", "добри", "добрия", "добрият", "добрата", "доброто", "добрите"],
    "чета": ["чете", "четеш", "четем", "четете", "четат", "четох", "четял", "четяха"],
    "съм": ["си", "е", "сме", "сте", "са", "бях", "беше", "бил", "била", "били"],
}
PRESENCE = ["интернет", "компютър", "телефон", "имейл", "сайт", "филм", "кафе", "окей",
            "мобилен", "по-добър", "градът", "града"]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    by_lemma = collections.defaultdict(list)
    by_form = collections.defaultdict(list)
    with gzip.open(TSV, "rt", encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            r = dict(zip(header, line.rstrip("\n").split("\t")))
            by_lemma[r["lemma"]].append(r)
            by_form[r["form"]].append(r)
    ok = True
    for lem in LEMMAS:
        groups = collections.defaultdict(list)
        for r in by_lemma.get(lem, []):
            groups[(r["pos"], r["tags"])].append(r["form"])
        if not groups:
            hosts = sorted({(r["lemma"], r["pos"]) for r in by_form.get(lem, [])})
            print(f"{lem}: not a lemma; occurs as a form of {hosts}")
        for (pos, tags), fs in groups.items():
            t = f" [{tags}]" if tags else ""
            print(f"{lem} ({pos}{t}, {len(fs)}): {' '.join(fs)}")
    print()
    for lem, need in MUST.items():
        have = {r["form"] for r in by_lemma.get(lem, [])}
        miss = [f for f in need if f not in have]
        ok &= not miss
        print(f"required forms of {lem}: {'OK' if not miss else 'MISSING ' + ' '.join(miss)}")
    print()
    for w in PRESENCE:
        hits = sorted({(r["lemma"], r["pos"]) for r in by_form.get(w, [])})
        print(f"{w}: {'present ' + str(hits) if hits else 'ABSENT'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
