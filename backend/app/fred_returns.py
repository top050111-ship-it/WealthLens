"""Convert locally saved, public FRED tables into a WealthLens historical input."""

import argparse
import csv
import json
import re
from calendar import monthrange
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path


def observations(filename: Path, code: str, title: str):
    with filename.open(encoding="utf-8-sig") as handle:
        text = handle.read(2_000_001)
    if len(text) > 2_000_000:
        raise ValueError("Source table is too large.")
    parsed = {}
    if title in text[:2000]:
        rows = re.findall(r"^\s*#(\d{4}-\d{2}-\d{2})\|\s*(\d+(?:\.\d+)?)\s*$", text, flags=re.MULTILINE)
    else:
        table = csv.DictReader(text.splitlines())
        if not table.fieldnames or code not in table.fieldnames:
            raise ValueError(f"The saved table must identify {code}.")
        column = next((value for value in ("observation_date", "DATE") if value in table.fieldnames), None)
        if not column:
            raise ValueError("The saved table has no observation date column.")
        rows = [(row[column], row[code]) for row in table if row[code] not in (None, "", ".")]
    for day, observation in rows:
        observed = date.fromisoformat(day)
        current = Decimal(observation)
        if not current.is_finite() or current <= 0 or observed in parsed:
            raise ValueError(f"Invalid or duplicate observation on {day}.")
        parsed[observed] = current
    if not parsed:
        raise ValueError(f"No observations for {code} in the saved table.")
    return parsed


def month_index(value: str):
    if not re.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])", value) or value.startswith("0000"):
        raise ValueError("Use YYYY-MM for the first and last return months.")
    year, month = (int(part) for part in value.split("-"))
    return year * 12 + month - 1


def monthly_document(prices, fx, first_month: str, last_month: str, as_of: date, today: date):
    start, end = month_index(first_month), month_index(last_month)
    if as_of > today or end < start or end - start >= 360 or start <= 12:
        raise ValueError("Check the source date and the requested history length.")
    completed = today.year * 12 + today.month - 2
    common = {}
    for day in sorted(prices.keys() & fx.keys()):
        month = day.year * 12 + day.month - 1
        if start - 1 <= month <= end and monthrange(day.year, day.month)[1] - day.day <= 7:
            common[month] = day
    returns = []
    for month in range(start, end + 1):
        year, index = divmod(month, 12)
        label = f"{year:04}-{index + 1:02}"
        if month > completed or date(year, index + 1, monthrange(year, index + 1)[1]) > as_of:
            raise ValueError(f"{label} is not a completed month by the requested cutoff.")
        if month - 1 not in common or month not in common:
            raise ValueError(f"{label} lacks aligned observations within seven days of both month ends.")
        prior, current = common[month - 1], common[month]
        returns.append({"month": label, "totalReturn": float(prices[current] / prices[prior] - 1),
                        "fxStart": float(fx[prior]), "fxEnd": float(fx[current])})
    return {"version": 1, "kind": "historical", "baseCurrency": "KRW", "asOf": as_of.isoformat(), "series": [{
        "symbol": "NASDAQXNDX", "instrumentCurrency": "USD", "dividendsIncluded": True, "splitsAdjusted": True,
        "source": {"name": "FRED · NASDAQ-100 Total Return", "reference": "https://fred.stlouisfed.org/series/NASDAQXNDX"},
        "fx": {"mode": "convert", "quote": "KRW_PER_USD",
               "source": {"name": "FRED · DEXKOUS", "reference": "https://fred.stlouisfed.org/series/DEXKOUS"}},
        "startMonth": first_month, "endMonth": last_month, "returns": returns,
    }]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--fx", type=Path, required=True)
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        prices = observations(args.index, "NASDAQXNDX", "Table Data - NASDAQ-100 Total Return")
        fx = observations(args.fx, "DEXKOUS", "Table Data - South Korean Won to U.S. Dollar Spot Exchange Rate")
        result = monthly_document(prices, fx, args.start, args.end, args.as_of, datetime.now(UTC).date())
        with args.output.open("x", encoding="utf-8") as out:
            json.dump(result, out, ensure_ascii=False, allow_nan=False, indent=2)
            out.write("\n")
    except (ValueError, ArithmeticError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
