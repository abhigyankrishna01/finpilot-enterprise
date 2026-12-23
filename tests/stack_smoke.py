"""Used by CI against `docker compose`: a separate worker must post an uploaded invoice."""

import json
import time
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8000/api"
SAMPLE = Path(__file__).parent.parent / "samples" / "01-clean-fasteners.txt"


def call(path, data=None, **headers):
    request = urllib.request.Request(BASE + path, data=data, headers=headers)
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


login = json.dumps({"username": "asha", "password": "finpilot-demo"}).encode()
token = call("/auth/login", login, **{"Content-Type": "application/json"})["token"]
auth = {"Authorization": f"Bearer {token}"}
body = (
    b'--x\r\nContent-Disposition: form-data; name="file"; filename="i.txt"\r\n'
    b"Content-Type: text/plain\r\n\r\n" + SAMPLE.read_bytes() + b"\r\n--x--\r\n"
)
sent = call("/invoices", body, **auth, **{"Content-Type": "multipart/form-data; boundary=x"})
run_id = sent["runs"][0]["run_id"]
for _ in range(60):
    run = call(f"/runs/{run_id}", **auth)
    if run["status"] not in ("pending", "running"):
        break
    time.sleep(1)
print(run["status"], run["error"] or "", [s["step"] for s in run["steps"]])
assert run["status"] == "completed"
