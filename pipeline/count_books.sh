#!/usr/bin/env bash
# Books (source "books"): petkopetkov/chitanka on Hugging Face, Bulgarian fiction from chitanka.info.
# Rows are single paragraphs, shuffled, with no book/title id (only a "text" column).
# All 6 parquet files (train x4, test, validation; ~1.03 GB) are counted in ONE bgcount run so that
# the exact paragraph de-duplication (--dedup-min-chars 60) spans all of them: some books/paragraphs
# occur many times (e.g. a paragraph with "нерадиоактивни" repeated ~1,500 times per shard).
# On success the per-shard parts of the earlier, non-deduplicated run are removed.
# Needs ~1.1 GB of free disk while it runs. Usage: bash pipeline/count_books.sh
set -uo pipefail
cd "$(dirname "$0")/.."
LEX=data/lexicon.tsv.gz
W=${WORKERS:-5}
REPO=petkopetkov/chitanka
BASE="https://huggingface.co/datasets/$REPO/resolve/main/data"
D=work/books_src
mkdir -p $D
curl -sS "https://huggingface.co/api/datasets/$REPO/tree/main/data" | python -I -c "
import json, sys
[print(x['path'].split('/')[-1], x['size']) for x in json.load(sys.stdin) if x['path'].endswith('.parquet')]" | tr -d '\r' > $D/sizes.txt
[ "$(wc -l < $D/sizes.txt)" -eq 6 ] || { echo "expected 6 parquet files, got: $(cat $D/sizes.txt)" >&2; exit 1; }

fetch() {  # name size; resumes until the file has its listed size
  local f="$D/$1" tries=0 have
  while :; do
    have=$(stat -c %s "$f" 2>/dev/null || echo 0)
    [ "$have" = "$2" ] && return 0
    [ "$have" -gt "$2" ] && rm -f "$f"
    tries=$((tries + 1)); [ $tries -gt 30 ] && { echo "giving up on $1" >&2; return 1; }
    # A stalled connection (under 100 KB/s for 30 s) is dropped and resumed on a fresh one.
    curl -sSL -C - --retry 5 --speed-limit 100000 --speed-time 30 -o "$f" "$BASE/$1" || sleep 3
  done
}
export -f fetch; export D BASE
xargs -P 3 -n 2 bash -c 'fetch "$0" "$1"' < $D/sizes.txt || { echo "download incomplete" >&2; exit 1; }

python -I pipeline/bgcount.py $D/*.parquet --fmt parquet --field text --source books --part chitanka \
  --lexicon $LEX --workers $W --dedup-min-chars 60 \
  --meta '{"url":"https://huggingface.co/datasets/petkopetkov/chitanka","desc":"Chitanka (chitanka.info) Bulgarian fiction, one row per paragraph, all 6 HF parquet files (train x4, test, validation) in one run with exact paragraph de-duplication (>=60 chars)","license":"Apache-2.0 (as declared on the HF dataset card)"}' \
  && rm -rf $D && rm -f data/counts/books/chitanka_*.json data/counts/books/chitanka_*.tsv.gz
