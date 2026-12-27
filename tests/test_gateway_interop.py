"""Exercise the optional SDK lab's upstream cases in standard offline CI."""
import os
import unittest
from unittest.mock import patch

from aicore.errors import ProviderUnavailable
from aicore.service import Service
from aicore.settings import Settings
from aicore.store import Store
from ci.interop.gateway import Synthetic


class GatewayInteropTests(unittest.TestCase):
    @patch.dict(os.environ, OPENAI_API_KEY="synthetic-upstream")
    def test_explicit_route_has_no_replay_and_preserves_unknowns(self):
        backend = Synthetic()
        store = Store()
        self.addCleanup(store.close)
        chat = Service(Settings(llm_daily_limit=4), store=store, transport=backend).chat
        body = dict(provider="openai", temperature=0, top_p=0.5, max_tokens=8,
                    messages=[{"role": "user", "content": "fixture"}])
        usage = chat.chat(dict(body, model="plain"))["usage"]
        self.assertIsNone(usage["prompt_tokens"])
        self.assertIsNone(usage["completion_tokens"])
        chunks = list(chat.stream(dict(body, model="tools", stream=True)))
        self.assertEqual([c["choices"][0]["delta"]["tool_calls"][0]["function"]["arguments"]
                          for c in chunks if c["choices"] and "tool_calls" in c["choices"][0]["delta"]], ["", "{}"])
        self.assertEqual(chunks[-1]["usage"]["completion_tokens"], 1)
        with self.assertRaises(ProviderUnavailable):
            chat.chat(dict(body, model="lost"))
        stream = chat.stream(dict(body, model="partial", stream=True))
        self.assertEqual(next(stream)["choices"][0]["delta"]["role"], "assistant")
        self.assertEqual(next(stream)["choices"][0]["delta"]["content"], "first")
        with self.assertRaises(ProviderUnavailable):
            next(stream)
        self.assertEqual(backend.calls, ["plain", "tools", "lost", "partial"])
        for row in store.llm_usage():
            if row["model"] != "tools":
                self.assertIsNone(row["input_tokens"])
                self.assertIsNone(row["output_tokens"])
