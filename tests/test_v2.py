import json
import shutil
import tempfile
import unittest
from pathlib import Path

from ruletrace import ask, changes, load, refresh, scan
from local_model import grounded_answer, semantic_scores, Ollama


class FakeLocalModel:
    def __init__(self):
        self.embed_calls = []
        self.generate_calls = []

    def generate(self, model, prompt):
        self.generate_calls.append((model, json.loads(prompt)))
        return {"answer": "A fictional rule applies [S1].", "citations": ["S1"]}

    def embed(self, model, inputs):
        self.embed_calls.append((model, inputs))
        return [[1.0, 0.0] if "expiry" in x.lower() else [0.0, 1.0] for x in inputs]


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "repo"
        self.root.mkdir()
        shutil.copytree(Path(__file__).resolve().parents[1] / "examples", self.root / "examples")
        self.out = Path(self.temp.name) / "out"

    def tearDown(self):
        self.temp.cleanup()

    def snap(self):
        return scan(self.root, ["examples/*.py"])

    def test_unannotated_discovery_and_graph(self):
        snap = self.snap()
        self.assertEqual(len(snap["rules"]), 7)
        expiry = next(r for r in snap["rules"] if r["name"] == "expiry_hours")
        self.assertIn("examples/policy.py::UNKNOWN_EXPIRY_HOURS", expiry["dependencies"])
        result = ask(snap, "When does an unknown lead expire?")
        self.assertEqual(result["mode"], "evidence_only")
        self.assertIn("UNKNOWN_EXPIRY_HOURS = 6", result["answer"])
        self.assertEqual(ask(snap, "weather in Iceland")["mode"], "no_match")

    def test_update_history_and_transitive_effect(self):
        before, _ = refresh(self.root, ["examples/*.py"], self.out)
        path = self.root / "examples/policy.py"
        path.write_text(path.read_text().replace("UNKNOWN_EXPIRY_HOURS = 6", "UNKNOWN_EXPIRY_HOURS = 9"))
        after, delta = refresh(self.root, ["examples/*.py"], self.out)
        self.assertNotEqual(before["snapshot_id"], after["snapshot_id"])
        self.assertEqual({c["id"]: c["change"] for c in delta}, {
            "examples/expiry.py::expiry_hours": "dependency_changed",
            "examples/expiry.py::process_lead": "dependency_changed",
            "examples/policy.py::UNKNOWN_EXPIRY_HOURS": "updated",
        })
        self.assertIn("UNKNOWN_EXPIRY_HOURS = 9", (self.out / "RULES.md").read_text())
        self.assertEqual(len(load(self.out / "history.json")), 1)
        refresh(self.root, ["examples/*.py"], self.out)
        self.assertEqual(len(load(self.out / "history.json")), 1)

    def test_incomplete_scan_does_not_replace_good_snapshot(self):
        before, _ = refresh(self.root, ["examples/*.py"], self.out)
        (self.root / "examples/broken.py").write_text("def broken(:")
        with self.assertRaisesRegex(ValueError, "Incomplete scan"):
            refresh(self.root, ["examples/*.py"], self.out)
        self.assertEqual(load(self.out / "rules.json")["snapshot_id"], before["snapshot_id"])

    def test_model_and_embeddings(self):
        snap = self.snap()
        fake = FakeLocalModel()
        result = ask(snap, "unknown expiry", "gemma3:4b", "embeddinggemma", fake, self.out / "embeddings.json" if self.out.exists() else None)
        self.assertEqual(result["mode"], "ai_draft")
        self.assertEqual(result["sources"][0]["label"], "S1")
        self.assertGreater(len(fake.generate_calls[0][1]["source_evidence"]), 0)
        self.out.mkdir(exist_ok=True)
        cache = self.out / "vectors.json"
        semantic_scores(fake, "embeddinggemma", snap, "expiry", cache)
        fake.embed_calls.clear()
        semantic_scores(fake, "embeddinggemma", snap, "another query", cache)
        self.assertEqual(fake.embed_calls, [("embeddinggemma", ["another query"])])

    def test_invalid_citations_rejected(self):
        fake = FakeLocalModel()
        fake.generate = lambda *_: {"answer": "Something [S99]", "citations": ["S99"]}
        snap = self.snap()
        with self.assertRaisesRegex(RuntimeError, "invalid source"):
            grounded_answer(fake, "gemma3:4b", snap, "Question?", snap["rules"])

    def test_generated_docs_reused(self):
        fake = FakeLocalModel()
        refresh(self.root, ["examples/*.py"], self.out, "gemma3:4b", fake)
        self.assertEqual(len(fake.generate_calls), 7)
        fake.generate_calls.clear()
        refresh(self.root, ["examples/*.py"], self.out, "gemma3:4b", fake)
        self.assertEqual(len(fake.generate_calls), 0)
        self.assertIn("Fictional rule", (self.out / "RULES.md").read_text().replace("fictional rule", "Fictional rule"))

    def test_cloud_model_name_blocked(self):
        with self.assertRaises(ValueError):
            Ollama.check_model("some-model:cloud")


if __name__ == "__main__":
    unittest.main()
