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

YEAR_RE = re.compile(r"(?<!\d)(\d{4})(?:\d{4})?(?!\d)")
SYMBOL_RE = re.compile(r"([A-HY]\d{2}[A-Z])\s*(\d+\s*/\s*\d+)", re.IGNORECASE)


def fail(message):
    message = " ".join(str(message).splitlines())
    print("error: " + message, file=sys.stderr)
    sys.exit(1)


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
        position = 0
        for match in SYMBOL_RE.finditer(piece):
            symbols.extend(part for part in re.split(r"\s+", piece[position:match.start()]) if part)
            symbols.append(match.group(1).upper() + " " + re.sub(r"\s+", "", match.group(2)))
            position = match.end()
        symbols.extend(part for part in re.split(r"\s+", piece[position:]) if part)
    return symbols


def top(counter, limit=10):
    ordered = sorted(counter.items(), key=lambda item: (-item[1], item[0]))
    return [{"value": key, "count": count} for key, count in ordered[:limit]]


def summarise(path, encoding, args):
    """One streaming pass over the file. Raises UnicodeDecodeError on bad bytes."""
    applicants = Counter()
    years = Counter()
    classes = Counter()
    missing = {}
    used = {}
    headers = None
    applicant_i = date_i = class_i = None
    row_count = 0
    with open(path, "r", encoding=encoding, newline="") as handle:
        for row in csv.reader(handle):
            if not any(c.strip() for c in row):
                continue
            if headers is None:
                headers = row
                applicant_i = find_column(headers, args.applicant_col, ("applicant", "assignee"))
                date_i = find_column(headers, args.date_col, ("date",))
                class_i = find_column(headers, args.class_col, ("cpc", "ipc", "classification"))
                if applicant_i is None and date_i is None and class_i is None:
                    fail("no applicant, date or classification column found in the header row")
                if applicant_i is not None:
                    used["applicant"] = headers[applicant_i]
                    missing["applicant"] = 0
                if date_i is not None:
                    used["date"] = headers[date_i]
                    missing["date"] = 0
                if class_i is not None:
                    used["classification"] = headers[class_i]
                    missing["classification"] = 0
                continue
            row_count += 1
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
                else:
                    missing["date"] += 1
            if class_i is not None:
                value = cell(row, class_i)
                if value:
                    classes.update(class_symbols(value))
                else:
                    missing["classification"] += 1
    if headers is None:
        fail("no rows found in %s" % path)
    return {
        "row_count": row_count,
        "columns_used": used,
        "top_applicants": top(applicants) if applicant_i is not None else None,
        "counts_per_year": dict(sorted(years.items())) if date_i is not None else None,
        "top_classification_symbols": top(classes) if class_i is not None else None,
        "rows_missing_column": missing,
    }


def main():
    parser = argparse.ArgumentParser(
        description="Summarise a patent search results CSV as JSON."
    )
    parser.add_argument("--file", required=True, help="CSV file exported by the user")
    parser.add_argument("--applicant-col", default=None, help="applicant column name")
    parser.add_argument("--date-col", default=None, help="date column name")
    parser.add_argument("--class-col", default=None, help="classification column name")
    args = parser.parse_args()

    result = None
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            result = summarise(args.file, encoding, args)
            break
        except UnicodeDecodeError:
            continue
        except OSError as exc:
            fail("cannot read file %s (%s)" % (args.file, exc.strerror or "error"))
        except csv.Error as exc:
            fail("cannot parse CSV (%s)" % exc)
    if result is None:
        fail("cannot decode file %s as utf-8 or cp1252" % args.file)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
