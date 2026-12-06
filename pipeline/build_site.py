"""Build the chart page: one self-contained HTML file (data, fonts, styles, scripts inline).

    python pipeline/build_site.py [data/chart.json] [-o site/index.html]

Reads site/src/{template.html, style.css, fonts.css, i18n.js, app.js, method.bg.html,
method.en.html} and site/fonts/*.woff2. The fonts become base64 data: URIs, so the page works
opened straight from disk (file://) with no network.
"""
import argparse
import base64
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "site" / "src"
FONTS = ROOT / "site" / "fonts"

REQUIRED = ("words", "steps", "counts", "line", "lineX", "lineY", "lvl", "sizes", "infl")


def check(d):
    missing = [k for k in REQUIRED if k not in d]
    if missing:
        sys.exit(f"chart data is missing: {', '.join(missing)}")
    n = d["words"].count("\n") + 1
    if sum(d["counts"]) != n:
        sys.exit(f"counts sum to {sum(d['counts'])}, but there are {n} words")
    if len(d["steps"]) != len(d["counts"]) or len(d["steps"]) != len(d["line"]):
        sys.exit("steps, counts and line must have the same length")
    if len(d["lvl"]) != n or len(d["infl"]) != n:
        sys.exit(f"lvl ({len(d['lvl'])}) and infl ({len(d['infl'])}) need one digit per word ({n})")
    if any(b >= a for a, b in zip(d["steps"], d["steps"][1:])):
        sys.exit("steps must be strictly descending")
    if len(d["lineX"]) != len(d["lineY"]):
        sys.exit("lineX and lineY must have the same length")
    if "meta" not in d:
        print("warning: no meta object; the page falls back to defaults", file=sys.stderr)
    return n


def inline_fonts(css):
    def repl(m):
        path = FONTS / m.group(1)
        data = base64.b64encode(path.read_bytes()).decode("ascii")
        return f"url(data:font/woff2;base64,{data})"
    return re.sub(r"url\(fonts/([\w.-]+\.woff2)\)", repl, css)


def json_for_script(d):
    # Compact, non-ASCII kept as is (UTF-8 page). "</" can't appear inside a <script> element, and
    # U+2028/9 are escaped for old parsers; "\/" and "\u2028" are the same strings in JSON.
    s = json.dumps(d, ensure_ascii=False, separators=(",", ":"))
    return s.replace("</", "<\\/").replace("<!--", "<\\u0021--").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def script_safe(js, name):
    if re.search(r"</script", js, re.I):
        sys.exit(f"{name} contains '</script'")
    return js


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("data", nargs="?", default=str(ROOT / "data" / "chart.json"))
    ap.add_argument("-o", "--out", default=str(ROOT / "site" / "index.html"))
    a = ap.parse_args()

    d = json.loads(Path(a.data).read_text(encoding="utf-8"))
    n = check(d)
    read = lambda name: (SRC / name).read_text(encoding="utf-8")
    parts = {
        "FONTS": inline_fonts(read("fonts.css")),
        "STYLE": read("style.css"),
        "METHOD_BG": read("method.bg.html"),
        "METHOD_EN": read("method.en.html"),
        "I18N": script_safe(read("i18n.js"), "i18n.js"),
        "APP": script_safe(read("app.js"), "app.js"),
        "DATA": json_for_script(d),
    }
    # One pass, so placeholders inside the inserted text (the methodology's {{N}}) are left alone.
    html = re.sub(r"\{\{(" + "|".join(parts) + r")\}\}", lambda m: parts[m.group(1)], read("template.html"))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8", newline="\n")
    print(f"wrote {out} ({out.stat().st_size / 1e6:.2f} MB, {n:,} words)")


if __name__ == "__main__":
    main()
