import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from io import BytesIO
import server

class DataIntegrityTests(unittest.TestCase):
    def test_supabase_url_rest_suffix_is_normalized(self):
        with patch.dict(server.os.environ, {"SUPABASE_URL":"https://demo.supabase.co/rest/v1/", "SUPABASE_SERVICE_ROLE_KEY":"secret"}):
            self.assertEqual(server._supabase_config()[0], "https://demo.supabase.co")

    def test_supabase_missing_table_is_not_permission_error(self):
        err=HTTPError("https://demo",404,"not found",{},BytesIO(b'{"code":"PGRST205","message":"Could not find the table"}'))
        with patch.object(server,"_supabase_config",return_value=("https://demo.supabase.co","secret")), patch("server.urlopen",side_effect=err):
            with self.assertRaises(server.DataError) as ctx: server._supabase_request("GET","twse_user_watchlists")
        self.assertIn("資料表不存在",str(ctx.exception))
        self.assertNotIn("權限不足",str(ctx.exception))

    def test_finmind_permission_error_is_explicit(self):
        with patch.object(server,"FINMIND_TOKEN","token"), patch.object(server,"fetch_json",return_value={"msg":"You do not have permission to access this dataset","data":[]}):
            with self.assertRaises(server.DataError) as ctx: server.finmind_rows("PrivateDataset","2330")
        self.assertIn("API 權限不足",str(ctx.exception))
        self.assertEqual(ctx.exception.status,403)

if __name__ == "__main__": unittest.main(verbosity=2)
