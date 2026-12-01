"""创建或复用学习沙箱，验证真实 API；不调用模型，不打印 API key。"""

import json
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

DIRECTORY = Path(__file__).resolve().parent
BASE_URL = "http://127.0.0.1:8090"


def main():
    config = tomllib.loads((DIRECTORY / "config.local.toml").read_text(encoding="utf-8"))
    headers = {"OPEN-SANDBOX-API-KEY": config["server"]["api_key"]}

    def request(method, path, data=None, content_type="application/json"):
        if isinstance(data, dict):
            data = json.dumps(data).encode()
        message = urllib.request.Request(
            BASE_URL + path, data=data,
            headers={**headers, "Content-Type": content_type}, method=method,
        )
        with urllib.request.urlopen(message, timeout=60) as response:
            return response.read()

    assert json.loads(request("GET", "/health"))["status"] == "healthy"
    try:
        urllib.request.urlopen(BASE_URL + "/v1/sandboxes", timeout=10)
    except urllib.error.HTTPError as error:
        assert error.code in (401, 403), error.code
    else:
        raise AssertionError("Sandbox API accepted an unauthenticated request")
    print("PASS: health and API authentication")

    state_file = DIRECTORY / "sandbox.local.json"
    sandbox = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else None
    if sandbox:
        try:
            sandbox = json.loads(request("GET", f"/v1/sandboxes/{sandbox['id']}"))
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
            sandbox = None
    if sandbox is None:
        sandbox = json.loads(request("POST", "/v1/sandboxes", {
            "image": {"uri": "python:3.12-slim"}, "timeout": None,
            "resourceLimits": {"cpu": "1000m", "memory": "512Mi"},
            "entrypoint": ["sh", "-c", "mkdir -p /workspace && exec tail -f /dev/null"],
            "metadata": {"name": "nanobot-learning-sandbox", "purpose": "lesson6", "managed-by": "nanobot-learn"},
        }))
    state_file.write_text(json.dumps(sandbox, ensure_ascii=False, indent=2), encoding="utf-8")
    assert sandbox["status"]["state"] == "Running", sandbox["status"]
    proxy = f"/v1/sandboxes/{sandbox['id']}/proxy/44772"

    raw = request("POST", proxy + "/command", {
        "command": "python -c \"print('SANDBOX_OK')\"", "cwd": "/workspace", "timeout": 10000,
    }).decode()
    events = [json.loads(line.removeprefix("data:").strip())
              for line in raw.splitlines() if line.strip().startswith(("{", "data:"))]
    assert any(event.get("type") == "stdout" and "SANDBOX_OK" in event.get("text", "") for event in events)
    assert any(event.get("type") == "execution_complete" and event.get("exit_code") == 0 for event in events)
    print("PASS: command execution through server proxy")

    file_path = "/workspace/.nanobot-deployment-check.txt"
    text = "OpenSandbox 文件读写正常。\n"
    boundary = "nanobot-" + uuid.uuid4().hex
    metadata = json.dumps({"path": file_path, "mode": 644})
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"metadata\"; filename=\"metadata.json\"\r\n"
        f"Content-Type: application/json\r\n\r\n{metadata}\r\n"
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"check.txt\"\r\n"
        f"Content-Type: application/octet-stream\r\n\r\n{text}\r\n--{boundary}--\r\n"
    ).encode()
    request("POST", proxy + "/files/upload", body, f"multipart/form-data; boundary={boundary}")
    downloaded = request("GET", proxy + "/files/download?" + urllib.parse.urlencode({"path": file_path}))
    assert downloaded.decode() == text
    print("PASS: UTF-8 file upload and download")
    print("Sandbox:", sandbox["id"])
    print("The learning sandbox remains running; no automatic expiration.")


if __name__ == "__main__":
    main()
