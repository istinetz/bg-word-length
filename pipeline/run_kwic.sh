#!/usr/bin/env bash
# Contexts for the words in work/kwic/targets.txt, per source, via pipeline/kwic.py (same filters
# and tokenizer as the counts). Usage: bash pipeline/run_kwic.sh <source>   -> work/kwic/<source>.tsv
#   subtitles | parliament | news (Leipzig news, streamed) | web | forums | books | wikipedia
# books and wikipedia download their parquet files (~1 GB, ~0.6 GB) and delete them afterwards.
set -uo pipefail
cd "$(dirname "$0")/.."
LEX=data/lexicon.tsv.gz
K=${K:-40}
T=work/kwic/targets.txt
KW="python -I pipeline/kwic.py --words $T --lexicon $LEX --k $K"
case "$1" in
  subtitles)
    curl -sSL --retry 5 "https://object.pouta.csc.fi/OPUS-OpenSubtitles/v2024/mono/bg.txt.gz" | gzip -dc |
      $KW - --fmt lines --workers 8 --out work/kwic/subtitles.tsv ;;
  parliament)
    curl -sSL --retry 5 "https://www.clarin.si/repository/xmlui/bitstream/handle/11356/2004/ParlaMint-BG.tgz" |
      tar -xzO --no-recursion --wildcards '*/ParlaMint-BG_*[0-9].txt' |
      $KW - --fmt tsvcol --col 1 --workers 3 --out work/kwic/parliament.tsv ;;
  news)
    for n in bul_news_2019_1M bul_news_2020_1M bul_news_2022_1M bul_newscrawl_2011_1M bul_newscrawl_2015_1M bul_newscrawl_2017_1M; do
      curl -sSL --retry 5 "https://downloads.wortschatz-leipzig.de/corpora/$n.tar.gz" | tar -xzO --wildcards '*-sentences.txt'
    done | $KW - --fmt tsvcol --col 1 --workers 3 --out work/kwic/news.tsv ;;
  web)   # the same 560 evenly spaced FineWeb-2 row groups as the counts; forum pages go to a side file
    python -I pipeline/fineweb_sample.py emit --web-rgs 560 --forums-out work/kwic/forums_web.jsonl.gz |
      $KW - --fmt jsonl --workers 3 --out work/kwic/web.tsv ;;
  forums)  # the extra forum row groups (as for the counts), then the forum pages from the web sample
    python -I pipeline/fineweb_sample.py emit --web-rgs 560 --only-extra --scan work/fineweb_scan.tsv.gz \
      --extra-forum-docs 60000 --forums-out work/kwic/forums_extra.jsonl.gz > /dev/null &&
    $KW work/kwic/forums_extra.jsonl.gz $( [ -f work/kwic/forums_web.jsonl.gz ] && echo work/kwic/forums_web.jsonl.gz ) \
      --fmt jsonl --workers 3 --out work/kwic/forums.tsv ;;
  books|wikipedia)
    if [ "$1" = books ]; then
      REPO=petkopetkov/chitanka; API="https://huggingface.co/api/datasets/$REPO/tree/main/data"
      BASE="https://huggingface.co/datasets/$REPO/resolve/main/data"; EXTRA="--dedup-min-chars 60"
    else
      API="https://huggingface.co/api/datasets/omarkamali/wikipedia-monthly/tree/main/20261001/bg/train"
      BASE="https://huggingface.co/datasets/omarkamali/wikipedia-monthly/resolve/main/20261001/bg/train"; EXTRA=""
    fi
    D=work/kwic/src_$1; mkdir -p $D
    curl -sS "$API" | python -I -c "import json,sys; [print(x['path'].split('/')[-1], x['size']) for x in json.load(sys.stdin) if x['path'].endswith('.parquet')]" | tr -d '\r' > $D/sizes.txt
    fetch() {
      local f="$D/$1" tries=0 have
      while :; do
        have=$(stat -c %s "$f" 2>/dev/null || echo 0)
        [ "$have" = "$2" ] && return 0
        [ "$have" -gt "$2" ] && rm -f "$f"
        tries=$((tries + 1)); [ $tries -gt 30 ] && { echo "giving up on $1" >&2; return 1; }
        curl -sSL -C - --retry 5 --speed-limit 100000 --speed-time 30 -o "$f" "$BASE/$1" || sleep 3
      done
    }
    export -f fetch; export D BASE
    xargs -P 4 -n 2 bash -c 'fetch "$0" "$1"' < $D/sizes.txt || { echo "download incomplete" >&2; exit 1; }
    $KW $D/*.parquet --fmt parquet --field text $EXTRA --workers 5 --out work/kwic/$1.tsv
    rc=$?; rm -rf $D; exit $rc ;;
  *) echo "unknown source $1" >&2; exit 2 ;;
esac
