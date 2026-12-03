from jobwatch.config import AppConfig
from jobwatch.scoring import commute_score, hours_fit, slot_fit

AV = {"mon": ["18:00-22:00"], "sat": ["09:00-20:00"], "sun": ["10:00-18:00"]}


def test_hours_fit():
    assert hours_fit(10, "", 20)[0] == 1
    assert hours_fit(35, "", 20)[0] == 0
    assert hours_fit(27.5, "", 20)[0] == 0.5
    assert hours_fit(None, "", 20)[0] == 0.5
    assert hours_fit(None, "Temps plein", 20)[0] == 0


def test_slot_fit():
    assert slot_fit([], AV)[0] == 0.6
    s, why = slot_fit(["soir"], AV)
    assert s == 1.0 and "evenings" in why
    assert slot_fit(["journée"], AV)[0] == 0.2
    assert slot_fit(["soir", "nuit"], AV)[0] == 0.6


def test_commute_score():
    assert commute_score(30, 60) == 0.5
    assert commute_score(90, 60) == 0
    assert commute_score(None, 60) == 0


def test_config_defaults():
    assert AppConfig().weights.availability == 0.5


def test_preferred_keyword_bonus_only_boosts():
    from jobwatch.filters import matches_keywords
    from jobwatch.scoring import score_offer

    cfg = AppConfig.model_validate(
        {"filters": {"preferred_keywords": ["tutorat"], "keyword_bonus": 0.1}}
    )
    base = {"schedule_hints": "[]", "weekly_hours": 10, "hours_label": "", "description": ""}
    a = score_offer({**base, "title": "Tutorat maths"}, None, cfg)
    b = score_offer({**base, "title": "Caissier"}, None, cfg)
    assert a.matched_keywords == ["tutorat"] and round(a.combined - b.combined, 3) == 0.1
    assert matches_keywords({"title": "Caissier", "description": ""}, cfg.filters)  # not filtered
