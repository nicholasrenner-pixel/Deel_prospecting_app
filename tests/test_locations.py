import pytest

from deel_signal.collectors.locations import parse_location, us_state


@pytest.mark.parametrize(("text", "expected"), [
    ("Remote - Poland", {"PL"}),
    ("São Paulo, Brazil", {"BR"}),
    ("London, UK", {"GB"}),
    ("Northern Ireland", {"GB"}),
    ("Anywhere in Ireland", {"IE"}),
    ("Republic of Ireland", {"IE"}),
    ("Atlanta, Georgia", {"US"}),       # the state, not the country
    ("New Mexico", {"US"}),
    ("San Francisco, CA", {"US"}),      # CA after a city is California
    ("Boise, ID", {"US"}),              # ID after a city is Idaho
    ("Remote - DE", {"DE"}),            # a bare code is a country
    ("Remote (US)", {"US"}),
    ("Waterloo, ON", {"CA"}),
    ("Bengaluru, Karnataka, India", {"IN"}),
    ("Lisbon or Remote (Portugal)", {"PT"}),
    ("Warsaw, Poland; Kraków", {"PL"}),
    ("Berlin or Amsterdam", {"DE", "NL"}),
    ("Viet Nam", {"VN"}),
    ("Paris, Texas", {"US"}),            # a US place named after a country's city
    ("Paris, TX", {"US"}),
    ("Lebanon, Pennsylvania", {"US"}),
    ("London, Ontario", {"CA"}),
    ("Sydney, New South Wales", {"AU"}),  # not Wales, UK
    ("New South Wales", {"AU"}),
    ("Toronto, CA", {"CA"}),             # CA is also Canada's code, so the city decides
    ("Bengaluru, IN", {"IN"}),           # IN is also India's code
    ("Remote - European Union", set()),
    ("EMEA", set()),
    ("Remote", set()),
    ("", set()),
    (None, set()),
])
def test_parse_location(text: str | None, expected: set[str]) -> None:
    assert parse_location(text) == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("Paoli, Pennsylvania", "PA"),
    ("San Francisco, CA", "CA"),
    ("New York, NY 10001", "NY"),
    ("CA", "CA"),
    ("california", "CA"),
    ("London", None),
    ("Toronto, ON", None),
    (None, None),
])
def test_us_state(text: str | None, expected: str | None) -> None:
    assert us_state(text) == expected
