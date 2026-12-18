"""CSV validation and persistence for vehicle running samples."""

import csv
import io
from hashlib import sha256
import json
import math
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rail_vehicle.data_quality import review_sampling_timestamps, summarize_timestamps
from rail_vehicle.db import DB_PATH, get_connection
from rail_vehicle.engineering_intake import assess_intake
from rail_vehicle.timestamp_utils import parse_iso_timestamp


REQUIRED_COLUMNS = (
    "timestamp",
    "vehicle_id",
    "speed_kmh",
    "lateral_accel",
    "vertical_accel",
)
MAX_SPEED_KMH = 600.0
MAX_ABS_ACCELERATION = 100.0
PREVIEW_LIMIT = 20
ERROR_LIMIT = 50
MAX_CSV_SIZE_MB = 50
MAX_CSV_SIZE_BYTES = MAX_CSV_SIZE_MB * 1024 * 1024
MAX_PROJECTED_WINDOW_ROWS = 10_000
_WINDOW_ID_CHUNK = 900  # Allow for SQLite builds with the older 999-variable limit.


@dataclass(frozen=True)
class BatchSampleWindow:
    """Inclusive UTC window with one-based coordinates in the full batch."""

    bounds: tuple[datetime, datetime]
    samples: list[dict[str, Any]]
    first_row: int
    batch_count: int


@dataclass
class CsvValidationResult:
    """Validation summary and source needed to stream valid rows on demand."""

    preview: list[dict[str, Any]]
    errors: list[str]
    source_row_count: int
    distinct_vehicle_count: int = 0
    minimum_timestamp: str | None = None
    maximum_timestamp: str | None = None
    sampling_summary: dict[str, Any] | None = None
    _source_content: bytes | str | None = field(default=None, repr=False)
    _vehicle_ids: dict[str, int] = field(default_factory=dict, repr=False)
    sampling_by_vehicle: dict[str, dict[str, Any]] = field(default_factory=dict)
    missing_by_field: dict[str, int] = field(default_factory=dict)
    naive_timestamp_rows: int = 0
    unknown_codes: dict[str, int] = field(default_factory=dict)
    resolutions: dict[str, str] = field(default_factory=dict)

    @property
    def is_valid(self) -> bool:
        return not self.errors and self.source_row_count > 0 and self._source_content is not None

    @property
    def source_sha256(self) -> str:
        content = self._source_content
        if content is None:
            raise ValueError("当前没有可核对的 CSV 内容。")
        return sha256(content if isinstance(content, bytes) else content.encode("utf-8")).hexdigest()

    @property
    def rows(self) -> list[dict[str, Any]]:
        """Materialize validated rows only for callers that explicitly need them."""
        return list(self.iter_rows())

    def iter_rows(self):
        """Reparse the validated immutable upload and yield rows incrementally."""
        if not self.is_valid:
            return
        yield from _iter_normalized_csv_rows(self._source_content, self._vehicle_ids)


def _make_csv_reader(content: bytes | str):
    if isinstance(content, bytes):
        stream = io.TextIOWrapper(io.BytesIO(content), encoding="utf-8-sig", newline="")
    else:
        stream = io.StringIO(content.lstrip("\ufeff"), newline="")
    return csv.reader(stream, strict=True)


def _read_headers(reader) -> tuple[list[str] | None, list[str]]:
    headers = next(reader, None)
    if not headers:
        return None, ["CSV 文件为空或缺少表头。"]

    headers = [header.strip() for header in headers]
    errors: list[str] = []
    if any(not header for header in headers):
        errors.append("CSV 表头不能包含空列名。")
    duplicates = sorted(
        header for header, count in Counter(headers).items() if count > 1
    )
    if duplicates:
        errors.append(f"CSV 存在重复列名：{', '.join(duplicates)}。")
    missing = [column for column in REQUIRED_COLUMNS if column not in headers]
    if missing:
        errors.append(f"CSV 缺少必需字段：{', '.join(missing)}。")
    return headers, errors


def _normalize_csv_row(
    values: list[str],
    headers: list[str],
    vehicle_ids: dict[str, int],
) -> tuple[dict[str, Any] | None, dict[str, str], list[str]]:
    raw = {
        header: values[index] if index < len(values) else ""
        for index, header in enumerate(headers)
    }
    if len(values) > len(headers):
        row_errors = ["列数超过表头定义"]
    else:
        row_errors = []

    missing_values = [
        column for column in REQUIRED_COLUMNS if not raw.get(column, "").strip()
    ]
    if missing_values:
        row_errors.append(f"以下字段为空：{', '.join(missing_values)}")

    parsed_timestamp: str | None = None
    timestamp_text = raw.get("timestamp", "").strip()
    if timestamp_text:
        try:
            if "T" not in timestamp_text and " " not in timestamp_text:
                raise ValueError("时间戳必须同时包含日期和时间")
            parsed = parse_iso_timestamp(timestamp_text)
            if parsed.tzinfo is not None:
                # Reject syntactically valid edge timestamps that cannot be
                # represented as UTC within datetime's supported year range.
                parsed.astimezone(timezone.utc)
            parsed_timestamp = parsed.isoformat(sep=" ")
        except OverflowError:
            row_errors.append("timestamp 超出可支持的 UTC 时间范围")
        except ValueError:
            row_errors.append(
                "timestamp 格式无效，请使用 ISO 8601 日期时间（例如 2026-10-08T09:30:00）"
            )

    vehicle_code = raw.get("vehicle_id", "").strip()
    vehicle_db_id = vehicle_ids.get(vehicle_code)
    # Unknown codes are counted once per file by validate_run_csv.
    # During the insertion pass an unresolved ID still rejects the row.

    number_values: dict[str, float] = {}
    for column in ("speed_kmh", "lateral_accel", "vertical_accel"):
        value_text = raw.get(column, "").strip()
        if not value_text:
            continue
        try:
            value = float(value_text)
        except ValueError:
            row_errors.append(f"{column} 必须是数字")
            continue
        if not math.isfinite(value):
            row_errors.append(f"{column} 必须是有限数值")
            continue
        number_values[column] = value

    speed = number_values.get("speed_kmh")
    if speed is not None and not 0 <= speed <= MAX_SPEED_KMH:
        row_errors.append(f"speed_kmh 必须在 0 至 {MAX_SPEED_KMH:g} 之间")
    for column in ("lateral_accel", "vertical_accel"):
        acceleration = number_values.get(column)
        if acceleration is not None and abs(acceleration) > MAX_ABS_ACCELERATION:
            row_errors.append(f"{column} 绝对值不能超过 {MAX_ABS_ACCELERATION:g}")

    if row_errors or parsed_timestamp is None or vehicle_db_id is None:
        return None, raw, row_errors
    return (
        {
            "timestamp": parsed_timestamp,
            "vehicle_id": vehicle_db_id,
            "speed_kmh": number_values["speed_kmh"],
            "lateral_accel": number_values["lateral_accel"],
            "vertical_accel": number_values["vertical_accel"],
        },
        raw,
        [],
    )


def _numbered_records(reader):
    end_line = reader.line_num
    for values in reader:
        first_line, end_line = end_line + 1, reader.line_num
        if values and any(value.strip() for value in values):
            yield first_line, values


def _iter_normalized_csv_rows(content: bytes | str, vehicle_ids: dict[str, int]):
    """Yield validated normalized rows; fail closed if the source changed or is malformed."""
    try:
        reader = _make_csv_reader(content)
        headers, header_errors = _read_headers(reader)
        if header_errors or headers is None:
            raise ValueError("CSV 内容与校验结果不一致。")
        for first_line, values in _numbered_records(reader):
            row, _raw, row_errors = _normalize_csv_row(values, headers, vehicle_ids)
            if row_errors or row is None:
                raise ValueError("CSV 内容与校验结果不一致。")
            yield {**row, "csv_line": first_line}
    except (csv.Error, UnicodeDecodeError):
        raise ValueError("CSV 内容与校验结果不一致。") from None


def validate_run_csv(
    content: bytes | str, vehicles: list[dict[str, Any]], *,
    resolutions: dict[str, str] | None = None,
) -> CsvValidationResult:
    """Parse and validate a CSV file without writing any database data."""
    if isinstance(content, bytes):
        content_size = len(content)
    else:
        try:
            content_size = len(content.encode("utf-8"))
        except UnicodeEncodeError:
            return CsvValidationResult(
                [], ["CSV 文件必须使用 UTF-8 编码（可包含 BOM）。"], 0
            )
    if content_size > MAX_CSV_SIZE_BYTES:
        return CsvValidationResult(
            [], [f"CSV 文件超过 {MAX_CSV_SIZE_MB} MB 大小上限。"], 0
        )
    vehicle_ids = {vehicle["vehicle_code"]: vehicle["id"] for vehicle in vehicles}
    vehicle_codes = {value: code for code, value in vehicle_ids.items()}
    # New records get temporary IDs only until the batch transaction commits.
    resolved = dict(resolutions or {})
    for i, (code, target) in enumerate(resolved.items(), 1):
        if (not code or code != code.strip() or code in vehicle_ids or
                any(ord(ch) < 32 for ch in code) or
                (target == code and len(code) > 50) or
                (target != code and (target not in vehicle_ids or target in resolved))):
            return CsvValidationResult([], ["车辆关联已失效或编号无效，请重新选择。"], 0)
        if target == code:
            vehicle_ids[code] = -i
            vehicle_codes[-i] = code
        else:
            vehicle_ids[code] = vehicle_ids[target]
    unknown = Counter()
    used = set()
    errors: list[str] = []
    preview: list[dict[str, str]] = []
    source_row_count = 0
    distinct_vehicle_ids: set[int] = set()
    minimum_timestamp: str | None = None
    maximum_timestamp: str | None = None
    minimum_timestamp_order: datetime | None = None
    maximum_timestamp_order: datetime | None = None
    sampling_timestamps: list[datetime] = []
    vehicle_timestamps: dict[str, list[datetime]] = {}
    error_details_truncated = False
    missing_by_field = Counter()
    naive_timestamp_rows = 0
    try:
        reader = _make_csv_reader(content)
        headers, header_errors = _read_headers(reader)
        if headers is None or header_errors:
            return CsvValidationResult([], header_errors, 0)
        required_indexes = {column: headers.index(column) for column in REQUIRED_COLUMNS}
        for row_number, values in _numbered_records(reader):
            source_row_count += 1
            index = required_indexes["vehicle_id"]
            code = values[index].strip() if index < len(values) else ""
            if code and code not in vehicle_ids:
                unknown[code] += 1
            if code in resolved:
                used.add(code)
            missing_by_field.update(column for column, index in required_indexes.items()
                                    if index >= len(values) or not values[index].strip())
            if error_details_truncated:
                if len(preview) < PREVIEW_LIMIT:
                    preview.append(
                        {
                            header: values[index] if index < len(values) else ""
                            for index, header in enumerate(headers)
                        }
                    )
                continue
            normalized_row, _raw, row_errors = _normalize_csv_row(
                values, headers, vehicle_ids
            )
            if len(preview) < PREVIEW_LIMIT:
                preview.append(_raw)
            if row_errors:
                row_messages = [
                    f"第 {row_number} 行：{message}。" for message in row_errors
                ]
                remaining_error_slots = max(0, ERROR_LIMIT - len(errors))
                errors.extend(row_messages[:remaining_error_slots])
                if len(row_messages) > remaining_error_slots:
                    errors.append("错误数量较多，已停止显示后续错误。")
                    error_details_truncated = True
            elif normalized_row is not None:
                distinct_vehicle_ids.add(normalized_row["vehicle_id"])
                timestamp = normalized_row["timestamp"]
                timestamp_order = datetime.fromisoformat(timestamp)
                if timestamp_order.tzinfo is None:
                    naive_timestamp_rows += 1
                    timestamp_order = timestamp_order.replace(tzinfo=timezone.utc)
                timestamp_order = timestamp_order.astimezone(timezone.utc)
                sampling_timestamps.append(timestamp_order)
                vehicle_code = vehicle_codes[normalized_row["vehicle_id"]]
                vehicle_timestamps.setdefault(vehicle_code, []).append(timestamp_order)
                if (
                    minimum_timestamp_order is None
                    or timestamp_order < minimum_timestamp_order
                ):
                    minimum_timestamp_order = timestamp_order
                    minimum_timestamp = timestamp
                if (
                    maximum_timestamp_order is None
                    or timestamp_order > maximum_timestamp_order
                ):
                    maximum_timestamp_order = timestamp_order
                    maximum_timestamp = timestamp
    except UnicodeDecodeError:
        return CsvValidationResult(
            [], ["CSV 文件必须使用 UTF-8 编码（可包含 BOM）。"], 0
        )
    except csv.Error:
        return CsvValidationResult(
            [], ["CSV 格式无效，请检查引号、列分隔符和字段长度。"], 0
        )

    if source_row_count == 0:
        errors.append("CSV 中没有可导入的数据行。")
    if unknown:
        errors.append(f"车辆编号“{next(iter(unknown))}”不存在，未登记编号共 {len(unknown)} 个，影响 {sum(unknown.values()):,} 行。")
    if used != resolved.keys():
        errors.append("关联编号与当前文件不一致，请重新选择。")
    return CsvValidationResult(
        unknown_codes=dict(unknown), resolutions=resolved,
        preview=preview,
        errors=errors,
        source_row_count=source_row_count,
        distinct_vehicle_count=len(distinct_vehicle_ids),
        minimum_timestamp=minimum_timestamp,
        maximum_timestamp=maximum_timestamp,
        sampling_summary=(
            summarize_timestamps(sampling_timestamps) if not errors else None
        ),
        _source_content=content,
        _vehicle_ids=vehicle_ids,
        missing_by_field=dict(missing_by_field),
        naive_timestamp_rows=naive_timestamp_rows,
        sampling_by_vehicle=(
            {code: review_sampling_timestamps(timestamps)
             for code, timestamps in vehicle_timestamps.items()} if not errors else {}
        ),
    )


def import_run_data(
    file_name: str,
    validation: CsvValidationResult,
    db_path: Path | str = DB_PATH,
    *, engineering_manifest: dict | None = None, source_kind: str = "unknown",
) -> int:
    """Atomically save a validated batch and its running samples."""
    if not validation.is_valid:
        raise ValueError("CSV 校验未通过，不能导入数据库。")
    if not file_name.strip():
        raise ValueError("导入文件名不能为空。")
    intake = assess_intake(validation, engineering_manifest) if engineering_manifest is not None else None
    from rail_vehicle.analysis_history import SOURCES, source_kind as resolved_source
    if source_kind not in SOURCES:
        raise ValueError("未知数据来源。")
    if intake:
        expected = resolved_source("unknown", json.dumps(intake))
        if source_kind not in ("unknown", expected):
            raise ValueError("所选来源与工程元数据的来源声明不同。")
        source_kind = expected

    try:
        with get_connection(db_path) as connection:
            cursor = connection.execute(
                "INSERT INTO import_batches (file_name, row_count, source_sha256, engineering_json, source_kind) VALUES (?, ?, ?, ?, ?)",
                (Path(file_name).name, validation.source_row_count,
                 validation.source_sha256, json.dumps(intake, ensure_ascii=False, allow_nan=False) if intake else None,
                 source_kind),
            )
            batch_id = int(cursor.lastrowid)
            assigned = {}
            for code, target in validation.resolutions.items():
                old_id = validation._vehicle_ids[code]
                if code == target:
                    if old_id >= 0:
                        raise ValueError
                    assigned[old_id] = connection.execute(
                        "INSERT INTO vehicles(vehicle_code, vehicle_type) VALUES (?, '待完善')",
                        (code,),
                    ).lastrowid
                elif not connection.execute(
                    """SELECT 1 FROM vehicles WHERE id=? AND vehicle_code=?
                       AND NOT EXISTS (SELECT 1 FROM vehicles WHERE vehicle_code=?)""",
                    (old_id, target, code),
                ).fetchone():
                    raise ValueError
                connection.execute(
                    "INSERT INTO batch_vehicle_links(batch_id, csv_code, target_code, vehicle_id) VALUES (?,?,?,?)",
                    (batch_id, code, target, assigned.get(old_id, old_id)),
                )

            inserted_row_count = 0

            def rows_for_import():
                nonlocal inserted_row_count
                for row in validation.iter_rows():
                    inserted_row_count += 1
                    yield {**row, "vehicle_id": assigned.get(row["vehicle_id"], row["vehicle_id"]),
                           "csv_line": row.get("csv_line"), "batch_id": batch_id}

            connection.executemany(
                """INSERT INTO run_samples
                   (batch_id, vehicle_id, timestamp, speed_kmh, lateral_accel, vertical_accel, csv_line)
                   VALUES (:batch_id, :vehicle_id, :timestamp, :speed_kmh,
                           :lateral_accel, :vertical_accel, :csv_line)""",
                rows_for_import(),
            )
            if inserted_row_count != validation.source_row_count:
                raise ValueError("CSV row count changed after validation")
            return batch_id
    except ValueError:
        raise ValueError("CSV 内容在导入阶段无法重新校验，本次导入已回滚。") from None
    except sqlite3.IntegrityError:
        raise ValueError("数据完整性校验失败，本次导入已回滚。") from None
    except sqlite3.Error:
        raise ValueError("数据库暂时无法保存运行数据，本次导入已回滚，请稍后重试。") from None
    except OSError:
        raise ValueError("无法访问数据库文件，本次导入未完成。请检查本地目录权限后重试。") from None


def list_import_batches(db_path: Path | str = DB_PATH) -> list[dict[str, Any]]:
    """Return import history, newest batch first."""
    with get_connection(db_path) as connection:
        rows = connection.execute(
            """SELECT id, file_name, row_count, imported_at
               FROM import_batches ORDER BY imported_at DESC, id DESC"""
        ).fetchall()
    return [dict(row) for row in rows]


def list_batch_vehicles(batch_id: int, db_path: Path | str = DB_PATH) -> list[dict[str, Any]]:
    """Return actual vehicles and their row counts in a batch, without loading samples."""
    with get_connection(db_path) as connection:
        rows = connection.execute(
            """SELECT v.id, v.vehicle_code, COUNT(*) AS sample_count
               FROM run_samples AS s JOIN vehicles AS v ON v.id = s.vehicle_id
               WHERE s.batch_id = ? GROUP BY v.id, v.vehicle_code
               ORDER BY v.vehicle_code COLLATE NOCASE, v.id""",
            (batch_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def list_vehicle_batches(
    vehicle_id: int, db_path: Path | str = DB_PATH
) -> list[dict[str, Any]]:
    """List import batches containing samples for the selected vehicle."""
    with get_connection(db_path) as connection:
        rows = connection.execute(
            """SELECT b.id, b.file_name, b.imported_at, b.source_sha256, b.source_kind, b.engineering_json, COUNT(s.id) AS sample_count
               FROM import_batches AS b
               JOIN run_samples AS s ON s.batch_id = b.id
               WHERE s.vehicle_id = ?
               GROUP BY b.id, b.file_name, b.imported_at
               ORDER BY b.imported_at DESC, b.id DESC""",
            (vehicle_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def list_batch_samples(
    vehicle_id: int, batch_id: int, db_path: Path | str = DB_PATH
) -> list[dict[str, Any]]:
    """Fetch one vehicle's samples from a selected import batch."""
    with get_connection(db_path) as connection:
        rows = connection.execute(
            """SELECT id AS sample_id, timestamp, speed_kmh, lateral_accel, vertical_accel, csv_line
               FROM run_samples
               WHERE vehicle_id = ? AND batch_id = ?
               ORDER BY timestamp, id""",
            (vehicle_id, batch_id),
        ).fetchall()
    samples = [dict(row) for row in rows]

    def chronological_key(sample: dict[str, Any]) -> tuple[int, datetime]:
        try:
            return 0, _stored_utc_time(sample["timestamp"])
        except (OverflowError, TypeError, ValueError):
            # Keep malformed legacy rows visible to callers, which report the
            # invalid timestamp, while sorting valid records deterministically.
            return 1, datetime.max.replace(tzinfo=timezone.utc)

    return sorted(samples, key=chronological_key)


def _stored_utc_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def list_batch_sample_window(
    vehicle_id: int, batch_id: int, start: datetime, end: datetime,
    db_path: Path | str = DB_PATH,
) -> BatchSampleWindow | None:
    """Read a narrow UTC window without loading the whole batch's observations.

    ``None`` requests the normal full read when the batch is empty, storage has
    legacy timestamps the fast path cannot sort, or the window is too dense.
    """
    if start.tzinfo is None or end.tzinfo is None or start > end:
        raise ValueError("窗口必须是有效的 UTC 时间范围。")
    with get_connection(db_path) as connection:
        # Both reads must see the same rows, even if another connection writes.
        connection.execute("BEGIN")
        timeline = connection.cursor()
        timeline.row_factory = None
        timeline.execute("SELECT id, timestamp FROM run_samples WHERE batch_id = ? AND vehicle_id = ?",
                         (batch_id, vehicle_id))
        first = last = None
        before = batch_count = 0
        selected: list[tuple[datetime, str, int]] = []
        for sample_id, raw_time in timeline:
            batch_count += 1
            try:
                instant = _stored_utc_time(raw_time)
            except (OverflowError, TypeError, ValueError):
                return None
            if first is None or instant < first:
                first = instant
            if last is None or instant > last:
                last = instant
            if instant < start:
                before += 1
            elif instant <= end:
                if len(selected) == MAX_PROJECTED_WINDOW_ROWS:
                    return None
                selected.append((instant, raw_time, sample_id))
        if first is None or last is None:
            return None

        # Match the complete reader's stable UTC order and keep duplicate rows.
        sample_ids = [sample_id for _, _, sample_id in sorted(selected)]
        payload_by_id = {}
        for offset in range(0, len(sample_ids), _WINDOW_ID_CHUNK):
            ids = sample_ids[offset:offset + _WINDOW_ID_CHUNK]
            placeholders = ", ".join("?" for _ in ids)
            for row in connection.execute(
                f"""SELECT id AS sample_id, timestamp, speed_kmh, lateral_accel, vertical_accel, csv_line
                    FROM run_samples WHERE id IN ({placeholders})""", ids,
            ):
                sample = dict(row)
                payload_by_id[sample["sample_id"]] = sample
        return BatchSampleWindow((first, last), [payload_by_id[sample_id] for sample_id in sample_ids],
                                 first_row=before + 1, batch_count=batch_count)
