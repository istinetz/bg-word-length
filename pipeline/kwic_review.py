"""Merge pipeline/kwic.py outputs into review packets: one block per target word with its chart
numbers, per-source rates and occurrence classes, and sample contexts (more from the sources that
weigh most in its frequency). Usage: python -I pipeline/kwic_review.py --batches 6
Writes work/kwic/review/batch_<n>.md
"""
import argparse
import csv
import os
import random
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
K = os.path.join(ROOT, "work", "kwic")
SOURCES = ["subtitles", "books", "news", "web", "wikipedia", "forums", "parliament"]
csv.field_size_limit(10 ** 7)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batches", type=int, default=6)
    ap.add_argument("--per-word", type=int, default=24)
    ap.add_argument("--width", type=int, default=75)
    ap.add_argument("--words", default=None, help="only these words (comma list)")
    ap.add_argument("--out", default=os.path.join(K, "review"))
    args = ap.parse_args()
    targets = [w.strip() for w in open(os.path.join(K, "targets.txt"), encoding="utf-8") if w.strip()]
    if args.words:
        targets = [w for w in args.words.split(",")]
    info = {}
    with open(os.path.join(ROOT, "data", "qa", "words.tsv"), encoding="utf-8") as f:
        rd = csv.DictReader(f, delimiter="\t")
        for r in rd:
            if r["word"] in targets:
                info[r["word"]] = r
    ctx = defaultdict(lambda: defaultdict(list))
    cnt = defaultdict(dict)
    have = []
    for s in SOURCES:
        p = os.path.join(K, s + ".tsv")
        if not os.path.exists(p):
            continue
        have.append(s)
        with open(p, encoding="utf-8") as f:
            next(f)
            for line in f:
                w, cls, c = line.rstrip("\n").split("\t", 2)
                ctx[w][s].append((cls, c))
        with open(p + ".counts.tsv", encoding="utf-8") as f:
            next(f)
            for line in f:
                w, *v = line.rstrip("\n").split("\t")
                cnt[w][s] = list(map(int, v))
    print("sources:", have, file=sys.stderr)
    rng = random.Random(1)
    os.makedirs(args.out, exist_ok=True)
    order = sorted(targets, key=lambda w: float(info[w]["dist"]) if w in info else 0)
    batches = [order[i::args.batches] for i in range(args.batches)]
    for bi, words in enumerate(batches, 1):
        out = []
        for w in words:
            r = info.get(w)
            if r is None:
                continue
            rates = {s: float(r.get(s) or 0) for s in SOURCES}
            out.append(f"## {w}\nlen {r['len']}, chart {float(r['per_million']):.3g}/M, distance {r['dist']}, "
                       f"tier {r['tier']}, lemmas {r.get('lemmas', '')}")
            out.append("per-million rates: " + ", ".join(f"{s} {rates[s]:.3g}" for s in SOURCES))
            out.append("occurrences (l=lowercase, I=sentence-start capital [both counted]; M=mid-sentence "
                       "capital, C=caps [not counted]): " + "; ".join(
                           f"{s} " + "/".join(f"{x}{v}" for x, v in zip("lIMC", cnt[w].get(s, [0, 0, 0, 0])))
                           for s in have))
            # Contexts: share of args.per_word proportional to each source's rate (min 2 if present).
            tot = sum(rates[s] for s in have) or 1
            quota = {s: max(2, round(args.per_word * rates[s] / tot)) if ctx[w][s] else 0 for s in have}
            for s in have:
                sample = ctx[w][s][:]
                rng.shuffle(sample)
                for cls, c in sample[:quota[s]]:
                    i = c.find("[[")
                    j = c.find("]]") + 2
                    c = c[max(0, i - args.width):j + args.width]
                    out.append(f"- [{s} {cls}] {c}")
            out.append("")
        with open(os.path.join(args.out, f"batch_{bi}.md"), "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(out))
        print(f"batch {bi}: {len(words)} words", file=sys.stderr)


if __name__ == "__main__":
    main()
