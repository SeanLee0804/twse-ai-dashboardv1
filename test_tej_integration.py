import gzip
import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from email.message import Message

import tej_integration as tej


class TejIntegrationTests(unittest.TestCase):
    def test_gzip_body_is_decompressed_even_without_content_encoding_header(self):
        body = json.dumps({"error": "invalid filter field"}).encode("utf-8")
        compressed = gzip.compress(body)
        decoded = tej._decode_response_body(compressed, {})
        self.assertEqual(decoded, body)

    def test_gzip_http_error_body_is_decoded_to_real_tej_message(self):
        body = json.dumps({"error": "Unknown column: close_d"}).encode("utf-8")
        compressed = gzip.compress(body)
        headers = Message()  # Intentionally omit Content-Encoding; detect gzip magic bytes.
        error = HTTPError("https://api.tej.com.tw/api/test", 400, "Bad Request", headers, io.BytesIO(compressed))
        with patch.object(tej, "_api_key", return_value="TEST_SECRET"), \
             patch.object(tej, "urlopen", side_effect=error):
            with self.assertRaises(tej.TejError) as caught:
                tej._api_json("test")
        self.assertIn("Unknown column: close_d", str(caught.exception))
        self.assertNotIn("\\u001f", str(caught.exception))

    def test_date_string_supports_iso_and_roc(self):
        self.assertEqual(tej._date_string("2026-12-08T00:00:00Z"), "2026-12-08")
        self.assertEqual(tej._date_string("20261208"), "2026-12-08")
        self.assertEqual(tej._date_string("1151208"), "2026-12-08")

    def test_number_parser(self):
        self.assertEqual(tej._number("1,234.50"), 1234.5)
        self.assertEqual(tej._number("－12.5"), -12.5)
        self.assertIsNone(tej._number("--"))

    def test_catalog_reads_table_ids_from_tej_key_info(self):
        fake = {
            "user": {
                "tables": {
                    "TRAIL/TAPRCD": {"tableId": "TRAIL/TAPRCD"},
                    "TRAIL/TAIACC": {"tableId": "TRAIL/TAIACC"},
                }
            }
        }
        with patch.object(tej, "_key_info", return_value=fake):
            ids = {row["tableId"] for row in tej._catalog()}
        self.assertEqual(ids, {"TRAIL/TAPRCD", "TRAIL/TAIACC"})

    def test_select_columns_uses_metadata_and_known_table_fields(self):
        metadata = {
            "columns": [
                {"name": "coid", "cname": "公司代號"},
                {"name": "mdate", "cname": "年月日"},
                {"name": "open_d", "cname": "開盤價"},
                {"name": "close_d", "cname": "收盤價"},
                {"name": "per_tej", "cname": "本益比"},
                {"name": "pbr_tej", "cname": "股價淨值比"},
                {"name": "other", "cname": "其他"},
            ]
        }
        cols = tej._selected_columns("prices", metadata)
        self.assertEqual(cols[:4], ["coid", "mdate", "open_d", "close_d"])
        self.assertIn("per_tej", cols)
        self.assertIn("pbr_tej", cols)

    def test_rows_from_payload_maps_array_rows_and_cursor(self):
        payload = {
            "datatable": {
                "columns": [{"name": "coid"}, {"name": "mdate"}],
                "data": [["2330", "2026-12-08"]],
                "next_cursor_id": "NEXT_1",
            }
        }
        columns, rows, cursor = tej._rows_from_payload(payload, [])
        self.assertEqual(rows, [{"coid": "2330", "mdate": "2026-12-08"}])
        self.assertEqual(cursor, "NEXT_1")
        self.assertEqual(columns[0]["name"], "coid")

    def test_stock_snapshot_joins_financial_codes_to_account_dictionary(self):
        access = {table: {"tableId": table} for table in tej.TEJ_TABLES.values()}
        def fake_dataset(key, code, start, end, limit, account_codes=None):
            base = {
                "key": key, "table": tej.TEJ_TABLES[key], "label": tej.TABLE_LABELS[key],
                "status": "ok", "columns": [], "rows": [], "count": 0, "asOf": "2026-12-08",
            }
            if key == "financial_values":
                base["rows"] = [{"coid": "2330", "mdate": "2026-09-30", "acc_code": "1100", "acc_value": 12345}]
            elif key == "account_dictionary":
                self.assertEqual(account_codes, ["1100"])
                base["rows"] = [{"code": "1100", "cname": "營業收入", "unit": "千元", "cgrp": "損益表"}]
            return base
        with patch.object(tej, "_table_access_map", return_value=access), \
             patch.object(tej, "_fetch_dataset", side_effect=fake_dataset), \
             patch.object(tej, "_cached", side_effect=lambda key, ttl, loader: loader()):
            result = tej._stock_snapshot("2330", 5)
        row = result["datasets"]["financial_values"]["rows"][0]
        self.assertEqual(row["accountName"], "營業收入")
        self.assertEqual(row["accountUnit"], "千元")
        self.assertEqual(result["aiContext"]["tables"]["financial_values"]["rows"][0]["accountName"], "營業收入")
        self.assertEqual(set(result["datasets"]), set(tej.TEJ_TABLES))

    def test_candles_uses_trail_taprcd_and_validates_ohlc(self):
        metadata = {
            "filters": ["coid", "mdate"],
            "columns": [
                {"name": "coid"}, {"name": "mdate"}, {"name": "open_d"},
                {"name": "high_d"}, {"name": "low_d"}, {"name": "close_d"},
                {"name": "volume"}, {"name": "per_tej"}, {"name": "pbr_tej"},
                {"name": "div_yid"},
            ],
        }
        rows = [
            {"coid": "2330", "mdate": "2026-12-08T00:00:00Z", "open_d": 100,
             "high_d": 110, "low_d": 95, "close_d": 105, "volume": 1234,
             "per_tej": 20, "pbr_tej": 5, "div_yid": 1.5},
            {"coid": "2330", "mdate": "2026-12-09T00:00:00Z", "open_d": 105,
             "high_d": 108, "low_d": 99, "close_d": 102, "volume": 1000,
             "per_tej": 19, "pbr_tej": 4.8, "div_yid": 1.6},
        ]
        calls = []
        def fake_fetch(table, filters=None, limit=300, cursor_id="", columns=None, sort=""):
            calls.append((table, filters, columns, sort))
            return {"rows": rows}
        with patch.object(tej, "_metadata", return_value=metadata), patch.object(tej, "_fetch_table", side_effect=fake_fetch):
            result = tej._candles("2330", "1M")
        self.assertEqual(calls[0][0], "TRAIL/TAPRCD")
        self.assertEqual(result["source"], "TEJ TRAIL/TAPRCD（歷史日資料）")
        self.assertEqual(result["candles"][-1]["close"], 102.0)
        self.assertEqual(result["valuation"]["pe"], 19.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
