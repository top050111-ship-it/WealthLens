"""Synthetic v1 maximum-cardinality data shared by round-trip and size-bound tests."""
from uuid import UUID


def maximal_workbook(character="한"):
    def uid(index):
        return str(UUID(int=index + 1))
    url = "https://example.org/" + "x" * (2083 - len("https://example.org/"))
    return {
        "version": 1, "as_of": "9999-12-31", "spending_krw": 100_000_000_000, "concentration_bps": 10000,
        "accounts": [{"id": uid(i), "name": character * 120, "institution": character * 120,
                      "type": "youth_savings", "isa_variant": None, "opened": "2026-01-01", "maturity": "9999-12-31"} for i in range(100)],
        "buckets": [{"id": uid(i), "name": character * 120, "target_krw": 100_000_000_000,
                     "due": "9999-12-31"} for i in range(100)],
        "assets": [{"id": uid(i), "account_id": uid(i % 100), "bucket_id": uid(i % 100), "name": character * 120,
                    "type": "deposit" if i < 100 else "alternative", "currency": "KRW" if i < 100 else "USD",
                    "minor_value": 100_000_000_000, "valuation_date": "2026-01-01",
                    "csv_code": None, "quote": None if i < 100 else {"krw_per_usd": "999999.9999", "as_of": "2026-01-01", "source": url}}
                   for i in range(200)],
        "liabilities": [{"id": uid(i), "name": character * 120, "balance_krw": 100_000_000_000,
                         "annual_rate_bps": 10000, "monthly_payment_krw": 100_000_000_000,
                         "maturity": "9999-12-31"} for i in range(100)],
        "deposits": [{"asset_id": uid(i), "opens": "2026-01-01", "matures": "2027-01-01",
                      "opening_contribution_included": False, "annual_rate_bps": 10000, "monthly_contribution_krw": 100_000_000_000,
                      "interest_tax_bps": 10000} for i in range(100)],
        "journal": [{"id": uid(i), "restored_from": None, "version": 1, "title": character * 120, "hypothesis": character * 2000,
                     "revisit_condition": character * 2000, "evidence": url, "as_of": "9999-12-31",
                     "conclusion": "insufficient"} for i in range(500)],
    }


def conservative_bound():
    """Compact UTF-8 JSON: text <=6B/codepoint, ASCII canonical HttpUrl <=2083B.

    Widen all 200 assets to the larger USD+quote shape, and all journal versions
    to 200. This over-approximates valid v1 documents without reducing schema limits.
    """
    from json import dumps
    book = maximal_workbook("\x01")
    for account in book["accounts"]:
        account["isa_variant"] = "standard"
    for asset in book["assets"]:
        asset.update(csv_code="A" * 40, type="alternative", currency="USD", quote=book["assets"][-1]["quote"])
    for entry in book["journal"]:
        entry["version"] = 200
        entry["restored_from"] = str(UUID(int=1))
    # Every variable-length value has its longest representation; UUIDs, dates,
    # enum values, decimal strings and keys are bounded ASCII.
    return len(dumps({"revision": str(UUID(int=1)), "workspace": book}, ensure_ascii=False,
                     separators=(",", ":")).encode("utf-8"))
