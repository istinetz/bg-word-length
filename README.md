# Bulgarian words too long, or too short, for how common they are

A Bulgarian counterpart of [shivers.dev/charts/word-length](https://shivers.dev/charts/word-length):
every Bulgarian word form used at least 0.01 times per million words, placed by its frequency (x, log scale)
and its length (y), with the average length of words used about as often drawn as a line. Words far above
the line are "too long" for how common they are; far below, "too short".

**To view it:** open `site/index.html` in a browser. It is one self-contained file (data, fonts, code),
so it works straight from disk, offline. Bulgarian by default; the footer has a link to the English version.

## How it was made

1. **Word list** (`pipeline/lexicon/`): the morphological dictionary of rechnik.chitanka.info ("Речко",
   built on bgOffice data): 108,695 headwords, 1.1 million inflected forms, each linked to its headword.
   Proper nouns, multi-word and hyphenated forms are dropped. `data/lexicon_supplement.tsv` adds 1,172
   hand-reviewed forms the 2013 dictionary lacks (ковид, подкаст, елате, братко, ...).
   `build_article_map.py` maps each definite form to its form without the article, from the
   dictionary's own form labels (`data/article_map.tsv.gz`): 452,511 forms; strings that are also
   an ordinary form (жените, моя) are left alone.
2. **Corpus**: seven sources, each counted separately by the same cleaner/tokenizer, `pipeline/bgcount.py`
   (read its docstring for every rule): OpenSubtitles 2024, Chitanka fiction, fine-news + Leipzig news,
   an even sample of FineWeb-2 web pages, Bulgarian Wikipedia (2026-10), FineWeb-2 forum pages and the
   ParlaMint-BG parliament transcripts. Nothing is stored except per-source token counts (`data/counts/`).
3. **Combine** (`pipeline/combine.py`): per-source rates per million, blended by a trimmed mean (each
   word's highest source dropped; books and forums weighted 1.4, news and parliament 0.7), filtered to dictionary forms, with article forms folded into the form without the article (къщата -> къща), rounded to centibel steps; the average
   line, familiarity tiers and inflection flags; QA reports in `data/qa/`. Output: `data/chart.json`.
   The 382 shortest rare words were read in context (`pipeline/kwic.py` pulls random examples of each
   word from every source exactly as they were counted; `pipeline/kwic_review.py` builds review
   packets). The verdicts are in `data/word_review.tsv`; the 67 words whose counted uses were mostly
   names, brands, abbreviations, typos, word fragments or foreign text are excluded.
4. **Page** (`site/src/`, built by `pipeline/build_site.py`): the original chart's code and design, with
   Bulgarian/English strings (`i18n.js`), Cyrillic support, Latin-to-Cyrillic search, inline fonts
   (Nunito Sans and Source Serif 4, OFL), and speed-ups for ~170k dots.

## Rebuilding

Everything streams; peak disk use is under 1 GB.

```sh
python -I pipeline/lexicon/build_lexicon.py                 # data/lexicon.tsv.gz
python -I pipeline/lexicon/build_article_map.py             # data/article_map.tsv.gz
bash pipeline/run_streams.sh subtitles                      # data/counts/subtitles
bash pipeline/run_streams.sh parliament                     # data/counts/parliament
bash pipeline/count_wikipedia.sh                            # data/counts/wikipedia
bash pipeline/count_news.sh                                 # data/counts/news
bash pipeline/count_books.sh                                # data/counts/books
bash pipeline/count_fineweb.sh                              # data/counts/web, data/counts/forums
python -I pipeline/combine.py                               # data/chart.json, data/qa/
python -I pipeline/build_site.py data/chart.json -o site/index.html
```

## Licenses and credits

The chart's design and drawing code (`site/src/app.js`, `site/src/style.css`, `site/src/template.html`)
are adapted from [shivers.dev/charts/word-length](https://shivers.dev/charts/word-length) by
[@thinkingshivers](https://x.com/thinkingshivers); that code and design belong to its author, who states
no license for them, and they are not covered by any license of this repository. They will be taken
down on request. Everything else (the Bulgarian corpus pipeline, cleaning, review and data) is this
project's own. Word data: bgOffice (GPL).
Corpora: OpenSubtitles via OPUS; Wikipedia (CC BY-SA 4.0); FineWeb-2 (ODC-By 1.0); Leipzig Corpora
Collection (CC BY); ParlaMint-BG (CC BY 4.0); fine-news; Chitanka texts via a Hugging Face dataset (used
only for counting; no text is redistributed). Fonts: Nunito Sans, Source Serif 4 (SIL OFL).
