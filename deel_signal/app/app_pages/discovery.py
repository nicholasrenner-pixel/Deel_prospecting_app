"""Account discovery: paste domains or upload a CSV, watch each enrichment job stage by stage."""

import asyncio
import csv
import io

import pandas as pd
import pycountry
import streamlit as st

from deel_signal.ai.llm import AiError
from deel_signal.app.ui import globe, radar, slow, step_state, waterfall
from deel_signal.core import db
from deel_signal.core.config import get_settings
from deel_signal.core.dedupe import canonical_domain
from deel_signal.core.http import Http
from deel_signal.core.scoring import INDUSTRIES, active_config, country_name, why_now
from deel_signal.enrichment.pipeline import (
    check_crawler_contact,
    default_collectors,
    discover,
    stage_names,
)
from deel_signal.providers.base import CompanyHit, IcpFilters
from deel_signal.providers.registry import company_search

MAX_DOMAINS = 25
settings = get_settings()
STAGES = stage_names(default_collectors(settings))

st.title("Account discovery")
st.caption(
    "Signals come from public, first-party sources only: the company's own website "
    f"(robots.txt first, one request every {settings.crawl_seconds_per_request:g} s), its public "
    "Greenhouse, Lever or Ashby job board, and its own press pages and feeds. Contacts come only "
    "from licensed providers."
)


def parse_domains(text: str, upload: bytes | None) -> tuple[list[str], list[str]]:
    raw = [line for line in text.splitlines() if line.strip()]
    if upload:
        rows = list(csv.reader(io.StringIO(upload.decode("utf-8-sig", errors="replace"))))
        header = [h.strip().lower() for h in rows[0]] if rows else []
        col = next((header.index(h) for h in ("domain", "website", "url") if h in header), None)
        body = rows[1:] if col is not None else rows
        raw += [r[col or 0] for r in body if len(r) > (col or 0)]
    good: dict[str, None] = {}
    bad = []
    for item in raw:
        try:
            good[canonical_domain(item)] = None
        except ValueError:
            bad.append(item.strip())
    return list(good), bad


async def search_icp(filters: IcpFilters) -> tuple[str, list[CompanyHit], float]:
    http = Http(settings.user_agent, 1.0)
    try:
        search = company_search(http)
        if search is None:
            return "", [], 0.0
        hits = await search.search_companies(filters)
        return search.label, hits, search.spent
    finally:
        await http.aclose()


def run_discovery(domains: list[str], hq_hints: dict[str, str] | None = None) -> None:
    if len(domains) > MAX_DOMAINS:
        st.warning(f"Running the first {MAX_DOMAINS} of {len(domains)} domains.",
                   icon=":material/warning:")
        domains = domains[:MAX_DOMAINS]
    try:
        check_crawler_contact(settings, domains)
    except ValueError as e:
        st.error(str(e), title="Crawler contact address missing", icon=":material/mail:")
        return

    status = {d: dict.fromkeys(STAGES, "pending") for d in domains}
    scanning = st.empty()
    scanning.html(radar(f"Scanning {len(domains)} {'company' if len(domains) == 1 else 'companies'}"
                        ": website, job boards, press pages and contact providers"))
    steps = st.empty()
    progress = st.progress(0.0, text="Starting")
    board = st.empty()

    def render() -> None:
        board.dataframe(pd.DataFrame(status).T.rename_axis("Domain").reset_index(),
                        hide_index=True, alt="Enrichment progress by domain and stage")

    def on_update(domain: str, stage: str, state: str) -> None:
        status[domain][stage] = state
        finished = sum(not s.startswith(("pending", "running")) for row in status.values()
                       for s in row.values())
        progress.progress(finished / (len(domains) * len(STAGES)),
                          text=f"{domain}: {stage} {state}")
        steps.html(waterfall([(s, step_state(v)) for s, v in status[domain].items()],
                             label=f"{domain} stages"))
        render()

    render()
    slow()
    results = asyncio.run(discover(domains, on_update, hq_hints=hq_hints))
    progress.progress(1.0, text="Done")
    scanning.empty()
    steps.empty()

    found = [r for r in results if r.company]
    if found:
        st.subheader("Results")
        st.dataframe(
            pd.DataFrame([{
                "Account": r.company.name,
                "Domain": r.domain,
                "Score": r.company.total_score,
                "Why now": why_now(r.company, 3),
                "Contacts": len(db.list_contacts(r.company.id)),
                "Spent": r.job.cost_usd,
                "Status": r.job.status,
            } for r in found if r.company]),
            hide_index=True,
            column_config={
                "Score": st.column_config.ProgressColumn(min_value=0, max_value=100,
                                                         format="%.0f"),
                "Spent": st.column_config.NumberColumn(format="$%.2f"),
            },
            alt="Score, top reasons, contacts found and data spend for each domain enriched",
        )
    for r in results:
        if r.job.errors or r.notes:
            with st.expander(f"{r.domain}: {len(r.job.errors)} errors, {len(r.notes)} notes"):
                for e in r.job.errors:
                    st.error(e, icon=":material/error:")
                for n in r.notes:
                    st.caption(n)


by_domains, by_icp = st.tabs([":material/list: Domains or CSV",
                              ":material/filter_alt: ICP filters"])
to_run: list[str] = []
hints: dict[str, str] = {}
with by_domains, st.form("discover"):
    text = st.text_area(
        "Company domains",
        placeholder="lumorapay.example\nyourprospect.com",
        help="One per line. Fictional .example domains replay the demo dataset offline.",
    )
    upload = st.file_uploader(
        "Or upload a CSV",
        type="csv",
        help="Uses a column named domain, website or url; otherwise the first column.",
    )
    if st.form_submit_button("Find signals", icon=":material/travel_explore:", type="primary"):
        to_run, bad = parse_domains(text, upload.getvalue() if upload else None)
        if bad:
            st.warning(", ".join(bad[:10]), title="Skipped: not a domain",
                       icon=":material/warning:")
        if not to_run:
            st.info("Add at least one domain.", icon=":material/info:")

with by_icp, st.form("icp"):
    icp = active_config().icp
    st.caption("Finds companies with Claude's web search (with an Anthropic key: about "
               "$0.10–0.50 a search), a licensed company database (Apollo, with a key) or, in "
               "demo mode, among the fictional demo companies. Then runs each through "
               "discovery, which checks the HQ on the company's own site.")
    emp = st.slider("Employees", 10, 10000, (icp.employee_min, icp.employee_max), step=10)
    if settings.market:
        hq = [settings.market]
        st.caption(f"HQ: {country_name(settings.market)} only (ONLY_HQ_COUNTRY in .env).")
    else:
        hq = st.multiselect("HQ country", sorted(c.alpha_2 for c in pycountry.countries),
                            format_func=country_name, placeholder="Any country")
    industries = st.multiselect(
        "Industry", sorted({*INDUSTRIES, *icp.target_industries}, key=str.lower),
        accept_new_options=True, placeholder="Any industry",
        help=f"{len(INDUSTRIES)} common industries; type to add your own.")
    limit = st.slider("Companies to find", 1, MAX_DOMAINS, 10)
    if st.form_submit_button("Find companies and signals", icon=":material/filter_alt:",
                             type="primary"):
        searching = st.empty()
        searching.html(globe("Searching for companies that match. A web search takes 20 to "
                             "60 seconds."))
        try:
            slow()
            label, hits, spent = asyncio.run(search_icp(IcpFilters(
                employee_min=emp[0], employee_max=emp[1], hq_countries=hq,
                industries=industries, limit=limit)))
        except AiError as e:
            st.error(str(e), icon=":material/error:")
            label, hits, spent = "-", [], 0.0
        finally:
            searching.empty()
        if not label:
            st.info("ICP search needs ANTHROPIC_API_KEY (web search) or APOLLO_API_KEY in .env, "
                    "or demo mode.", icon=":material/key:")
        elif not hits and label != "-":
            st.info(f"{label} found no companies matching these filters.",
                    icon=":material/search_off:")
        elif hits:
            st.caption(f"{label} found {len(hits)}" + (f" for ${spent:.2f}" if spent else ""))
            if any(h.reason for h in hits):
                st.dataframe(
                    pd.DataFrame([{"Company": h.name, "Domain": h.domain, "HQ": h.hq_country,
                                   "Employees": h.employee_count, "Why it fits": h.reason,
                                   "Evidence": h.evidence_url} for h in hits]),
                    hide_index=True,
                    column_config={"Evidence": st.column_config.LinkColumn(display_text="Open")},
                    alt="Companies the web search found, why each fits and the page that shows it",
                )
            to_run = [h.domain for h in hits]
            hints = {h.domain: "-".join(filter(None, (h.hq_country, h.hq_state)))
                     for h in hits if h.hq_country}

if to_run:
    run_discovery(to_run, hints)

st.subheader("Recent enrichment jobs")
jobs = sorted(db.list_jobs(), key=lambda j: j.started_at, reverse=True)[:15]
if jobs:
    st.dataframe(
        pd.DataFrame([{
            "Domain": j.domain,
            "Status": j.status,
            "Started": j.started_at,
            "Stages": ", ".join(f"{k}: {v}" for k, v in j.stages.items()),
            "Errors": "; ".join(j.errors),
            "Cost": j.cost_usd,
        } for j in jobs]),
        hide_index=True,
        column_config={
            "Started": st.column_config.DatetimeColumn(format="MMM D, HH:mm"),
            "Cost": st.column_config.NumberColumn(format="$%.2f"),
        },
        alt="The 15 most recent enrichment jobs with stage status and errors",
    )
else:
    st.caption("No jobs yet.")
