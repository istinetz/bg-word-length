"""Streaming Bulgarian token counter: the one place where corpus text is cleaned and tokenized.

Every source (Wikipedia, subtitles, news, web, books, parliament...) goes through this script, so
all of them follow exactly the same rules. It reads documents, cleans them, and writes the counts
of every Cyrillic token, keeping enough case/context information for the combine step to decide
what counts as a use of a common word.

Cleaning, in order:
  * Unicode NFC; soft hyphens and zero-width joiners removed (they sit inside words); zero-width
    spaces and odd spaces become spaces; hyphen look-alikes (U+2010, U+2011) become "-".
  * Stress marks are removed (книга with a combining acute -> книга). "и" + grave is the pronoun
    "ѝ", kept distinct from "и" ("and") so it does not inflate it; it is not in the chart.
  * Words broken across lines by hyphenation are rejoined ("Бълга-⏎рия", OCR "отгово- рът",
    "Наема¬теля" -> one word). Dialogue dashes at the start of a line or utterance ("-Да.") are
    set apart from the word they precede.
  * Tokens are runs of Cyrillic letters, optionally joined by single hyphens (по-голям stays one
    token). A token touching a digit, Latin letter, underscore, inner apostrophe or asterisk is
    dropped whole, so mixed-script junk ("Tовa", "COVID-19-ия"), "к'во" fragments and censored
    swearing ("е*ат") never become words; neither do suffixes quoted with a leading hyphen ("-ят").
  * Documents in another Cyrillic language are dropped: Russian/Ukrainian/Serbian/Macedonian
    letters (ы э ё і ї є ґ ў ђ ј љ њ ћ џ ѓ ќ ѕ) in more than 2% of a document's tokens (or 2+ such
    tokens in a short one). With --lexicon, documents of 12+ tokens where under half of the
    lowercase tokens are Bulgarian word forms are dropped as well (catches Russian without its
    tell-tale letters, transliteration noise and machine garbage).
  * Optional exact de-duplication of long paragraphs (--dedup-min-chars), for boilerplate.

Output (data/counts/<source>/<part>.tsv.gz), one row per lowercased token:
  token  lower  cap_init  cap_mid  caps  dot_lower  dot_cont
    lower     occurrences written in lowercase
    cap_init  Capitalized at the start of a document or sentence (ordinary words, capitalized by
              position). A new line counts as a sentence start only if the line reads as prose (30+
              characters ending in . ! ? or …), so names in lists and headings do not.
    cap_mid   Capitalized in mid-sentence (mostly proper nouns: "Стара" in "Стара Загора")
    caps      ALL CAPS (headlines, emphasis)
    dot_lower lowercase occurrences directly followed by "." (abbreviations: "с." = село, "ал." = алинея)
    dot_cont  of those, the ones where the sentence plainly goes on after the "." (a lowercase letter,
              digit or ) / , ; : ] follows): abbreviation uses of any word ("уд./мин", "дем. зона")
plus <part>.json with totals. The combine step decides how to use the columns.
"""
from __future__ import annotations

import argparse
import bz2
import gzip
import hashlib
import io
import json
import lzma
import multiprocessing as mp
import os
import re
import sys
import tarfile
import time
import unicodedata
from collections import Counter

# ---- Text normalisation ------------------------------------------------------------------------
_DELETE = dict.fromkeys(map(ord, "­‌‍⁠﻿"), None)          # inside words
_SPACE = dict.fromkeys(map(ord, "​     　"), " ")
_HYPHEN = dict.fromkeys(map(ord, "‐‑"), "-")
_TABLE = {**_DELETE, **_SPACE, **_HYPHEN}
_SPECIAL = re.compile("[­‌‍⁠﻿​     　‐‑̀-ͯ]")
_GRAVE_I = re.compile("([иИ])̀")
_MARKS = re.compile("[̀-ͯ]")
_DIGITS = re.compile(r"\d+")
# Hyphenation: a letter, "-" or "¬", a line break (or, OCR-style, a space) and a lowercase letter.
_HYPH_BREAK = re.compile(r"([^\W\d_])[-¬][ \t]*\n[ \t]*([а-яѝ])")
_HYPH_SPACE = re.compile(r"(?<![\w-])([^\W\d_]{2,})- (?=[а-яѝ]{2,})")
_NOT_SIGN = re.compile(r"([^\W\d_])¬[ \t]*([^\W\d_])")
# A dash glued to the next word at the start of a line or utterance is a dialogue dash ("-Да."),
# not a hyphen; it is set apart so that any other chunk with a leading hyphen can be rejected.
_DIALOGUE = re.compile(r"(^[ \t]*|[.!?…:;\"“”„«»][ \t]*)[-–—]+(?=[^\W\d_])", re.M)


def normalize(text: str) -> str:
    if not unicodedata.is_normalized("NFC", text):
        text = unicodedata.normalize("NFC", text)
    if _SPECIAL.search(text):
        text = text.translate(_TABLE)
        # NFC composes и+grave to ѝ already; handle leftovers, then drop remaining stress marks.
        text = _GRAVE_I.sub(lambda m: "ѝ" if m.group(1) == "и" else "Ѝ", text)
        text = _MARKS.sub("", text)
    if "ѐ" in text or "Ѐ" in text:          # ѐ is just a stressed е
        text = text.replace("ѐ", "е").replace("Ѐ", "Е")
    if "-" in text or "¬" in text:
        text = _HYPH_BREAK.sub(r"\1\2", text)
        text = _NOT_SIGN.sub(r"\1\2", text)
        text = _HYPH_SPACE.sub(r"\1", text)
        text = _DIALOGUE.sub(r"\1– ", text)
    # Numbers collapse to "0": they are never words, and this keeps the tallies small.
    return _DIGITS.sub("0", text)


# ---- Tokens ------------------------------------------------------------------------------------
# The text is cut into maximal runs of word characters, hyphens, apostrophes and asterisks
# ("chunks"), counted as they are; only the distinct chunks are classified, at the end (see
# clean_chunk). A chunk is a token only if, after shedding edge apostrophes (used as quotes) and
# edge asterisks (footnotes), it is Cyrillic letters joined by single hyphens. So a word touching
# a digit, a Latin letter, an underscore, an inner apostrophe or asterisk, or a leading hyphen is
# dropped whole ("Tовa", "COVID-19", "к'во", "е*ат", "-ят").
_CH = r"[\w'’ʼ`*-]"
CHUNK_RE = re.compile(_CH + "+")
TOKEN_FULL = re.compile(r"[Ѐ-ӿ]+(?:-[Ѐ-ӿ]+)*")
# First chunk of a line or of a sentence (after . ! ? … : and a space), past opening quotes,
# brackets, bullets, dialogue dashes and list numbers ("1. Първо").
INIT_RE = re.compile(r"(?:\A|^(?=[^\n]{30,}[.!?…][\"'»”)\]]*[ \t]*$)|[.!?…:]\s)"
                     r"(?:[^\w'’ʼ`*-]|-(?=[\s\w]))*?(?:0[.)]\s+)?([\w'’ʼ`]" + _CH + "*)", re.M)
# Short chunks followed by a full stop, and the chunk after them: abbreviations ("с.", "ал.").
DOT_RE = re.compile(r"(?<![\w'’ʼ`*-])(" + _CH + r"{1,6})\.(?:\s+[\"'„“”«»(\[]*(?=([\w'’ʼ`]" + _CH + "*)))?")
# Short chunks followed by a full stop after which the sentence plainly goes on: a lowercase letter,
# a digit or ) / , ; : ] ("уд./мин", "яз. на", "ал. 0", "(пис.)"). A sentence that ends with the
# word is followed by a capital instead, so these are abbreviation uses.
DOTC_RE = re.compile(r"(?<![\w'’ʼ`*-])(" + _CH + r"{1,6})\.(?=[ \t]*[a-zа-яѝ0)/,;:\]])")
# A capital right after one of these abbreviations is a name ("с. Горна Липница", "гр. Стара
# Загора", "ул. „Раковска“"), not a sentence start, even though it follows a full stop.
ABBREVS = set(("с гр ул бул пл кв ж обл общ р о п-в м-р нос вр яз ез х-ще "
               "др ген полк кап лейт адм майор сержант ст мл проф доц акад инж арх д-р г-н г-жа г-ца св "
               "бл ап вх ет им нар вм вж ср напр т ч чл ал стр изд бр рис табл гл зам пред мин "
               "лв млн млрд хил км кг см мм г в вв хр сл пр ок прибл").split())
FOREIGN_CHARS = "ыэёіїєґўђјљњћџѓќѕЫЭЁІЇЄҐЎЂЈЉЊЋЏЃЌЅ"
FOREIGN_RE = re.compile(f"[{FOREIGN_CHARS}]")
FOREIGN_WORD_RE = re.compile(r"\w*[" + FOREIGN_CHARS + r"]\w*")


def clean_chunk(ch: str) -> str | None:
    t = ch.strip("*")                     # footnote / emphasis stars at the edges are fine
    if "*" in t:                          # inside: censored ("е*ат")
        return None
    t = t.strip("'’ʼ`")
    return t if TOKEN_FULL.fullmatch(t) else None


# ---- Worker ------------------------------------------------------------------------------------
PRUNE_AT = 4_000_000


class Tally:
    def __init__(self, lexicon_path: str | None, min_cov: float):
        self.raw = Counter()      # raw chunk -> count
        self.init = Counter()     # raw chunk -> count at sentence start
        self.dot = Counter()      # raw chunk -> count followed by "."
        self.dotc = Counter()     # raw chunk -> count followed by "." and a continuing sentence
        self.stats = Counter()
        self.lex = None
        self.min_cov = min_cov
        if lexicon_path:
            with gzip.open(lexicon_path, "rt", encoding="utf-8") as f:
                next(f)
                self.lex = {line.split("\t", 1)[0] for line in f}
        self.prunes = 0

    def keep(self, text: str):
        """Normalize a document and apply the document filters: (text, chunks), or None if dropped."""
        st = self.stats
        st["docs_in"] += 1
        text = normalize(text)
        chunks = CHUNK_RE.findall(text)
        n = len(chunks)
        if not n:
            st["docs_empty"] += 1
            return None
        if FOREIGN_RE.search(text):
            foreign = len(FOREIGN_WORD_RE.findall(text))
            if foreign > 0.02 * n or (foreign >= 2 and n < 100):
                st["docs_foreign_letters"] += 1
                st["chunks_foreign_letters"] += n
                return None
        if self.lex is not None and n >= 12:
            low = [c for c in chunks[:120] if "а" <= c[0] <= "я" and c.isalpha() and c.islower()]
            if len(low) >= 8:
                cov = sum(1 for c in low if c in self.lex) / len(low)
                if cov < self.min_cov:
                    st["docs_low_coverage"] += 1
                    st["chunks_low_coverage"] += n
                    return None
        st["docs_kept"] += 1
        st["chunks"] += n
        return text, chunks

    def doc(self, text: str) -> None:
        kept = self.keep(text)
        if kept is None:
            return
        text, chunks = kept
        self.raw.update(chunks)
        self.init.update(INIT_RE.findall(text))
        pairs = DOT_RE.findall(text)
        if pairs:
            self.dot.update(p for p, _ in pairs)
            after = [nx for p, nx in pairs if nx and p.lower() in ABBREVS]
            if after:
                self.init.subtract(after)
            self.dotc.update(DOTC_RE.findall(text))
        if len(self.raw) > PRUNE_AT:
            self.prune()

    def prune(self) -> None:
        # Lossy counting: forget chunks seen once so far. A word can lose at most one count per
        # prune; prunes are rare (a few per hundred million tokens) and only affect hapaxes.
        for c in (self.raw, self.init, self.dot, self.dotc):
            for k in [k for k, v in c.items() if v <= 1]:
                del c[k]
        self.prunes += 1


def worker(q_in: mp.Queue, q_out: mp.Queue, lexicon: str | None, min_cov: float, tmpdir: str, wid: int):
    t = Tally(lexicon, min_cov)
    while True:
        batch = q_in.get()
        if batch is None:
            break
        for d in batch:
            t.doc(d)
    path = os.path.join(tmpdir, f"w{wid}.json.gz")
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=1) as f:
        json.dump({"raw": t.raw, "init": t.init, "dot": t.dot, "dotc": t.dotc, "stats": t.stats,
                   "prunes": t.prunes}, f,
                  ensure_ascii=False)
    q_out.put(path)


# ---- Readers -----------------------------------------------------------------------------------
def open_bin(path: str):
    if path == "-":
        return sys.stdin.buffer
    if path.endswith(".gz"):
        return gzip.open(path, "rb")
    if path.endswith(".xz"):
        return lzma.open(path, "rb")
    if path.endswith(".bz2"):
        return bz2.open(path, "rb")
    if path.endswith(".zst"):
        import zstandard  # pip install zstandard
        return zstandard.ZstdDecompressor(max_window_size=2 ** 31).stream_reader(open(path, "rb"))
    return open(path, "rb")


def text_lines(path: str):
    with io.TextIOWrapper(open_bin(path), encoding="utf-8", errors="replace", newline=None) as f:
        yield from f


def read_docs(args):
    for path in args.inputs:
        if args.fmt == "lines":
            if args.group_lines > 1:            # short lines (subtitles): blocks of N lines
                buf = []
                for line in text_lines(path):
                    buf.append(line)
                    if len(buf) >= args.group_lines:
                        yield "".join(buf); buf = []
                if buf:
                    yield "".join(buf)
            else:
                yield from text_lines(path)
        elif args.fmt == "paragraphs":     # blank-line separated documents
            buf = []
            for line in text_lines(path):
                if line.strip():
                    buf.append(line)
                elif buf:
                    yield "".join(buf); buf = []
            if buf:
                yield "".join(buf)
        elif args.fmt == "jsonl":
            for line in text_lines(path):
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                v = rec.get(args.field)
                if isinstance(v, str):
                    yield v
        elif args.fmt == "parquet":
            import pyarrow.parquet as pq
            pf = pq.ParquetFile(path)
            for b in pf.iter_batches(batch_size=2000, columns=[args.field]):
                for v in b.column(0).to_pylist():
                    if v:
                        yield v
        elif args.fmt == "tsvcol":          # e.g. Leipzig "id<TAB>sentence"
            for line in text_lines(path):
                parts = line.rstrip("\n").split("\t")
                if len(parts) > args.col:
                    yield parts[args.col]
        elif args.fmt == "leipzig":         # a Leipzig .tar.gz: its *-sentences.txt member
            with tarfile.open(path, "r|*") as tf:
                for m in tf:
                    if m.isfile() and m.name.endswith("-sentences.txt"):
                        f = io.TextIOWrapper(tf.extractfile(m), encoding="utf-8", errors="replace")
                        for line in f:
                            parts = line.rstrip("\n").split("\t", 1)
                            if len(parts) == 2:
                                yield parts[1]
        else:
            raise SystemExit(f"unknown format {args.fmt}")


# ---- Aggregation -------------------------------------------------------------------------------
def aggregate(raw: Counter, init: Counter, dot: Counter, dotc: Counter):
    """Raw chunk counts -> per lowercase token: lower, cap_init, cap_mid, caps, dot_lower, dot_cont."""
    def fold(c: Counter) -> Counter:
        out = Counter()
        for ch, n in c.items():
            t = clean_chunk(ch)
            if t is not None and n > 0:
                out[t] += n
        return out
    raw_t, init_t, dot_t, dotc_t = fold(raw), fold(init), fold(dot), fold(dotc)
    rows: dict[str, list[int]] = {}
    mixed = tokens = 0
    for tok, n in raw_t.items():
        tokens += n
        low = tok.lower()
        r = rows.get(low)
        if r is None:
            r = rows[low] = [0, 0, 0, 0, 0, 0]
        if tok == low:
            r[0] += n
        elif tok[0].isupper() and tok[1:] == low[1:]:      # Capitalized (incl. one-letter "В")
            ini = max(0, min(init_t.get(tok, 0), n))
            r[1] += ini
            r[2] += n - ini
        elif tok == tok.upper():
            r[3] += n
        else:
            mixed += n
    for tok, n in dot_t.items():
        if tok in rows and tok == tok.lower():
            rows[tok][4] += min(n, rows[tok][0])
    for tok, n in dotc_t.items():
        if tok in rows and tok == tok.lower():
            rows[tok][5] += min(n, rows[tok][4])
    return rows, mixed, tokens


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+", help="input files, or - for stdin")
    ap.add_argument("--source", required=True)
    ap.add_argument("--part", default="all")
    ap.add_argument("--fmt", default="lines", choices=["lines", "paragraphs", "jsonl", "parquet", "tsvcol", "leipzig"])
    ap.add_argument("--field", default="text")
    ap.add_argument("--group-lines", type=int, default=1, help="lines format: treat blocks of N lines as one document")
    ap.add_argument("--col", type=int, default=1)
    ap.add_argument("--lexicon", default=None, help="data/lexicon.tsv.gz: enables the coverage filter")
    ap.add_argument("--min-coverage", type=float, default=0.5)
    ap.add_argument("--dedup-min-chars", type=int, default=0, help="drop exact repeats of paragraphs this long")
    ap.add_argument("--max-tokens", type=float, default=0, help="stop after about this many tokens (0 = all)")
    ap.add_argument("--max-docs", type=int, default=0)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--out", default=None, help="output directory (default data/counts/<source>)")
    ap.add_argument("--meta", default="{}", help="JSON merged into the part's stats (url, license, ...)")
    args = ap.parse_args()

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    outdir = args.out or os.path.join(root, "data", "counts", args.source)
    os.makedirs(outdir, exist_ok=True)
    tmpdir = os.path.join(root, "work", f"tmp_{args.source}_{args.part}_{os.getpid()}")
    os.makedirs(tmpdir, exist_ok=True)
    lexicon = args.lexicon
    if lexicon and not os.path.exists(lexicon):
        sys.exit(f"lexicon not found: {lexicon}")

    q_in, q_out = mp.Queue(maxsize=args.workers * 3), mp.Queue()
    procs = [mp.Process(target=worker, args=(q_in, q_out, lexicon, args.min_coverage, tmpdir, k), daemon=True)
             for k in range(args.workers)]
    for p in procs:
        p.start()

    t0 = time.time()
    seen: set[bytes] = set()
    dup_paras = dup_chars = 0
    batch, bchars, docs, chars, est_tokens = [], 0, 0, 0, 0.0
    for d in read_docs(args):
        if args.dedup_min_chars:
            keep = []
            for para in d.split("\n"):
                if len(para) >= args.dedup_min_chars:
                    h = hashlib.blake2b(para.strip().encode("utf-8", "replace"), digest_size=8).digest()
                    if h in seen:
                        dup_paras += 1; dup_chars += len(para)
                        continue
                    seen.add(h)
                keep.append(para)
            d = "\n".join(keep)
        batch.append(d); bchars += len(d); docs += 1
        if bchars >= 2_000_000 or len(batch) >= 20000:
            q_in.put(batch); chars += bchars; est_tokens += bchars / 6.6
            batch, bchars = [], 0
            if docs % 50 == 0 or True:
                el = time.time() - t0
                print(f"\r[{args.source}/{args.part}] {docs:,} docs  ~{est_tokens/1e6:,.0f}M tok  "
                      f"{chars/1e6/el:,.1f} MB/s", end="", file=sys.stderr, flush=True)
            if args.max_tokens and est_tokens >= args.max_tokens:
                break
        if args.max_docs and docs >= args.max_docs:
            break
    if batch:
        q_in.put(batch); chars += bchars
    for _ in procs:
        q_in.put(None)
    paths = [q_out.get() for _ in procs]
    for p in procs:
        p.join()
    print(f"\n[{args.source}/{args.part}] read done in {time.time()-t0:,.0f}s; merging", file=sys.stderr)

    raw, init, dot, dotc, stats, prunes = Counter(), Counter(), Counter(), Counter(), Counter(), 0
    for path in paths:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            part = json.load(f)
        raw.update(part["raw"]); init.update(part["init"]); dot.update(part["dot"]); dotc.update(part["dotc"])
        stats.update(part["stats"]); prunes += part["prunes"]
        os.remove(path)
    os.rmdir(tmpdir)

    rows, mixed, tokens = aggregate(raw, init, dot, dotc)
    stats["tokens"] = tokens  # Cyrillic word tokens: the denominator
    out = os.path.join(outdir, f"{args.part}.tsv.gz")
    with gzip.open(out + ".tmp", "wt", encoding="utf-8", compresslevel=6) as f:
        f.write("token\tlower\tcap_init\tcap_mid\tcaps\tdot_lower\tdot_cont\n")
        for tok, r in sorted(rows.items(), key=lambda kv: -sum(kv[1][:4])):
            if sum(r[:4]) == 0:
                continue
            f.write(tok + "\t" + "\t".join(map(str, r)) + "\n")
    os.replace(out + ".tmp", out)
    info = {"source": args.source, "part": args.part, "inputs": args.inputs, "fmt": args.fmt,
            "chars_read": chars, "docs_read": docs, "dedup_paragraphs": dup_paras, "dedup_chars": dup_chars,
            "mixed_case_tokens_dropped": mixed, "prunes": prunes, "types": len(rows),
            "lexicon_filter": bool(lexicon), "min_coverage": args.min_coverage if lexicon else None,
            "seconds": round(time.time() - t0), **stats, **json.loads(args.meta)}
    with open(os.path.join(outdir, f"{args.part}.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, ensure_ascii=False, indent=1)
    print(json.dumps({k: info[k] for k in ("docs_read", "docs_kept", "tokens", "types", "seconds") if k in info}),
          file=sys.stderr)


if __name__ == "__main__":
    main()
