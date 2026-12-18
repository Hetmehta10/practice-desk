import pytest
from fastapi.testclient import TestClient
from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


def login(client, email):
    r = client.post("/api/login", json={"email": email, "password": "demo123"})
    assert r.status_code == 200
    return {"Authorization": "Bearer " + r.json()["token"]}


def test_firm_boundary(client):
    jun = login(client, "owner@juniper.demo")
    mer = login(client, "owner@meridian.demo")
    assert client.get("/api/clients", headers=jun).json()[0]["id"] == "client_j"
    assert client.get("/api/clients/client_j/documents", headers=mer).status_code == 404


def test_unassigned_firm_denied(client):
    other = login(client, "owner@northstar.demo")
    assert client.get("/api/clients/client_j/documents", headers=other).status_code == 404


def test_login_rejects_wrong_password(client):
    assert client.post("/api/login", json={"email": "owner@juniper.demo", "password": "wrong"}).status_code == 401


def test_workspace_documents_are_scoped(client):
    jun = login(client, "owner@juniper.demo")
    mer = login(client, "owner@meridian.demo")
    assert isinstance(client.get("/api/clients/client_j/documents", headers=jun).json(), list)
    assert client.get("/api/clients/client_m/documents", headers=jun).status_code == 404
    assert client.get("/api/clients/client_m/documents", headers=mer).status_code == 200


def test_invoice_parser_extracts_supplier_and_rows():
    import fitz
    from pathlib import Path
    from app.main import parse_document_structure
    path = (
        Path(__file__).parents[1]
        / "fixtures/UBI_SDE_Dense_Demo_Fixtures/01_Juniper_Transit/01_steel_tax_invoice.pdf"
    )
    doc = fitz.open(path)
    pages = [{"text": p.get_text("text", sort=True)} for p in doc]
    parsed = parse_document_structure(pages)
    assert parsed["supplier"] == "Northforge Steelworks"
    assert parsed["buyer"] == "Juniper Transit"
    assert parsed["invoice_number"] == "NST-441"
    assert parsed["line_item_count"] == 30
