import io
import json
from contextlib import closing, redirect_stdout, redirect_stderr
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from aicore import capsule
from aicore.budget import ProjectBudget
from aicore.cli import main
from aicore.errors import InvalidRequest
from aicore.images import ImageRequest, MODEL
from aicore.store import Store
from aicore.transport import Transport


class Bundle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name, "app.json")
        self.doc = capsule.bundle_example("fixture:latest")
        self.write(self.doc)
        network = patch.object(Transport, "open", side_effect=AssertionError)
        self.network = network.start()
        self.addCleanup(network.stop)

    def write(self, doc):
        self.file.write_text(json.dumps(doc), encoding="utf-8-sig")

    def cli(self, op, *args, code=0):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
            self.assertEqual(main(["capsule", op, str(self.file), *args]), code)
            return json.loads(out.getvalue()) if code == 0 else None

    @patch.object(Store, "__init__", side_effect=AssertionError)
    def test_offline_and_legacy(self, state):
        recipes = capsule.load_bundle(self.file)
        report = self.cli("doctor")
        self.assertEqual(report, self.cli("plan"))
        self.assertEqual(report["requests"], 0)
        self.assertEqual(set(recipes), {"chat.private", "search.wikipedia", "image.generate"})
        for name, recipe in recipes.items():
            self.write(recipe)
            self.assertEqual(capsule.load(self.file), recipe)
            self.assertEqual(capsule.load_bundle(self.file), {name: recipe})
            self.assertEqual(report["capabilities"][name], self.cli("plan"))
        self.assertEqual(len({v["unit"] for v in report["capabilities"].values()}), 3)
        self.network.assert_not_called()
        state.assert_not_called()

    @patch.object(Store, "__init__", side_effect=AssertionError)
    def test_replacement_missing_and_unselected_invalid(self, state):
        args = ("--project", "reader", "--request-id", "chat", "--prompt-stdin")
        old = capsule.load_bundle(self.file)
        self.write(capsule.bundle_example())
        self.assertNotIn("chat.private", capsule.load_bundle(self.file))
        self.assertIn("chat.private", old)
        self.cli("invoke", *args, code=2)
        self.doc["recipes"][-1]["approve_paid"] = True
        self.write(self.doc)
        self.cli("invoke", *args, code=2)
        state.assert_not_called()

    def test_reject_ambiguous_and_authority(self):
        chat, search, image = self.doc["recipes"]
        for recipes in ([], [chat, chat], [None], [self.doc], {}, [chat, search, image, image],
                        [dict(search, limit=True)], [dict(chat, model="other:cloud")]):
            self.write(dict(self.doc, recipes=recipes))
            with self.assertRaises(InvalidRequest):
                capsule.load_bundle(self.file)
        for field in ("url", "script", "include", "project", "key", "allow_wikipedia", "fallback",
                      "approve_paid", "free_only", "daily_limit", "state_db", "version"):
            for doc in (dict(self.doc, **{field: "x"}),
                        dict(self.doc, recipes=[dict(image, **{field: "x"})])):
                self.write(doc)
                with self.assertRaises(InvalidRequest):
                    capsule.load_bundle(self.file)
        self.file.write_text('{"recipes": [],' + json.dumps(self.doc)[1:], encoding="utf-8")
        with self.assertRaises(InvalidRequest):
            capsule.load_bundle(self.file)
        with self.assertRaises(InvalidRequest):
            capsule.load_bundle("https://example.invalid/recipe")

    def test_no_inherited_authority(self):
        recipes = capsule.load_bundle(self.file)
        with closing(Store(self.file.with_suffix(".db"))) as db:
            budget = ProjectBudget(db, "reader")
            budget.configure("different:latest", ceiling=500, max_output=64)
            r = capsule.invoke(recipes["chat.private"], "x", budget=budget, request_id="chat")
            self.assertEqual(r["receipt"]["status"], "rejected")
            with self.assertRaises(InvalidRequest):
                capsule.search(recipes["search.wikipedia"], "public", store=db, project="reader",
                               request_id="search", daily_limit=1)
            r = capsule.image(recipes["image.generate"], ImageRequest("openai", MODEL, "fixture"),
                              store=db, project="reader", request_id="image", daily_limit=1)
            self.assertEqual(r["receipt"]["status"], "rejected")
            self.assertEqual(db.usage(), [])
            self.assertEqual(budget.status()["available"], 500)
        self.network.assert_not_called()
