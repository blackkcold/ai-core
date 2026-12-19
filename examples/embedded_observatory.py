"""Offline Observatory-style summarization; never opens a real provider socket."""

from aicore import Core, Settings, new_session_id


class FixtureTransport:
    def request_json(self, method, url, *, headers, body, timeout):
        assert method == "POST"
        assert url == "https://api.commandcode.ai/provider/v1/chat/completions"
        assert headers["CommandCode-Session-Id"] == conversation
        return {"choices": [{"message": {"content": "Synthetic event summary."}}]}


if __name__ == "__main__":
    from unittest.mock import patch

    conversation = new_session_id()
    request = {
        "provider": "command-code",
        "model": "deepseek/deepseek-v4-flash",
        "session_id": conversation,
        "messages": [{"role": "user", "content": "Summarize this synthetic event."}],
        "max_tokens": 64,
    }
    settings = Settings(state_db=":memory:", command_code_enabled=True, llm_daily_limit=1)
    with patch.dict("os.environ", {"CMD_API_KEY": "test-fixture-only"}):
        with Core(settings, transport=FixtureTransport()) as core:
            print(core.chat(request)["choices"][0]["message"]["content"])
