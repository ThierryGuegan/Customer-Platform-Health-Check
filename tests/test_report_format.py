from datetime import datetime

import Customer_Platform_Health_Check as hc


def make_platform():
    return hc.Platform("postgres", "operator", "pwd", "localhost", 2284,
                       "http://console/", "user", "pwd", "key", 30, "http://dashboard/")


class FakeCursor:
    def execute(self, query):
        pass

    def fetchone(self):
        return ("PostgreSQL 13.0, compiled by Visual C++ build 1914, 64-bit",)

    def close(self):
        pass


class FakeConnection:
    def cursor(self):
        return FakeCursor()

    def close(self):
        pass


def test_postgres_version_is_shown_as_text(monkeypatch):
    monkeypatch.setattr(hc.psycopg2, "connect", lambda **k: FakeConnection())
    assert make_platform().check_postgres_status() == "OK - PostgreSQL 13.0, compiled by Visual C++ build 1914, 64-bit"


GENERAL = [["CSS Status", "License Key in Console"], ["OK - PostgreSQL 13.0", "OK - fine"]]
APPS = [["Application Name", "License Key in CSS"], ["Gestion des dépôts", "OK - fine"]]


def test_report_date_without_microseconds():
    page = make_platform().create_html_table(APPS, GENERAL, "host", datetime(2026, 12, 18, 0, 19, 18, 934197), "Version-1.3.1.0")
    assert "<b>Generated on:</b> 2026-12-18 00:19:18 " in page
    assert "934197" not in page


def test_report_has_no_stray_closing_paragraph():
    page = make_platform().create_html_table(APPS, GENERAL, "host", datetime(2026, 12, 18), "v", exit_code=0)
    assert page.count("<p") == page.count("</p>")


def test_html_document_declares_utf8():
    page = hc.html_document("<p>body</p>", "host", datetime(2026, 12, 18, 0, 19))
    assert page.startswith("<!DOCTYPE html>")
    assert '<meta charset="utf-8">' in page
    assert "<title>Health check host 2026-12-18 00:19</title>" in page
    assert "<body>\n<p>body</p>\n</body>" in page
