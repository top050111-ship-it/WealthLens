"""CSV data is untrusted manual evidence, never a verified broker feed."""

from uuid import uuid4
from pydantic import ValidationError
from .strict_csv import parse_csv, csv_text
from .transaction_model import Trade, TransactionPlan

HEADERS = tuple(
    "id,kind,account_id,cash_asset_id,asset_id,liability_id,to_cash_asset_id,traded_on,quantity,unit_price,amount_minor,currency,fee_minor,tax_minor,interest_minor,fx_rate,fx_date,fx_source,fx_observed_at,memo,journal_ids".split(
        ","
    )
)


def identity(t):
    return (
        t.kind,
        t.traded_on,
        t.account_id,
        t.cash_asset_id,
        t.asset_id,
        t.to_cash_asset_id,
        t.liability_id,
        t.quantity,
        t.amount_minor,
        t.currency,
    )


def import_rows(text, plan):
    rows = parse_csv(text, HEADERS)
    seen = {identity(t) for t in plan.trades}
    ids = {t.id for t in plan.trades}
    accepted, duplicates, errors = [], [], []
    lines = {}
    for line, row in rows:
        if row is None:
            errors.append({"line": line, "reason": "열 개수가 헤더와 다릅니다."})
            continue
        try:
            obj = {k: v.strip() or None for k, v in row.items()}
            obj["id"] = obj["id"] or str(uuid4())
            obj["journal_ids"] = (
                obj["journal_ids"].split(";") if obj["journal_ids"] else []
            )
            obj["memo"] = row["memo"] or None
            for key in ("amount_minor", "fee_minor", "tax_minor", "interest_minor"):
                raw = row[key] or ("0" if key != "amount_minor" else "")
                if not raw.isascii() or not raw.isdecimal():
                    raise ValueError(
                        "금액·수수료·세금·이자는 통화 최소단위 정수로 입력하세요."
                    )
                obj[key] = int(raw)
            fx = {
                k: obj.pop(k)
                for k in ("fx_rate", "fx_date", "fx_source", "fx_observed_at")
            }
            if any(fx.values()) and not all(fx.values()):
                raise ValueError("환율·기준일·출처·관측 시각을 모두 입력하세요.")
            obj["quote"] = (
                {
                    "krw_per_usd": fx["fx_rate"],
                    "as_of": fx["fx_date"],
                    "source": fx["fx_source"],
                    "observed_at": fx["fx_observed_at"],
                }
                if fx["fx_rate"]
                else None
            )
            obj.update(source="csv", voided=False)
            trade = Trade.model_validate(obj)
            if trade.id in ids or identity(trade) in seen:
                duplicates.append(
                    {
                        "line": line,
                        "reason": "기존/파일 내 동일 ID 또는 날짜·계좌·자산·유형·수량·금액 중복",
                    }
                )
                continue
            ids.add(trade.id)
            seen.add(identity(trade))
            accepted.append(trade)
            lines[str(trade.id)] = line
        except ValidationError as e:
            errors.append(
                {
                    "line": line,
                    "reason": "; ".join(
                        ".".join(map(str, x["loc"])) + ": " + x["msg"]
                        for x in e.errors(include_input=False, include_context=False)
                    ),
                }
            )
        except (ValueError, OverflowError) as e:
            errors.append(
                {
                    "line": line,
                    "reason": str(e)
                    if type(e) is ValueError
                    else "정수 범위를 확인하세요.",
                }
            )
    payload = plan.model_dump(mode="json")
    payload["trades"].extend(t.model_dump(mode="json") for t in accepted)
    if len(payload["trades"]) > 5000:
        errors.append({"line": None, "reason": "기존 거래와 합쳐5000건을 넘습니다."})
        combined = None
    else:
        try:
            combined = TransactionPlan.model_validate(payload)
        except ValidationError:
            errors.append(
                {
                    "line": None,
                    "reason": "거래일은 초기일~기준일 안이어야 합니다. 초기 기준과 행의 날짜를 확인하세요.",
                }
            )
            combined = None
    return combined, {
        "_lines": lines,
        "rows": len(rows),
        "accepted": len(accepted),
        "duplicates": duplicates,
        "errors": errors,
    }


def template():
    return csv_text(HEADERS, [])


def to_csv(plan):
    # Lossless archive text, not intended for direct spreadsheet execution.
    rows = []
    for t in plan.trades:
        if t.voided:
            continue
        d = t.model_dump(mode="json")
        q = d.pop("quote") or {}
        d.update(
            fx_rate=q.get("krw_per_usd"),
            fx_date=q.get("as_of"),
            fx_source=q.get("source"),
            fx_observed_at=q.get("observed_at"),
            journal_ids=";".join(d["journal_ids"]),
        )
        rows.append([d.get(k) for k in HEADERS])
    return csv_text(HEADERS, rows)
