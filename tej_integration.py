"""TEJ REST integration for TWSE Pro.

TEJ credentials are read only from the server environment.  The module adds
admin-authenticated GET routes to the existing TWSE Pro Handler and leaves the
existing TWSE/TPEx/FinMind and Gemini handlers intact.
Python 3.9+; standard library only.
"""
from __future__ import annotations

import gzip
import io
import json
import os
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode
from urllib.request import Request, urlopen

TEJ_TABLES = {
    "prices": "TRAIL/TAPRCD",
    "foreign": "TRAIL/TAQFII",
    "institutional": "TRAIL/TATINST1",
    "margin": "TRAIL/TAGIN",
    "revenue": "TRAIL/TASALE",
    "account_dictionary": "TRAIL/TAIACC",
    "financial_values": "TRAIL/TAIM1A",
}
TABLE_LABELS = {
    "prices": "歷史股價與估值指標",
    "foreign": "外資持股資料",
    "institutional": "三大法人買賣資料",
    "margin": "融資融券與借券資料",
    "revenue": "月營收資料",
    "account_dictionary": "會計科目字典",
    "financial_values": "財報會計科目數值",
}

# These are the column IDs visible in the user's supplied TEJ table screenshots.
# Optional columns are selected only when the live metadata confirms they exist.
FIXED_COLUMNS = {
    "prices": (
        "open_d", "high_d", "low_d", "close_d", "volume", "amount", "roi",
        "per_tej", "pbr_tej", "div_yid",
    ),
    "foreign": ("ttl_stk", "inv_pct", "rem_stk", "rem_pct", "qfi_sno", "lmt", "mv3"),
    "institutional": (),
    "margin": (),
    "revenue": (
        "d0001", "d0002", "d0003", "d0004", "d0005", "d0006", "d0007",
        "t8107", "t8111", "r18", "t8133", "t8134", "r25", "r26", "r26a",
    ),
    "account_dictionary": ("id", "code", "acseq", "cname", "ename", "unit", "cgrp", "egrp"),
    "financial_values": ("acc_code", "acc_value"),
}
COLUMN_KEYWORDS = {
    "foreign": ("外資", "持股", "投資", "可投資", "股數", "比率", "比例", "qfi_"),
    "institutional": ("外資", "投信", "自營商", "法人", "買賣超", "買進", "賣出", "買超", "賣超", "qfi_", "fund_", "dlr_"),
    "margin": ("融資", "融券", "借券", "餘額", "增減", "使用率", "張數", "gin", "buy_l", "sell_l", "buy_s", "sell_s", "chg_la", "chg_sa", "short_la"),
}
FINANCIAL_ACCOUNT_TERMS = (
    "營業收入", "營業毛利", "營業利益", "稅前淨利", "本期淨利", "歸屬母公司",
    "每股盈餘", "資產總計", "負債總計", "權益總計", "營業活動", "現金及約當現金", "存貨",
)

_CACHE = {}
_CACHE_LOCK = threading.Lock()
_RATE_LOCK = threading.Lock()
# TEJ REST may reject overlapping requests with HTTP 400 (禁止並行處理).
# Serialize every upstream request across all routes in this process.
_API_REQUEST_LOCK = threading.RLock()
_RATE_BUCKETS = {}
_MAX_BYTES = 30_000_000
_TAIPEI = timezone(timedelta(hours=8))


class TejError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def _cached(key, ttl, loader):
    now = time.time()
    with _CACHE_LOCK:
        item = _CACHE.get(key)
        if item and now - item[0] < ttl:
            return item[1]
    value = loader()
    with _CACHE_LOCK:
        _CACHE[key] = (time.time(), value)
    return value


def _api_key():
    value = os.environ.get("TEJ_API_KEY", "").strip()
    if not value:
        raise TejError("Render 尚未設定 TEJ_API_KEY。請到 Render → Environment 新增 TEJ_API_KEY。", 503)
    return value


def _decode_response_body(raw, headers=None):
    """Decode TEJ response bytes, including gzip bodies returned with or without headers."""
    headers = headers or {}
    try:
        encoding = str(headers.get("Content-Encoding", "") or "").lower()
    except Exception:
        encoding = ""

    is_gzip = "gzip" in encoding or bytes(raw[:3]) == b"\x1f\x8b\x08"
    if is_gzip:
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(raw), mode="rb") as stream:
                decoded = stream.read(_MAX_BYTES + 1)
            if len(decoded) > _MAX_BYTES:
                raise TejError("TEJ 解壓縮後資料超過安全大小限制，請縮小查詢範圍。", 502)
            return decoded
        except TejError:
            raise
        except (OSError, EOFError, ValueError) as exc:
            raise ValueError("TEJ GZIP 回應解壓縮失敗：" + str(exc)[:100])
    return raw


def _response_text(raw, headers=None):
    decoded = _decode_response_body(raw, headers)
    charset = "utf-8-sig"
    try:
        if hasattr(headers, "get_content_charset"):
            charset = headers.get_content_charset() or charset
    except Exception:
        pass
    return decoded.decode(charset, "replace")


def _error_detail(text):
    """Extract a useful message from JSON error payloads, otherwise return text."""
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return str(text).strip() or "上游服務未提供錯誤內容"
    if isinstance(payload, dict):
        for name in ("error", "message", "detail", "msg", "description"):
            value = payload.get(name)
            if isinstance(value, dict):
                value = value.get("message") or value.get("detail") or value.get("error")
            if value:
                return str(value)
    return json.dumps(payload, ensure_ascii=False)


def _api_json(path, params=None, timeout=24, include_key=True):
    key = _api_key()
    query = dict(params or {})
    if include_key:
        query["api_key"] = key
    base = os.environ.get("TEJ_API_BASE", "https://api.tej.com.tw/api/").strip().rstrip("/") + "/"
    url = base + str(path).lstrip("/") + "?" + urlencode(query, doseq=True)
    request = Request(url, headers={
        "User-Agent": "TWSE-Pro-TEJ/2.0",
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
    })
    try:
        with _API_REQUEST_LOCK:
            with urlopen(request, timeout=timeout) as response:
                raw = response.read(_MAX_BYTES + 1)
                headers = response.headers
        if len(raw) > _MAX_BYTES:
            raise TejError("TEJ 回傳資料超過安全大小限制，請縮小日期範圍或每頁筆數。", 502)
        payload = json.loads(_response_text(raw, headers))
        if isinstance(payload, dict) and payload.get("error"):
            detail = payload.get("error")
            if isinstance(detail, dict):
                detail = detail.get("message") or detail.get("detail") or "TEJ API 回報錯誤"
            detail_text = str(detail)[:180]
            lowered = detail_text.lower()
            if any(term in lowered for term in ("permission", "unauthorized", "forbidden", "no access", "權限不足", "未授權")):
                raise TejError("API 權限不足：TEJ 帳號未獲得此資料表或功能的存取授權。", 403)
            raise TejError("TEJ API：" + detail_text, 502)
        return payload
    except HTTPError as exc:
        try:
            error_raw = exc.read(_MAX_BYTES + 1)
            if len(error_raw) > _MAX_BYTES:
                detail = "TEJ 錯誤回應超過安全大小限制"
            else:
                detail = _error_detail(_response_text(error_raw, exc.headers))
        except TejError:
            raise
        except Exception as decode_exc:
            detail = "TEJ 錯誤回應解碼失敗：" + str(decode_exc)[:100]
        detail = detail.replace(key, "***")[:300]
        if exc.code in (401, 403):
            raise TejError("TEJ API Key 無效、到期，或目前方案沒有該資料表權限。", 403)
        if exc.code == 404:
            raise TejError("TEJ 找不到指定資料表或 API 路徑，請確認資料表代碼。", 404)
        if exc.code == 429:
            raise TejError("TEJ API 呼叫次數或資料筆數額度可能已達上限。", 429)
        raise TejError("TEJ API HTTP %s：%s" % (exc.code, detail), 502)
    except TejError:
        raise
    except (URLError, TimeoutError, OSError) as exc:
        raise TejError("TEJ API 連線失敗或逾時：" + str(exc)[:140], 503)
    except (ValueError, UnicodeError):
        raise TejError("TEJ API 回傳內容不是有效 JSON。", 502)


def _key_info():
    key = _api_key()
    return _cached(
        ("tej-key-info", hash(key)), 30,
        lambda: _api_json("apiKeyInfo/" + quote(key, safe=""), include_key=False),
    )


def _catalog():
    info = _key_info()
    user = info.get("user") if isinstance(info, dict) else {}
    user = user if isinstance(user, dict) else {}
    raw = user.get("tables") or info.get("tables") or {}
    items = []
    if isinstance(raw, dict):
        iterable = raw.items()
    elif isinstance(raw, list):
        iterable = [("", item) for item in raw]
    else:
        iterable = []
    for key, value in iterable:
        value = value if isinstance(value, dict) else {}
        table_id = str(value.get("tableId") or value.get("id") or key).strip().upper()
        if re.fullmatch(r"[A-Z0-9_-]+/[A-Z0-9_-]+", table_id):
            items.append({
                "tableId": table_id,
                "startUsageDate": value.get("startUsageDate"),
                "endUsageDate": value.get("endUsageDate"),
                "dataStartYear": value.get("dataStartYear"),
                "dataEndYear": value.get("dataEndYear"),
            })
    # De-duplicate table IDs while preserving deterministic order.
    unique = {item["tableId"]: item for item in items}
    return [unique[key] for key in sorted(unique)]


def _status():
    info = _key_info()
    user = info.get("user") if isinstance(info, dict) else {}
    user = user if isinstance(user, dict) else {}
    tables = _catalog()
    return {
        "configured": True,
        "valid": bool(tables),
        "tableCount": len(tables),
        "tables": tables,
        "account": {
            "startDate": info.get("startDate") or user.get("subscritionStartDate"),
            "endDate": info.get("endDate") or user.get("subscritionEndDate"),
        },
        "usage": {
            "dailyCallLimit": info.get("reqDayLimit"),
            "dailyCallsUsed": info.get("todayReqCount"),
            "dailyRowLimit": info.get("rowsDayLimit"),
            "dailyRowsUsed": info.get("todayRows"),
            "monthlyRowLimit": info.get("rowsMonthLimit"),
            "monthlyRowsUsed": info.get("monthRows"),
        },
        "checkedAt": datetime.now(_TAIPEI).isoformat(timespec="seconds"),
    }


def _authorize_table(table):
    table = str(table or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9_-]+/[A-Z0-9_-]+", table):
        raise TejError("資料表格式錯誤，應為 TRAIL/TAPRCD 這種格式。", 400)
    allowed = {item["tableId"] for item in _catalog()}
    if table not in allowed:
        raise TejError("目前這組 TEJ API Key 未授權資料表：" + table, 403)
    return table


def _metadata(table):
    table = _authorize_table(table)

    def loader():
        db_code, table_code = table.split("/", 1)
        payload = _api_json("datatables/%s/%s/metadata" % (db_code, table_code))
        result = payload.get("datatable", payload) if isinstance(payload, dict) else None
        if not isinstance(result, dict):
            raise TejError("TEJ metadata 回傳格式不正確。", 502)
        return result

    return _cached(("tej-metadata", table), 86400, loader)


def _column_meta(metadata):
    return [item for item in (metadata.get("columns") or []) if isinstance(item, dict) and item.get("name")]


def _allowed_fields(metadata):
    result = set(str(x) for x in (metadata.get("filters") or []) if x)
    result.update(str(item["name"]) for item in _column_meta(metadata))
    return result


def _selected_columns(dataset_key, metadata, max_columns=36):
    fields = _column_meta(metadata)
    available = {str(item["name"]) for item in fields}
    if dataset_key == "account_dictionary":
        preferred = list(FIXED_COLUMNS[dataset_key])
    else:
        preferred = [name for name in ("coid", "mdate") if name in available]
        preferred += [name for name in FIXED_COLUMNS.get(dataset_key, ()) if name in available]

    selected = []
    for name in preferred:
        if name in available and name not in selected:
            selected.append(name)

    keywords = COLUMN_KEYWORDS.get(dataset_key, ())
    if keywords:
        for item in fields:
            name = str(item.get("name") or "")
            desc = " ".join(str(item.get(key) or "") for key in ("name", "cname", "description"))
            if name and name not in selected and any(word in desc for word in keywords):
                selected.append(name)

    # For the user's company-trading tables, keep the metadata-driven field list
    # broad enough to show the actual TEJ schema, but bounded for response size.
    if len(selected) <= 2:
        for item in fields:
            name = str(item.get("name") or "")
            if name and name not in selected:
                selected.append(name)
            if len(selected) >= min(12, max_columns):
                break

    return selected[:max_columns]


def _rows_from_payload(payload, fallback_columns):
    table_data = payload.get("datatable", payload) if isinstance(payload, dict) else {}
    if not isinstance(table_data, dict):
        raise TejError("TEJ 資料回傳格式不正確。", 502)
    columns = table_data.get("columns") or fallback_columns or []
    names = [
        str(item.get("name")) if isinstance(item, dict) else str(item)
        for item in columns
    ]
    rows = []
    for raw in table_data.get("data") or []:
        if isinstance(raw, dict):
            rows.append(dict(raw))
        elif isinstance(raw, (list, tuple)):
            rows.append({names[i]: raw[i] for i in range(min(len(names), len(raw)))})
    meta = payload.get("meta") if isinstance(payload, dict) else {}
    meta = meta if isinstance(meta, dict) else {}
    cursor = meta.get("next_cursor_id") or table_data.get("next_cursor_id")
    return columns, rows, cursor


def _fetch_table(table, filters=None, limit=300, cursor_id="", columns=None, sort=""):
    table = _authorize_table(table)
    metadata = _metadata(table)
    available = _allowed_fields(metadata)
    params = {"opts.per_page": max(1, min(int(limit or 300), 10000))}

    for key, value in (filters or {}).items():
        if value is None or str(value).strip() == "":
            continue
        match = re.fullmatch(r"([A-Za-z0-9_]+)(?:\.(gt|gte|lt|lte|ne))?", str(key))
        if not match:
            raise TejError("篩選欄位格式不正確：" + str(key), 400)
        field = match.group(1)
        if field not in available:
            raise TejError("資料表 " + table + " 不支援欄位篩選：" + field, 400)
        params[str(key)] = str(value)[:200]

    if columns:
        selected = [str(x).strip() for x in columns if str(x).strip()]
        if not selected or len(selected) > 40 or any(x not in available for x in selected):
            raise TejError("指定欄位不存在或超過 40 欄。", 400)
        params["opts.columns"] = ",".join(selected)

    if sort:
        match = re.fullmatch(r"([A-Za-z0-9_]+)(?:\.(asc|desc))?", str(sort))
        if not match or match.group(1) not in available:
            raise TejError("排序欄位不存在。", 400)
        params["opts.sort"] = match.group(1) + "." + (match.group(2) or "asc")

    if cursor_id:
        cursor_id = str(cursor_id)
        if len(cursor_id) > 256 or not re.fullmatch(r"[A-Za-z0-9_-]+", cursor_id):
            raise TejError("TEJ 分頁游標格式不正確。", 400)
        params = {"opts.cursor_id": cursor_id}

    db_code, table_code = table.split("/", 1)
    payload = _api_json("datatables/%s/%s.json" % (db_code, table_code), params)
    returned_columns, rows, next_cursor = _rows_from_payload(payload, _column_meta(metadata))
    return {
        "table": table,
        "tableName": metadata.get("name") or table,
        "description": metadata.get("description") or "",
        "columns": returned_columns,
        "rows": rows,
        "count": len(rows),
        "nextCursorId": next_cursor,
        "source": "TEJ REST API",
        "filters": filters or {},
    }


def _table_access_map():
    return {item["tableId"]: item for item in _catalog()}


def _date_string(value):
    raw = str(value or "").strip()
    if not raw:
        return ""
    # TEJ documents ISO timestamps; use the date portion for chart keys.
    if re.match(r"^\d{4}-\d{2}-\d{2}", raw):
        return raw[:10]
    if re.fullmatch(r"\d{8}", raw):
        return raw[:4] + "-" + raw[4:6] + "-" + raw[6:8]
    if re.fullmatch(r"\d{7}", raw):
        return str(int(raw[:3]) + 1911) + "-" + raw[3:5] + "-" + raw[5:7]
    return ""


def _number(value):
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").strip().replace(",", "").replace("－", "-").replace("＋", "+")
    if not text or text in ("--", "---", "N/A", "-", "—"):
        return None
    try:
        result = float(text)
        return result if result == result and abs(result) < 1e17 else None
    except (TypeError, ValueError):
        return None


def _fetch_dataset(dataset_key, code, start_date, end_date, limit, account_codes=None):
    table = TEJ_TABLES[dataset_key]
    access = _table_access_map()
    if table not in access:
        return {
            "key": dataset_key, "table": table, "label": TABLE_LABELS[dataset_key],
            "status": "not_authorized", "columns": [], "rows": [],
            "error": "目前 TEJ API Key 未授權此資料表。",
        }

    metadata = _metadata(table)
    allowed = _allowed_fields(metadata)
    if dataset_key != "account_dictionary":
        missing_filters = [name for name in ("coid", "mdate") if name not in allowed]
        if missing_filters:
            raise TejError(
                table + " 缺少必要的公司／日期欄位，已停止未篩選查詢：" + ", ".join(missing_filters),
                502,
            )
    columns = _selected_columns(dataset_key, metadata)
    filters = {}
    if dataset_key == "account_dictionary":
        wanted = list(dict.fromkeys(str(value).strip() for value in (account_codes or []) if str(value).strip()))[:120]
        if wanted and "code" in allowed:
            filters["code"] = ",".join(wanted)
    else:
        if "coid" in allowed:
            filters["coid"] = code
        if "mdate" in allowed:
            filters["mdate.gte"] = start_date
            filters["mdate.lte"] = end_date
    sort = "mdate.desc" if "mdate" in allowed else ""
    result = _fetch_table(table, filters, limit=limit, columns=columns, sort=sort)
    rows = result["rows"]
    if "mdate" in allowed:
        rows.sort(key=lambda row: _date_string(row.get("mdate")), reverse=True)
    return {
        "key": dataset_key,
        "table": table,
        "label": TABLE_LABELS[dataset_key],
        "status": "ok",
        "columns": result["columns"],
        "rows": rows,
        "count": len(rows),
        "asOf": max((_date_string(row.get("mdate")) for row in rows), default=None) or None,
        "description": result.get("description") or metadata.get("description") or "",
    }


def _account_map(rows):
    mapping = {}
    for row in rows or []:
        code = str(row.get("code") or "").strip()
        if code:
            mapping[code] = {
                "name": str(row.get("cname") or code),
                "englishName": str(row.get("ename") or ""),
                "unit": str(row.get("unit") or "-"),
                "group": str(row.get("cgrp") or ""),
                "sequence": row.get("acseq"),
            }
    return mapping


def _compact_ai_context(datasets, code, years):
    preferred = {
        "prices": ("coid", "mdate", "close_d", "volume", "roi", "per_tej", "pbr_tej", "div_yid"),
        "foreign": ("coid", "mdate", "ttl_stk", "inv_pct", "rem_stk", "rem_pct"),
        "revenue": (
            "coid", "mdate", "d0001", "d0002", "d0003", "d0004", "d0005",
            "d0006", "d0007", "t8107", "t8111", "r18", "t8133", "t8134", "r25", "r26",
        ),
        "financial_values": ("coid", "mdate", "acc_code", "accountName", "acc_value", "accountUnit"),
    }
    row_limits = {
        "prices": 3, "foreign": 3, "institutional": 2,
        "margin": 2, "revenue": 5, "financial_values": 24,
    }
    compact = {}
    for key in ("prices", "foreign", "institutional", "margin", "revenue", "financial_values"):
        dataset = datasets.get(key) or {}
        source_columns = [item for item in (dataset.get("columns") or []) if isinstance(item, dict)]
        available = {str(item.get("name")): item for item in source_columns if item.get("name")}
        if key == "financial_values":
            available.setdefault("accountName", {"name": "accountName", "cname": "會計科目", "unit": "-"})
            available.setdefault("accountUnit", {"name": "accountUnit", "cname": "單位", "unit": "-"})
        selected = [name for name in preferred.get(key, ()) if name in available]
        if key in ("institutional", "margin"):
            keywords = COLUMN_KEYWORDS.get(key, ())
            for item in source_columns:
                name = str(item.get("name") or "")
                desc = " ".join(str(item.get(field) or "") for field in ("name", "cname", "description"))
                if name and name not in selected and any(word in desc for word in keywords):
                    selected.append(name)
        source_rows = list(dataset.get("rows") or [])
        if not selected:
            selected = list(available)[:8] or (list(source_rows[0].keys())[:8] if source_rows else [])
        selected = selected[:12]

        rows = []
        if key == "financial_values":
            dates = sorted({_date_string(row.get("mdate")) for row in source_rows if row.get("mdate")}, reverse=True)[:2]
            selected_rows = [row for row in source_rows if _date_string(row.get("mdate")) in dates]
            important = [row for row in selected_rows if any(term in str(row.get("accountName") or "") for term in FINANCIAL_ACCOUNT_TERMS)]
            source_rows = (important or selected_rows)[:row_limits[key]]
        else:
            source_rows = source_rows[:row_limits.get(key, 2)]
        for row in source_rows:
            rows.append({name: row.get(name) for name in selected if name in row})

        compact[key] = {
            "table": dataset.get("table"),
            "label": dataset.get("label"),
            "status": dataset.get("status"),
            "asOf": dataset.get("asOf"),
            "columns": [
                {field: available[name].get(field) for field in ("name", "cname", "unit") if available[name].get(field) is not None}
                for name in selected if name in available
            ],
            "rows": rows,
            "error": dataset.get("error"),
        }
    return {
        "source": "TEJ REST API",
        "database": "TRAIL",
        "code": code,
        "years": years,
        "tables": compact,
    }


def _stock_snapshot(code, years):
    if not re.fullmatch(r"\d{4,6}", code):
        raise TejError("股票代號格式錯誤，請輸入 4～6 碼代號。", 400)
    today = datetime.now(_TAIPEI).date()
    long_start = (today - timedelta(days=365 * years + 35)).isoformat()
    short_start = (today - timedelta(days=400)).isoformat()
    end_date = today.isoformat()
    cache_key = ("tej-stock-snapshot", code, years)

    def loader():
        access = _table_access_map()
        datasets = {}
        dictionary_table = TEJ_TABLES["account_dictionary"]

        plan = {
            "prices": (short_start, 1500),
            "foreign": (short_start, 500),
            "institutional": (short_start, 500),
            "margin": (short_start, 500),
            "revenue": (long_start, 500),
            "financial_values": (long_start, 2000),
        }

        def load_one(key):
            start, limit = plan[key]
            return _fetch_dataset(key, code, start, end_date, limit)

        # Do not fan out requests: TEJ can return HTTP 400「禁止並行處理」
        # when several table requests overlap. _api_json also serializes requests
        # from other routes (status/search/metadata) in this server process.
        for key in plan:
            try:
                datasets[key] = load_one(key)
            except Exception as exc:
                datasets[key] = {
                    "key": key, "table": TEJ_TABLES[key], "label": TABLE_LABELS[key],
                    "status": "error", "columns": [], "rows": [], "error": str(exc)[:220],
                }

        # Resolve only the account codes actually present in this company's financial rows.
        # This avoids downloading the entire global account dictionary on every stock query.
        if dictionary_table in access:
            try:
                account_codes = list(dict.fromkeys(
                    str(row.get("acc_code") or "").strip()
                    for row in (datasets.get("financial_values", {}).get("rows") or [])
                    if str(row.get("acc_code") or "").strip()
                ))
                datasets["account_dictionary"] = _cached(
                    ("tej-account-dictionary", dictionary_table, tuple(sorted(account_codes[:120]))), 86400,
                    lambda: _fetch_dataset("account_dictionary", code, long_start, end_date, 1000, account_codes),
                )
            except Exception as exc:
                datasets["account_dictionary"] = {
                    "key": "account_dictionary", "table": dictionary_table,
                    "label": TABLE_LABELS["account_dictionary"], "status": "error",
                    "columns": [], "rows": [], "error": str(exc)[:180],
                }
        else:
            datasets["account_dictionary"] = {
                "key": "account_dictionary", "table": dictionary_table,
                "label": TABLE_LABELS["account_dictionary"], "status": "not_authorized",
                "columns": [], "rows": [], "error": "目前 TEJ API Key 未授權此資料表。",
            }

        dictionary = _account_map(datasets.get("account_dictionary", {}).get("rows", []))
        financial = datasets.get("financial_values", {})
        for row in financial.get("rows", []):
            account = dictionary.get(str(row.get("acc_code") or "").strip(), {})
            row["accountName"] = account.get("name") or str(row.get("acc_code") or "")
            row["accountUnit"] = account.get("unit") or "-"
            row["accountGroup"] = account.get("group") or ""

        # Bound the browser payload while retaining enough history for research.
        row_limits = {
            "prices": 35, "foreign": 35, "institutional": 35,
            "margin": 35, "revenue": 80, "financial_values": 800,
        }
        for key, limit in row_limits.items():
            if key in datasets:
                datasets[key]["rows"] = (datasets[key].get("rows") or [])[:limit]
        # Convert dictionary columns to compact, readable fields for the UI.
        datasets["account_dictionary"]["rows"] = (datasets["account_dictionary"].get("rows") or [])[:100]
        all_dates = [
            _date_string(row.get("mdate"))
            for dataset in datasets.values()
            for row in (dataset.get("rows") or [])
            if row.get("mdate")
        ]
        return {
            "source": "TEJ REST API",
            "database": "TRAIL",
            "code": code,
            "years": years,
            "updatedAt": datetime.now(_TAIPEI).isoformat(timespec="seconds"),
            "asOf": max(all_dates) if all_dates else None,
            "datasets": datasets,
            "aiContext": _compact_ai_context(datasets, code, years),
        }

    return _cached(cache_key, 900, loader)


def _candles(code, window):
    if not re.fullmatch(r"\d{4,6}", code):
        raise TejError("股票代號格式錯誤。", 400)
    spans = {"1M": 45, "3M": 120, "6M": 230, "1Y": 400, "3Y": 1150, "5Y": 1900}
    if window not in spans:
        raise TejError("不支援的 TEJ K 線期間。", 400)
    today = datetime.now(_TAIPEI).date()
    start = (today - timedelta(days=spans[window])).isoformat()
    end = today.isoformat()
    cache_key = ("tej-candles", code, window)

    def loader():
        table = TEJ_TABLES["prices"]
        metadata = _metadata(table)
        available = _allowed_fields(metadata)
        required = ("coid", "mdate", "open_d", "high_d", "low_d", "close_d")
        missing = [name for name in required if name not in available]
        if missing:
            raise TejError("TEJ TRAIL/TAPRCD 缺少 K 線必要欄位：" + ", ".join(missing), 502)
        selected = list(required) + [name for name in ("volume", "per_tej", "pbr_tej", "div_yid") if name in available]
        result = _fetch_table(
            table,
            filters={"coid": code, "mdate.gte": start, "mdate.lte": end},
            limit=10000,
            columns=selected,
            sort="mdate.asc",
        )
        candles_by_date = {}
        latest_row = None
        for row in result["rows"]:
            day = _date_string(row.get("mdate"))
            values = [_number(row.get(name)) for name in ("open_d", "high_d", "low_d", "close_d")]
            open_price, high_price, low_price, close_price = values
            if day and all(value is not None and value > 0 for value in values):
                if low_price <= min(open_price, close_price) <= max(open_price, close_price) <= high_price:
                    candles_by_date[day] = {
                        "time": day, "open": open_price, "high": high_price,
                        "low": low_price, "close": close_price,
                        "volume": _number(row.get("volume")),
                    }
                    if latest_row is None or day >= _date_string(latest_row.get("mdate")):
                        latest_row = row
        candles = [candles_by_date[key] for key in sorted(candles_by_date)]
        if not candles:
            raise TejError("TEJ TRAIL/TAPRCD 沒有這檔股票的有效歷史日 K，請確認授權與股票代號。", 404)
        return {
            "code": code,
            "range": window,
            "candles": candles,
            "source": "TEJ TRAIL/TAPRCD（歷史日資料）",
            "asOf": candles[-1]["time"],
            "quality": "historical_daily",
            "valuation": {
                "date": candles[-1]["time"],
                "price": candles[-1]["close"],
                "pe": _number(latest_row.get("per_tej")) if latest_row else None,
                "pb": _number(latest_row.get("pbr_tej")) if latest_row else None,
                "dividendYield": _number(latest_row.get("div_yid")) if latest_row else None,
            },
        }

    return _cached(cache_key, 1800 if window in ("1M", "3M") else 7200, loader)


def _authorize_request(handler, ns):
    auth = handler.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise TejError("使用 TEJ 專業研究前，請先登入 Google 帳號。", 401)
    verifier = ns.get("verify_google_id_token")
    if not callable(verifier):
        raise TejError("後端 Google 身分驗證尚未初始化。", 503)
    user = verifier(auth[7:].strip())
    email = str(user.get("email", "")).strip().lower()
    allowed = ns.get("TEJ_ALLOWED_EMAILS") or set()
    if not email or email not in allowed:
        raise TejError("此 Google 帳號尚未獲得 TEJ 使用授權，請聯絡網站管理員。", 403)


def _rate_limit(handler):
    try:
        ip = handler.client_address[0]
    except Exception:
        ip = "unknown"
    now = time.time()
    with _RATE_LOCK:
        recent = [stamp for stamp in _RATE_BUCKETS.get(ip, []) if now - stamp < 60]
        if len(recent) >= 30:
            raise TejError("TEJ 查詢過於頻繁，請稍候一分鐘再試。", 429)
        recent.append(now)
        _RATE_BUCKETS[ip] = recent


def _handle_get(ns, handler, parsed):
    try:
        _authorize_request(handler, ns)
        _rate_limit(handler)
        args = parse_qs(parsed.query)

        if parsed.path == "/api/tej/status":
            return handler.json_reply(200, _status())

        if parsed.path == "/api/tej/search":
            keyword = (args.get("q") or [""])[0].strip()[:80]
            if not keyword:
                raise TejError("請輸入資料表搜尋關鍵字。", 400)
            result = _api_json("search/table/" + quote(keyword, safe=""))
            if isinstance(result, dict):
                result = result.get("result") or result.get("tables") or result.get("data") or []
            allowed = {item["tableId"] for item in _catalog()}
            rows = []
            for item in result if isinstance(result, list) else []:
                if not isinstance(item, dict):
                    continue
                table_id = str(item.get("tableId") or item.get("table_id") or "").strip().upper()
                if not re.fullmatch(r"[A-Z0-9_-]+/[A-Z0-9_-]+", table_id):
                    continue
                rows.append({
                    "tableId": table_id,
                    "tableName": str(item.get("tableName") or item.get("name") or ""),
                    "tableDesc": str(item.get("tableDesc") or item.get("description") or "")[:500],
                    "matchType": item.get("matchType"),
                    "authorized": table_id in allowed,
                })
            return handler.json_reply(200, {"keyword": keyword, "results": rows[:100]})

        if parsed.path == "/api/tej/metadata":
            table = (args.get("table") or [""])[0]
            return handler.json_reply(200, {"table": table, "metadata": _metadata(table)})

        if parsed.path == "/api/tej/data":
            table = (args.get("table") or [""])[0]
            metadata = _metadata(table)
            allowed = _allowed_fields(metadata)
            filters = {}
            code = (args.get("code") or [""])[0].strip()
            start = (args.get("start") or [""])[0].strip()
            end = (args.get("end") or [""])[0].strip()
            if code and "coid" in allowed:
                filters["coid"] = code
            if start and "mdate" in allowed:
                filters["mdate.gte"] = start
            if end and "mdate" in allowed:
                filters["mdate.lte"] = end
            raw_filters = (args.get("filters") or [""])[0]
            if raw_filters:
                try:
                    extra = json.loads(raw_filters)
                except ValueError:
                    raise TejError("filters 必須是 JSON 物件。", 400)
                if not isinstance(extra, dict):
                    raise TejError("filters 必須是 JSON 物件。", 400)
                filters.update(extra)
            try:
                limit = int((args.get("limit") or ["300"])[0])
            except (TypeError, ValueError):
                raise TejError("每頁筆數必須是整數。", 400)
            result = _fetch_table(
                table,
                filters=filters,
                limit=max(1, min(limit, 10000)),
                cursor_id=(args.get("cursor") or [""])[0],
                columns=[x for x in (args.get("columns") or [""])[0].split(",") if x.strip()] or None,
                sort=(args.get("sort") or [""])[0],
            )
            return handler.json_reply(200, result)

        if parsed.path == "/api/tej/stock":
            code = (args.get("code") or [""])[0].strip()
            try:
                years = int((args.get("years") or ["5"])[0])
            except (TypeError, ValueError):
                years = 5
            years = max(1, min(years, 10))
            return handler.json_reply(200, _stock_snapshot(code, years))

        if parsed.path == "/api/tej/candles":
            code = (args.get("code") or [""])[0].strip()
            window = (args.get("range") or ["1Y"])[0]
            return handler.json_reply(200, _candles(code, window))

        return handler.json_reply(404, {"error": "未知 TEJ 端點"})

    except TejError as exc:
        return handler.json_reply(exc.status, {"error": str(exc)})
    except (ValueError, TypeError):
        return handler.json_reply(400, {"error": "TEJ 查詢參數格式錯誤。"})
    except Exception:
        return handler.json_reply(502, {"error": "TEJ 服務暫時無法完成查詢，請檢查 Render 後端日誌。"})


def install(server_globals):
    """Install authenticated TEJ GET routes without replacing existing handlers."""
    handler_class = server_globals.get("Handler")
    if handler_class is None or getattr(handler_class, "_tej_routes_installed", False):
        return
    original_get = handler_class.do_GET

    def patched_get(self):
        from urllib.parse import urlsplit
        parsed = urlsplit(self.path)
        if parsed.path.startswith("/api/tej/"):
            return _handle_get(server_globals, self, parsed)
        return original_get(self)

    handler_class.do_GET = patched_get
    handler_class._tej_routes_installed = True
