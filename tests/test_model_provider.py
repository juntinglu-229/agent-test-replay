import json
from unittest.mock import patch

from agent_test_replay.model_provider import CompatibleTextModel


class Response:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def read(self):
        return json.dumps({"choices": [{"message": {"content": "{}"}}],
                           "usage": {"prompt_tokens": 12, "completion_tokens": 3}}).encode()


def test_provider_tracks_tokens_without_real_network(monkeypatch):
    monkeypatch.setenv("TEST_MODEL_KEY", "synthetic-key")
    model = CompatibleTextModel("https://example.invalid/chat/completions", "test-model", "TEST_MODEL_KEY")
    with patch("agent_test_replay.model_provider.urlopen", return_value=Response()) as send:
        assert model.complete("synthetic prompt") == "{}"
    assert send.call_count == 1
    assert model.calls == 1 and model.input_tokens == 12 and model.output_tokens == 3
    payload = json.loads(send.call_args.args[0].data)
    assert payload["enable_thinking"] is False and payload["enable_search"] is False


def test_json_mode_sent(monkeypatch):
    monkeypatch.setenv("MISSING", "synthetic-key")
    model = CompatibleTextModel("https://example.invalid/chat/completions", "m", key_env="MISSING", json_mode=True)
    with patch("agent_test_replay.model_provider.urlopen", return_value=Response()) as send:
        model.complete("{}");
    assert json.loads(send.call_args.args[0].data)["response_format"] == {"type": "json_object"}


def test_pre_call_budget_and_usage_required(monkeypatch):
    monkeypatch.setenv("TEST_MODEL_KEY", "synthetic-key")
    model = CompatibleTextModel("https://example.invalid/chat/completions", "test-model", "TEST_MODEL_KEY",
                                max_requests=1, budget_yuan=0.000001)
    with patch("agent_test_replay.model_provider.urlopen", return_value=Response()):
        try:
            model.complete("prompt")
            assert False
        except RuntimeError as exc:
            assert "pre-call" in str(exc)
    assert model.calls == 0

    model = CompatibleTextModel("https://example.invalid/chat/completions", "test-model", "TEST_MODEL_KEY")
    class MissingUsage(Response):
        def read(self):
            return json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()
    with patch("agent_test_replay.model_provider.urlopen", return_value=MissingUsage()):
        try:
            model.complete("prompt")
            assert False
        except RuntimeError as exc:
            assert "usage missing" in str(exc)
    assert model.calls == 0
