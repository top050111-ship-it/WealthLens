"""Explicit reconciliation into existing ledger schemas; never invent closing marks or FX."""

from datetime import date
from decimal import Decimal
from pydantic import ValidationError
from .ledger_versions import validate_document
from .transaction_engine import TransactionError


def apply_ledger(plan, result, book):
    if plan.as_of < book.as_of:
        raise TransactionError(
            "현재 장부보다 과거 기준일로 덮어쓰지 않습니다. 직접 평가액 유지 또는 최신 기준일을 선택하세요."
        )
    document = book.model_dump(mode="json")
    assets = {str(a["id"]): a for a in document["assets"]}
    marks = {str(m.asset_id): m for m in plan.marks}
    contracts = {str(d["asset_id"]): d for d in document["deposits"]}
    changes = []
    notes = []
    retired = {
        k: v
        for k, v in result.get("retired_deposit_contracts", {}).items()
        if k in assets
    }
    quantities = {p["asset_id"]: Decimal(p["quantity"]) for p in result["positions"]}
    for key, contract in retired.items():
        if key not in contracts and quantities.get(key, Decimal(0)) > 0:
            contracts[key] = dict(contract)
            document["deposits"].append(dict(contract))
            changes.append(
                {
                    "asset_id": key,
                    "field": "restored_contract",
                    "before": "completed",
                    "after": "active_recorded_terms",
                }
            )
            notes.append(
                "만기 취소/정정으로 원금이 남아 보존된 계약 조건을 현재 일정에 복원합니다."
            )
    completed = set()

    def quote_for(key):
        mark = marks.get(key)
        if mark and mark.quote:
            return mark.quote.model_dump(mode="json")
        if assets[key].get("quote"):
            return assets[key]["quote"]
        candidates = [
            t
            for t in plan.trades
            if not t.voided
            and t.quote
            and key in (str(t.asset_id), str(t.cash_asset_id), str(t.to_cash_asset_id))
        ]
        if candidates:
            q = max(
                enumerate(candidates), key=lambda pair: (pair[1].traded_on, pair[0])
            )[1].quote.model_dump(mode="json")
            q.pop("observed_at", None)
            return q
        return None

    for row in result["positions"]:
        key = row["asset_id"]
        asset = assets[key]
        if row["calculated_minor_value"] is None:
            raise TransactionError(
                "거래 기준 반영에는 남은 수량의 평가 단가가 필요합니다."
            )
        changes.append(
            {
                "asset_id": key,
                "field": "minor_value",
                "before": asset["minor_value"],
                "after": row["calculated_minor_value"],
                "currency": asset["currency"],
            }
        )
        asset["minor_value"] = row["calculated_minor_value"]
        asset["valuation_date"] = plan.as_of.isoformat()
        if key in contracts:
            maturity = date.fromisoformat(contracts[key]["matures"])
            matured = [
                t
                for t in plan.trades
                if not t.voided
                and t.kind == "deposit_maturity"
                and str(t.asset_id) == key
            ]
            if any(t.traded_on < maturity for t in matured):
                raise TransactionError(
                    "계약 만기 전 수령은 계약 정정/중도 해지 근거를 먼저 확인하세요."
                )
            if Decimal(row["quantity"]) == 0 and matured:
                completed.add(key)
                changes.append(
                    {
                        "asset_id": key,
                        "field": "completed_contract",
                        "before": "active",
                        "after": "removed_from_current_schedule",
                    }
                )
            else:
                asset["valuation_date"] = min(plan.as_of, maturity).isoformat()
        if book.version == 2:
            changes.append(
                {
                    "asset_id": key,
                    "field": "cost_basis_krw",
                    "before": asset.get("cost_basis_krw"),
                    "after": row["cost_basis_krw"],
                }
            )
            asset["cost_basis_krw"] = row["cost_basis_krw"]
        if asset["currency"] == "USD":
            asset["quote"] = quote_for(key)
            if asset["quote"] is None:
                raise TransactionError("외화 자산 평가에 쓸 명시 환율이 없습니다.")
    for key, value in result["cash"].items():
        asset = assets[key]
        changes.append(
            {
                "asset_id": key,
                "field": "minor_value",
                "before": asset["minor_value"],
                "after": value,
                "currency": asset["currency"],
            }
        )
        asset["minor_value"] = value
        asset["valuation_date"] = plan.as_of.isoformat()
        if asset["currency"] == "USD":
            asset["quote"] = quote_for(key)
            if asset["quote"] is None:
                raise TransactionError("외화 현금의 평가 환율을 입력하세요.")
        if book.version == 2:
            from .ledger import round_won

            before_basis = asset.get("cost_basis_krw")
            asset["cost_basis_krw"] = (
                value
                if asset["currency"] == "KRW"
                else round_won(
                    Decimal(value) / 100 * Decimal(asset["quote"]["krw_per_usd"])
                )
            )
            changes.append(
                {
                    "asset_id": key,
                    "field": "cost_basis_krw",
                    "before": before_basis,
                    "after": asset["cost_basis_krw"],
                }
            )
    for debt in document["liabilities"]:
        key = str(debt["id"])
        if key in result["liability_balances"]:
            changes.append(
                {
                    "liability_id": key,
                    "field": "balance_krw",
                    "before": debt["balance_krw"],
                    "after": result["liability_balances"][key],
                }
            )
            debt["balance_krw"] = result["liability_balances"][key]
    for key, contract in contracts.items():
        if key in completed:
            retired[key] = dict(contract)
        else:
            retired.pop(key, None)
    document["deposits"] = [
        d for d in document["deposits"] if str(d["asset_id"]) not in completed
    ]
    document["as_of"] = plan.as_of.isoformat()
    notes.append(
        "남은 수량×명시 평가 단가·기록된 환율 기준입니다. 시장 가격/환율을 자동 갱신하지 않습니다."
    )
    if completed:
        notes.append(
            "전액 만기 수령된 예적금은 현재 계약 일정에서 제거합니다. 변경 전 계약은 원장 백업 보존 정책에 따라 남고, 거래 기록에는 실제 원금·이자 수령액이 남습니다."
        )
    if book.version == 1:
        notes.append(
            "v1 장부에는 원가 필드가 없어 거래 계층에만 보관합니다. P1 변환 후 원가를 다시 반영하면 P4에 연결됩니다."
        )
    notes.append(
        "P2/P3 연결 리비전·기준일과 계좌 과세 재원/납입 이력을 다시 확인하세요. 세액공제·과세 재원을 자동 판정하지 않습니다."
    )
    try:
        proposed = validate_document(document)
    except ValidationError:
        raise TransactionError(
            "반영 장부의 개별 금액 상한·참조·계약/평가 날짜를 확인하세요. 원본은 변경되지 않았습니다."
        ) from None
    return proposed, changes, notes, retired
