"""ATS payload parsing, news classification and feeds. Payload shapes mirror the live APIs."""

from deel_signal.collectors.ats_jobs import (
    find_boards,
    is_contractor,
    parse_ashby,
    parse_greenhouse,
    parse_lever,
)
from deel_signal.collectors.base import Job
from deel_signal.collectors.news import classify, parse_feed


def test_find_boards_from_links_and_embeds() -> None:
    boards = find_boards([
        "https://boards.greenhouse.io/embed/job_board/js?for=acmewidgets",
        "https://job-boards.greenhouse.io/acmewidgets/jobs/123",
        "https://jobs.eu.lever.co/acme-eu",
        "https://jobs.ashbyhq.com/Acme",
        "https://www.example.org/careers",
    ])
    assert [(b.vendor, b.token, b.eu) for b in boards] == [
        ("greenhouse", "acmewidgets", False), ("lever", "acme-eu", True), ("ashby", "Acme", False)]


def test_parse_greenhouse_falls_back_to_offices() -> None:
    jobs = parse_greenhouse({"jobs": [
        {"title": "AE", "location": {"name": "Anywhere in Ireland"},
         "absolute_url": "https://job-boards.greenhouse.io/x/jobs/1",
         "first_published": "2026-12-11T10:04:37-05:00", "content": "&lt;p&gt;Hi&lt;/p&gt;",
         "offices": []},
        {"title": "SE", "location": {"name": "Flexible"}, "absolute_url": "https://x.org/2",
         "offices": [{"name": "Republic of Ireland", "location": None}]},
    ]})
    assert [j.countries for j in jobs] == [["IE"], ["IE"]]
    assert jobs[0].description == "Hi" and jobs[0].posted_at is not None


def test_parse_lever_uses_country_and_commitment() -> None:
    jobs = parse_lever([{"text": "CSM", "country": "US", "createdAt": "1788199939703",
                         "workplaceType": "remote", "hostedUrl": "https://jobs.lever.co/x/1",
                         "categories": {"location": "Atlanta, Georgia", "commitment": "Contract",
                                        "allLocations": ["Atlanta, Georgia", "Toronto"]},
                         "descriptionPlain": "Help customers", "lists": []}])
    j = jobs[0]
    assert j.countries == ["CA", "US"] and j.remote and is_contractor(j)
    assert j.posted_at is not None and j.posted_at.year >= 2026


def test_parse_ashby_reads_addresses_and_skips_unlisted() -> None:
    jobs = parse_ashby({"jobs": [
        {"title": "EM", "location": "Remote - European Union", "isListed": True,
         "isRemote": True, "employmentType": "FullTime", "jobUrl": "https://jobs.ashbyhq.com/x/1",
         "publishedAt": "2024-03-04T14:29:08.532+00:00",
         "address": {"postalAddress": {"addressCountry": "European Union"}},
         "secondaryLocations": [{"location": "Spain",
                                 "address": {"postalAddress": {"addressCountry": "Spain"}}}]},
        {"title": "Hidden", "isListed": False},
    ]})
    assert len(jobs) == 1 and jobs[0].countries == ["ES"] and not is_contractor(jobs[0])


def test_contractor_detection() -> None:
    assert is_contractor(Job(title="Freelance Designer", source="t"))
    assert is_contractor(Job(title="Designer", description="B2B contract, 6 months", source="t"))
    assert not is_contractor(Job(title="Account Executive", employment_type="Full-time",
                                 description="Grow revenue", source="t"))


def test_classify_headlines() -> None:
    assert classify("Acme raises $48M Series B to expand in Europe") == (
        "funding", {"amount": "$48M", "stage": "Series B"})
    assert classify("Acme closes €15 million seed round") == (
        "funding", {"amount": "€15M", "stage": "Seed"})
    assert classify("Acme appoints Dana Lee as Chief People Officer")[0] == "people_exec"
    assert classify("Acme acquires Widgetly")[0] == "acquisition"
    assert classify("Acme opens office in Lisbon")[0] == "expansion"
    assert classify("Acme opens a new chapter")[0] is None  # expansion words need a place
    assert classify("Acme fined over contractor misclassification")[0] == "compliance"
    assert classify("Acme lays off 10% of staff")[0] == "layoffs"


def test_parse_rss_and_atom() -> None:
    rss = """<rss><channel><item><title>Acme opens office in Singapore</title>
      <link>https://acmewidgets.io/press/sg</link>
      <pubDate>Tue, 01 Dec 2026 09:00:00 GMT</pubDate></item>
      <item><title>No date</title><link>https://x</link></item></channel></rss>"""
    atom = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Acme raises $5M</title>
      <link href="https://acmewidgets.io/blog/seed"/><updated>2026-11-02T10:00:00Z</updated>
      </entry></feed>"""
    assert [(t, u) for t, u, _ in parse_feed(rss)] == [
        ("Acme opens office in Singapore", "https://acmewidgets.io/press/sg")]
    assert parse_feed(atom)[0][0] == "Acme raises $5M"
    assert parse_feed("not xml <") == []
