"""Bounded UTF-8 CSV parsing shared by manual importers; errors never echo row data."""

import csv
from io import StringIO


class CsvError(ValueError):
    pass


def parse_csv(text, headers, max_rows=5000, max_bytes=8 * 1024 * 1024):
    try:
        size = len(text.encode("utf-8", errors="strict"))
    except UnicodeError:
        raise CsvError(
            "UTF-8로 변환해 다시 저장하세요. 손상된 문자/EUC-KR 파일은 읽지 않습니다."
        ) from None
    if size > max_bytes:
        raise CsvError("CSV는8MiB 이하여야 합니다.")
    if "\ufffd" in text or "\x00" in text:
        raise CsvError("대체 문자/널 문자를 거부합니다. 원본을 UTF-8 CSV로 변환하세요.")
    text = text.removeprefix("\ufeff")
    try:
        reader = csv.reader(StringIO(text, newline=""), strict=True)
        if next(reader, None) != list(headers):
            raise CsvError(
                "헤더가 다릅니다. 제공된 템플릿 순서와 열 이름을 사용하세요."
            )
        rows = []
        for row in reader:
            if len(rows) >= max_rows:
                raise CsvError(f"CSV는{max_rows}행 이하여야 합니다.")
            rows.append(
                (
                    reader.line_num,
                    dict(zip(headers, row)) if len(row) == len(headers) else None,
                )
            )
        return rows
    except csv.Error:
        raise CsvError("CSV 따옴표·필드 크기·열 형식을 확인하세요.") from None


def csv_text(headers, rows):
    stream = StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\r\n")
    writer.writerow(headers)
    writer.writerows(rows)
    return stream.getvalue()
