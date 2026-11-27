#!/usr/bin/env python3
"""Summarise a patent search export (CSV) as JSON.

Reads only the file given with --file. Writes nothing. No network.
Prints: row count, the columns used, top 10 applicants, counts per year,
top 10 classification symbols, and rows missing each used column.
"""

import argparse
import csv
import json
import re
import sys
from collections import Counter

YEAR_RE = re.compile(r"(?<!\d)(\d{4})(?!\d)")
SYMBOL_RE = re.compile(r"([A-HY]\d{2}[A-Z])\s*(\d+\s*/\s*\d+)", re.IGNORECASE)


def fail(message):
    print("error: " + message, file=sys.stderr)
    sys.exit(1)


def read_text(path):
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except OSError as exc:
        fail("cannot read file %s (%s)" % (path, exc.strerror or "error"))
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    fail("cannot decode file %s as utf-8 or cp1252" % path)


def find_column(headers, wanted, keywords):
    """Return the index of the column to use, or None."""
    if wanted is not None:
        for index, name in enumerate(headers):
            if name.strip() == wanted.strip():
                return index
        fail("column not found: %s" % wanted)
    for index, name in enumerate(headers):
        lowered = name.lower()
        if any(keyword in lowered for keyword in keywords):
            return index
    return None


def cell(row, index):
    if index is None or index >= len(row):
        return ""
    return row[index].strip()


def class_symbols(value):
    symbols = []
    for piece in re.split(r"[;,]", value):
        piece = piece.strip()
        if not piece:
            continue
        found = SYMBOL_RE.findall(piece)
        if found:
            for group, rest in found:
                symbols.append(group.upper() + " " + re.sub(r"\s+", "", rest))
        else:
            symbols.extend(part for part in re.split(r"\s+", piece) if part)
    return symbols


def top(counter, limit=10):
    ordered = sorted(counter.items(), key=lambda item: (-item[1], item[0]))
    return [{"value": key, "count": count} for key, count in ordered[:limit]]


def main():
    parser = argparse.ArgumentParser(
        description="Summarise a patent search results CSV as JSON."
    )
    parser.add_argument("--file", required=True, help="CSV file exported by the user")
    parser.add_argument("--applicant-col", default=None, help="applicant column name")
    parser.add_argument("--date-col", default=None, help="date column name")
    parser.add_argument("--class-col", default=None, help="classification column name")
    args = parser.parse_args()

    text = read_text(args.file)
    try:
        rows = [r for r in csv.reader(text.splitlines(keepends=True)) if any(c.strip() for c in r)]
    except csv.Error as exc:
        fail("cannot parse CSV (%s)" % exc)
    if not rows:
        fail("no rows found in %s" % args.file)

    headers = rows[0]
    data = rows[1:]
    applicant_i = find_column(headers, args.applicant_col, ("applicant", "assignee"))
    date_i = find_column(headers, args.date_col, ("date",))
    class_i = find_column(headers, args.class_col, ("cpc", "ipc", "classification"))
    if applicant_i is None and date_i is None and class_i is None:
        fail("no applicant, date or classification column found in the header row")

    applicants = Counter()
    years = Counter()
    classes = Counter()
    missing = {}
    used = {}
    if applicant_i is not None:
        used["applicant"] = headers[applicant_i]
        missing["applicant"] = 0
    if date_i is not None:
        used["date"] = headers[date_i]
        missing["date"] = 0
    if class_i is not None:
        used["classification"] = headers[class_i]
        missing["classification"] = 0

    for row in data:
        if applicant_i is not None:
            value = cell(row, applicant_i)
            if value:
                applicants[value] += 1
            else:
                missing["applicant"] += 1
        if date_i is not None:
            value = cell(row, date_i)
            if value:
                match = YEAR_RE.search(value)
                if match:
                    years[match.group(1)] += 1
            else:
                missing["date"] += 1
        if class_i is not None:
            value = cell(row, class_i)
            if value:
                classes.update(class_symbols(value))
            else:
                missing["classification"] += 1

    result = {
        "row_count": len(data),
        "columns_used": used,
        "top_applicants": top(applicants) if applicant_i is not None else None,
        "counts_per_year": dict(sorted(years.items())) if date_i is not None else None,
        "top_classification_symbols": top(classes) if class_i is not None else None,
        "rows_missing_column": missing,
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
