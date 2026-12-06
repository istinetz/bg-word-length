#!/usr/bin/env bash
# Web and forums (sources "web" and "forums") from FineWeb-2, Bulgarian (bul_Cyrl), read over HTTP
# range requests by pipeline/fineweb_sample.py (nothing large is stored):
#  * web:    560 row groups spread evenly over all 12 shards (~546k pages); forum-like pages are
#            routed to a side file instead (see is_forum in fineweb_sample.py).
#  * forums: those forum pages plus the forum pages of the 487 row groups richest in them (from the
#            URL scan, work/fineweb_scan.tsv.gz), ~60k extra pages, mostly bg-mamma.com.
# Usage: bash pipeline/count_fineweb.sh
set -uo pipefail
cd "$(dirname "$0")/.."
LEX=data/lexicon.tsv.gz
W=${WORKERS:-5}
URL="https://huggingface.co/datasets/HuggingFaceFW/fineweb-2"
[ -f work/fineweb_scan.tsv.gz ] || python -I pipeline/fineweb_sample.py scan --out work/fineweb_scan.tsv.gz || exit 1

python -I pipeline/fineweb_sample.py emit --web-rgs 560 --forums-out work/forums.jsonl.gz \
    --summary work/logs/fineweb_emit_web.json |
  python -I pipeline/bgcount.py - --fmt jsonl --source web --part fineweb --lexicon $LEX --workers $W \
    --meta "{\"url\":\"$URL\",\"desc\":\"FineWeb-2 Bulgarian (bul_Cyrl), evenly sampled row groups\",\"license\":\"ODC-By 1.0\"}" \
  || { echo "web count failed" >&2; exit 1; }

python -I pipeline/fineweb_sample.py emit --web-rgs 560 --only-extra --scan work/fineweb_scan.tsv.gz \
    --extra-forum-docs 60000 --forums-out work/forums_extra.jsonl.gz --summary work/logs/fineweb_emit_extra.json \
    > /dev/null || { echo "forum harvest failed" >&2; exit 1; }
python -I pipeline/bgcount.py work/forums.jsonl.gz work/forums_extra.jsonl.gz --fmt jsonl --source forums \
    --part fineweb_forums --lexicon $LEX --workers $W \
    --meta "{\"url\":\"$URL\",\"desc\":\"Forum and discussion pages from FineWeb-2 Bulgarian (bul_Cyrl), selected by URL (from the 560 evenly sampled row groups plus 487 extra row groups with the most forum pages)\",\"license\":\"ODC-By 1.0\"}" \
  && rm -f work/forums.jsonl.gz work/forums_extra.jsonl.gz
