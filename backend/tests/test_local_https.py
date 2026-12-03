from fastapi.testclient import TestClient

import app.main as main


def test_ca_certificate_endpoint_serves_the_local_root_ca(tmp_path, monkeypatch):
    certificate = tmp_path / "local-ca.crt"
    certificate.write_bytes(b"-----BEGIN CERTIFICATE-----\ntest\n-----END CERTIFICATE-----\n")
    monkeypatch.setattr(main, "_local_ca_path", lambda: certificate)

    response = TestClient(main.app).get("/ca.crt")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-x509-ca-cert")
    assert "house-management-ca.crt" in response.headers["content-disposition"]
    assert response.content == certificate.read_bytes()


def test_ca_certificate_endpoint_reports_missing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "_local_ca_path", lambda: tmp_path / "missing.crt")

    response = TestClient(main.app).get("/ca.crt")

    assert response.status_code == 404
