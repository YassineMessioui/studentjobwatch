from datetime import date

from jobwatch.text import (
    days_ago,
    detect_hints,
    extract_contact,
    hours_cells,
    hours_summary,
    norm,
    parse_weekly_hours,
    total_hours,
)


def test_norm_is_accent_and_case_insensitive():
    assert norm("Éducateur Spécialisé") == "educateur specialise"


def test_weekly_hours_french_and_english():
    assert parse_weekly_hours("Poste 20H/semaine") == 20
    assert parse_weekly_hours("12,5 h par semaine") == 12.5
    assert parse_weekly_hours("Temps partiel - 22H18/semaine") == 22.3
    assert parse_weekly_hours("About 6 hours per week") == 6
    assert parse_weekly_hours("10 h/week, evenings") == 10
    assert parse_weekly_hours("Full time, 35h/week") == 35
    assert parse_weekly_hours("Temps plein") is None
    assert parse_weekly_hours("meeting at 18h") is None
    assert parse_weekly_hours("99 hours per week") is None  # implausible: ignored


def test_hints_in_both_languages():
    assert {"soir", "week-end", "temps partiel"} <= set(
        detect_hints("cours du soir", "le week-end", "Temps partiel")
    )
    assert {"soir", "samedi", "temps partiel", "nuit"} <= set(
        detect_hints("Evening shifts", "every Saturday", "part-time", "night work")
    )
    assert detect_hints("nothing relevant here") == []


def test_extract_contact_phones_and_emails():
    t = "Call 01 23 45 67 89 or +44 20 7946 0958, mail jobs@acme.example.org."
    got = extract_contact(t).split(" · ")
    assert "01 23 45 67 89" in got and "jobs@acme.example.org" in got
    assert any(x.startswith("+44") for x in got)
    assert extract_contact("write to hr@mairie.example.org.Tous les CV") == "hr@mairie.example.org"
    assert extract_contact("nothing") == ""


def test_hours_summary_total_and_cells():
    assert hours_summary(18, "CDD - 6 Mois - Temps partiel - 18H/semaine") == (
        "18 h/week × 6 months ≈ 468 h total"
    )
    assert hours_summary(None, "Temps plein") == "Temps plein"
    assert total_hours(18, "6 mois") == 468 and total_hours(None, "6 mois") is None
    assert hours_cells(10.5) == {"tens": "1", "ones": "0", "dec": "5"}
    assert hours_cells(None) is None


def test_days_ago():
    t = date(2026, 11, 30)
    assert days_ago("2026-11-30", t) == "today"
    assert days_ago("2026-11-29T10:00:00+00:00", t) == "yesterday"
    assert days_ago("2026-11-12", t) == "18 days ago"
    assert days_ago(None, t) == "" and days_ago("garbage", t) == ""
