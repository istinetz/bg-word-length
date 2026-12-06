#!/usr/bin/env bash
# News (source "news"), two parts families, summed by combine.py:
#  * finenews_<k>: ksolovev/fine-news on Hugging Face, bul_Cyrl (Common Crawl News, cleaned and
#    deduplicated, 2016-08..2026-04): 121 parquet files, ~1.29 GB. Downloaded in batches of at most
#    ~250 MB (files in month order), counted, deleted. Only the "text" column is counted (the title
#    is in metadata.title; most texts start with it anyway). pipeline/finenews_filter.py drops pages
#    from spam hosts (www.mexc.com: machine-translated crypto pages, up to 79% of some 2025 months),
#    and paragraphs of 30+ characters repeated word for word within a batch are counted once: site
#    footers, cookie and comment notices and sidebars sit inside many article texts.
#  * leipzig_<name>: Leipzig Corpora Collection news sentence files, streamed (no disk).
# Usage: bash pipeline/count_news.sh            (parts that already exist are skipped)
set -uo pipefail
cd "$(dirname "$0")/.."
LEX=data/lexicon.tsv.gz
W=${WORKERS:-5}
OUT=data/counts/news
D=work/news_src
mkdir -p $D $OUT

need_space() {  # wait until >= 1.2 GB free
  local av
  while :; do
    av=$(df -k . | awk 'NR==2{print $4}')
    [ "$av" -ge 1200000 ] && return 0
    echo "low disk ($av KB free), waiting" >&2; sleep 60
  done
}

fetch() {  # url size dest; resumes until the file has its listed size
  local tries=0 have
  while :; do
    have=$(stat -c %s "$3" 2>/dev/null || echo 0)
    [ "$have" = "$2" ] && return 0
    [ "$have" -gt "$2" ] && rm -f "$3"
    tries=$((tries + 1)); [ $tries -gt 30 ] && { echo "giving up on $1" >&2; return 1; }
    curl -sSL -C - --retry 5 --speed-limit 100000 --speed-time 30 -o "$3" "$1" || sleep 3
  done
}
export -f fetch

# ---- fine-news --------------------------------------------------------------------------------
REPO=ksolovev/fine-news
FN_URL="https://huggingface.co/datasets/$REPO"
FN_LIC="No dataset-wide text license: article text remains under publishers' copyright; INFINI-NEWS terms restrict bulk text to academic research (only aggregate counts used here)"
LIST=$D/files.txt   # "<batch> <url> <size> <month>"
if [ ! -s $LIST ]; then
  curl -sS "https://huggingface.co/api/datasets/$REPO/tree/main/data" | python -I -c "
import json, sys
for x in json.load(sys.stdin):
    if x['type'] == 'directory': print(x['path'])" | tr -d '\r' | sort > $D/months.txt
  while read -r m; do
    curl -sS "https://huggingface.co/api/datasets/$REPO/tree/main/$m/bul_Cyrl" | python -I -c "
import json, sys
try: items = json.load(sys.stdin)
except ValueError: items = []
for x in items if isinstance(items, list) else []:
    if x['type'] == 'file' and x['path'].endswith('.parquet'): print(x['path'], x['size'])"
  done < $D/months.txt | tr -d '\r' | sort | awk -v base="$FN_URL/resolve/main/" \
    'BEGIN{b=1; s=0} {if (s + $2 > 250e6) {b++; s=0} s += $2; split($1, a, "/"); print b, base $1, $2, a[2]}' > $LIST.tmp
  [ -s $LIST.tmp ] || { echo "could not list fine-news files" >&2; exit 1; }
  mv $LIST.tmp $LIST
fi
echo "fine-news: $(wc -l < $LIST) files, $(awk '{print $1}' $LIST | sort -u | wc -l) batches" >&2

for b in $(awk '{print $1}' $LIST | sort -nu); do
  part=finenews_$b
  [ -s $OUT/$part.json ] && { echo "skip $part" >&2; continue; }
  need_space
  awk -v b=$b '$1==b' $LIST > $D/batch.txt
  months=$(awk '{print $4}' $D/batch.txt | sort -u | sed -n '1p;$p' | paste -sd' ' | sed 's/ /../')
  nfiles=$(wc -l < $D/batch.txt)
  echo "[$(date +%T)] batch $b: $nfiles files, months $months" >&2
  awk -v d=$D '{n = split($2, a, "/"); print $2, $3, d "/" $4 "_" a[n]}' $D/batch.txt |
    xargs -P 4 -n 3 bash -c 'fetch "$0" "$1" "$2"' || { echo "download incomplete (batch $b)" >&2; exit 1; }
  python -I pipeline/finenews_filter.py $D/*.parquet | \
    python -I pipeline/bgcount.py - --fmt jsonl --field text --source news --part $part \
    --lexicon $LEX --workers $W --dedup-min-chars 30 \
    --meta "{\"url\":\"$FN_URL\",\"desc\":\"fine-news (Common Crawl News, cleaned and deduplicated), Bulgarian (bul_Cyrl), months $months, $nfiles parquet files (batch $b), spam hosts dropped, repeated paragraphs (30+ chars) counted once\",\"license\":\"$FN_LIC\"}"
  rc=$?
  rm -f $D/*.parquet
  [ $rc -eq 0 ] || { rm -f $OUT/$part.json $OUT/$part.tsv.gz; echo "bgcount failed on batch $b" >&2; exit 1; }
done
rm -rf $D

# ---- Leipzig ----------------------------------------------------------------------------------
# Each .tar.gz holds <name>-sentences.txt ("id<TAB>sentence"); one sentence = one document.
for n in bul_news_2019_1M bul_news_2020_1M bul_news_2022_1M bul_newscrawl_2011_1M bul_newscrawl_2015_1M bul_newscrawl_2017_1M; do
  part=leipzig_$n
  [ -s $OUT/$part.json ] && { echo "skip $part" >&2; continue; }
  URL=https://downloads.wortschatz-leipzig.de/corpora/$n.tar.gz
  curl -sSfL --retry 5 "$URL" | tar -xzO --wildcards '*sentences.txt' | python -I pipeline/bgcount.py - --fmt tsvcol --col 1 \
    --source news --part $part --lexicon $LEX --workers $W \
    --meta "{\"url\":\"$URL\",\"desc\":\"Leipzig Corpora Collection $n (Bulgarian news sentences, 1M sentences)\",\"license\":\"CC BY 4.0\"}"
  st=("${PIPESTATUS[@]}")
  if [ "${st[0]}" -ne 0 ] || [ "${st[1]}" -ne 0 ] || [ "${st[2]}" -ne 0 ]; then
    echo "failed on $n (curl/tar/bgcount exit ${st[*]}); removing the partial part" >&2
    rm -f $OUT/$part.json $OUT/$part.tsv.gz; exit 1
  fi
done
