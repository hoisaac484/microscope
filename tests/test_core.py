import tempfile, unittest
from pathlib import Path
from microscope import seed, demo, Broker, plan
class TestCore(unittest.TestCase):
    def test_demo(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/'source.db'; seed(db,1000); r=demo(db,'investigate customer 1024')
            self.assertTrue(r['baseline_match']); self.assertTrue(r['source_unchanged'])
            self.assertGreater(r['stages'][1]['records'],r['stages'][0]['records'])
            self.assertEqual([x['approved'] for x in r['policy_events']],[True,False,False])
            self.assertFalse(r['stages'][1]['result']['salary_data_present'])
    def test_invalid_request(self):
        with self.assertRaises(ValueError): plan('select all salaries')
    def test_unauthorised_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/'source.db'; seed(db,10)
            with self.assertRaises(PermissionError): Broker(db,9999)
if __name__=='__main__': unittest.main()
