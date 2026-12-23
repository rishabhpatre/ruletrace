import tempfile
import unittest
from pathlib import Path
from ruletrace import scan, changes, retrieve, report

class RuleTraceTests(unittest.TestCase):
    def test_catalog_and_change(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            p=root/"rules.py"
            code='@business_rule("expiry", "Unknown lead expiry")\ndef expiry(kind):\n    if kind == "unknown":\n        return 3\n    return 48\n'
            p.write_text(code)
            before=scan(root,["*.py"])
            self.assertEqual(len(before["rules"]),1)
            self.assertIn("kind == 'unknown'",report(before))
            self.assertEqual(retrieve(before,"What is the unknown lead expiry?")[0]["id"],"expiry")
            self.assertEqual(retrieve(before,"weather in Iceland"),[])
            p.write_text(code.replace("return 3","return 6"))
            after=scan(root,["*.py"])
            self.assertEqual(changes(before,after)[0]["change"],"updated")
            p.unlink()
            self.assertEqual(changes(after,scan(root,["*.py"]))[0]["change"],"removed")

if __name__=="__main__":
    unittest.main()
