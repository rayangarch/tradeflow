"""End-to-end tests through the HTTP API."""

from __future__ import annotations

EQUITY = {
    "product_type": "EQUITY",
    "side": "BUY",
    "symbol": "AURA",
    "quantity": 1000,
    "price": 56.6,
    "trade_date": "2026-06-01",
    "book_code": "EQ-FLOW-PAR",
    "counterparty_code": "ATLAS_AM",
    "currency": "eur",
}

IRS = {
    "product_type": "IRS",
    "side": "RECEIVE_FIXED",
    "quantity": 20_000_000,
    "trade_date": "2026-06-05",
    "book_code": "RATES-EUR-PAR",
    "counterparty_code": "BLUEPEAK",
    "currency": "EUR",
    "irs": {"maturity_date": "2031-06-09", "fixed_rate": 0.029},
}


def book(client, payload):
    r = client.post("/trades", json=payload, headers={"X-User": "alice"})
    assert r.status_code == 201, r.text
    return r.json()


def test_health_and_docs(client):
    assert client.get("/health").json()["status"] == "ok"
    schema = client.get("/openapi.json").json()
    assert "/trades/{key}/amend" in schema["paths"]
    assert client.get("/", follow_redirects=False).status_code in (302, 307)


def test_reference_data_endpoints(client):
    assert len(client.get("/counterparties").json()) == 4
    assert {b["code"] for b in client.get("/books").json()} >= {"EQ-FLOW-PAR", "RATES-EUR-PAR"}
    r = client.post("/counterparties", json={"code": "NEWCO", "name": "New Co"})
    assert r.status_code == 201
    assert client.post("/counterparties", json={"code": "NEWCO", "name": "dup"}).status_code == 409
    assert client.post("/books", json={"code": "TEST-BOOK", "desk": "Test"}).status_code == 201
    r = client.post("/instruments", json={"instrument_type": "EQUITY", "symbol": "ZETA", "currency": "EUR"})
    assert r.status_code == 201 and r.json()["id"] > 0
    assert any(i["symbol"] == "ZETA" for i in client.get("/instruments").json())


def test_full_equity_lifecycle(client):
    trade = book(client, EQUITY)
    ref = trade["trade_ref"]
    assert trade["status"] == "PENDING" and trade["currency"] == "EUR"
    assert trade["allowed_events"] == ["VALIDATE", "VALIDATION_FAILED", "AMEND", "CANCEL", "FIXING", "COUPON"]

    r = client.post(f"/trades/{ref}/validate", params={"business_date": "2026-06-01"})
    assert r.status_code == 200 and r.json()["ok"]

    r = client.post(f"/trades/{ref}/confirmations")
    assert r.status_code == 201
    conf = r.json()
    assert conf["raw_message"].startswith("8=FIX.4.4|9=") and "TradeReportID(571)" in conf["readable"]

    r = client.post("/simulator/counterparty-ack", json={"trade_report_id": conf["trade_report_id"]})
    assert r.status_code == 200 and r.json()["status"] == "AFFIRMED"
    assert client.get(f"/trades/{ref}").json()["status"] == "CONFIRMED"

    r = client.post("/eod/run", params={"as_of": "2026-06-03"})
    assert r.json()["settled"] == [ref]

    events = [e["event_type"] for e in client.get(f"/trades/{ref}/events").json()]
    assert events == ["NEW", "VALIDATE", "CONFIRMATION_SENT", "CONFIRM", "SETTLE"]
    assert client.get(f"/trades/{ref}/events").json()[0]["created_by"] == "alice"

    positions = client.get("/positions", params={"as_of": "2026-12-18"}).json()
    assert positions[0]["instrument"] == "AURA" and positions[0]["quantity"] == 1000
    report = client.get("/pnl", params={"as_of": "2026-12-18", "book": "EQ-FLOW-PAR"}).json()
    assert report["previous_date"] == "2026-12-17" and "EUR" in report["total_pnl"]


def test_validation_failure_returns_422(client):
    trade = book(client, {**EQUITY, "counterparty_code": "OLDFIELD"})
    r = client.post(f"/trades/{trade['trade_ref']}/validate")
    assert r.status_code == 422
    body = r.json()
    assert not body["ok"] and body["errors"][0]["code"] == "VAL-003"
    assert body["trade"]["status"] == "PENDING"
    # the failed attempt is still in the audit trail (transaction committed)
    events = client.get(f"/trades/{trade['id']}/events").json()
    assert events[-1]["event_type"] == "VALIDATION_FAILED"


def test_amend_cancel_and_versions(client):
    trade = book(client, IRS)
    ref = trade["trade_ref"]
    assert len(client.get(f"/trades/{ref}/cashflows").json()) == 15
    r = client.post(f"/trades/{ref}/amend", json={"reason": "rate typo", "irs": {"fixed_rate": 0.0285}})
    assert r.status_code == 200 and r.json()["version"] == 2
    versions = client.get(f"/trades/{ref}/versions").json()
    assert [v["snapshot"]["economics"]["fixed_rate"] for v in versions] == [0.029, 0.0285]
    assert len(client.get(f"/trades/{ref}/cashflows", params={"include_cancelled": True}).json()) == 30
    assert (
        client.post(f"/trades/{ref}/cancel", json={"reason": "client walked away"}).json()["status"]
        == "CANCELLED"
    )
    r = client.post(f"/trades/{ref}/amend", json={"reason": "too late", "quantity": 1})
    assert r.status_code == 409 and r.json()["code"] == "CONFLICT"


def test_errors_are_structured(client):
    r = client.get("/trades/TF-999999")
    assert r.status_code == 404 and r.json() == {
        "code": "NOT_FOUND",
        "message": "Trade 'TF-999999' not found",
    }
    r = client.post("/trades", json={**EQUITY, "side": "PAY_FIXED"})
    assert r.status_code == 422  # schema validation
    r = client.post("/confirmations/inbound", json={"raw": "not fix"})
    assert r.status_code == 422 and r.json()["code"] == "FIX_PARSE_ERROR"


def test_market_data_and_exceptions(client):
    r = client.post("/market-data/prices", json=[{"symbol": "AURA", "price_date": "2027-01-04", "price": 60}])
    assert r.status_code == 200
    assert client.get("/market-data/prices", params={"symbol": "AURA"}).json()[-1]["price"] == 60
    r = client.post(
        "/market-data/fixings", json=[{"index_name": "EURIBOR-6M", "fixing_date": "2027-01-04", "value": 3}]
    )
    assert r.status_code == 422  # 3 means 300%: rejected
    r = client.post(
        "/market-data/curves", json={"currency": "EUR", "curve_date": "2027-01-04", "points": {"1": 0.02}}
    )
    assert r.status_code == 200
    assert any(c["curve_date"] == "2027-01-04" for c in client.get("/market-data/curves").json())
    assert client.get("/market-data/fixings", params={"index_name": "EURIBOR-3M"}).json()

    trade = book(client, EQUITY)
    client.post(f"/trades/{trade['trade_ref']}/validate")
    reports = client.post("/eod/run-range", params={"start": "2026-06-01", "end": "2026-06-05"}).json()
    assert len(reports) == 5
    [exc] = client.get("/exceptions").json()
    assert exc["category"] == "UNCONFIRMED_AT_SETTLEMENT"
    r = client.post(f"/exceptions/{exc['id']}/resolve", json={"comment": "confirmed by phone"})
    assert r.json()["resolved"] is True
    assert client.get("/exceptions").json() == []
    assert len(client.get("/exceptions", params={"resolved": True}).json()) == 1


def test_manual_confirmation_and_search(client):
    trade = book(client, IRS)
    ref = trade["trade_ref"]
    client.post(f"/trades/{ref}/validate")
    r = client.post(f"/trades/{ref}/confirm-manually", json={"comment": "paper confirmation received"})
    assert r.json()["status"] == "CONFIRMED"
    assert [t["trade_ref"] for t in client.get("/trades", params={"status": "CONFIRMED"}).json()] == [ref]
    assert client.get("/trades", params={"product_type": "EQUITY"}).json() == []
    assert len(client.get(f"/trades/{ref}/confirmations").json()) == 0
