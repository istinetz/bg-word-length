"""Mock chart data for developing the page, before the Bulgarian corpus exists.

    python pipeline/mock_data.py path/to/original/page.html

Takes the original English chart's data (inline in its page), maps a-z one-to-one to Cyrillic
letters and writes, in the data contract of data/chart.json:
  data/mock_chart.json        the same 68k words, transliterated
  data/mock_chart_large.json  ~220k words (each word plus suffixed, rarer variants), for perf tests
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LAT = "abcdefghijklmnopqrstuvwxyz"
CYR = "абцдефгхийклмнопярстувшжъз"
MAP = str.maketrans(LAT, CYR)


def load_original(page):
    s = Path(page).read_text(encoding="utf-8")
    m = re.search(r'<script id="data" type="application/json">(.*?)</script>', s, re.S)
    return json.loads(m.group(1))


def meta_for(n, default_words):
    sources = [
        ("wiki", "Уикипедия", "Wikipedia", 120_000_000, "https://bg.wikipedia.org/"),
        ("subs", "Субтитри (OpenSubtitles)", "Subtitles (OpenSubtitles)", 260_000_000, "https://opus.nlpl.eu/OpenSubtitles.php"),
        ("news", "Новини", "News", 90_000_000, None),
        ("web", "Уеб текстове", "Web text", 400_000_000, None),
        ("books", "Книги (Моята библиотека)", "Books (chitanka.info)", 150_000_000, "https://chitanka.info/"),
        ("parl", "Стенограми на Народното събрание", "National Assembly transcripts", 60_000_000, "https://www.parliament.bg/"),
    ]
    return {
        "N": n,
        "tokens": sum(s[3] for s in sources),
        "sources": [{"id": i, "name_bg": bg, "name_en": en, "tokens": t, "url": u} for i, bg, en, t, u in sources],
        "lexicon": {"name_bg": "БГ Офис (bgoffice)", "name_en": "BG Office (bgoffice)", "url": "https://github.com/bgoffice/bgoffice"},
        "lenTop": 20,
        "homeY1": 23.65,
        "defaultWords": default_words,
        "mock": True,
    }


def smooth_line(steps, counts, lengths_by_step):
    """A rough stand-in for the pipeline's line: mean length in a +-10 cb window, then 240 points."""
    means = []
    for s in steps:
        tot = cnt = 0
        for t in range(s - 10, s + 11):
            if t in lengths_by_step:
                tot += lengths_by_step[t][0]; cnt += lengths_by_step[t][1]
        means.append(tot / cnt)
    lo, hi = steps[-1] / 100, steps[0] / 100
    xs = [lo + (hi - lo) * k / 239 for k in range(240)]
    pts = sorted(zip([s / 100 for s in steps], means))
    ys = []
    j = 0
    for x in xs:
        while j + 1 < len(pts) and pts[j + 1][0] < x:
            j += 1
        if j + 1 < len(pts):
            (x0, y0), (x1, y1) = pts[j], pts[j + 1]
            t = 0 if x1 == x0 else min(1, max(0, (x - x0) / (x1 - x0)))
            ys.append(round(y0 + (y1 - y0) * t, 4))
        else:
            ys.append(round(pts[-1][1], 4))
    return [round(m, 3) for m in means], [round(x, 4) for x in xs], ys


def build(entries, default_words):
    """entries: (word, centibel step, tier, inflected). Returns the chart.json contract."""
    entries.sort(key=lambda e: (-e[1], e[0]))
    steps, counts = [], []
    for _, cb, _, _ in entries:
        if steps and steps[-1] == cb:
            counts[-1] += 1
        else:
            steps.append(cb); counts.append(1)
    by_step = {}
    for w, cb, _, _ in entries:
        a = by_step.setdefault(cb, [0, 0]); a[0] += len(w); a[1] += 1
    line, lx, ly = smooth_line(steps, counts, by_step)
    words = [e[0] for e in entries]
    present = set(words)
    return {
        "words": "\n".join(words), "steps": steps, "counts": counts, "line": line,
        "lineX": lx, "lineY": ly,
        "lvl": "".join(str(e[2]) for e in entries), "sizes": [1, 2, 3, 4],
        "infl": "".join("1" if e[3] else "0" for e in entries),
        "meta": meta_for(len(words), [w for w in default_words if w in present]),
    }


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    d = load_original(sys.argv[1])
    W = d["words"].split("\n")
    cbs = [cb for cb, c in zip(d["steps"], d["counts"]) for _ in range(c)]
    defaults = [w.translate(MAP) for w in ["discombobulating", "oversimplification", "straightforward", "international",
                                           "information", "something", "jilt", "zit", "yak", "ox", "cum", "good"]]
    base = [(w.translate(MAP), cb, int(lv), inf == "1") for w, cb, lv, inf in zip(W, cbs, d["lvl"], d["infl"])]

    out = ROOT / "data"
    out.mkdir(exist_ok=True)
    small = build(list(base), defaults)
    # Keep the original's own line for the small mock, so it matches the original chart exactly.
    small.update(line=d["line"], lineX=d["lineX"], lineY=d["lineY"])
    (out / "mock_chart.json").write_text(json.dumps(small, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    big = list(base)
    seen = {e[0] for e in base}
    for k, (w, cb, lv, inf) in enumerate(base):
        for j, suf in enumerate(("та", "ите", "ове")):
            if j == 2 and k % 3:
                continue
            v = w + suf
            if v in seen:
                continue
            seen.add(v)
            big.append((v, cb - 25 - 20 * j, min(3, lv + 1), True))
    large = build(big, defaults)
    (out / "mock_chart_large.json").write_text(json.dumps(large, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"mock_chart.json: {small['meta']['N']:,} words; mock_chart_large.json: {large['meta']['N']:,} words")
    print("lengths:", sorted(Counter(len(e[0]) for e in big).items())[-5:])


if __name__ == "__main__":
    main()
