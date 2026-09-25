import time

from fastapi.testclient import TestClient

from siris.api import app


def _wait(client, rid, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        r = client.get(f"/api/reviews/{rid}").json()
        if r["status"] in ("done", "error"):
            return r
        time.sleep(0.2)
    raise TimeoutError


def test_upload_review_and_outputs(sample_files):
    client = TestClient(app)
    files = [("files", (name, path.read_bytes(), "application/pdf")) for path, name in sample_files]
    rid = client.post("/api/reviews", data={"name": "API test", "profile": "vic-council-idm", "use_ai": "false"}, files=files).json()["id"]
    r = _wait(client, rid)
    assert r["status"] == "done", r["error"]
    assert r["counts"]["critical"] >= 2
    assert "text" not in r["project"]["sheets"][0]

    assert client.get(f"/api/reviews/{rid}/report.html").status_code == 200
    pdf = client.get(f"/api/reviews/{rid}/markup.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    png = client.get(f"/api/reviews/{rid}/page/0/0.png?dpi=50")
    assert png.status_code == 200 and png.content.startswith(b"\x89PNG")

    fid = r["findings"][0]["id"]
    assert client.post(f"/api/reviews/{rid}/findings/{fid}/disposition", json={"status": "dismissed", "note": "n/a"}).status_code == 200
    assert client.get("/api/reviews").json()[0]["counts"]["critical"] == r["counts"]["critical"] - (1 if r["findings"][0]["severity"] == "critical" else 0)

    # corrected model round trip
    model = client.get(f"/api/reviews/{rid}/model").json()
    model["network"]["structures"]["SWP4"]["surface_level"] = 104.5
    model["network"]["structures"]["SWP4"]["observations"] = []
    assert client.put(f"/api/reviews/{rid}/model", json=model).status_code == 200
    r2 = _wait(client, rid)
    assert r2["has_manual_model"]
    assert not any(f["check"] == "standards.cover" and "SWP4" in f["subject"] for f in r2["findings"])

    assert client.delete(f"/api/reviews/{rid}").status_code == 200
    assert client.get(f"/api/reviews/{rid}").status_code == 404


def test_rejects_non_pdf():
    client = TestClient(app)
    res = client.post("/api/reviews", data={"name": "x"}, files=[("files", ("a.pdf", b"hello", "application/pdf"))])
    assert res.status_code == 400


def test_bad_ids_are_404():
    client = TestClient(app)
    assert client.get("/api/reviews/../../etc").status_code == 404
    assert client.get("/api/reviews/zzzzzzzzzzzz").status_code == 404


def test_basic_auth(monkeypatch):
    from siris.config import get_settings

    monkeypatch.setenv("SIRIS_AUTH_USER", "brad")
    monkeypatch.setenv("SIRIS_AUTH_PASSWORD", "pw")
    get_settings.cache_clear()
    client = TestClient(app)
    assert client.get("/api/reviews").status_code == 401
    assert client.get("/api/reviews", auth=("brad", "pw")).status_code == 200
    assert client.get("/api/health").status_code == 200
