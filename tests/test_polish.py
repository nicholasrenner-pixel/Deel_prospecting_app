"""Phase 7: exports, the demo-mode toggle, self-hosted fonts."""

import csv
import io
from pathlib import Path

from streamlit.testing.v1 import AppTest

from deel_signal.core import compliance as cp
from deel_signal.core import db
from deel_signal.core.config import get_settings, save_demo_mode
from deel_signal.core.http import Http
from deel_signal.core.models import Company
from deel_signal.exports import csv_export
from deel_signal.exports.crm_schema import HUBSPOT, SALESFORCE
from deel_signal.providers.registry import providers_for

ROOT = Path(__file__).parents[1]
APP = str(ROOT / "deel_signal" / "app" / "streamlit_app.py")


def rows(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text)))


def test_exports_leave_out_suppressed_and_failed_emails(seeded_db: Path) -> None:
    companies = {c.id: c for c in db.list_companies()}
    contacts = db.list_contacts()
    blocked = next(c for c in contacts if c.work_email)
    assert blocked.work_email
    cp.add_suppression("email", blocked.work_email.value)
    bad = next(c for c in db.list_contacts() if c.work_email and not c.do_not_contact)
    assert bad.work_email
    bad.work_email.status = "invalid"
    db.save_contact(bad)
    contacts = db.list_contacts()

    plain = csv_export.build(contacts, companies, "csv")
    assert plain.exported == len(contacts) - 1
    assert plain.excluded["on the suppression list"] == 1
    out = rows(plain.text)
    assert blocked.full_name not in {r["full_name"] for r in out}
    bad_row = next(r for r in out if r["full_name"] == bad.full_name)
    assert bad_row["work_email"] == "" and bad_row["work_email_status"] == "invalid"

    hub = rows(csv_export.build(contacts, companies, "hubspot").text)
    assert list(hub[0]) == [f.column for f in HUBSPOT]
    sf = rows(csv_export.build(contacts, companies, "salesforce").text)
    assert list(sf[0]) == [f.column for f in SALESFORCE]
    assert all(r["Company"] and r["LastName"] and r["LeadSource"] == "Deel Signal" for r in sf)

    csv_export.log_download(plain)
    entry = next(a for a in db.list_audit() if a.action == "export")
    assert entry.source == "export_csv" and "1 on the suppression list" in entry.detail


def test_contacts_page_has_export_buttons(seeded_db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=30)
    at.switch_page("app_pages/contacts.py").run()
    assert not at.exception
    labels = [b.label for b in at.get("download_button")]
    assert labels == ["Export CSV", "Export HubSpot", "Export Salesforce"]


def test_demo_toggle_persists_and_switches_providers(seeded_db: Path) -> None:
    http = Http("DeelSignalBot/test", 0, retry_wait=0)
    assert providers_for("lumorapay.example", http, ["apollo"])  # mock while demo mode is on
    save_demo_mode(False)
    assert get_settings().demo_mode is False
    assert providers_for("lumorapay.example", http, ["apollo"]) == []

    at = AppTest.from_file(APP, default_timeout=30)
    at.switch_page("app_pages/providers.py").run()
    assert not at.exception
    assert at.toggle(key="demo_toggle").value is False
    assert at.warning[0].proto.title == "DEMO MODE: fictional data"  # demo data still loaded
    at.toggle(key="demo_toggle").set_value(True).run()
    get_settings.cache_clear()
    assert get_settings().demo_mode is True


def test_fonts_are_self_hosted() -> None:
    """No request from the viewer's browser to Google Fonts: the font files ship with the app."""
    config = (ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8")
    assert "googleapis" not in config and "enableStaticServing = true" in config
    fonts = ROOT / "deel_signal" / "app" / "static" / "fonts"
    assert (fonts / "Inter-Variable.woff2").stat().st_size > 10_000
    assert (fonts / "OFL-Inter.txt").exists()


def test_banner_says_which_companies_are_invented(seeded_db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert "Every company" in at.warning[0].proto.body
    db.save_company(Company(name="Acme Widgets", domain="acmewidgets.io",
                            website="https://acmewidgets.io/"))
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert at.warning[0].proto.title == "DEMO MODE: fictional data"
    assert "The other companies are real" in at.warning[0].proto.body
