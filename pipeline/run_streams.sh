#!/usr/bin/env bash
# Streams the three sources that need no disk: Wikipedia, OpenSubtitles, ParlaMint-BG.
# Usage: bash pipeline/run_streams.sh wikipedia|subtitles|parliament
set -euo pipefail
cd "$(dirname "$0")/.."
LEX=data/lexicon.tsv.gz
W=${WORKERS:-4}
case "$1" in
  wikipedia)
    bash pipeline/count_wikipedia.sh ;;
  subtitles)
    URL="https://object.pouta.csc.fi/OPUS-OpenSubtitles/v2024/mono/bg.txt.gz"
    curl -sSL --retry 5 "$URL" | gzip -dc | python -I pipeline/bgcount.py - --fmt lines \
      --source subtitles --lexicon $LEX --workers $W \
      --meta "{\"url\":\"$URL\",\"desc\":\"OpenSubtitles v2024 (OPUS), Bulgarian monolingual\",\"license\":\"OPUS / opensubtitles.org terms\"}" ;;
  parliament)
    URL="https://www.clarin.si/repository/xmlui/bitstream/handle/11356/2004/ParlaMint-BG.tgz"
    curl -sSL --retry 5 "$URL" | tar -xzO --no-recursion --wildcards '*/ParlaMint-BG_*[0-9].txt' | python -I pipeline/bgcount.py - --fmt tsvcol --col 1 \
      --source parliament --lexicon $LEX --workers $W \
      --meta "{\"url\":\"$URL\",\"desc\":\"ParlaMint-BG 5.0, plenary debates of the National Assembly 2014-2022\",\"license\":\"CC BY 4.0\"}" ;;
esac
