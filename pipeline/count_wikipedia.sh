#!/usr/bin/env bash
# Bulgarian Wikipedia, 2026-10-01 snapshot as parquet (omarkamali/wikipedia-monthly): 63 files, ~600 MB.
# (The Wikimedia CirrusSearch bz2 dump is newer, but decompressing it is single-threaded and slow.)
# Hugging Face transfers sometimes end early, so each file is resumed until it has its listed size.
set -uo pipefail
cd "$(dirname "$0")/.."
LEX=data/lexicon.tsv.gz
W=${WORKERS:-5}
API="https://huggingface.co/api/datasets/omarkamali/wikipedia-monthly/tree/main/20261001/bg/train"
BASE="https://huggingface.co/datasets/omarkamali/wikipedia-monthly/resolve/main/20261001/bg/train"
D=work/wikipedia_src
mkdir -p $D
curl -sS "$API" | python -I -c "import json,sys; [print(x['path'].split('/')[-1], x['size']) for x in json.load(sys.stdin) if x['path'].endswith('.parquet')]" | tr -d '\r' > $D/sizes.txt
[ -s $D/sizes.txt ] || { echo "could not list files" >&2; exit 1; }

fetch() {  # name size
  local f="$D/$1" tries=0 have
  while :; do
    have=$(stat -c %s "$f" 2>/dev/null || echo 0)
    [ "$have" = "$2" ] && return 0
    [ "$have" -gt "$2" ] && rm -f "$f"
    tries=$((tries + 1)); [ $tries -gt 30 ] && { echo "giving up on $1" >&2; return 1; }
    curl -sSL -C - --retry 5 -o "$f" "$BASE/$1" || sleep 3
  done
}
export -f fetch; export D BASE
xargs -P 6 -n 2 bash -c 'fetch "$0" "$1"' < $D/sizes.txt || { echo "download incomplete" >&2; exit 1; }

python -I pipeline/bgcount.py $D/*.parquet --fmt parquet --field text \
  --source wikipedia --lexicon $LEX --workers $W \
  --meta '{"url":"https://huggingface.co/datasets/omarkamali/wikipedia-monthly","desc":"Bulgarian Wikipedia, 2026-10-01 snapshot (311,783 articles)","license":"CC BY-SA 4.0"}' \
  && rm -rf $D
