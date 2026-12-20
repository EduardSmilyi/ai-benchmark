import http.client
import json
from urllib.parse import urlsplit

import pytest

from llm.metrics import aggregate_requests, request_metrics
from llm.parsing import ResponseAccumulator, api_kind
from llm.proxy import MeteringProxy
from llm.recorder import Recorder


def accumulate(kind, *events, body=None):
    acc = ResponseAccumulator(kind)
    for e in events:
        acc.feed_event(e)
    if body is not None:
        acc.feed_body(body)
    return acc.result()


def test_openai_stream_and_body_agree():
    call = {"id": "c1", "function": {"name": "f", "arguments": '{"a":1}'}}
    usage = {"prompt_tokens": 10, "completion_tokens": 4, "prompt_tokens_details": {"cached_tokens": 3}}
    stream = accumulate(
        "openai",
        {"model": "m", "choices": [{"delta": {"reasoning_content": "hm"}}]},
        {"choices": [{"delta": {"content": "he"}}]},
        {"choices": [{"delta": {"content": "y", "tool_calls": [
            {"index": 0, "id": "c1", "function": {"name": "f", "arguments": '{"a"'}}]}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": ":1}"}}]}, "finish_reason": "stop"}]},
        {"usage": usage, "choices": []})
    body = accumulate("openai", body={"model": "m", "usage": usage, "choices": [{"finish_reason": "stop", "message": {
        "content": "hey", "reasoning_content": "hm", "tool_calls": [call]}}]})
    assert stream == body
    assert stream["text"] == "hey" and stream["usage"]["cached_tokens"] == 3
    assert stream["tool_calls"] == [{"id": "c1", "name": "f", "arguments": '{"a":1}'}]


def test_anthropic_stream_and_body():
    usage = {"input_tokens": 5, "cache_read_input_tokens": 7, "output_tokens": 2}
    stream = accumulate(
        "anthropic",
        {"type": "message_start", "message": {"model": "m", "usage": {"input_tokens": 5, "cache_read_input_tokens": 7}}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "hm"}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "hey"}},
        {"type": "content_block_start", "index": 2, "content_block": {"type": "tool_use", "id": "x", "name": "f"}},
        {"type": "content_block_delta", "index": 2, "delta": {"type": "input_json_delta", "partial_json": '{"a": 1}'}},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 2}})
    body = accumulate("anthropic", body={"model": "m", "usage": usage, "stop_reason": "tool_use", "content": [
        {"type": "thinking", "thinking": "hm"}, {"type": "text", "text": "hey"},
        {"type": "tool_use", "id": "x", "name": "f", "input": {"a": 1}}]})
    assert stream == body
    assert stream["usage"]["prompt_tokens"] == 12


def test_responses_api():
    usage = {"input_tokens": 3, "output_tokens": 1}
    stream = accumulate("responses", {"type": "response.output_text.delta", "delta": "hi"},
                        {"type": "response.completed", "response": {"model": "m", "usage": usage}})
    body = accumulate("responses", body={"model": "m", "usage": usage,
                                         "output": [{"content": [{"type": "output_text", "text": "hi"}]}]})
    assert stream == body


def test_api_kind():
    assert [api_kind(p) for p in ("/v1/messages?beta=1", "/v1/messages/count_tokens", "/v1/chat/completions",
                                  "/v1/responses", "/v1/models")] == ["anthropic", "other", "openai", "responses", "other"]


def record(timings=None, streamed=True, completion=11):
    usage = {"prompt_tokens": 100, "completion_tokens": completion, "cached_tokens": 20, "reasoning_tokens": None}
    return {"kind": "openai", "status": 200, "proxy_error": None, "streamed": streamed,
            "response": {"text": "x" * 40, "reasoning": "", "tool_calls": [{"name": "f"}], "usage": usage, "timings": timings},
            "timing": {"ttft_s": 2.0, "gen_s": 1.0, "total_s": 4.0}}


def test_server_timings_win():
    m = request_metrics(record({"prompt_per_second": 500, "predicted_per_second": 50, "prompt_n": 80,
                                "draft_n": 10, "draft_n_accepted": 7}))
    assert (m["prompt_tps"], m["gen_tps"], m["speed_source"], m["draft_accepted"]) == (500, 50, "server", 7)


def test_measured_timings():
    m = request_metrics(record())
    assert (m["prompt_tps"], m["gen_tps"], m["speed_source"]) == (40, 10, "measured")
    m = request_metrics(record(streamed=False, completion=12))
    assert (m["gen_tps"], m["speed_source"]) == (3, "measured-nonstream")
    assert request_metrics(record(completion=None))["completion_tokens"] == 10  # estimated from the text


def test_aggregate():
    recs = [record(), record(), {**record(), "status": 500}]
    for r in recs:
        r["metrics"] = request_metrics(r)
    agg = aggregate_requests(recs, 1000)
    assert (agg["llm_requests"], agg["llm_requests_failed"], agg["tool_calls_by_model"]) == (3, 1, {"f": 2})
    assert (agg["context_tokens_peak"], agg["context_used_pct"], agg["input_tokens_total"]) == (111, 11.1, 200)
    assert aggregate_requests([], None)["gen_speed_tps_avg"] is None


@pytest.fixture
def metered(llm, tmp_path):
    """(fake server, function sending a request through the proxy, recorder)"""
    recorder = Recorder()
    recorder.start_run(tmp_path)
    proxy = MeteringProxy(llm.url, recorder).start()

    def send(method, path, body=None):
        conn = http.client.HTTPConnection(urlsplit(proxy.url).netloc, timeout=10)
        conn.request(method, path, json.dumps(body) if body else None, {"Authorization": "Bearer secret-key"})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    yield llm, send, recorder
    proxy.stop()


def records_after(proxy_recorder, count):
    """The proxy records a request just after the client got its last byte."""
    import time
    for _ in range(200):
        if len(proxy_recorder._records) >= count:
            break
        time.sleep(0.01)
    return proxy_recorder.end_run()


def test_proxy_relays_and_records(metered, tmp_path):
    llm, send, recorder = metered
    llm.sse({"choices": [{"delta": {"content": "hi"}}]}, {"choices": [], "usage": {"prompt_tokens": 3, "completion_tokens": 1}})
    llm.json({"data": [{"id": "m"}]})
    llm.json({"detail": "nope"}, status=500)
    status, data = send("POST", "/v1/chat/completions", {"model": "m"})
    assert status == 200 and data.count(b"data: ") == 3
    assert json.loads(send("GET", "/v1/models")[1]) == {"data": [{"id": "m"}]}
    assert send("POST", "/v1/messages", {"model": "m"})[0] == 500
    chat, models, failed = records_after(recorder, 3)
    assert (chat["response"]["text"], chat["streamed"], chat["metrics"]["context_tokens"]) == ("hi", True, 4)
    assert chat["request"] == {"model": "m"} and chat["timing"]["ttft_s"] is not None
    assert models["kind"] == "other" and models["response"]["body"] == {"data": [{"id": "m"}]}
    assert "nope" in failed["response"]["error"]
    assert llm.requests[0]["headers"]["Authorization"] == "Bearer secret-key"
    assert "secret-key" not in (tmp_path / "conversation.jsonl").read_text(encoding="utf-8")


def test_proxy_reports_unreachable_upstream(tmp_path):
    recorder = Recorder()
    recorder.start_run(tmp_path)
    proxy = MeteringProxy("http://127.0.0.1:1", recorder).start()
    conn = http.client.HTTPConnection(urlsplit(proxy.url).netloc, timeout=20)
    conn.request("POST", "/v1/messages", "{}")
    assert conn.getresponse().status == 502
    assert records_after(recorder, 1)[0]["proxy_error"]
    conn.close()
    proxy.stop()
