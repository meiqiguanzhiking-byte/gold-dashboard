import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fx_provenance import cny_carry_records, annotate_cny


class FxProvenance(unittest.TestCase):
    def test_matches_current_value_and_propagates_only_valid_derived_dates(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "metadata.json"
            path.write_text(json.dumps({"usdcny_carried_records": {"2026-11-30": {
                "source_observation_date": "2026-11-27", "value": 6.6645,
                "private_path": "must not export"}}}), encoding="utf-8")
            self.assertEqual(cny_carry_records({"2026-11-30": 7.0}, path), {})
            self.assertEqual(cny_carry_records({"2026-11-30": None}, path), {})
            records = cny_carry_records({"2026-11-30": 6.6645}, path)
            self.assertEqual(set(records["2026-11-30"]), {"source_observation_date", "value"})
            item = {"history": [{"observation_date": "2026-11-30", "value": None}],
                    "metadata": {}, "latest": {}, "warnings": []}
            annotate_cny(item, records)
            self.assertNotIn("cny_carried_records", item["metadata"])
            item["history"][0]["value"] = 12.34
            annotate_cny(item, records)
            self.assertEqual(item["metadata"]["cny_carried_records"], records)
            self.assertIn("非当日新报价", item["warnings"][0])
