from jobwatch.config import AppConfig, Filters
from jobwatch.filters import filter_reasons, matches_keywords, passes_pre
from jobwatch.models import RawOffer
from jobwatch.scoring import score_offer
from jobwatch.store import Store


def _row(title="Maths tutor", desc="Evenings", hours=6.0, **kw):
    st = Store(":memory:")
    st.upsert_offers(
        [
            RawOffer(
                id="1",
                source="example_fixture",
                url="u",
                title=title,
                company="c",
                contract_type="CDD",
                location_label="X (75)",
                description=desc,
                weekly_hours=hours,
            )
        ]
    )
    for k, v in kw.items():
        st.db.execute(f"UPDATE offers SET {k}=? WHERE id='1'", (v,))
    return st.all_offers()[0]


def test_keywords_are_case_and_accent_insensitive():
    f = Filters(exclude_keywords=["nuit"], include_keywords=["éducation"])
    assert matches_keywords(_row("Éducation civique", "journée"), f)
    assert not matches_keywords(_row("Éducation", "travail de NUIT"), f)  # excluded word wins
    assert not matches_keywords(_row("Cooking", "evenings"), f)  # include list is a hard filter


def test_empty_include_list_means_everything_passes():
    assert matches_keywords(_row("Anything"), Filters())


def test_hours_over_the_limit_are_hidden_not_deleted():
    f = Filters(max_weekly_hours=20)
    assert passes_pre(_row(hours=12), f)
    assert not passes_pre(_row(hours=35), f)
    assert passes_pre(_row(hours=None), f)  # unknown hours are kept: the score says "unknown"


def test_hidden_and_expired_offers_are_excluded_unless_asked():
    f = Filters()
    assert not passes_pre(_row(hidden=1), f)
    assert not passes_pre(_row(expired=1), f)
    assert passes_pre(_row(hidden=1), f, include_inactive=True)


def test_filter_reasons_explain_each_rule():
    cfg = AppConfig.model_validate(
        {
            "filters": {
                "max_commute_minutes": 30,
                "min_availability_score": 0.9,
                "max_weekly_hours": 5,
                "exclude_keywords": ["maths"],
            }
        }
    )
    s = score_offer(_row(), None, cfg)
    s.commute_minutes = 50
    why = " | ".join(filter_reasons(s, cfg.filters))
    assert "excluded keyword: maths" in why and "6 h/week > max 5" in why
    assert "commute 50 min > max 30" in why and "availability" in why


def test_changing_filters_reevaluates_stored_offers():
    row = _row(hours=25)
    assert not passes_pre(row, Filters(max_weekly_hours=20))
    assert passes_pre(row, Filters(max_weekly_hours=30))  # same stored offer, new config
