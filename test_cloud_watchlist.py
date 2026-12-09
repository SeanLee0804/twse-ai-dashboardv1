import unittest
from unittest.mock import patch
import server

class CloudWatchlistTests(unittest.TestCase):
    def test_get_returns_empty_when_no_cloud_row(self):
        with patch.object(server, "_supabase_request", return_value=[]):
            self.assertEqual(server.get_cloud_watchlist("google-sub-1"), {"found": False, "codes": [], "updatedAt": None})

    def test_get_returns_saved_codes(self):
        with patch.object(server, "_supabase_request", return_value=[{"codes":["2308","2330"],"updated_at":"2026-12-09T00:00:00Z"}]):
            result = server.get_cloud_watchlist("google-sub-1")
        self.assertEqual(result["codes"], ["2308", "2330"])
        self.assertTrue(result["found"])

    def test_save_uses_verified_google_sub_and_filters_codes(self):
        user = {"sub":"google-sub-1", "email":"member@example.com"}
        with patch.object(server, "_supabase_request", return_value=None) as request:
            result = server.save_cloud_watchlist(user, ["2308", "bad", "2330", "2308", 1234])
        self.assertEqual(result["count"], 2)
        args = request.call_args[0]
        self.assertEqual(args[0], "POST")
        self.assertEqual(args[1], "twse_user_watchlists?on_conflict=google_sub")
        self.assertEqual(args[2]["google_sub"], "google-sub-1")
        self.assertEqual(args[2]["codes"], ["2308", "2330"])

    def test_save_rejects_missing_google_subject(self):
        with self.assertRaises(server.DataError):
            server.save_cloud_watchlist({"email":"member@example.com"}, ["2308"])

if __name__ == "__main__":
    unittest.main()
