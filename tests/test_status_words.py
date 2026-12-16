import json

import pytest

import Customer_Platform_Health_Check as hc


@pytest.mark.parametrize("status, code", [
    ("OK - fine", hc.EXIT_OK),
    ("WARNING - License key expires today", hc.EXIT_WARN),
    ("CRITICAL - License key has expired on 2026-12-01", hc.EXIT_KO),
    ("ERROR", hc.EXIT_ERR),
    ("WARNING==> \nC:\\: WARNING - (8.0% free space remaining, 8.0 GB)", hc.EXIT_WARN),
    ("Global Status: ERROR\n(x)", hc.EXIT_ERR),
    # Words of versions 1.0.0.x to 1.2.0.0, still understood.
    ("WARN - x", hc.EXIT_WARN),
    ("KO - x", hc.EXIT_KO),
    ("ERR", hc.EXIT_ERR),
])
def test_status_words(status, code):
    assert hc.status_exit_code(status) == code


def test_exit_labels_are_the_words_of_version_1_1():
    assert hc.EXIT_LABELS == {0: "OK", 1: "WARNING", 2: "CRITICAL", 3: "ERROR"}


@pytest.mark.parametrize("status, color", [
    ("WARNING - soon", "#E67E00"),
    ("CRITICAL - expired", "red"),
    ("ERROR - unreachable", "red"),
])
def test_status_cell_colors_the_leading_word(status, color):
    cell = hc.status_cell(status)
    word = status.split(" ")[0]
    assert f"color:{color};" in cell and f">{word}</span>" in cell
    assert cell.count("<span") == cell.count("</span>")


def test_status_cell_without_status_word():
    assert hc.status_cell("OK - fine") == "<td style='border:1px solid black; border-collapse: collapse; text-align: center;'>OK - fine</td>\n"


def test_json_report_uses_the_new_words(tmp_path):
    from datetime import datetime
    path = tmp_path / "r.json"
    hc.write_json_report(str(path), "h", datetime(2026, 12, 16), "1.2.0.0", hc.EXIT_KO,
                         [["CSS Status"], ["CRITICAL - the database is not accepting connection"]],
                         [["Application Name", "License Key in CSS"]])
    assert json.loads(path.read_text())["status"] == "CRITICAL"
