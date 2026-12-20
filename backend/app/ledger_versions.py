"""Explicit document dispatch; legacy text recovery never mutates the stored original."""
from copy import deepcopy
import re

from .ledger import Workspace
from .ledger_v2 import WorkspaceV2

SCHEMAS = {1: Workspace, 2: WorkspaceV2}


class UnsupportedDocumentVersion(ValueError):
    pass


def document_schema(document):
    version = document.get('version') if isinstance(document, dict) else None
    if type(version) is not int or version not in SCHEMAS:
        raise UnsupportedDocumentVersion('지원하지 않는 장부 버전입니다. 원본을 내려받아 호환 버전을 확인하세요.')
    return SCHEMAS[version]


def validate_document(document):
    if isinstance(document, Workspace):
        return document
    return document_schema(document).model_validate(document)


def read_document(document):
    schema = document_schema(document)  # Dispatch before any recovery transformation.
    recovered = deepcopy(document)
    # Only fields previously accepted by clean_text/clean_note are migrated.
    for pane in ('accounts', 'assets', 'buckets', 'liabilities', 'journal'):
        rows = recovered.get(pane, [])
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            for field in ('name', 'institution', 'title', 'hypothesis', 'revisit_condition'):
                if isinstance(row.get(field), str):
                    pattern = r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]' if field in ('hypothesis', 'revisit_condition') else r'[\x00-\x1f\x7f-\x9f]'
                    row[field] = re.sub(pattern, ' ', row[field])
    return schema.model_validate(recovered), recovered != document
