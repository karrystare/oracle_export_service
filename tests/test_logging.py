import json


def read_log_lines(var_dir):
    text = (var_dir / "logs" / "app.log").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def test_a_request_is_logged_as_json_with_its_request_id(client, var_dir):
    client.get("/health/live", headers={"X-Request-ID": "trace-log-1"})

    lines = read_log_lines(var_dir)
    tagged = [line for line in lines if line.get("request_id") == "trace-log-1"]
    assert tagged, f"no log line carried the request id; got {lines}"
    assert {"ts", "level", "logger", "msg"} <= tagged[0].keys()
