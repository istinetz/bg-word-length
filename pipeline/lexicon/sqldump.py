"""Minimal streaming reader for MySQL `mysqldump` files (gzip or plain).

Yields rows of a given table as tuples of Python values (str / int / float / None).
Treats the dump purely as data: nothing is executed.
"""
import gzip
import re

_TOKEN = re.compile(r"""\(|\)|,|'((?:[^'\\]|\\.)*)'|(NULL)|([-+0-9.eE]+)""", re.S)
_ESC = {"0": "\0", "'": "'", '"': '"', "b": "\b", "n": "\n", "r": "\r",
        "t": "\t", "Z": "\x1a", "\\": "\\", "%": "\\%", "_": "\\_"}
_ESC_RE = re.compile(r"\\(.)", re.S)


def _unescape(s):
    if "\\" not in s:
        return s
    return _ESC_RE.sub(lambda m: _ESC.get(m.group(1), m.group(1)), s)


def _num(s):
    try:
        return int(s)
    except ValueError:
        return float(s)


def _parse_values(body):
    row = None
    for m in _TOKEN.finditer(body):
        tok = m.group(0)
        if tok == "(":
            row = []
        elif tok == ")":
            yield tuple(row)
            row = None
        elif tok == ",":
            continue
        elif row is None:
            continue
        elif m.group(1) is not None:
            row.append(_unescape(m.group(1)))
        elif m.group(2):
            row.append(None)
        else:
            row.append(_num(m.group(3)))


_INSERT = re.compile(r"INSERT INTO `(\w+)` VALUES ")


def iter_tables(path, tables):
    """Single pass over the dump; yield (table, row) for rows of the given tables."""
    tables = set(tables)
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", errors="strict", newline="\n") as fh:
        for line in fh:
            if not line.startswith("INSERT INTO `"):
                continue
            m = _INSERT.match(line)
            if not m or m.group(1) not in tables:
                continue
            t = m.group(1)
            for row in _parse_values(line[m.end():]):
                yield t, row


def iter_rows(path, table):
    """Yield every row tuple from `INSERT INTO `table` VALUES ...;` lines."""
    for _, row in iter_tables(path, [table]):
        yield row


def table_columns(path, table):
    """Return column names from the first CREATE TABLE for `table`."""
    opener = gzip.open if str(path).endswith(".gz") else open
    cols, inside = [], False
    with opener(path, "rt", encoding="utf-8", newline="\n") as fh:
        for line in fh:
            if line.startswith(f"CREATE TABLE `{table}`"):
                inside = True
                continue
            if inside:
                m = re.match(r"\s+`(\w+)`", line)
                if m:
                    cols.append(m.group(1))
                elif line.startswith(")"):
                    return cols
    return cols
