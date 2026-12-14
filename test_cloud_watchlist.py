import unittest
from unittest.mock import patch
import server

class CloudFeatureTests(unittest.TestCase):
    def test_chip_snapshot_maps_finmind_fields_and_units(self):
        def fake(dataset, code, days=35):
            if dataset == 'TaiwanStockInstitutionalInvestorsBuySell':
                return [
                    {'date':'2026-12-11','name':'Foreign_Investor','buy':2500000,'sell':1500000},
                    {'date':'2026-12-11','name':'Investment_Trust','buy':300000,'sell':100000},
                    {'date':'2026-12-11','name':'Dealer_self','buy':100000,'sell':200000},
                ]
            return [{'date':'2026-12-10','ForeignInvestmentSharesRatio':42.36,'ForeignInvestmentShares':123456789}]
        with patch.object(server,'finmind_rows',side_effect=fake):
            row=server.stock_chip_snapshot('2330')
        self.assertEqual(row['foreignPct'],42.36)
        self.assertEqual(row['foreignNetToday'],1000)
        self.assertEqual(row['trustNetToday'],200)
        self.assertEqual(row['dealerNetToday'],-100)
        self.assertEqual(row['institutionalDate'],'2026-12-11')
        self.assertEqual(row['foreignDate'],'2026-12-10')

    def test_cloud_report_read_shape(self):
        with patch.object(server,'_supabase_request',return_value=[{'report':{'date':'2026-12-14'},'generated_at':'2026-12-14T06:00:00Z','generated_by':'admin@example.com'}]):
            result=server.get_cloud_market_report()
        self.assertTrue(result['found'])
        self.assertEqual(result['report']['date'],'2026-12-14')

    def test_cloud_report_write_requires_admin(self):
        with self.assertRaises(server.DataError):
            server.save_cloud_market_report({'email':'viewer@example.com'},{'date':'2026-12-14'})

if __name__=='__main__': unittest.main()
