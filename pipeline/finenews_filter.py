"""Emit fine-news articles as JSONL ({"text": ...}) for bgcount, minus pages from spam hosts.

fine-news is deduplicated per article, but a few sites are not news at all: www.mexc.com (a crypto
exchange) contributes templated, machine-translated "price prediction" pages that make up 50-79% of
some 2025 months. Those hosts are dropped here; everything else passes through unchanged.
Usage: python -I pipeline/finenews_filter.py file1.parquet ... | python -I pipeline/bgcount.py - --fmt jsonl ...
"""
import io
import json
import sys
from collections import Counter
from urllib.parse import urlparse

import pyarrow.parquet as pq

SPAM_HOSTS = {"www.mexc.com", "mexc.com"}


def host_of(meta):
    if not isinstance(meta, dict):
        return ""
    h = meta.get("url_hostname") or ""
    if not h and meta.get("url"):
        h = urlparse(meta["url"]).hostname or ""
    return h.lower()


def main():
    dropped, kept = Counter(), 0
    out = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", newline="\n")  # not the console codepage
    for path in sys.argv[1:]:
        pf = pq.ParquetFile(path)
        cols = [c for c in ("text", "metadata") if c in pf.schema_arrow.names]
        for batch in pf.iter_batches(batch_size=2000, columns=cols):
            texts = batch.column(cols.index("text")).to_pylist()
            metas = batch.column(cols.index("metadata")).to_pylist() if "metadata" in cols else [None] * len(texts)
            for t, m in zip(texts, metas):
                if not t:
                    continue
                h = host_of(m)
                if h in SPAM_HOSTS:
                    dropped[h] += 1
                    continue
                out.write(json.dumps({"text": t}, ensure_ascii=False) + "\n")
                kept += 1
    out.flush()
    print(f"[finenews_filter] kept {kept:,} articles; dropped {dict(dropped)}", file=sys.stderr)


if __name__ == "__main__":
    main()
