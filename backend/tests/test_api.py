import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.services import llm


def ask(client, repo_id, question, history=()):
    response = client.post(f"/api/repos/{repo_id}/ask", json={"question": question, "history": list(history)})
    assert response.status_code == 200, response.text
    events = []
    for block in response.text.strip().split("\n\n"):
        head, data = block.split("\n", 1)
        events.append((head.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


def symbol(client, repo_id, name):
    return next(s for s in client.get(f"/api/repos/{repo_id}/symbols", params={"q": name}).json() if s["name"] == name)


def test_health(client):
    assert client.get("/health").json()["status"] == "healthy"
    assert client.get("/db-health").json()["pgvector"]["enabled"]


def test_search_finds_code_by_meaning(client, repo_id):
    hits = client.get(f"/api/repos/{repo_id}/search", params={"q": "where are credentials checked when someone signs in?"}).json()
    assert hits[0]["path"] == "shop/auth.py"
    assert "meaning" in hits[0]["why"]


def test_search_finds_names(client, repo_id):
    hits = client.get(f"/api/repos/{repo_id}/search", params={"q": "what does find_user do"}).json()
    assert hits[0]["symbol"] == "find_user" and "name" in hits[0]["why"]


@pytest.mark.parametrize("q", ["a' or \"b", "()", "%%", "or or", "\\\\", "naïve 日本"])
def test_search_survives_odd_input(client, repo_id, q):
    assert client.get(f"/api/repos/{repo_id}/search", params={"q": q}).status_code == 200


def test_file_view(client, repo_id):
    files = {f["path"]: f["id"] for f in client.get(f"/api/repos/{repo_id}/files").json()}
    file = client.get(f"/api/repos/{repo_id}/files/{files['shop/auth.py']}").json()
    assert [s["name"] for s in file["symbols"]] == ["verify_password", "login"]
    assert {f["path"] for f in file["imported_by"]} == {"shop/web.py", "tests/test_auth.py"}


def test_impact_is_transitive(client, repo_id):
    target = symbol(client, repo_id, "find_user")
    result = client.get(f"/api/repos/{repo_id}/impact", params={"symbol_id": target["id"]}).json()
    assert {i["name"]: i["distance"] for i in result["items"]} == {"login": 1, "handle_login": 2, "test_login": 2}
    assert (result["direct"], result["tests"]) == (1, 1)


def test_trace(client, repo_id):
    start = symbol(client, repo_id, "handle_login")
    root = client.get(f"/api/repos/{repo_id}/symbols/{start['id']}/trace").json()["root"]
    assert [c["name"] for c in root["children"]] == ["login"]
    assert [c["name"] for c in root["children"][0]["children"]] == ["find_user", "verify_password"]


def test_insights(client, repo_id):
    data = client.get(f"/api/repos/{repo_id}/insights").json()
    assert "never_called_anywhere" in [u["name"] for u in data["unused"]]
    assert "find_user" not in [u["name"] for u in data["unused"]]
    assert data["tour"][0]["path"] == "README.md"


def test_reindexing_reuses_embeddings(client, repo_id):
    from app.services.indexer import store_files
    from tests.conftest import SAMPLE

    store_files(repo_id, SAMPLE, branch="main", sha="def", skipped={})
    stats = client.get(f"/api/repos/{repo_id}").json()["stats"]
    assert stats["embeddings_reused"] == stats["chunks"] > 0


def test_search_only_answer_without_credentials(client, repo_id):
    events = ask(client, repo_id, "How does login work?")
    assert [e for e, _ in events] == ["sources", "token", "done"]
    meta = events[-1][1]["meta"]
    assert meta["mode"] == "search" and meta["cited"] and not meta["invalid"]
    saved = client.get(f"/api/repos/{repo_id}/questions").json()[0]
    assert saved["id"] == events[-1][1]["id"] and saved["sources"]


def test_llm_answer_streams_and_checks_citations(client, repo_id, fake_openai):
    fake_openai["text"] = ["`login` checks ", "the hash [1].", " Also [99]."]
    save(client, key="k")
    first = ask(client, repo_id, "How does login work?")
    assert "".join(d["text"] for e, d in first if e == "token") == "`login` checks the hash [1]. Also [99]."
    done = first[-1][1]
    assert done["meta"]["mode"] == "llm" and done["meta"]["cited"] == [1] and done["meta"]["invalid"] == [99]

    ask(client, repo_id, "And who calls it?", history=[done["id"]])
    sent = fake_openai["requests"][-1]
    assert [m["role"] for m in sent["messages"]] == ["system", "user", "assistant", "user"]
    assert "[1]" not in json.dumps(sent["messages"][2])
    assert "shop/auth.py, lines" in json.dumps(sent["messages"][3])


def test_llm_failures_are_reported_and_not_saved(client, repo_id, fake_openai):
    save(client, key="k")
    before = len(client.get(f"/api/repos/{repo_id}/questions").json())
    fake_openai["finish"] = "content_filter"
    event, data = ask(client, repo_id, "How does login work?")[-1]
    assert event == "error" and "declined" in data["message"]
    fake_openai["status"] = 401
    event, data = ask(client, repo_id, "How does login work?")[-1]
    assert event == "error" and "rejected the key" in data["message"]
    assert len(client.get(f"/api/repos/{repo_id}/questions").json()) == before


def test_errors(client, repo_id):
    assert client.post("/api/repos", json={"url": "https://gitlab.com/a/b"}).status_code == 422
    assert client.get("/api/repos/999999").status_code == 404
    assert client.get(f"/api/repos/{repo_id}/files/999999").status_code == 404
    assert client.get(f"/api/repos/{repo_id}/impact").status_code == 422


@pytest.fixture
def fake_openai(client, monkeypatch):
    """A local stand-in for the OpenAI-compatible APIs of Ollama, Gemini and Groq."""
    from dataclasses import replace

    from app.database.connection import SessionLocal
    from app.database.models import Settings

    seen = {"requests": [], "status": 200, "finish": "stop", "text": ["Login checks ", "the hash [1]."]}

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, body, kind="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers["Authorization"] == "Bearer bad-key":
                return self.reply(401, b'{"error": {"message": "invalid bad-key"}}')
            self.reply(200, json.dumps({"object": "list", "data": [{"id": "models/good-model", "object": "model"}]}).encode())

        def do_POST(self):
            seen["requests"].append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            if seen["status"] != 200:
                return self.reply(seen["status"], b'{"error": {"message": "slow down"}}')
            chunks = [{"content": t} for t in seen["text"]] + [{}]
            body = "".join("data: " + json.dumps({"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "good-model", "choices": [
                {"index": 0, "delta": d, "finish_reason": None if d else seen["finish"]}]}) + "\n\n" for d in chunks)
            self.reply(200, (body + "data: [DONE]\n\n").encode(), "text/event-stream")

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    fake = replace(llm.PROVIDERS["groq"], base_url=f"http://127.0.0.1:{server.server_port}/v1", model="good-model")
    monkeypatch.setitem(llm.PROVIDERS, "groq", fake)
    yield seen
    server.shutdown()
    with SessionLocal.begin() as db:
        db.query(Settings).delete()


def save(client, provider="groq", key="", model=""):
    return client.put("/api/settings", json={"provider": provider, "api_key": key, "model": model})


def test_settings_are_checked_before_saving(client, fake_openai):
    assert save(client).status_code == 422  # no key yet
    rejected = save(client, key="bad-key")
    assert rejected.status_code == 422 and "rejected the key" in rejected.json()["detail"]
    assert "no model named" in save(client, key="k", model="other").json()["detail"]
    assert client.get("/api/settings").json()["provider"] == ""


def test_saved_key_is_never_returned(client, fake_openai):
    assert "secret-123" not in save(client, key="secret-123").text
    shown = client.get("/api/settings")
    assert shown.json()["provider"] == "groq" and "secret-123" not in shown.text
    assert save(client).status_code == 200  # the saved key is reused
    assert client.delete("/api/settings/keys/groq").json()["provider"] == ""


def test_free_provider_answers(client, repo_id, fake_openai):
    save(client, key="k")
    events = ask(client, repo_id, "How does login work?")
    meta = events[-1][1]["meta"]
    assert (meta["mode"], meta["model"], meta["cited"]) == ("llm", "good-model", [1])
    assert "shop/auth.py" in json.dumps(fake_openai["requests"][-1])
    fake_openai["finish"] = "length"
    assert ask(client, repo_id, "How does login work?")[-1][1]["meta"]["note"]
    fake_openai["text"] = []
    assert "empty answer" in ask(client, repo_id, "How does login work?")[-1][1]["message"]
    fake_openai["status"] = 429
    assert "usage limit" in ask(client, repo_id, "How does login work?")[-1][1]["message"]
    fake_openai["status"] = 503
    assert "too busy" in ask(client, repo_id, "How does login work?")[-1][1]["message"]


def test_answers_can_be_turned_off(client, repo_id, fake_openai):
    save(client, key="k")
    assert client.get("/api/status").json()["provider"] == "Groq"
    save(client, provider="")
    assert ask(client, repo_id, "How does login work?")[-1][1]["meta"]["mode"] == "search"
    assert not fake_openai["requests"]


def test_other_websites_are_refused(client):
    assert client.get("/api/repos", headers={"Host": "evil.example"}).status_code == 400
    body = {"provider": "", "model": "", "api_key": ""}
    assert client.put("/api/settings", json=body, headers={"Origin": "https://evil.example"}).status_code == 403


def test_excerpts_are_trimmed_to_the_limit():
    from types import SimpleNamespace

    from app.services.rag import fit

    hits = [SimpleNamespace(content="x" * 1000) for _ in range(5)]
    assert len(fit(hits, 2500)) == 2 and len(fit(hits, 10)) == 1


@pytest.mark.parametrize("pause", [0, 0.05])  # the reader leaves while text is being sent, or being written
def test_leaving_stops_the_model(client, repo_id, monkeypatch, pause):
    """Against a real server, because the test client never disconnects."""
    import gc
    import socket
    import time
    from types import SimpleNamespace

    import httpx
    import uvicorn

    from app.main import app

    state = {"stopped": False, "sent": 0}
    limit = 200 if pause else 10**9

    def endless(messages):
        try:
            while state["sent"] < limit:
                state["sent"] += 1
                time.sleep(pause)
                yield SimpleNamespace(text="word ", response_metadata={})
        finally:
            state["stopped"] = True

    monkeypatch.setattr(llm, "current", lambda db: llm.Choice(llm.PROVIDERS["ollama"], "m"))
    monkeypatch.setattr(llm, "chat_model", lambda choice: SimpleNamespace(stream=endless))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="off", log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    gc.collect()
    gc.disable()  # closing must not depend on garbage collection
    body = {"question": "How does login work?", "history": []}
    with httpx.stream("POST", f"http://127.0.0.1:{port}/api/repos/{repo_id}/ask", json=body, timeout=30) as response:
        for line in response.iter_lines():
            if line == "event: token":
                break
    for _ in range(40):
        if state["stopped"]:
            break
        time.sleep(0.05)
    gc.enable()
    server.should_exit = True
    thread.join(5)
    stopped, state["sent"] = state["stopped"], limit  # also ends the loop if it is still running
    assert stopped
