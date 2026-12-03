from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from jobwatch.config import AppConfig, Settings
from jobwatch.notify.digest import (
    MAX_CARDS,
    build_digest,
    build_message,
    commute_text,
    hours_text,
    match_key,
    plural,
    reason_sentence,
    render,
    split_town,
)
from jobwatch.notify.preview import FIXTURES, fixture_scored

NOW = datetime(2026, 11, 30, 18, 30, tzinfo=ZoneInfo("Europe/Paris"))


def cfg(**notify):
    c = AppConfig.model_validate(
        {
            "searches": [{"name": "demo", "source": "example_fixture"}],
            "filters": {"max_commute_minutes": 60, "max_weekly_hours": 20},
            "availability": {"mon": ["18:00-22:00"], "sat": ["09:00-20:00"]},
            "notify": notify,
        }
    )
    return c


def test_match_thresholds():
    assert [match_key(x) for x in (0.9, 0.75, 0.74, 0.5, 0.49, 0.3, 0.29, 0)] == [
        "great",
        "great",
        "good",
        "good",
        "fair",
        "fair",
        "weak",
        "weak",
    ]


def test_plural():
    assert plural(1, "en") == "offer" and plural(2, "en") == "offers"
    assert plural(1, "fr") == "offre" and plural(3, "fr") == "offres"


def test_split_town():
    assert split_town("GOMETZ LA VILLE (91)") == ("Gometz La Ville", "91")
    assert split_town("Exampleville (91)") == ("Exampleville", "91")
    assert split_town("Paris") == ("Paris", "")


def test_subjects():
    c = cfg()
    one = build_digest(fixture_scored(1, c), c, now=NOW)
    assert one.subject == ("New job: Teaching assistant (nursery school) · Exampleville · 34 min")
    assert one.header_count == "1 new offer matching your filters"
    many = build_digest(fixture_scored(7, c), c, now=NOW)
    assert many.subject.startswith("7 new jobs · best: ") and many.subject.endswith(" min)")
    assert many.header_count == "7 new offers matching your filters"


def test_approx_flag_and_wording():
    c = cfg()
    scored = {s.row["id"]: s for s in fixture_scored(7, c)}
    est, real = scored["fx1"], scored["fx7"]
    assert commute_text(est, "en") == "34 min (approx.)"
    assert commute_text(est, "en", plain=True) == "34 min by transit (approx.)"
    assert commute_text(real, "en") == "34 min"
    assert "est." not in commute_text(est, "en")


def test_hours_wording():
    c = cfg()
    scored = {s.row["id"]: s for s in fixture_scored(7, c)}
    assert hours_text(scored["fx1"].row, "en") == "Part-time"  # part-time, no number
    assert hours_text(scored["fx3"].row, "en") == "10.5 h/week"
    assert hours_text(scored["fx5"].row, "en") == "Hours not stated"
    assert hours_text(scored["fx3"].row, "fr") == "10.5 h/semaine"


def test_reason_sentences_have_no_raw_tokens():
    c = cfg()
    for s in fixture_scored(7, c):
        r = reason_sentence(s, c, "en")
        for bad in ("hours unknown", "temps partiel", "no schedule info", ";", "(est.)"):
            assert bad not in r.lower(), (bad, r)
    s1 = fixture_scored(1, c)[0]
    assert reason_sentence(s1, c, "en") == (
        "Part-time, hours not stated: check if evenings/weekends are possible."
    )


def test_over_limit_sentence():
    c = cfg()
    s = {x.row["id"]: x for x in fixture_scored(7, c)}["fx6"]  # 35 h/week
    assert reason_sentence(s, c, "en") == "35 h/week is above your 20 h/week limit."


def test_overflow_over_five_offers():
    c = cfg()
    d = build_digest(fixture_scored(7, c), c, now=NOW)
    assert len(d.cards) == MAX_CARDS == 5 and len(d.rest) == 2
    html, text = render(d)
    assert html.count("View offer") == 5
    assert "More new jobs" in html and "More new jobs:" in text
    assert d.see_all_url == ""
    d2 = build_digest(
        fixture_scored(7, c),
        c,
        Settings(public_url="https://jobs.example.com/", _env_file=None),
        NOW,
    )
    html2, text2 = render(d2)
    assert "https://jobs.example.com" in html2 and "See all in JobWatch" in text2


def test_five_or_fewer_has_no_overflow():
    c = cfg()
    d = build_digest(fixture_scored(5, c), c, now=NOW)
    assert d.rest == [] and "More new jobs" not in render(d)[0]


def test_sorted_best_first_and_preheader():
    c = cfg()
    d = build_digest(fixture_scored(7, c), c, now=NOW)
    top = d.cards[0]
    assert d.preheader.startswith(top.company_line.split(" · ")[0])
    assert d.preheader.endswith(f"{top.match_label} match")


def test_french_language():
    c = cfg(language="fr")
    d = build_digest(fixture_scored(1, c), c, now=NOW)
    assert d.subject.startswith("Nouvelle offre : ")
    assert d.header_count == "1 offre correspondant à vos filtres"
    html, _ = render(d)
    assert "Voir l&#39;offre" in html and 'lang="fr"' in html


def test_plain_text_snapshot():
    c = cfg()
    d = build_digest(fixture_scored(1, c), c, now=NOW)
    _, text = render(d)
    assert text == (
        "1 new offer matching your filters\n"
        "JobWatch · 30 Nov 2026\n"
        "\n"
        "Teaching assistant (nursery school)\n"
        "Little Oaks School · Exampleville (75)\n"
        "34 min by transit (approx.) · Part-time · Fair match\n"
        "Part-time, hours not stated: check if evenings/weekends are possible.\n"
        "Posted today\n"
        "→ https://careers.example.org/jobs/fx1\n"
        "\n"
        "--\n"
        "Filters: demo · max 60 min · ≤20 h/week · Run at 18:30\n"
        "Found a job? Stop these emails with: jobwatch pause\n"
    )


def test_message_is_multipart_with_both_parts():
    c = cfg()
    msg = build_message(
        fixture_scored(2, c), c, Settings(mail_from="a@b.c", _env_file=None), "me@x.y", NOW
    )
    assert msg["Subject"].startswith("2 new jobs")
    kinds = {p.get_content_type() for p in msg.iter_parts()}
    assert kinds == {"text/plain", "text/html"}
    html = msg.get_body(("html",)).get_content()
    assert "prefers-color-scheme" in html and "display:none" in html  # dark CSS + preheader
    assert "<script" not in html and "http://" not in html.replace("http://www.w3.org", "")


@pytest.mark.parametrize("n", range(1, len(FIXTURES) + 1))
def test_every_fixture_count_renders(n):
    c = cfg()
    html, text = render(build_digest(fixture_scored(n, c), c, now=NOW))
    assert html and text
