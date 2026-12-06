"""Evenly sampled FineWeb-2 Bulgarian (bul_Cyrl) documents, read over HTTP range requests.

The shards (~4.8 GB each) do not fit on disk, so only the bytes of the needed column chunks are
fetched: the parquet footer of every shard (kept in memory), then for each chosen row group the
`url` and `text` column chunks. Row groups (~1,000 documents each) are chosen evenly across all
row groups of all 12 shards (deterministic: evenly spaced global indices), so the sample is not
biased by crawl order.

Documents whose URL looks like a forum / discussion board (see is_forum) go ONLY to a gzip JSONL
file (--forums-out); all others go to stdout as JSONL {"text": ...} for bgcount.py.

Subcommands
  emit   python -I pipeline/fineweb_sample.py emit --web-rgs 1250 --forums-out work/forums.jsonl.gz
           [--scan work/fineweb_scan.tsv.gz --extra-forum-docs 60000]  > stdout (web JSONL)
         With --scan, additional row groups (not in the web sample) with the most forum documents
         are read too, and only their forum documents are kept, until --extra-forum-docs.
         --only-extra skips the web row groups (to harvest extra forums in a separate run; give
         the same --web-rgs so the web sample's row groups are excluded).
  scan   python -I pipeline/fineweb_sample.py scan --out work/fineweb_scan.tsv.gz
         Reads only the url column of every row group; writes per row group the number of forum
         documents (used by emit --scan) and prints the top forum hosts.
  probe  python -I pipeline/fineweb_sample.py probe --rgs 60   (url samples + throughput test)

Robustness: every range request is retried with backoff; signed CDN redirects are re-resolved
when they expire. emit writes its progress (row groups done) to stderr; it is deterministic, so a
failed run is simply rerun (bgcount output is only written at the end).
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures as cf
import gzip
import io
import json
import os
import re
import struct
import sys
import threading
import time
from urllib.parse import urlsplit

import pyarrow.parquet as pq
import requests

REPO = "HuggingFaceFW/fineweb-2"
CONFIG_DIR = "data/bul_Cyrl/train"
TREE = f"https://huggingface.co/api/datasets/{REPO}/tree/main/{CONFIG_DIR}"
RESOLVE = f"https://huggingface.co/datasets/{REPO}/resolve/main/"
FOOTER_CACHE = None   # --footer-cache DIR: keep the shard footers (~10 MB each) between runs
UA = {"User-Agent": "bg-word-length-corpus-sampler/1.0"}

# ---- Forum detection ---------------------------------------------------------------------------
FORUM_HOSTS = (                     # known forums whose URLs need not look like forum software
    "bg-mamma.com", "bgmamma.com", "forum.abv.bg", "forums.data.bg", "forum.boec.bg",
    "offroad-bulgaria.com", "forum.dir.bg", "forum.all.bg", "bb-team.org", "grinders.org",
    "bebefon.bg", "kik-info.com", "clubs.dir.bg", "darkbb.com", "niceboard.com", "forumotion.com",
)
NOT_FORUM_HOSTS = (                 # "forum" in the name or forum-like URLs, but not discussions
    "forumzdrave.bg", "forum24.bg", "forum-int.com", "beinsadouno.bg", "beinsadouno.com",
    "support.microsoft.com", "uservoice.com", "tourismboard.bg", "slovo.bg",
    "novinite.bg", "shop.bb-team.org",
)
# A host label containing "forum" (forum.gong.bg, bulgarianforum.net, x.forumotion.com) ...
FORUM_HOST_RE = re.compile(r"forum", re.I)
# ... or a path typical of forum software (phpBB, SMF, vBulletin, IPB, XenForo, UBB, MyBB...).
FORUM_PATH_RE = re.compile(
    r"/forums?(?:/|\.php|$|\?)|/forum\d+/|viewtopic|showthread|showflat|showthreaded|viewthread"
    r"|printthread|showtopic|showpost\.php|viewforum|printpage\.php\?forum|[?&;/]topic[=,]\d"
    r"|index\.php\?/topic/|/topic/\d+-|/threads?/|phpbb|/smf/|vbulletin|/mybb/|/t\d+-topic"
    r"|[?&]cls=forum|forum/index\.php",
    re.I)


def host_of(url: str) -> str:
    try:
        h = urlsplit(url).hostname or ""
    except ValueError:
        return ""
    return h[4:] if h.startswith("www.") else h


def is_forum(url: str) -> bool:
    if not url:
        return False
    h = host_of(url)
    if any(h == x or h.endswith("." + x) for x in NOT_FORUM_HOSTS):
        return False
    if any(h == x or h.endswith("." + x) for x in FORUM_HOSTS):
        return True
    if FORUM_HOST_RE.search(h):
        return True
    i = url.find(h) + len(h) if h else 0
    return bool(FORUM_PATH_RE.search(url[i:]))


# ---- HTTP range reading ------------------------------------------------------------------------
_tls = threading.local()


def session() -> requests.Session:
    s = getattr(_tls, "s", None)
    if s is None:
        s = _tls.s = requests.Session()
        s.headers.update(UA)
    return s


class Shard:
    def __init__(self, path: str, size: int):
        self.path, self.size = path, size
        self.url = RESOLVE + path
        self.cdn = None
        self.lock = threading.Lock()
        self.md = None

    def resolve(self, force=False):
        with self.lock:
            if self.cdn is None or force:
                r = session().head(self.url, allow_redirects=True, timeout=60)
                r.raise_for_status()
                self.cdn = r.url
            return self.cdn

    def get(self, start: int, end: int) -> bytes:
        """Bytes [start, end) with retries."""
        delay = 2.0
        for attempt in range(12):
            url = self.resolve(force=attempt > 0 and attempt % 3 == 0)
            try:
                r = session().get(url, headers={"Range": f"bytes={start}-{end - 1}"}, timeout=120)
                if r.status_code in (401, 403, 404, 410):
                    self.resolve(force=True)
                    raise IOError(f"HTTP {r.status_code}")
                r.raise_for_status()
                data = r.content
                if len(data) != end - start:
                    raise IOError(f"short read {len(data)} != {end - start}")
                return data
            except Exception as e:  # noqa: BLE001 - network errors of any kind are retried
                print(f"\n[fineweb] retry {attempt + 1} {self.path} {start}-{end}: {e}", file=sys.stderr)
                time.sleep(delay)
                delay = min(delay * 2, 60)
        raise IOError(f"giving up on {self.path} {start}-{end}")

    def load_footer(self):
        cache = None
        if FOOTER_CACHE:
            os.makedirs(FOOTER_CACHE, exist_ok=True)
            cache = os.path.join(FOOTER_CACHE, f"{self.path.replace('/', '_')}.{self.size}.footer")
        if cache and os.path.exists(cache):
            with open(cache, "rb") as f:
                foot = f.read()
        else:
            tail = self.get(self.size - 8, self.size)
            n = struct.unpack("<I", tail[:4])[0]
            foot = self.get(self.size - 8 - n, self.size - 8) + tail
            if cache:
                with open(cache + ".tmp", "wb") as f:
                    f.write(foot)
                os.replace(cache + ".tmp", cache)
        self.md = pq.ParquetFile(SparseFile(self.size, {self.size - len(foot): foot})).metadata
        return self


class SparseFile(io.RawIOBase):
    """A file of a given size of which only some byte ranges are known (in memory)."""

    def __init__(self, size: int, segs: dict[int, bytes]):
        self.size, self.segs, self.pos = size, segs, 0

    def seekable(self): return True
    def readable(self): return True
    def tell(self): return self.pos

    def seek(self, off, whence=0):
        self.pos = off if whence == 0 else (self.pos + off if whence == 1 else self.size + off)
        return self.pos

    def readinto(self, b):
        for st, data in self.segs.items():
            if st <= self.pos < st + len(data):
                d = data[self.pos - st:self.pos - st + len(b)]
                b[:len(d)] = d
                self.pos += len(d)
                return len(d)
        raise IOError(f"read outside fetched ranges at {self.pos}")


def chunk_range(md, rg: int, col: str):
    g = md.row_group(rg)
    for c in range(g.num_columns):
        cc = g.column(c)
        if cc.path_in_schema == col:
            st = cc.dictionary_page_offset if cc.has_dictionary_page and cc.dictionary_page_offset else cc.data_page_offset
            st = min(st, cc.data_page_offset)
            return st, st + cc.total_compressed_size
    raise KeyError(col)


class Stats:
    def __init__(self):
        self.bytes = 0
        self.lock = threading.Lock()

    def add(self, n):
        with self.lock:
            self.bytes += n


STATS = Stats()


def read_columns(shard: Shard, rg: int, cols: list[str]) -> dict[str, list]:
    segs = {}
    for col in cols:
        a, b = chunk_range(shard.md, rg, col)
        segs[a] = shard.get(a, b)
        STATS.add(b - a)
    pf = pq.ParquetFile(SparseFile(shard.size, segs), metadata=shard.md)
    t = pf.read_row_group(rg, columns=cols)
    return {c: t.column(c).to_pylist() for c in cols}


def list_shards() -> list[Shard]:
    r = session().get(TREE, timeout=60)
    r.raise_for_status()
    files = sorted((d["path"], d["size"]) for d in r.json() if d["path"].endswith(".parquet"))
    return [Shard(p, s) for p, s in files]


def load_all(threads: int) -> tuple[list[Shard], list[tuple[int, int]]]:
    shards = list_shards()
    with cf.ThreadPoolExecutor(threads) as ex:
        list(ex.map(Shard.load_footer, shards))
    rgs = [(si, rg) for si, s in enumerate(shards) for rg in range(s.md.num_row_groups)]
    print(f"[fineweb] {len(shards)} shards, {len(rgs):,} row groups, "
          f"{sum(s.md.num_rows for s in shards):,} docs", file=sys.stderr)
    return shards, rgs


def evenly(n_total: int, k: int) -> list[int]:
    """k evenly spaced indices in range(n_total), centred in their strata."""
    k = min(k, n_total)
    return [int((i + 0.5) * n_total / k) for i in range(k)]


def interleaved(seq: list) -> list:
    """seq reordered so that every prefix is spread over the whole of it (bit-reversal order)."""
    n = len(seq)
    bits = max(1, (n - 1).bit_length())
    key = lambda i: int(format(i, f"0{bits}b")[::-1], 2)
    return [seq[i] for i in sorted(range(n), key=key)]


def ordered_map(ex, fn, items, lookahead, deadline=None):
    """Like ex.map but with bounded lookahead (memory). After `deadline` (time.time()) no new
    items are started; the ones in flight are finished and yielded."""
    items = iter(items)
    pending = collections.deque()
    for it in items:
        pending.append(ex.submit(fn, it))
        if len(pending) >= lookahead:
            break
    while pending:
        fut = pending.popleft()
        if deadline is None or time.time() < deadline:
            nxt = next(items, None)
            if nxt is not None:
                pending.append(ex.submit(fn, nxt))
        yield fut.result()


# ---- Subcommands -------------------------------------------------------------------------------
def cmd_probe(args):
    shards, rgs = load_all(args.threads)
    pick = [rgs[i] for i in evenly(len(rgs), args.rgs)]
    hosts, fhosts = collections.Counter(), collections.Counter()
    t0 = time.time(); b0 = STATS.bytes
    n = nf = 0
    words = 0
    with cf.ThreadPoolExecutor(args.threads) as ex, open(args.urls_out, "w", encoding="utf-8") as fo:
        def job(x):
            si, rg = x
            return read_columns(shards[si], rg, ["url", "text"] if args.text else ["url"])
        for cols in ordered_map(ex, job, pick, args.threads * 2):
            for k, u in enumerate(cols["url"]):
                n += 1
                h = host_of(u)
                hosts[h] += 1
                f = is_forum(u)
                if f:
                    nf += 1; fhosts[h] += 1
                fo.write(("F\t" if f else ".\t") + u + "\n")
                if args.text:
                    words += len(re.findall(r"[^\W\d_]+", cols["text"][k]))
    el = time.time() - t0
    print(f"{len(pick)} row groups, {n} docs, {nf} forum ({nf / max(n, 1):.2%}); "
          f"{(STATS.bytes - b0) / 1e6:.1f} MB in {el:.1f}s = {(STATS.bytes - b0) / 1e6 / el:.1f} MB/s; "
          f"words/rg={words / len(pick):,.0f}", file=sys.stderr)
    print("top hosts:", hosts.most_common(40), file=sys.stderr)
    print("top forum hosts:", fhosts.most_common(60), file=sys.stderr)


def cmd_scan(args):
    shards, rgs = load_all(args.threads)
    if args.limit:
        rgs = [rgs[i] for i in evenly(len(rgs), args.limit)]
    fhosts = collections.Counter()
    t0 = time.time()
    n = nf = 0
    with cf.ThreadPoolExecutor(args.threads) as ex, gzip.open(args.out + ".tmp", "wt", encoding="utf-8") as fo:
        fo.write("shard\trg\tdocs\tforum_docs\n")
        def job(x):
            si, rg = x
            return x, read_columns(shards[si], rg, ["url"])["url"]
        deadline = time.time() + args.deadline_minutes * 60 if args.deadline_minutes else None
        order = interleaved(rgs)       # any prefix (deadline) is spread over all shards
        for i, ((si, rg), urls) in enumerate(ordered_map(ex, job, order, args.threads * 4, deadline)):
            f = [u for u in urls if is_forum(u)]
            n += len(urls); nf += len(f)
            for u in f:
                fhosts[host_of(u)] += 1
            fo.write(f"{si}\t{rg}\t{len(urls)}\t{len(f)}\n")
            if i % 200 == 0:
                el = time.time() - t0
                print(f"\r[scan] {i:,}/{len(rgs):,} rg  {n:,} docs  {nf:,} forum  "
                      f"{STATS.bytes / 1e6 / max(el, 1e-9):.1f} MB/s", end="", file=sys.stderr, flush=True)
    os.replace(args.out + ".tmp", args.out)
    print(f"\n[scan] {i + 1:,} of {len(rgs):,} rg scanned, {n:,} docs, {nf:,} forum docs in {time.time() - t0:,.0f}s", file=sys.stderr)
    print("[scan] top forum hosts:", json.dumps(fhosts.most_common(100), ensure_ascii=False), file=sys.stderr)


def cmd_emit(args):
    shards, rgs = load_all(args.threads)
    web_idx = evenly(len(rgs), args.web_rgs)
    web = [rgs[i] for i in web_idx]
    web_set = set(web)
    extra = []
    if args.scan:
        cand = []
        with gzip.open(args.scan, "rt", encoding="utf-8") as f:
            next(f)
            for line in f:
                si, rg, docs, fd = map(int, line.split("\t"))
                if (si, rg) not in web_set and fd >= args.extra_min:
                    cand.append((fd, si, rg))
        cand.sort(key=lambda t: (-t[0], t[1], t[2]))
        tot = 0
        for fd, si, rg in cand:
            if tot >= args.extra_forum_docs:
                break
            extra.append((si, rg)); tot += fd
        # kept in order of forum density, so a deadline cuts the least useful row groups
        print(f"[emit] extra forum row groups: {len(extra)} (~{tot:,} forum docs, min {extra and min(c[0] for c in cand[:len(extra)])} per rg)",
              file=sys.stderr)
    # Web row groups in interleaved order: if the deadline stops the run early, the row groups
    # done so far are still spread evenly over all shards.
    jobs = ([] if args.only_extra else [(x, True) for x in interleaved(web)]) + [(x, False) for x in extra]
    deadline = time.time() + args.deadline_minutes * 60 if args.deadline_minutes else None
    done_web = done_extra = 0
    shards_hit = collections.Counter()
    out = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", newline="\n", write_through=False)
    fdocs = wdocs = fchars = wchars = 0
    fhosts = collections.Counter()
    t0 = time.time()

    def job(j):
        (si, rg), is_web = j
        return j, read_columns(shards[si], rg, ["url", "text"])

    with cf.ThreadPoolExecutor(args.threads) as ex, \
            gzip.open(args.forums_out, "wt", encoding="utf-8", compresslevel=6) as ff:
        for i, ((x, is_web), cols) in enumerate(ordered_map(ex, job, jobs, args.threads * 2, deadline)):
            if is_web:
                done_web += 1; shards_hit[x[0]] += 1
            else:
                done_extra += 1
            for u, t in zip(cols["url"], cols["text"]):
                if not t:
                    continue
                line = json.dumps({"text": t}, ensure_ascii=False) + "\n"
                if is_forum(u):
                    ff.write(line); fdocs += 1; fchars += len(t); fhosts[host_of(u)] += 1
                elif is_web:
                    out.write(line); wdocs += 1; wchars += len(t)
            if i % 20 == 0:
                el = time.time() - t0
                print(f"\r[emit] {i + 1:,}/{len(jobs):,} rg  web {wdocs:,} docs {wchars / 1e6:,.0f}M ch  "
                      f"forum {fdocs:,} docs {fchars / 1e6:,.0f}M ch  {STATS.bytes / 1e6 / max(el, 1e-9):.1f} MB/s",
                      end="", file=sys.stderr, flush=True)
    out.flush()
    summary = {"row_groups_total": len(rgs), "web_row_groups_planned": len(web) if not args.only_extra else 0,
               "web_row_groups_done": done_web, "web_row_groups_per_shard": [shards_hit[k] for k in range(len(shards))],
               "extra_forum_row_groups_planned": len(extra), "extra_forum_row_groups_done": done_extra,
               "stopped_by_deadline": done_web + done_extra < len(jobs),
               "web_docs": wdocs, "web_chars": wchars, "forum_docs": fdocs, "forum_chars": fchars,
               "bytes_fetched": STATS.bytes, "seconds": round(time.time() - t0),
               "forum_hosts_top": fhosts.most_common(60)}
    print("\n[emit] " + json.dumps(summary, ensure_ascii=False), file=sys.stderr)
    if args.summary:
        with open(args.summary, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe")
    p.add_argument("--rgs", type=int, default=60)
    p.add_argument("--text", action="store_true")
    p.add_argument("--urls-out", default="work/fineweb_probe_urls.txt")
    p = sub.add_parser("scan")
    p.add_argument("--out", default="work/fineweb_scan.tsv.gz")
    p.add_argument("--limit", type=int, default=0, help="scan only this many evenly spaced row groups")
    p.add_argument("--deadline-minutes", type=float, default=0, help="stop after this many minutes")
    p = sub.add_parser("emit")
    p.add_argument("--web-rgs", type=int, default=1250)
    p.add_argument("--forums-out", default="work/forums.jsonl.gz")
    p.add_argument("--scan", default=None)
    p.add_argument("--extra-forum-docs", type=int, default=0)
    p.add_argument("--extra-min", type=int, default=5, help="skip extra row groups with fewer forum docs")
    p.add_argument("--only-extra", action="store_true",
                   help="read only the extra forum row groups (the web sample was emitted by another run)")
    p.add_argument("--summary", default=None)
    p.add_argument("--deadline-minutes", type=float, default=0,
                   help="stop starting new row groups after this many minutes (output stays consistent)")
    for p in sub.choices.values():
        p.add_argument("--threads", type=int, default=6)
        p.add_argument("--footer-cache", default=None, help="directory to keep shard footers in (~120 MB)")
    args = ap.parse_args()
    global FOOTER_CACHE
    FOOTER_CACHE = args.footer_cache
    {"probe": cmd_probe, "scan": cmd_scan, "emit": cmd_emit}[args.cmd](args)


if __name__ == "__main__":
    main()
