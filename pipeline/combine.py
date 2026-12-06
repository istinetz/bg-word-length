"""Combine per-source counts into the chart's data (data/chart.json) plus QA reports (data/qa/).

Steps
  1. Per source: a word's count = lowercase uses + capitalized uses at the start of a sentence.
     Capitalized uses in mid-sentence (names: "Стара" in "Стара Загора", "Роза", "Мира") are not
     counted, nor are ALL-CAPS uses (acronyms collide with words: ГЕРБ, БАН, ВОЛЯ; for ordinary
     words caps are under 1% of uses). Sentence-start capitals are reduced by the share a name
     spelled the same would contribute: q x the mid-sentence capitals, where q is the source's
     typical ratio of sentence-start to mid-sentence capitals for pure names (words outside the
     dictionary that are almost never lowercase), and never more than the older rule allowed
     (scaled by 2*l/(l+M) when mid-sentence capitals M outnumber lowercase uses l).
     Abbreviation uses are not counted: for words on the ABBREV_WORDS list ("с." = село, "в." =
     век, "ал." = алинея, ...), and for any word that is followed by a full stop and then a
     continuing sentence (lowercase, digit, bracket: "уд./мин", "дем. зона", "(пис.)") far more
     often than ordinary words are in that source, every use directly followed by "." is dropped.
     Article forms are folded into the form without the article (data/article_map.tsv.gz, built
     by pipeline/lexicon/build_article_map.py from the dictionary's form labels): "къщата" counts
     as "къща", "ветеринарномедицинската" as "ветеринарномедицинска", since Bulgarian writes as a
     suffix the article English writes as "the". Strings that are also an ordinary form ("моя",
     "абата") keep their own counts.
     A source vouches for a word only with at least --min-count (2) counted uses; a single
     occurrence (often a typo) counts as none.
  2. Per source: per-million rate = count / the source's Cyrillic word tokens * 1e6.
  3. A word's frequency = a trimmed mean of its rates over the sources: the single highest rate
     is dropped and the rest averaged (a source where it never appears contributes 0), so no one
     genre can inflate a word on its own ("уважаеми" in parliament, "село" in Wikipedia). The
     average is weighted per source (--weights): news and parliament 0.7, books and forums 1.4,
     the rest 1, to lean the chart toward everyday and literary language over official prose.
  4. Kept: forms in the Bulgarian lexicon (lowercase Bulgarian letters only, no hyphen) with a
     frequency of at least 0.01 per million, seen in at least 2 sources. Excluded: the short words
     whose counted uses, read in context (pipeline/kwic.py, data/word_review.tsv), turned out to be
     mostly something else (names, brands, abbreviations, typos, word fragments, foreign text).
  5. Frequencies are rounded to steps of 0.01 in log10 (about 2.3% apart), as wordfreq does.
  6. The line: at each step, the weighted mean length of the nearest words (a window of at least
     25 words, tricube weights), forced never to rise as words get more common (isotonic
     regression), then lightly smoothed.
  7. Familiarity tiers: lemmas ranked by the summed frequency of all their forms; a form's tier is
     the best tier of its lemmas. Inflected = the form is not the headword of any of its lemmas.
"""
from __future__ import annotations

import argparse
import glob
import gzip
import json
import math
import os
import sys
from collections import defaultdict

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BG = set("абвгдежзийклмнопрстуфхцчшщъьюя")
# The only one-letter words: the dictionary also lists letter names (т, ц, ш, ь), which in text
# are almost always initials or abbreviations ("т.е.").
ONE_LETTER = set("авеиосуя")

# Words whose uses directly before a full stop are (almost always) abbreviations, so those uses
# are not counted: "с." = село, "в." = век, "о." = остров, "ал." = алинея, "ген." = генерал...
# Picked by inspecting the share of uses followed by "." per source (data/qa/dot_ratio.tsv) and a
# manual audit; words that genuinely end sentences ("да.", "ни.", "им.", "но...") are not here.
ABBREV_WORDS = set("с в о ал ген тел ок мин сек гл бул кв обл общ св проф доц акад инж арх стр изд бр рис табл зам "
                   "пред лв хил млн млрд км кг см мм чл т ч г р п м н ср вж нар ет вх ап бл пл ул гр др сл хр вм "
                   "напр прибл кап полк лейт адм бел яз ар кат куб рус дек спец ас тир кол свещ".split())

# Dictionary entries that in running text are almost always fragments, dialect, archaic spellings
# or foreign words rather than uses of the entry (audit of the shortest, rarest words).
EXCLUDE = set("еш их щя ся га во ле ду ем ки ри ши хи чан юда лан киа диз".split())
# Forms the dictionary wrongly lists as headwords of their own (so they'd show in the lists).
NOT_HEADWORDS = set("истинската състои дал бие".split())
# Capitalized mid-sentence for religious reasons, not because they are names of something else.
CAPITALIZED_COMMON = set("бог бога богу господ господа господи боже сатана".split())
# Subtitle credit lines ("Превод: ...", "Субтитри: ...") are boilerplate, not language.
SUBTITLE_CREDITS = set("превод преводът субтитри субтитрите синхронизация синхронизирано редакция корекция "
                       "тайминг".split())

# How each source is described in the methodology (name, note, link), in both languages.
SOURCE_INFO = {
    "subtitles": dict(name_bg="Субтитри на филми и сериали", name_en="Film and TV subtitles",
                      note_bg="OpenSubtitles 2024 от OPUS", note_en="OpenSubtitles 2024, via OPUS",
                      url="https://opus.nlpl.eu/OpenSubtitles/corpus/version/OpenSubtitles"),
    "books": dict(name_bg="Книги", name_en="Books",
                  note_bg="художествена литература от „Моята библиотека“, chitanka.info, без повторените абзаци",
                  note_en="fiction from chitanka.info, repeated paragraphs removed",
                  url="https://huggingface.co/datasets/petkopetkov/chitanka"),
    "news": dict(name_bg="Новини", name_en="News",
                 note_bg="български новинарски сайтове 2016–2026 от fine-news, извадка от CC-News, и новинарските корпуси на Лайпцигския университет",
                 note_en="Bulgarian news sites 2016–2026 from fine-news, a CC-News subset, and the Leipzig news corpora",
                 url="https://huggingface.co/datasets/ksolovev/fine-news"),
    "web": dict(name_bg="Уеб страници", name_en="Web pages",
                note_bg="равномерна извадка от FineWeb-2", note_en="sampled evenly from FineWeb-2",
                url="https://huggingface.co/datasets/HuggingFaceFW/fineweb-2"),
    "wikipedia": dict(name_bg="Уикипедия", name_en="Wikipedia",
                      note_bg="версията от 1 октомври 2026 г.", note_en="the 1 October 2026 snapshot",
                      url="https://bg.wikipedia.org/"),
    "forums": dict(name_bg="Форуми", name_en="Forums",
                   note_bg="форумни и дискусионни страници от FineWeb-2, избрани по адреса им, предимно BG-Mamma",
                   note_en="forum and discussion pages from FineWeb-2, picked by their address, mostly BG-Mamma",
                   url="https://huggingface.co/datasets/HuggingFaceFW/fineweb-2"),
    "parliament": dict(name_bg="Стенограми на Народното събрание", name_en="Parliament transcripts",
                       note_bg="ParlaMint-BG, 2014–2022", note_en="ParlaMint-BG, 2014–2022",
                       url="https://www.clarin.si/repository/xmlui/handle/11356/2004"),
}
SOURCE_ORDER = ["subtitles", "books", "news", "web", "wikipedia", "forums", "parliament"]


def load_lexicon(path, supplement=None):
    forms = defaultdict(list)          # form -> [(lemma, pos, is_base)]
    def read(f):
        header = next(f).rstrip("\n").split("\t")
        ix = {k: header.index(k) for k in ("form", "lemma", "pos", "is_base")}
        n = 0
        for line in f:
            if not line.strip() or line.startswith("#"):
                continue
            p = line.rstrip("\n").split("\t")
            row = (p[ix["lemma"]], p[ix["pos"]], p[ix["is_base"]] == "1")
            if row not in forms[p[ix["form"]]]:
                forms[p[ix["form"]]].append(row); n += 1
        return n
    with gzip.open(path, "rt", encoding="utf-8") as f:
        read(f)
    added = 0
    if supplement and os.path.exists(supplement):
        with open(supplement, encoding="utf-8") as f:
            added = read(f)
    return forms, added


def load_source(sdir):
    counts, tokens, infos = {}, 0, []
    for js in sorted(glob.glob(os.path.join(sdir, "*.json"))):
        info = json.load(open(js, encoding="utf-8"))
        tsv = js[:-5] + ".tsv.gz"
        if not os.path.exists(tsv):
            continue
        infos.append(info)
        tokens += info.get("tokens", 0)
        with gzip.open(tsv, "rt", encoding="utf-8") as f:
            next(f)
            for line in f:
                p = line.rstrip("\n").split("\t")
                vals = [int(x) for x in p[1:7]] + [0] * (7 - len(p))
                v = counts.get(p[0])
                if v is None:
                    counts[p[0]] = vals
                else:
                    for k in range(6):
                        v[k] += vals[k]
    return counts, tokens, infos


def word_ok(w):
    return bool(w) and all(c in BG for c in w) and (len(w) > 1 or w in ONE_LETTER)


def tricube(u):
    u = np.clip(np.abs(u), 0, 1)
    return (1 - u ** 3) ** 3


def pav_nonincreasing(y, w):
    """Weighted isotonic regression, non-increasing in index order."""
    vals, wts, lens = [], [], []
    for yi, wi in zip(y, w):
        vals.append(yi); wts.append(wi); lens.append(1)
        while len(vals) > 1 and vals[-2] < vals[-1]:
            v = (vals[-2] * wts[-2] + vals[-1] * wts[-1]) / (wts[-2] + wts[-1])
            wts[-2] += wts[-1]; lens[-2] += lens[-1]; vals[-2] = v
            vals.pop(); wts.pop(); lens.pop()
    out = []
    for v, n in zip(vals, lens):
        out += [v] * n
    return np.array(out)


def average_line(cb_steps, step_counts, step_len_sums, min_words=25, grid_n=240, smooth_sd=0.1):
    """cb_steps ascending (centibels). Returns per-step line values and a smoothed grid."""
    x = np.asarray(cb_steps) / 100.0
    c = np.asarray(step_counts, float)
    s = np.asarray(step_len_sums, float)
    raw = np.empty(len(x))
    for k, xk in enumerate(x):
        # Grow the window over steps by distance until it holds at least min_words words.
        d = np.abs(x - xk)
        order = np.argsort(d, kind="stable")
        cum = np.cumsum(c[order])
        j = int(np.searchsorted(cum, min_words))
        j = min(j, len(order) - 1)
        r = d[order[j]]
        # Include every step at that distance; weight toward the closest.
        rr = r * 1.25 + 0.005
        wt = tricube(d / rr) * (d <= rr)
        raw[k] = (wt * s).sum() / (wt * c).sum()
    # Never rises as words get more common: non-increasing in x.
    iso = pav_nonincreasing(raw, c)
    gx = np.linspace(x[0], x[-1], grid_n)
    gy = np.interp(gx, x, iso)
    # Light smoothing (Gaussian in log-frequency, edge-padded so the ends stay put and it stays monotone).
    step = gx[1] - gx[0]
    half = int(math.ceil(3 * smooth_sd / step))
    kern = np.exp(-0.5 * ((np.arange(-half, half + 1) * step) / smooth_sd) ** 2)
    kern /= kern.sum()
    pad = np.concatenate([np.full(half, gy[0]), gy, np.full(half, gy[-1])])
    gy_s = np.convolve(pad, kern, mode="valid")
    line_steps = np.interp(x, gx, gy_s)
    return raw, iso, gx, gy_s, line_steps


def main():
    sys.stdout.reconfigure(encoding="utf-8")       # the log prints Cyrillic words
    ap = argparse.ArgumentParser()
    ap.add_argument("--counts", default=os.path.join(ROOT, "data", "counts"))
    ap.add_argument("--lexicon", default=os.path.join(ROOT, "data", "lexicon.tsv.gz"))
    ap.add_argument("--supplement", default=os.path.join(ROOT, "data", "lexicon_supplement.tsv"),
                    help="curated forms missing from the dictionary (same columns)")
    ap.add_argument("--trim", type=int, default=1, help="highest source rates dropped per word")
    ap.add_argument("--weights", default="news=0.7,parliament=0.7,books=1.4,forums=1.4",
                    help="per-source weights in the trimmed mean (others 1)")
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "chart.json"))
    ap.add_argument("--qa", default=os.path.join(ROOT, "data", "qa"))
    ap.add_argument("--min-rate", type=float, default=0.01)
    ap.add_argument("--min-sources", type=int, default=2)
    ap.add_argument("--min-count", type=float, default=2, help="counted uses a source needs to vouch for a word")
    ap.add_argument("--article-map", default=os.path.join(ROOT, "data", "article_map.tsv.gz"),
                    help="article forms folded into their article-free forms ('' to keep them apart)")
    ap.add_argument("--review", default=os.path.join(ROOT, "data", "word_review.tsv"),
                    help="words read in context; decision=exclude rows are left out")
    ap.add_argument("--sources", default="", help="comma list to restrict (default: all dirs)")
    ap.add_argument("--tiers", default="10000,20000,40000", help="lemma-rank cut-offs for tiers 0..n")
    ap.add_argument("--default-words", default="средностатистически,местопрестъпление,изключително,благодаря,живот,ад,еж,мех,куб,електрокардиограма,разпространение")
    args = ap.parse_args()
    os.makedirs(args.qa, exist_ok=True)

    lex, supp_added = load_lexicon(args.lexicon, args.supplement)
    print(f"lexicon: {len(lex):,} forms ({supp_added} rows from the supplement)")
    abbrev = ABBREV_WORDS
    excluded = set(EXCLUDE)
    reviewed = 0
    if args.review and os.path.exists(args.review):
        with open(args.review, encoding="utf-8") as f:
            hdr = next(f).rstrip("\n").split("\t")
            for line in f:
                r = dict(zip(hdr, line.rstrip("\n").split("\t")))
                reviewed += 1
                if r.get("decision") == "exclude":
                    excluded.add(r["word"])
    print(f"excluded words: {len(excluded)} ({reviewed} reviewed in context)")
    # Definite forms ("къщата", "ветеринарномедицинската") count toward the form without the
    # article ("къща", ...): Bulgarian writes the article as a suffix where English writes "the".
    amap = {}
    if args.article_map and os.path.exists(args.article_map):
        with gzip.open(args.article_map, "rt", encoding="utf-8") as f:
            next(f)
            for line in f:
                p = line.rstrip("\n").split("\t")
                amap[p[0]] = p[1]
    print(f"article forms to fold: {len(amap):,}")
    folded_forms = set()

    sids = [s for s in sorted(os.listdir(args.counts)) if os.path.isdir(os.path.join(args.counts, s))]
    if args.sources:
        sids = [s for s in sids if s in args.sources.split(",")]
    sources, rates = [], {}
    all_words = set()
    oov = defaultdict(float)
    dot_stats = defaultdict(lambda: np.zeros(2))
    for sid in sids:
        counts, tokens, infos = load_source(os.path.join(args.counts, sid))
        if not tokens:
            continue
        r = {}
        # q: sentence-start capitals per mid-sentence capital for pure names in this source.
        nm = [v[1] / v[2] for w, v in counts.items()
              if v[2] >= 30 and v[0] <= 0.02 * v[2] and w not in lex and word_ok(w)]
        q = float(np.median(nm)) if nm else 0.1
        # b: share of an ordinary word's dotted uses followed by a continuing sentence (untidy
        # writing); a word far above it is being used as an abbreviation.
        bb = [v[5] / v[4] for w, v in counts.items()
              if v[0] >= 500 and v[4] >= 50 and len(w) >= 3 and w in lex and w not in abbrev]
        b = float(np.median(bb)) if bb else 0.0
        abbr_cut = max(0.3, 3 * b)
        auto_abbr = []
        acc, moved, kept_n = defaultdict(float), 0.0, 0.0
        for w, v in counts.items():
            low, ini, mid = v[0], v[1], v[2]
            # Sentence-initial capitals mix the word with a name spelled the same ("Франк",
            # "Оскар", "Ева"). Mid-sentence, the name is capitalized and the word is not, so the
            # name shows there: sentence starts lose the share such a name would bring (q x its
            # mid-sentence capitals), and while mid-sentence capitals outnumber lowercase uses
            # they are also scaled down, to nothing for a word only ever seen as a name.
            if w not in CAPITALIZED_COMMON:
                cap = ini * 2 * low / (low + mid) if mid > low else ini
                ini = min(cap, max(0.0, ini - q * mid))
            if sid == "subtitles" and w in SUBTITLE_CREDITS:
                ini = 0
            n = low + ini
            dot, dotc = v[4], v[5]
            if w in abbrev:
                n -= dot
            elif dot >= 3 and dotc > abbr_cut * dot:
                n -= dot
                if w in lex:
                    auto_abbr.append((dot, w))
            if len(w) <= 6 and w in lex:
                dot_stats[w] += (v[4], v[0])
            if w in lex and word_ok(w) and w not in excluded:
                t = amap.get(w, w)
                if t in excluded or n <= 0:
                    continue
                acc[t] += n
                if t != w:
                    moved += n
                    folded_forms.add(w)
                kept_n += n
            elif n >= args.min_count and word_ok(w) and "-" not in w:
                oov[w] += n / tokens * 1e6
        r = {w: n / tokens * 1e6 for w, n in acc.items() if n >= args.min_count}
        print(f"  {sid}: {moved / max(kept_n, 1):.1%} of counted uses are article forms, folded")
        rates[sid] = r
        all_words |= r.keys()
        info = SOURCE_INFO.get(sid, dict(name_bg=sid, name_en=sid, url=""))
        auto_abbr.sort(reverse=True)
        print(f"  {sid}: q={q:.3f} (from {len(nm)} names), dot-continue baseline b={b:.3f}; "
              f"auto-abbreviations: {' '.join(w for _, w in auto_abbr[:30])}")
        sources.append({"id": sid, **info, "tokens": int(tokens), "parts": len(infos),
                        "nameStartRatio": round(q, 4), "dotContBaseline": round(b, 4),
                        "licenses": sorted({i.get("license", "") for i in infos} - {""})})
        print(f"{sid}: {tokens:,} tokens, {len(r):,} lexicon forms")
    sources.sort(key=lambda x: SOURCE_ORDER.index(x["id"]) if x["id"] in SOURCE_ORDER else 99)
    S = len(sources)
    sid_list = [s["id"] for s in sources]

    weights = {s: 1.0 for s in sid_list}
    for kv in filter(None, args.weights.split(",")):
        k_, v_ = kv.split("="); weights[k_.strip()] = float(v_)
    for src in sources:
        src["weight"] = weights[src["id"]]
    words, freqs, nsrc = [], [], []
    for w in all_words:
        pairs = sorted((rates[s].get(w, 0.0), weights[s]) for s in sid_list)
        kept = pairs[:S - args.trim] if S > args.trim + 1 else pairs
        m = sum(r * wt for r, wt in kept) / sum(wt for _, wt in kept)
        k = sum(1 for r, _ in pairs if r > 0)
        if m >= args.min_rate * 0.9999 and k >= min(args.min_sources, S):
            words.append(w); freqs.append(m); nsrc.append(k)
    freqs = np.array(freqs)
    cb = np.round(100 * np.log10(freqs)).astype(int)
    keep = cb >= round(100 * math.log10(args.min_rate))
    words = [w for w, k in zip(words, keep) if k]; freqs = freqs[keep]; cb = cb[keep]
    order = sorted(range(len(words)), key=lambda i: (-cb[i], -freqs[i], words[i]))
    words = [words[i] for i in order]; freqs = freqs[order]; cb = cb[order]
    N = len(words)
    lens = np.array([len(w) for w in words])
    print(f"chart words: {N:,}")

    # Steps (descending), counts, length sums.
    steps, counts, lsum = [], [], []
    for w, c, L in zip(words, cb, lens):
        if not steps or steps[-1] != c:
            steps.append(int(c)); counts.append(0); lsum.append(0)
        counts[-1] += 1; lsum[-1] += int(L)
    asc = slice(None, None, -1)
    raw, iso, gx, gy, line_asc = average_line(steps[asc], counts[asc], lsum[asc])
    line = line_asc[asc]

    # Familiarity tiers from lemma frequency.
    lemma_f = defaultdict(float)
    for w, f in zip(words, freqs):
        for lemma, _, _ in lex[w]:
            lemma_f[lemma] += f
    lemma_rank = {l: k for k, (l, _) in enumerate(sorted(lemma_f.items(), key=lambda kv: -kv[1]))}
    cuts = [int(x) for x in args.tiers.split(",")]
    def tier(rank):
        for t, cut in enumerate(cuts):
            if rank < cut:
                return t
        return len(cuts)
    lvl, infl = [], []
    for w in words:
        lvl.append(str(min(tier(lemma_rank[l]) for l, _, _ in lex[w])))
        infl.append("0" if w not in NOT_HEADWORDS and any(b for _, _, b in lex[w]) else "1")
    sizes = list(range(1, len(cuts) + 2))

    step_ix = {c: k for k, c in enumerate(steps)}
    avg = np.array([line[step_ix[c]] for c in cb])
    dist = lens - avg

    maxlen = int(lens.max())
    default_words = [w for w in args.default_words.split(",") if w]
    meta = {
        "N": N, "tokens": int(sum(s["tokens"] for s in sources)), "sources": sources,
        "minRate": args.min_rate, "minSources": args.min_sources,
        "tiers": cuts, "tierCounts": {str(t): lvl.count(str(t)) for t in range(len(cuts) + 1)},
        "inflected": infl.count("1"), "maxLen": maxlen,
        # The y-axis runs to the longest length held by at least 3 words; a lone outlier
        # (непротивоконституционствувателствувайте, 39) sits above it, as in the original.
        "lenTop": 20, "homeY1": int(max(L for L in set(lens.tolist()) if (lens >= L).sum() >= 3)) + 0.65,
        "defaultWords": default_words, "lemmas": len(lemma_f),
        "lexicon": {"name_bg": "„Речко“ (rechnik.chitanka.info), изграден върху данните на bgOffice",
                    "name_en": "Rechko (rechnik.chitanka.info), built on bgOffice data",
                    "url": "https://rechnik.chitanka.info/",
                    "lemmas": 108695, "forms": 1116452},
        "sourceLine_bg": "Източник: собствен корпус · „Речко“", "sourceLine_en": "Source: own corpus · Rechko",
        "meanLen": round(float(lens.mean()), 2), "trim": args.trim, "weights": weights,
        "excludedReviewed": len(excluded) - len(EXCLUDE), "reviewed": reviewed, "minCount": args.min_count,
        "articleFormsFolded": len(folded_forms), "articleMapForms": len(amap), "supplementRows": supp_added,
        "familiarLemmas": cuts[0], "headwords": infl.count("0"),
    }
    data = {"words": "\n".join(words), "steps": steps, "counts": counts,
            "line": [round(float(v), 3) for v in line],
            "lineX": [round(float(v), 4) for v in gx], "lineY": [round(float(v), 4) for v in gy],
            "lvl": "".join(lvl), "sizes": sizes, "infl": "".join(infl), "meta": meta}
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print(f"wrote {args.out} ({os.path.getsize(args.out)/1e6:.1f} MB)")

    # ---- QA ----------------------------------------------------------------------------------
    with open(os.path.join(args.qa, "words.tsv"), "w", encoding="utf-8") as f:
        f.write("word\tlen\tper_million\tcb\tavg\tdist\ttier\tinfl\tn_sources\t" + "\t".join(sid_list) + "\tlemmas\n")
        for i, w in enumerate(words):
            f.write(f"{w}\t{lens[i]}\t{freqs[i]:.4g}\t{cb[i]}\t{avg[i]:.2f}\t{dist[i]:+.2f}\t{lvl[i]}\t{infl[i]}\t"
                    f"{sum(1 for s in sid_list if rates[s].get(w))}\t"
                    + "\t".join(f"{rates[s].get(w, 0):.3g}" for s in sid_list)
                    + "\t" + ",".join(sorted({l for l, _, _ in lex[w]})) + "\n")
    with open(os.path.join(args.qa, "oov_top.tsv"), "w", encoding="utf-8") as f:
        for w, v in sorted(oov.items(), key=lambda kv: -kv[1])[:5000]:
            f.write(f"{w}\t{v / S:.4g}\n")
    with open(os.path.join(args.qa, "dot_ratio.tsv"), "w", encoding="utf-8") as f:
        f.write("word\tdot\tlower\tratio\tabbrev\n")
        for w, (d, l) in sorted(dot_stats.items(), key=lambda kv: -(kv[1][0] / max(kv[1][1], 1))):
            if l >= 200:
                f.write(f"{w}\t{int(d)}\t{int(l)}\t{d / l:.3f}\t{int(w in abbrev)}\n")
    # Words one source carries (its rate far above the others'): genre-specific or artifacts.
    with open(os.path.join(args.qa, "source_skew.tsv"), "w", encoding="utf-8") as f:
        f.write("word\tper_million\ttop_source\tshare_of_sum\n")
        rows = []
        for i, w in enumerate(words):
            vals = [rates[s].get(w, 0.0) for s in sid_list]
            tot = sum(vals)
            k = int(np.argmax(vals))
            rows.append((vals[k] / tot, freqs[i], w, sid_list[k]))
        for share, fr, w, s in sorted(rows, key=lambda r: -(r[0] * math.log10(r[1] * 100 + 1)))[:3000]:
            f.write(f"{w}\t{fr:.4g}\t{s}\t{share:.2f}\n")
    with open(os.path.join(args.qa, "line.tsv"), "w", encoding="utf-8") as f:
        f.write("cb\tcount\traw\tiso\tline\n")
        for k, c in enumerate(steps[asc]):
            f.write(f"{c}\t{counts[asc][k]}\t{raw[k]:.3f}\t{iso[k]:.3f}\t{line_asc[k]:.3f}\n")
    print(json.dumps({k: meta[k] for k in ("N", "tokens", "tierCounts", "inflected", "maxLen", "meanLen")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
