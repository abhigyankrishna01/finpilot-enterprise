"""Used by CI against `docker compose`: FinPilot sign-in, real embeddings, a cited answer."""

import json
import urllib.request

BASE = "http://127.0.0.1:3100/api"


def post(path, body, **headers):
    headers["Content-Type"] = "application/json"
    request = urllib.request.Request(BASE + path, json.dumps(body).encode(), headers)
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


token = post("/login", {"username": "asha", "password": "finpilot-demo"})["token"]
question = {"question": "Is Nilgiri allowed to outsource a shipment to a different haulier?"}
reply = post("/ask", question, Authorization=f"Bearer {token}")
print(reply["method"], reply["statements"], [s["id"] for s in reply["sources"]])
assert reply["method"] == "vector"
assert reply["statements"] and "V003/6.1" in [s["id"] for s in reply["sources"]]
