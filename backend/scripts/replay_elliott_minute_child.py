"""Verify an imported raw minute window against the pinned daily archive."""

import argparse
import csv
import json
import re
from datetime import date, datetime
from hashlib import file_digest
from pathlib import Path

from app.indicators.elliott_minute_evidence import inspect_minute_child
from app.services.theory_archive import Archive
from app.services.theory_minute import OHLC
from scripts.audit_theory_factor_evidence import ARCHIVE_SHA


def read_minute_csv(path, symbol):
    with path.open(newline="", encoding="utf-8-sig") as fd:
        reader = csv.DictReader(fd)
        if not {"datetime", *OHLC} <= set(reader.fieldnames or ()):
            raise ValueError("CSV requires datetime,open,high,low,close")
        for row in reader:
            if "symbol" in row and row["symbol"] != symbol:
                raise ValueError("minute CSV includes a different symbol")
            yield {"datetime": datetime.fromisoformat(row["datetime"]), **{key: row[key] for key in OHLC}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "data", "minute-csv", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--role", required=True)
    parser.add_argument("--first-side", required=True, choices=("high", "low"))
    for name in ("first", "last", "context-start", "context-end"):
        parser.add_argument("--" + name, required=True, type=date.fromisoformat)
    parser.add_argument("--as-of", required=True, type=datetime.fromisoformat)
    parser.add_argument("--minutes", required=True, type=int, choices=(1, 5, 15, 30, 60))
    parser.add_argument("--tick", required=True)
    parser.add_argument("--raw-close-stamped", required=True, action="store_true",
                        help="confirm unadjusted price and bar-end timestamps; no autodetection")
    parser.add_argument("--allow-single-print-auction", action="store_true")
    parser.add_argument("--allow-opening-print", action="store_true")
    parser.add_argument("--source-float32", action="store_true")
    parser.add_argument("--compare-ties", action="store_true",
                        help="compare all bounded equal-price endpoints; never elect a unique timestamp")
    parser.add_argument("--audit-child-legs", action="store_true",
                        help="audit shared Z/F legs for ambiguous endpoints; does not elect a wave")
    parser.add_argument("--pivot-limit", type=int, default=45)
    parser.add_argument("--sparse-partitions", action="store_true",
                        help="meter visited branches and terminal trials; exact endpoints only")
    parser.add_argument("--prune-infeasible-partitions", action="store_true",
                        help="reject impossible child spans or triangle overlap before terminal trials")
    parser.add_argument("--source-reference", help="source ID or pinned content URL; never used to fetch data")
    args = parser.parse_args()
    if args.prune_infeasible_partitions and not (args.sparse_partitions and args.audit_child_legs):
        parser.error("--prune-infeasible-partitions requires --sparse-partitions and --audit-child-legs")
    if args.audit_child_legs and not args.compare_ties:
        parser.error("--audit-child-legs requires --compare-ties")
    if not 4 <= args.pivot_limit <= 512:
        parser.error("pivot-limit must be between 4 and 512")
    if not re.fullmatch(r"[0-9]{6}\.(SH|SZ)", args.symbol):
        parser.error("verify a Shanghai or Shenzhen stock code")
    if not args.context_start < args.first < args.last < args.context_end:
        parser.error("context must cover both boundaries and outside sessions")
    with args.archive.open("rb") as fd:
        if file_digest(fd, "sha256").hexdigest() != ARCHIVE_SHA:
            raise ValueError("archive digest mismatch")
    with args.minute_csv.open("rb") as fd:
        minute_sha = file_digest(fd, "sha256").hexdigest()
    archive = Archive(args.data)
    days = [d for d in archive.sessions if args.context_start <= d <= args.context_end]
    code, exchange = args.symbol.split(".")
    daily, _ = archive.load(exchange + code)
    result = inspect_minute_child(read_minute_csv(args.minute_csv, args.symbol), daily, days, args.role,
                                  args.first, args.first_side, args.last, minutes=args.minutes, tick=args.tick,
                                  as_of=args.as_of, allow_closing_auction=args.allow_single_print_auction,
                                  allow_opening_print=args.allow_opening_print, source_float32=args.source_float32,
                                  compare_ties=args.compare_ties, pivot_limit=args.pivot_limit,
                                  sparse_partitions=args.sparse_partitions, audit_child_legs=args.audit_child_legs,
                                  prune_infeasible_partitions=args.prune_infeasible_partitions)
    record = {"symbol": args.symbol, "daily_archive_sha256": ARCHIVE_SHA, "minute_input_sha256": minute_sha,
              "price_basis": "raw", "timestamps": "bar_end", "source_reference": args.source_reference, **result}
    args.output.write_text(json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
