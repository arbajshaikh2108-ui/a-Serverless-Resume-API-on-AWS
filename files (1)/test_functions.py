"""Offline unit tests (no AWS access needed). Run from the project root: python -m unittest discover tests"""
import importlib.util
import json
import os
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("TABLE_NAME", "test-table")

ROOT = Path(__file__).resolve().parent.parent


def load_module(name, relative_path):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


api = load_module("api_app", "src/api/app.py")
seeder = load_module("seeder_app", "src/seeder/app.py")


class FakeTable:
    """Minimal stand-in for a boto3 Table that answers Query by partition key."""

    def __init__(self, data):
        self.data = data
        self.calls = []

    def query(self, **kwargs):
        section = kwargs["KeyConditionExpression"].get_expression()["values"][1]
        self.calls.append((section, kwargs["ScanIndexForward"]))
        return {"Items": self.data.get(section, [])}


SAMPLE = {
    "personal": [{"section": "personal", "sk": "profile", "name": "Test User", "years": Decimal("2")}],
    "experience": [{"section": "experience", "sk": "2024-01#acme", "company": "Acme"}],
    "education": [{"section": "education", "sk": "2023#uni", "institution": "Uni"}],
    "skills": [{"section": "skills", "sk": "Cloud", "category": "Cloud", "items": ["Lambda"]}],
}


class ApiHandlerTests(unittest.TestCase):
    def setUp(self):
        self.table = FakeTable(SAMPLE)
        api.table = self.table

    def call(self, resource):
        result = api.handler({"resource": resource}, None)
        return result["statusCode"], json.loads(result["body"])

    def test_personal_returns_single_object_without_key_attributes(self):
        status, body = self.call("/resume/personal")
        self.assertEqual(status, 200)
        self.assertEqual(body, {"name": "Test User", "years": 2})

    def test_experience_is_queried_newest_first(self):
        status, body = self.call("/resume/experience")
        self.assertEqual(status, 200)
        self.assertEqual(body, [{"company": "Acme"}])
        self.assertEqual(self.table.calls, [("experience", False)])

    def test_skills_are_queried_in_ascending_order(self):
        self.call("/resume/skills")
        self.assertEqual(self.table.calls, [("skills", True)])

    def test_full_resume_contains_all_sections(self):
        status, body = self.call("/resume")
        self.assertEqual(status, 200)
        self.assertEqual(list(body), ["personal", "experience", "education", "skills"])

    def test_empty_table_returns_404(self):
        api.table = FakeTable({})
        self.assertEqual(self.call("/resume")[0], 404)
        self.assertEqual(self.call("/resume/skills")[0], 404)

    def test_unknown_route_returns_404(self):
        self.assertEqual(self.call("/nope")[0], 404)

    def test_backend_error_returns_generic_500(self):
        api.table = MagicMock()
        api.table.query.side_effect = RuntimeError("secret internals")
        status, body = self.call("/resume/skills")
        self.assertEqual(status, 500)
        self.assertNotIn("secret", json.dumps(body))


class SeederTests(unittest.TestCase):
    def setUp(self):
        self.items = seeder.build_items(seeder.load_resume())

    def test_every_item_has_both_keys_and_they_are_unique(self):
        keys = [(i["section"], i["sk"]) for i in self.items]
        self.assertTrue(all(section and sk for section, sk in keys))
        self.assertEqual(len(keys), len(set(keys)))

    def test_all_four_sections_are_present(self):
        self.assertEqual({i["section"] for i in self.items}, {"personal", "experience", "education", "skills"})

    def test_experience_sort_key_starts_with_start_date(self):
        keys = [i["sk"] for i in self.items if i["section"] == "experience"]
        self.assertTrue(all(key[:7].count("-") == 1 and "#" in key for key in keys))

    def test_slug(self):
        self.assertEqual(seeder.slug("Sample Company, Inc."), "sample-company-inc")


if __name__ == "__main__":
    unittest.main()
