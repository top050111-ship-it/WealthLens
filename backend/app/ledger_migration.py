"""Pure v1 -> v2 conversion; uncertain classifications are never confirmed."""

from copy import deepcopy

from .ledger import Workspace, ledger_summary
from .ledger_v2 import WorkspaceV2


def migrate_v1_to_v2(original):
    source = Workspace.model_validate(deepcopy(original))
    if source.version != 1:
        raise ValueError("v1 문서만 변환할 수 있습니다.")
    data = source.model_dump(mode="json")
    data["version"] = 2
    for account in data["accounts"]:
        account["wrapper_type"] = account["type"]
    contracts = {row["asset_id"]: row for row in data["deposits"]}
    confirmed = 0
    for asset in data["assets"]:
        legacy = asset["type"]
        classification, confidence = "unclassified", "needs_review"
        if legacy == "cash":
            classification, confidence = "cash", "confirmed"
        elif legacy == "deposit":
            contract = contracts.get(asset["id"])
            classification = (
                "installment_savings"
                if contract and contract["monthly_contribution_krw"] > 0
                else "time_deposit"
            )
            confidence = "confirmed" if contract else "needs_review"
        elif legacy == "alternative":
            classification = "alternative"
        elif legacy == "insurance":
            classification, confidence = "insurance_surrender", "inferred"
        asset.update(
            asset_class=classification,
            classification_source="migration_inferred",
            classification_confidence=confidence,
            legacy_type=legacy,
        )
        confirmed += confidence == "confirmed"
    converted = WorkspaceV2.model_validate(data)
    before, after = ledger_summary(source), ledger_summary(converted)
    if any(
        before[key] != after[key]
        for key in (
            "net_worth_krw",
            "known_assets_krw",
            "total_debt_krw",
            "missing_valuations",
        )
    ):
        raise ValueError("변환 금액 불변 조건을 확인하세요.")
    return converted, {
        "confirmed": confirmed,
        "needs_review": sum(
            a.classification_confidence == "needs_review" for a in converted.assets
        ),
        "inferred": sum(
            a.classification_confidence == "inferred" for a in converted.assets
        ),
        "defaults": "원가·수령 시점·납입 원금 구분은 미확인(null), 세제 needs_rule, 버킷 목적 unknown",
        "losses": [],
        "net_worth_delta_krw": 0 if before["net_worth_krw"] is not None else None,
        "net_worth_complete": before["net_worth_krw"] is not None,
    }
