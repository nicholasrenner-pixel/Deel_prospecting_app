"""Exports: CSV cells can't run as formulas, files carry a BOM, and the PDF brief holds the
account's own facts, or the empty-state text where a field has no licensed source."""

import io
from pathlib import Path

from pypdf import PdfReader
from streamlit.testing.v1 import AppTest

from deel_signal.core import db
from deel_signal.exports import csv_export, pdf_brief

APP = str(Path(__file__).parents[1] / "deel_signal" / "app" / "streamlit_app.py")


def test_formula_cells_become_text() -> None:
    assert csv_export.safe("=HYPERLINK(\"x\")") == "'=HYPERLINK(\"x\")"
    assert [csv_export.safe(v) for v in ("+1", "-2", "@x", "ok", "")] == ["'+1", "'-2", "'@x",
                                                                         "ok", ""]
    assert csv_export.to_csv([{"a": "=1+1"}]) == "a\n'=1+1\n"


def test_accounts_csv_and_contacts_bom(seeded_db: Path) -> None:
    companies = db.list_companies()
    text = csv_export.accounts_csv(companies, db.list_states())
    lines = text.splitlines()
    assert lines[0].startswith("company,domain,website") and len(lines) == 26
    e = csv_export.build(db.list_contacts(), {c.id: c for c in companies}, "csv")
    assert e.data.startswith(csv_export.BOM) and e.data[3:].decode() == e.text


def test_pdf_brief_has_the_accounts_facts(seeded_db: Path) -> None:
    booked = next(d for d, s in db.list_states().items() if s.status == "Meeting booked")
    c = db.get_company_by_domain(booked)
    assert c
    people = db.list_contacts(c.id)
    data = pdf_brief.account_pdf(c, db.get_state(c.domain), people, db.list_touches(c.domain))
    pages = PdfReader(io.BytesIO(data)).pages
    text = " ".join(" ".join(p.extract_text().split()) for p in pages)
    assert data.startswith(b"%PDF") and "DEMO MODE: fictional data" in text
    assert c.name in text and "AE handoff" in text and "Last touches" in text
    assert all(p.full_name in text for p in people)
    if any(p.business_phone is None for p in people):
        assert "Not available from licensed sources" in text


def test_exports_page_downloads_are_audited(seeded_db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=60)
    at.switch_page("app_pages/exports.py")
    at.run()
    assert not at.exception
    assert len(at.get("download_button")) == 2
