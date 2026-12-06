"""Keyword-in-context for chosen words, seeing the corpus exactly as bgcount.py counts it.

Documents pass the same normalization and document filters (Tally.keep), and a word occurrence is
a chunk that bgcount would count for that word. Each occurrence is classed as
  l  lowercase                      (counted)
  I  capitalized at sentence start  (counted, possibly scaled down in combine.py)
  M  capitalized mid-sentence       (not counted)
  C  ALL CAPS                       (not counted)
and for every word a uniform random sample (reservoir) of up to --k counted contexts is kept.

Usage (same input options as bgcount.py):
  ... | python -I pipeline/kwic.py - --fmt lines --words work/kwic/targets.txt --out work/kwic/subtitles.tsv
Output TSV: word, class, context (the word marked as [[word]]); a summary file <out>.counts.tsv
holds per word: l, I, M, C.
"""
from __future__ import annotations

import argparse
import multiprocessing as mp
import os
import pickle
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bgcount  # noqa: E402
from bgcount import CHUNK_RE, INIT_RE, Tally, clean_chunk, read_docs  # noqa: E402

WIDTH = 100


class Sampler:
    def __init__(self, targets, k, seed):
        self.targets, self.k = targets, k
        self.variants = frozenset(targets) | {p + w for w in targets for p in ("-", "--", "'", "’")} \
            | {w + s for w in targets for s in ("'", "’")}
        self.rng = random.Random(seed)
        self.n = {w: [0, 0, 0, 0] for w in targets}     # l, I, M, C
        self.res = {w: [] for w in targets}

    def add(self, w, cls, ctx):
        c = self.n[w]
        c["lIMC".index(cls)] += 1
        if cls not in "lI":
            return
        seen = c[0] + c[1]
        r = self.res[w]
        if len(r) < self.k:
            r.append((cls, ctx))
        else:
            j = self.rng.randrange(seen)
            if j < self.k:
                r[j] = (cls, ctx)

    def doc(self, text):
        targets = self.targets
        # Fast skip (C-level): no lowercased chunk equals a target (or a target with a leading "-").
        if self.variants.isdisjoint(CHUNK_RE.findall(text.lower())):
            return
        init_pos = None
        for m in CHUNK_RE.finditer(text):
            t = clean_chunk(m.group())
            if t is None:
                continue
            low = t.lower()
            if low not in targets:
                continue
            if t == low:
                cls = "l"
            elif t[0].isupper() and t[1:] == low[1:]:
                if init_pos is None:
                    init_pos = {x.start(1) for x in INIT_RE.finditer(text)}
                cls = "I" if m.start() in init_pos else "M"
            elif t == t.upper():
                cls = "C"
            else:
                continue
            s, e = m.start(), m.end()
            ctx = (text[max(0, s - WIDTH):s] + "[[" + text[s:e] + "]]" + text[e:e + WIDTH])
            ctx = ctx.replace("\t", " ").replace("\r", "").replace("\n", " ⏎ ")
            self.add(low, cls, ctx)


def worker(q_in, q_out, lexicon, min_cov, targets, k, seed, tmp):
    tally = Tally(lexicon, min_cov)
    smp = Sampler(targets, k, seed)
    while True:
        batch = q_in.get()
        if batch is None:
            break
        for d in batch:
            kept = tally.keep(d)
            if kept is not None:
                smp.doc(kept[0])
    with open(tmp, "wb") as f:
        pickle.dump((smp.n, smp.res, dict(tally.stats)), f)
    q_out.put(tmp)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+")
    ap.add_argument("--words", required=True, help="file with one target word per line")
    ap.add_argument("--out", required=True)
    ap.add_argument("--k", type=int, default=30, help="contexts kept per word")
    ap.add_argument("--fmt", default="lines", choices=["lines", "paragraphs", "jsonl", "parquet", "tsvcol", "leipzig"])
    ap.add_argument("--field", default="text")
    ap.add_argument("--group-lines", type=int, default=1)
    ap.add_argument("--col", type=int, default=1)
    ap.add_argument("--lexicon", default=None)
    ap.add_argument("--min-coverage", type=float, default=0.5)
    ap.add_argument("--dedup-min-chars", type=int, default=0)
    ap.add_argument("--max-docs", type=int, default=0)
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()

    with open(args.words, encoding="utf-8") as f:
        targets = frozenset(w.strip().lower() for w in f if w.strip())
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    q_in, q_out = mp.Queue(maxsize=args.workers * 3), mp.Queue()
    tmps = [f"{args.out}.w{i}.pkl" for i in range(args.workers)]
    procs = [mp.Process(target=worker, daemon=True,
                        args=(q_in, q_out, args.lexicon, args.min_coverage, targets, args.k, i, tmps[i]))
             for i in range(args.workers)]
    for p in procs:
        p.start()

    import hashlib
    t0 = time.time()
    seen = set()
    batch, bchars, docs, chars = [], 0, 0, 0
    for d in read_docs(args):
        if args.dedup_min_chars:          # same exact-paragraph de-duplication as bgcount
            keep = []
            for para in d.split("\n"):
                if len(para) >= args.dedup_min_chars:
                    h = hashlib.blake2b(para.strip().encode("utf-8", "replace"), digest_size=8).digest()
                    if h in seen:
                        continue
                    seen.add(h)
                keep.append(para)
            d = "\n".join(keep)
        batch.append(d); bchars += len(d); docs += 1
        if bchars >= 2_000_000 or len(batch) >= 20000:
            q_in.put(batch); chars += bchars; batch, bchars = [], 0
            print(f"\r[kwic] {docs:,} docs {chars/1e6:,.0f} MB {chars/1e6/(time.time()-t0):.1f} MB/s",
                  end="", file=sys.stderr, flush=True)
        if args.max_docs and docs >= args.max_docs:
            break
    if batch:
        q_in.put(batch); chars += bchars
    for _ in procs:
        q_in.put(None)
    paths = [q_out.get() for _ in procs]
    for p in procs:
        p.join()

    # Merge: a uniform sample of the union, weighting each worker's reservoir by its counted hits.
    rng = random.Random(0)
    n = {w: [0, 0, 0, 0] for w in targets}
    pools = {w: [] for w in targets}
    stats = {}
    for path in paths:
        with open(path, "rb") as f:
            wn, wres, st = pickle.load(f)
        os.remove(path)
        for k_, v in st.items():
            stats[k_] = stats.get(k_, 0) + v
        for w in targets:
            hits = wn[w][0] + wn[w][1]
            n[w] = [a + b for a, b in zip(n[w], wn[w])]
            if wres[w]:
                per = hits / len(wres[w])
                pools[w].extend((rng.random() ** (1 / per), x) for x in wres[w])
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        f.write("word\tclass\tcontext\n")
        for w in sorted(targets):
            for _, (cls, ctx) in sorted(pools[w], reverse=True)[:args.k]:
                f.write(f"{w}\t{cls}\t{ctx}\n")
    with open(args.out + ".counts.tsv", "w", encoding="utf-8", newline="\n") as f:
        f.write("word\tl\tI\tM\tC\n")
        for w in sorted(targets):
            f.write(w + "\t" + "\t".join(map(str, n[w])) + "\n")
    print(f"\n[kwic] done: {docs:,} docs, {chars/1e6:,.0f} MB, {time.time()-t0:,.0f}s; "
          f"kept {stats.get('docs_kept', 0):,} of {stats.get('docs_in', 0):,} docs", file=sys.stderr)


if __name__ == "__main__":
    main()
