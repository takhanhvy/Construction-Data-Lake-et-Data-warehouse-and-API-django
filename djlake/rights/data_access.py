from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

import pandas as pd
from django.conf import settings
from django.utils import timezone

from .utils import resolve_resource

logger = logging.getLogger(__name__)

SUPPORTED_SUFFIXES = {".parquet", ".json", ".jsonl", ".csv"}
MAX_PAGE_SIZE = 10


@dataclass
class QueryResult:
    total: int
    page: int
    page_size: int
    records: List[Dict]


def _collect_files(base_path: Path) -> List[Path]:
    if base_path.is_file():
        return [base_path]

    files: List[Path] = []
    for path in sorted(base_path.rglob("*")):
        if path.suffix.lower() in SUPPORTED_SUFFIXES:
            files.append(path)
    return files


def _read_file(path: Path) -> pd.DataFrame:
    suffix = path.suffix.lower()
    if suffix == ".parquet":
        return pd.read_parquet(path)
    if suffix in {".json", ".jsonl"}:
        return pd.read_json(path, lines=True)
    if suffix == ".csv":
        return pd.read_csv(path)
    raise ValueError(f"Format non supporté: {path}")


def _coalesce_columns(df: pd.DataFrame, candidates: Sequence[str]) -> Optional[str]:
    for col in candidates:
        if col in df.columns:
            return col
    return None


def _sanitize_records(df: pd.DataFrame) -> List[Dict]:
    safe_df = df.where(pd.notnull(df), None)
    return safe_df.to_dict(orient="records")


def _apply_string_filter(df: pd.DataFrame, column_names: Iterable[str], value: Optional[str]) -> pd.DataFrame:
    if not value:
        return df
    for column in column_names:
        if column in df.columns:
            return df[df[column].astype(str).str.lower() == value.lower()]
    return df


def _apply_numeric_filter(
    df: pd.DataFrame,
    column_names: Iterable[str],
    eq: Optional[float] = None,
    gt: Optional[float] = None,
    lt: Optional[float] = None,
) -> pd.DataFrame:
    column = _coalesce_columns(df, column_names)
    if not column:
        return df
    numeric_df = df.copy()
    numeric_df[column] = pd.to_numeric(numeric_df[column], errors="coerce")
    if eq is not None:
        numeric_df = numeric_df[numeric_df[column] == eq]
    if gt is not None:
        numeric_df = numeric_df[numeric_df[column] > gt]
    if lt is not None:
        numeric_df = numeric_df[numeric_df[column] < lt]
    return numeric_df


def _apply_projection(df: pd.DataFrame, fields: Optional[List[str]]) -> pd.DataFrame:
    if not fields:
        return df
    columns = [col for col in fields if col in df.columns]
    if not columns:
        return df
    return df[columns]


def load_dataframe(resource_path: str) -> pd.DataFrame:
    base = resolve_resource(resource_path)
    files = _collect_files(base)
    if not files:
        raise FileNotFoundError(f"Aucun fichier trouvé pour {resource_path}")

    frames = []
    for path in files:
        try:
            frames.append(_read_file(path))
        except ValueError:
            continue
    if not frames:
        df = pd.DataFrame()
    else:
        df = pd.concat(frames, ignore_index=True)

    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def query_dataset(
    resource_path: str,
    *,
    page: int = 1,
    page_size: int = MAX_PAGE_SIZE,
    fields: Optional[List[str]] = None,
    filters: Optional[Dict[str, str]] = None,
) -> QueryResult:
    df = load_dataframe(resource_path)
    filters = filters or {}

    df = _apply_string_filter(df, ["payment_method"], filters.get("payment_method"))
    df = _apply_string_filter(df, ["country", "user_country"], filters.get("country"))
    df = _apply_string_filter(df, ["product_category"], filters.get("product_category"))
    df = _apply_string_filter(df, ["status"], filters.get("status"))

    df = _apply_numeric_filter(
        df,
        ["amount", "total_amount", "price"],
        eq=_maybe_float(filters.get("amount_eq")),
        gt=_maybe_float(filters.get("amount_gt")),
        lt=_maybe_float(filters.get("amount_lt")),
    )
    df = _apply_numeric_filter(
        df,
        ["customer_rating", "rating"],
        eq=_maybe_float(filters.get("customer_rating_eq")),
        gt=_maybe_float(filters.get("customer_rating_gt")),
        lt=_maybe_float(filters.get("customer_rating_lt")),
    )

    df = _apply_projection(df, fields)

    total = len(df.index)
    page = max(page, 1)
    page_size = max(1, min(page_size, MAX_PAGE_SIZE))
    start = (page - 1) * page_size
    end = start + page_size
    page_df = df.iloc[start:end]

    return QueryResult(
        total=total,
        page=page,
        page_size=page_size,
        records=_sanitize_records(page_df),
    )


def _maybe_float(value: Optional[str]) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _ensure_timestamp(df: pd.DataFrame) -> Optional[str]:
    ts_col = _coalesce_columns(df, ["timestamp", "event_time", "created_at", "snapshot_date"])
    if ts_col and ts_col in df.columns:
        df[ts_col] = pd.to_datetime(df[ts_col], errors="coerce")
        return ts_col
    return None


def compute_spent_last_minutes(df: pd.DataFrame, minutes: int = 5) -> Dict[str, float]:
    if df.empty:
        return {"amount": 0.0, "count": 0}
    timestamp_col = _ensure_timestamp(df)
    amount_col = _coalesce_columns(df, ["amount", "total_amount", "price"])
    if not timestamp_col or not amount_col:
        return {"amount": 0.0, "count": 0}

    threshold = timezone.now() - timedelta(minutes=minutes)
    mask = df[timestamp_col] >= threshold
    window = df.loc[mask]
    total_amount = float(window[amount_col].fillna(0).astype(float).sum())
    count = int(len(window.index))
    return {"amount": round(total_amount, 2), "count": count}


def compute_total_per_user(df: pd.DataFrame) -> List[Dict]:
    user_col = _coalesce_columns(df, ["user_id", "customer_id"])
    txn_col = _coalesce_columns(df, ["transaction_type", "status"])
    amount_col = _coalesce_columns(df, ["amount", "total_amount", "price"])
    if not user_col or not amount_col:
        return []
    group_cols = [user_col]
    if txn_col:
        group_cols.append(txn_col)
    grouped = (
        df[group_cols + [amount_col]]
        .fillna({amount_col: 0})
        .groupby(group_cols, dropna=False)
        .sum(numeric_only=True)
        .reset_index()
    )
    grouped = grouped.rename(
        columns={
            user_col: "user",
            txn_col or user_col: "transaction_type",
            amount_col: "total_amount",
        }
    )
    return _sanitize_records(grouped)


def compute_top_products(df: pd.DataFrame, limit: int = 5) -> List[Dict]:
    product_col = _coalesce_columns(df, ["product_id", "product", "product_name"])
    if not product_col:
        return []
    grouped = (
        df[product_col]
        .value_counts(dropna=True)
        .head(limit)
        .reset_index()
        .rename(columns={"index": "product", product_col: "count"})
    )
    return _sanitize_records(grouped)


def list_all_resources(root: Optional[Path] = None) -> List[str]:
    root = root or Path(settings.DATA_LAKE_ROOT)
    resources = []
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES:
            rel = path.relative_to(root).as_posix()
            resources.append(rel)
    return resources


def get_specific_version(resource_path: str, version: str) -> Path:
    normalized = resource_path.rstrip("/")
    if not normalized.startswith("tables/"):
        raise ValueError("Versioning uniquement disponible pour les tables.")
    base = f"{normalized}/version={version}"
    return resolve_resource(base)


def extract_transaction(df: pd.DataFrame, transaction_id: str) -> Optional[Dict]:
    tx_col = _coalesce_columns(df, ["transaction_id", "id"])
    if not tx_col or tx_col not in df.columns:
        return None
    matches = df[df[tx_col].astype(str) == str(transaction_id)]
    if matches.empty:
        return None
    record = matches.iloc[0].to_dict()
    for key, value in list(record.items()):
        if isinstance(value, (pd.Timestamp, datetime)):
            record[key] = value.isoformat()
    return record


def full_text_search(resources: Iterable[str], needle: str, from_date: Optional[str] = None, limit: int = 20) -> Dict:
    matches: List[Dict] = []
    scanned_resources: List[str] = []
    parsed_date = None
    if from_date:
        try:
            parsed_date = datetime.fromisoformat(from_date)
        except ValueError:
            parsed_date = None

    for resource in resources:
        try:
            df = load_dataframe(resource)
        except FileNotFoundError:
            continue
        scanned_resources.append(resource)
        subset = df
        if parsed_date:
            ts_col = _ensure_timestamp(subset)
            if ts_col:
                subset = subset[subset[ts_col] >= parsed_date]
        for row in _sanitize_records(subset):
            if parsed_date:
                ts_str = row.get("timestamp") or row.get("event_time") or row.get("created_at")
                if ts_str:
                    try:
                        if datetime.fromisoformat(str(ts_str).replace("Z", "")) < parsed_date:
                            continue
                    except ValueError:
                        pass
            row_text = json.dumps(row, ensure_ascii=False).lower()
            if needle.lower() in row_text:
                matches.append({"resource": resource, "record": row})
                if len(matches) >= limit:
                    break
        if len(matches) >= limit:
            break

    return {
        "query": needle,
        "matches": matches,
        "resources_scanned": scanned_resources,
        "suggested_engine": "OpenSearch / Elasticsearch pour la recherche plein texte",
    }
