import json

import httpx
import pytest
import yaml

from jobwatch.config import AppConfig, Settings
from jobwatch.llm.analyze import SCHEMA, system_prompt, user_prompt, validate
from jobwatch.llm.gemini import GeminiClient, LlmAuthError, LlmError
from jobwatch.llm.profile import load_profile
from jobwatch.llm.runner import analyze_pending
from jobwatch.models import RawOffer
from jobwatch.store import Store

DESC = "Poste ouvert. Permis B obligatoire. Titulaire d'un BAFA exigé. Horaires: 20h/semaine."


def _store(desc=DESC):
    st = Store(":memory:")
    st.upsert_offers(
        [
            RawOffer(
                id="1",
                source="example_fixture",
                url="http://x",
                title="Animateur",
                company="Mairie",
                contract_type="CDD",
                location_label="Exampleville (91)",
                description=desc,
                weekly_hours=10,
                hours_label="",
            )
        ]
    )
    return st, st.all_offers()[0]


def _cfg(tmp_path, enabled=True):
    (tmp_path / "profile.yaml").write_text(
        yaml.safe_dump(
            {"summary": "Student", "certifications": ["BAFA"], "driving_licence": "none"}
        )
    )
    return AppConfig.model_validate(
        {
            "llm": {
                "enabled": enabled,
                "profile_path": str(tmp_path / "profile.yaml"),
                "min_interval_seconds": 0,
            }
        }
    )


def test_profile_rendering(tmp_path):
    (tmp_path / "p.yaml").write_text(
        "summary: Student\ncertifications:\n  - BAFA\n  - PSC1\nlanguages:\n  French: B2\nempty: ''\n"
    )
    text = load_profile(tmp_path / "p.yaml")
    assert "summary: Student" in text and "- BAFA" in text and "French: B2" in text
    assert "empty" not in text
    assert load_profile(tmp_path / "missing.yaml") is None


def test_prompts_contain_profile_constraints_and_injection_guard(tmp_path):
    cfg = _cfg(tmp_path)
    _, row = _store()
    u = user_prompt("summary: Student", cfg, row)
    assert "summary: Student" in u and "Permis B obligatoire" in u and "Yearly cap" not in u
    capped = AppConfig.model_validate({"yearly_hours_cap": 800})
    assert "Yearly cap on salaried work: 800 hours" in user_prompt("p", capped, row)
    s = system_prompt("en")
    assert "untrusted" in s and "VERBATIM" in s and "English" in s
    assert "French" in system_prompt("fr")


def test_disqualified_needs_verified_evidence():
    _, row = _store()
    ok = validate(
        {
            "verdict": "disqualified",
            "summary": "s",
            "schedule_fit": "fits",
            "schedule_note": "",
            "blockers": [
                {
                    "requirement": "driving licence",
                    "kind": "licence_or_certification",
                    "candidate_meets_it": False,
                    "evidence": "Permis B obligatoire",
                }
            ],
            "to_check": [],
        },
        row,
    )
    assert ok.verdict == "disqualified" and ok.blockers[0]["verified"] is True
    # quote not in the posting -> downgraded, never hides the offer
    fake = validate(
        {
            "verdict": "disqualified",
            "summary": "s",
            "schedule_fit": "fits",
            "schedule_note": "",
            "blockers": [
                {
                    "requirement": "10 years experience",
                    "kind": "experience",
                    "candidate_meets_it": False,
                    "evidence": "10 ans d'expérience requis",
                }
            ],
            "to_check": [],
        },
        row,
    )
    assert fake.verdict == "unlikely" and fake.blockers[0]["verified"] is False
    none = validate({"verdict": "disqualified", "summary": "s", "blockers": []}, row)
    assert none.verdict == "check"


def test_validate_survives_garbage():
    _, row = _store()
    a = validate(
        {"verdict": "banana", "blockers": ["x", 3, {"requirement": ""}], "to_check": [None, " a "]},
        row,
    )
    assert (
        a.verdict == "check"
        and a.blockers == []
        and a.to_check == ["None", "a"]
        or a.to_check == ["a"]
    )
    assert a.schedule_fit == "unclear"


def _client(handler):
    return GeminiClient(
        "KEY",
        "gemini-test",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        sleep=lambda s: None,
    )


def test_gemini_request_shape_and_parse():
    seen = {}

    def handler(req):
        seen["url"], seen["key"], seen["body"] = (
            str(req.url),
            req.headers["x-goog-api-key"],
            json.loads(req.content),
        )
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": '{"a": 1}'}]}, "finishReason": "STOP"}
                ]
            },
        )

    out = _client(handler).generate_json("sys", "user", SCHEMA)
    assert out == {"a": 1}
    assert seen["url"].endswith("/models/gemini-test:generateContent") and seen["key"] == "KEY"
    gc = seen["body"]["generationConfig"]
    assert (
        gc["responseMimeType"] == "application/json"
        and gc["responseSchema"] == SCHEMA
        and gc["temperature"] == 0
    )
    assert seen["body"]["systemInstruction"]["parts"][0]["text"] == "sys"


def test_gemini_errors_and_retry():
    calls = []

    def flaky(req):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(429, json={"error": {"message": "slow down"}})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "{}"}]}}]})

    assert _client(flaky).generate_json("s", "u", SCHEMA) == {}
    assert len(calls) == 3
    with pytest.raises(LlmAuthError):
        _client(
            lambda r: httpx.Response(403, json={"error": {"message": "bad key"}})
        ).generate_json("s", "u", {})
    with pytest.raises(LlmError):
        _client(
            lambda r: httpx.Response(
                200, json={"candidates": [{"content": {"parts": [{"text": "nope"}]}}]}
            )
        ).generate_json("s", "u", {})
    with pytest.raises(LlmError):
        _client(
            lambda r: httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}})
        ).generate_json("s", "u", {})
    with pytest.raises(LlmError):
        _client(lambda r: httpx.Response(429, json={})).generate_json("s", "u", {})


class FakeLLM:
    def __init__(self, verdict="fits", evidence="Permis B obligatoire"):
        self.calls, self.verdict, self.evidence = 0, verdict, evidence

    def generate_json(self, system, user, schema):
        self.calls += 1
        blockers = (
            [{"requirement": "driving licence", "evidence": self.evidence}]
            if self.verdict == "disqualified"
            else []
        )
        return {
            "verdict": self.verdict,
            "summary": "Résumé.",
            "blockers": blockers,
            "schedule_fit": "fits",
            "schedule_note": "Evenings ok.",
            "to_check": [],
        }


def test_runner_analyses_once_and_reanalyses_when_profile_changes(tmp_path):
    cfg = _cfg(tmp_path)
    st, _ = _store()
    llm = FakeLLM()
    s = Settings(_env_file=None)
    assert analyze_pending(st, cfg, s, client=llm) == (1, None)
    assert analyze_pending(st, cfg, s, client=llm) == (0, None) and llm.calls == 1  # cached
    (tmp_path / "profile.yaml").write_text("summary: Someone else")
    assert analyze_pending(st, cfg, s, client=llm)[0] == 1 and llm.calls == 2
    assert st.analyses()[("example_fixture", "1")]["verdict"] == "fits"


def test_runner_noop_cases(tmp_path):
    st, _ = _store()
    s = Settings(_env_file=None)
    assert analyze_pending(st, _cfg(tmp_path, enabled=False), s) == (0, None)
    n, err = analyze_pending(st, _cfg(tmp_path), s)  # enabled, no key
    assert n == 0 and "GEMINI_API_KEY" in err
    cfg = _cfg(tmp_path)
    (tmp_path / "profile.yaml").unlink()
    assert "profile not found or empty" in analyze_pending(st, cfg, s, client=FakeLLM())[1]


def test_runner_respects_limit_and_stops_on_auth_error(tmp_path):
    cfg = _cfg(tmp_path)
    st = Store(":memory:")
    st.upsert_offers(
        [
            RawOffer(
                id=str(i),
                source="example_fixture",
                url="u",
                title="t",
                company="c",
                contract_type="CDD",
                location_label="X (91)",
            )
            for i in range(5)
        ]
    )
    llm = FakeLLM()
    assert analyze_pending(st, cfg, Settings(_env_file=None), client=llm, limit=2)[0] == 2

    class Denied:
        def generate_json(self, *a):
            raise LlmAuthError("403: no")

    st2 = Store(":memory:")
    st2.upsert_offers(
        [
            RawOffer(
                id="1",
                source="example_fixture",
                url="u",
                title="t",
                company="c",
                contract_type="CDD",
                location_label="X (91)",
            )
        ]
    )
    n, err = analyze_pending(st2, cfg, Settings(_env_file=None), client=Denied())
    assert n == 0 and "stopped" in err


def test_disqualified_is_hidden_sorted_last_and_not_emailed(tmp_path):
    from jobwatch.filters import filter_reasons
    from jobwatch.notify.digest import build_digest, render
    from jobwatch.pipeline import score_all
    from jobwatch.scoring import sort_scored

    cfg = _cfg(tmp_path)
    st = Store(":memory:")
    st.upsert_offers(
        [
            RawOffer(
                id=str(i),
                source="example_fixture",
                url="u",
                title=f"Job {i}",
                company="c",
                contract_type="CDD",
                location_label="X (91)",
                description=DESC,
                weekly_hours=8,
            )
            for i in (1, 2)
        ]
    )
    analyze_pending(st, cfg, Settings(_env_file=None), client=FakeLLM("fits"))
    # make offer 1 disqualified explicitly
    st.save_analysis(
        "example_fixture",
        "1",
        "fp",
        "m",
        "disqualified",
        json.dumps(
            {
                "verdict": "disqualified",
                "summary": "No car.",
                "schedule_fit": "fits",
                "schedule_note": "",
                "to_check": [],
                "blockers": [
                    {
                        "requirement": "driving licence",
                        "evidence": "Permis B obligatoire",
                        "verified": True,
                    }
                ],
            }
        ),
    )
    scored = score_all(st, cfg, None, None, compute=False)
    dq = [s for s in scored if s.row["id"] == "1"][0]
    assert any(
        "disqualified by your profile: driving licence" in r
        for r in filter_reasons(dq, cfg.filters)
    )
    ordered = sort_scored(scored, "combined")
    assert ordered[-1].row["id"] == "1"  # disqualified last

    # digest: AI block shown for non-disqualified, skipped line when told
    ok = [s for s in scored if s.row["id"] != "1"]
    d = build_digest(ok, cfg, skipped=1)
    html, text = render(d)
    assert "Résumé." in html and "AI read" in text and "1 offer skipped" in text


def test_web_hides_disqualified_until_show_all(tmp_path):
    from fastapi.testclient import TestClient

    from jobwatch.web.app import create_app

    (tmp_path / "c.yaml").write_text("searches: []\nfilters: {max_weekly_hours: 35}\n")
    s = Settings(config_path=tmp_path / "c.yaml", _env_file=None)
    st = Store(":memory:")
    st.upsert_offers(
        [
            RawOffer(
                id="1",
                source="example_fixture",
                url="u",
                title="Needs a car",
                company="c",
                contract_type="CDD",
                location_label="X (91)",
                description=DESC,
            )
        ]
    )
    st.save_analysis(
        "example_fixture",
        "1",
        "fp",
        "m",
        "disqualified",
        json.dumps(
            {
                "verdict": "disqualified",
                "summary": "Requires a car.",
                "schedule_fit": "unclear",
                "schedule_note": "",
                "to_check": [],
                "blockers": [
                    {
                        "requirement": "driving licence",
                        "evidence": "Permis B obligatoire",
                        "verified": True,
                    }
                ],
            }
        ),
    )
    c = TestClient(create_app(s, st))
    assert "Needs a car" not in c.get("/").text
    page = c.get("/", params={"show_all": "true"}).text
    assert "Needs a car" in page and "Disqualified" in page and "driving licence" in page
    assert "AI read" in page and "Requires a car." in page


def test_evidence_may_come_from_the_hours_field():
    st = Store(":memory:")
    st.upsert_offers(
        [
            RawOffer(
                id="9",
                source="example_fixture",
                url="u",
                title="Magasinier",
                company="c",
                contract_type="CDD",
                location_label="X (91)",
                hours_label="CDD - 10 Mois - 35H/semaine",
                description="Rangement.",
            )
        ]
    )
    row = st.all_offers()[0]
    a = validate(
        {
            "verdict": "disqualified",
            "summary": "s",
            "blockers": [
                {
                    "requirement": "full time",
                    "kind": "full_time_hours",
                    "candidate_meets_it": False,
                    "evidence": "35H/semaine",
                }
            ],
        },
        row,
    )
    assert a.verdict == "disqualified" and a.blockers[0]["verified"] is True


def _row(desc="Travail en journée. Licence 3 minimum. Permis B."):
    st = Store(":memory:")
    st.upsert_offers(
        [
            RawOffer(
                id="7",
                source="example_fixture",
                url="u",
                title="Poste",
                company="c",
                contract_type="CDD",
                location_label="X (91)",
                description=desc,
            )
        ]
    )
    return st.all_offers()[0]


def test_schedule_only_blockers_never_disqualify():
    a = validate(
        {
            "verdict": "disqualified",
            "summary": "s",
            "blockers": [
                {
                    "requirement": "daytime",
                    "kind": "schedule",
                    "candidate_meets_it": False,
                    "evidence": "Travail en journée",
                }
            ],
        },
        _row(),
    )
    assert a.verdict == "unlikely"  # soft conflict: demoted, still visible by default


def test_met_requirements_are_not_blockers():
    a = validate(
        {
            "verdict": "disqualified",
            "summary": "s",
            "blockers": [
                {
                    "requirement": "Licence 3",
                    "kind": "diploma",
                    "candidate_meets_it": True,
                    "evidence": "Licence 3 minimum",
                }
            ],
        },
        _row(),
    )
    assert a.blockers == [] and a.verdict == "check"
    b = validate(
        {
            "verdict": "disqualified",
            "summary": "s",
            "blockers": [
                {
                    "requirement": "Licence 3",
                    "kind": "diploma",
                    "candidate_meets_it": True,
                    "evidence": "Licence 3 minimum",
                },
                {
                    "requirement": "Permis B",
                    "kind": "licence_or_certification",
                    "candidate_meets_it": False,
                    "evidence": "Permis B",
                },
            ],
        },
        _row(),
    )
    assert b.verdict == "disqualified" and len(b.blockers) == 1


def test_missing_kind_is_treated_as_soft():
    a = validate(
        {
            "verdict": "disqualified",
            "summary": "s",
            "blockers": [{"requirement": "x", "evidence": "Licence 3 minimum"}],
        },
        _row(),
    )
    assert a.verdict == "unlikely"


def test_prompt_states_the_rules():
    s = system_prompt("en")
    assert "does_not_meet" in s and "mandatory" in s and "BOTH the level and the field" in s
    assert "never disqualifies" in s and "untrusted" in s and "VERBATIM" in s


PROFILE_TXT = "education:\n  - Bac+5 in engineering (master's level)\ncertifications:\n  - None\n"
POSTING = (
    "Le profil recherché\n- Niveau Bac +3 minimum dans le domaine de la santé, de la sécurité ou "
    "de l'ergonomie\n- Expérience dans la fonction publique territoriale souhaitée\n"
)


def _req(requirement, kind, mandatory, status, evidence):
    return {
        "requirement": requirement,
        "kind": kind,
        "mandatory": mandatory,
        "status": status,
        "evidence": evidence,
    }


def test_field_of_study_requirement_disqualifies_and_is_listed():
    row = _row(POSTING)
    a = validate(
        {
            "verdict": "check",
            "summary": "s",
            "requirements": [
                _req(
                    "Bac+3 minimum in health, safety or ergonomics",
                    "diploma",
                    True,
                    "does_not_meet",
                    "Niveau Bac +3 minimum dans le domaine de la santé, de la sécurité ou de l'ergonomie",
                ),
                _req(
                    "Public-sector experience",
                    "experience",
                    False,
                    "does_not_meet",
                    "Expérience dans la fonction publique territoriale souhaitée",
                ),
            ],
        },
        row,
        PROFILE_TXT,
    )
    assert (
        a.verdict == "disqualified"
    )  # decided by the checked requirement, not the model's "check"
    assert [b["requirement"] for b in a.blockers] == [
        "Bac+3 minimum in health, safety or ergonomics"
    ]
    assert len(a.requirements) == 2 and a.requirements[1]["mandatory"] is False  # 'souhaitée'


def test_desired_requirement_never_disqualifies():
    row = _row(POSTING)
    a = validate(
        {
            "verdict": "disqualified",
            "summary": "s",
            "requirements": [
                _req(
                    "Public-sector experience",
                    "experience",
                    True,
                    "does_not_meet",
                    "Expérience dans la fonction publique territoriale souhaitée",
                )
            ],
        },
        row,
        PROFILE_TXT,
    )
    assert (
        a.verdict == "check" and a.blockers == []
    )  # desired wording overrides a wrong "mandatory"


def test_unclear_mandatory_requirement_prevents_fits():
    row = _row(POSTING)
    a = validate(
        {
            "verdict": "fits",
            "summary": "s",
            "requirements": [
                _req(
                    "Bac+3 minimum in health or safety",
                    "diploma",
                    True,
                    "unclear",
                    "Niveau Bac +3 minimum dans le domaine de la santé",
                )
            ],
        },
        row,
        PROFILE_TXT,
    )
    assert a.verdict == "check"
    assert any("Confirm you meet: Bac+3 minimum in health or safety" in t for t in a.to_check)


def test_requirement_found_in_profile_counts_as_met():
    row = _row(POSTING)
    a = validate(
        {
            "verdict": "disqualified",
            "summary": "s",
            "requirements": [
                _req(
                    "Bac+5 in engineering",
                    "diploma",
                    True,
                    "does_not_meet",
                    "Niveau Bac +3 minimum dans le domaine de la santé",
                )
            ],
        },
        row,
        PROFILE_TXT,
    )
    assert a.requirements[0]["status"] == "meets" and a.blockers == [] and a.verdict == "check"


def test_requirements_shown_in_the_web_details(tmp_path):
    from fastapi.testclient import TestClient

    from jobwatch.web.app import create_app

    (tmp_path / "c.yaml").write_text("searches: []\nfilters: {max_weekly_hours: 35}\n")
    st = Store(":memory:")
    st.upsert_offers(
        [
            RawOffer(
                id="1",
                source="example_fixture",
                url="u",
                title="Conseiller",
                company="c",
                contract_type="CDD",
                location_label="X (91)",
                weekly_hours=5,
            )
        ]
    )
    st.save_analysis(
        "example_fixture",
        "1",
        "fp",
        "m",
        "check",
        json.dumps(
            {
                "verdict": "check",
                "summary": "S.",
                "blockers": [],
                "schedule_fit": "unclear",
                "schedule_note": "",
                "to_check": [],
                "contact": {},
                "requirements": [
                    {
                        "requirement": "Bac+3 in health",
                        "kind": "diploma",
                        "mandatory": True,
                        "status": "does_not_meet",
                        "evidence": "Niveau Bac +3",
                        "verified": True,
                    },
                    {
                        "requirement": "Public sector experience",
                        "kind": "experience",
                        "mandatory": False,
                        "status": "unclear",
                        "evidence": "",
                        "verified": False,
                    },
                ],
            }
        ),
    )
    page = (
        TestClient(create_app(Settings(config_path=tmp_path / "c.yaml", _env_file=None), st))
        .get("/")
        .text
    )
    assert "What they ask for" in page and "You don&#39;t" in page and "Bac+3 in health" in page
    assert "(nice to have)" in page and "Niveau Bac +3" in page


def test_hard_blocker_needs_requirement_wording_or_the_title():
    row = _row("Missions: gestion financière du service. Expérience obligatoire en restauration.")
    duties = validate(
        {
            "verdict": "disqualified",
            "summary": "s",
            "blockers": [
                {
                    "requirement": "management",
                    "kind": "experience",
                    "candidate_meets_it": False,
                    "evidence": "gestion financière du service",
                }
            ],
        },
        row,
    )
    assert duties.verdict == "unlikely"  # duties are not a stated requirement
    stated = validate(
        {
            "verdict": "disqualified",
            "summary": "s",
            "blockers": [
                {
                    "requirement": "restaurant experience",
                    "kind": "experience",
                    "candidate_meets_it": False,
                    "evidence": "Expérience obligatoire en restauration",
                }
            ],
        },
        row,
    )
    assert stated.verdict == "disqualified"
    st = Store(":memory:")
    st.upsert_offers(
        [
            RawOffer(
                id="8",
                source="example_fixture",
                url="u",
                title="Pharmacien H/F",
                company="c",
                contract_type="CDD",
                location_label="X (91)",
                description="Dispensation.",
            )
        ]
    )
    pharm = validate(
        {
            "verdict": "disqualified",
            "summary": "s",
            "blockers": [
                {
                    "requirement": "Pharmacy degree",
                    "kind": "diploma",
                    "candidate_meets_it": False,
                    "evidence": "Pharmacien H/F",
                }
            ],
        },
        st.all_offers()[0],
    )
    assert pharm.verdict == "disqualified"  # the title itself is the requirement


def test_blocker_already_in_profile_is_dropped():
    row = _row("Missions: gestion financière du service des sports.")
    a = validate(
        {
            "verdict": "disqualified",
            "summary": "s",
            "blockers": [
                {
                    "requirement": "Bac+5 in engineering",
                    "kind": "diploma",
                    "candidate_meets_it": False,
                    "evidence": "gestion financière du service des sports",
                }
            ],
        },
        row,
        profile="education:\n  - Bac+5 in engineering (master's level)",
    )
    assert a.blockers == [] and a.verdict == "check"


def test_contact_extraction_is_verified_against_the_posting():
    row = _row(
        "Postulez: 01 23 45 67 89 ou rh@townhall.example.org, site https://www.townhall.example.org/emplois ."
    )
    a = validate(
        {
            "verdict": "check",
            "summary": "s",
            "blockers": [],
            "contact": {
                "phones": ["01 23 45 67 89", "06 99 99 99 99"],  # second one is invented
                "emails": ["rh@townhall.example.org", "fake@nowhere.com"],  # second one is invented
                "websites": [
                    "https://www.townhall.example.org/emplois",
                    "evil.example.com",
                    "javascript:alert(1)",
                ],
                "how_to_apply": "Appeler ou écrire.",
            },
        },
        row,
    )
    assert a.contact["phones"] == ["01 23 45 67 89"]
    assert a.contact["emails"] == ["rh@townhall.example.org"]
    assert a.contact["websites"] == ["https://www.townhall.example.org/emplois"]
    assert a.contact["how_to_apply"] == "Appeler ou écrire."


def test_contact_missing_or_garbage_is_safe():
    a = validate({"verdict": "check", "summary": "s", "blockers": [], "contact": "nope"}, _row())
    assert a.contact == {"phones": [], "emails": [], "websites": [], "how_to_apply": ""}
    b = validate({"verdict": "check", "summary": "s", "blockers": []}, _row())
    assert b.contact["phones"] == []


def test_contact_shown_in_web_and_email(tmp_path):
    from fastapi.testclient import TestClient

    from jobwatch.notify.digest import build_digest, render
    from jobwatch.pipeline import score_all
    from jobwatch.web.app import create_app

    (tmp_path / "c.yaml").write_text("searches: []\nfilters: {max_weekly_hours: 35}\n")
    s = Settings(config_path=tmp_path / "c.yaml", _env_file=None)
    st = Store(":memory:")
    st.upsert_offers(
        [
            RawOffer(
                id="1",
                source="example_fixture",
                url="u",
                title="Cours",
                company="c",
                contract_type="CDD",
                location_label="X (91)",
                weekly_hours=5,
            )
        ]
    )
    st.save_analysis(
        "example_fixture",
        "1",
        "fp",
        "m",
        "fits",
        json.dumps(
            {
                "verdict": "fits",
                "summary": "Ok.",
                "blockers": [],
                "schedule_fit": "fits",
                "schedule_note": "",
                "to_check": [],
                "contact": {
                    "phones": ["01 23 45 67 89"],
                    "emails": ["rh@x.fr"],
                    "websites": ["https://x.fr/emploi"],
                    "how_to_apply": "Send CV.",
                },
            }
        ),
    )
    page = TestClient(create_app(s, st)).get("/").text
    assert 'href="tel:0123456789"' in page and 'href="mailto:rh@x.fr"' in page
    assert 'href="https://x.fr/emploi"' in page and "How to apply" in page
    cfg = AppConfig()
    d = build_digest(score_all(st, cfg, None, None, compute=False), cfg)
    html, text = render(d)
    assert "01 23 45 67 89 · rh@x.fr · https://x.fr/emploi" in text and "Contact:" in text


def test_level_only_diploma_requirement_is_compared_in_code():
    row = _row("Vous disposez d'une Licence 3 minimum validée et d'une expérience.")
    q = _req("Licence 3 minimum", "diploma", True, "does_not_meet", "Licence 3 minimum validée")
    a = validate(
        {"verdict": "disqualified", "summary": "s", "requirements": [q]},
        row,
        "education:\n  - Bac+5 in engineering (master's level)",
    )
    assert a.requirements[0]["status"] == "meets" and a.verdict == "check"  # Bac+5 >= L3
    # the same level requirement WITH a field is not waved through by level alone
    row2 = _row("Niveau Bac +3 minimum dans le domaine de la santé")
    q2 = _req(
        "Bac+3 in health",
        "diploma",
        True,
        "does_not_meet",
        "Niveau Bac +3 minimum dans le domaine de la santé",
    )
    b = validate(
        {"verdict": "check", "summary": "s", "requirements": [q2]},
        row2,
        "education:\n  - Bac+5 in engineering (master's level)",
    )
    assert b.requirements[0]["status"] == "does_not_meet" and b.verdict == "disqualified"
    # a higher required level than the profile's still counts
    row3 = _row("Doctorat exigé, Bac +8")
    q3 = _req("Bac+8", "diploma", True, "does_not_meet", "Doctorat exigé, Bac +8")
    c = validate(
        {"verdict": "check", "summary": "s", "requirements": [q3]},
        row3,
        "education:\n  - Bac+5 in engineering",
    )
    assert c.verdict == "disqualified"


def test_experience_blocker_must_mention_experience():
    row = _row("Garde d'un enfant de 6 ans, Autiste (TSA Léger). Mercredi 9h-12h.")
    q = _req(
        "Experience with autism",
        "experience",
        True,
        "does_not_meet",
        "Garde d'un enfant de 6 ans, Autiste (TSA Léger)",
    )
    a = validate({"verdict": "disqualified", "summary": "s", "requirements": [q]}, row, PROFILE_TXT)
    assert (
        a.verdict == "unlikely"
    )  # a duty line with a child's age is not an experience requirement
    row2 = _row("Expérience en charcuterie exigée.")
    q2 = _req(
        "Deli experience", "experience", True, "does_not_meet", "Expérience en charcuterie exigée."
    )
    assert (
        validate(
            {"verdict": "check", "summary": "s", "requirements": [q2]}, row2, PROFILE_TXT
        ).verdict
        == "disqualified"
    )


def test_runner_logs_each_offer_and_records_runs(tmp_path, caplog):
    import logging

    cfg = _cfg(tmp_path)
    st, _ = _store()
    with caplog.at_level(logging.INFO, logger="jobwatch.llm.runner"):
        assert analyze_pending(st, cfg, Settings(_env_file=None), client=FakeLLM()) == (1, None)
    text = caplog.text
    assert (
        "AI analysis: 1 offers to analyse" in text
        and "-> fits" in text
        and "AI analysis done: analysed=1" in text
    )
    run = st.last_run("llm")
    assert run["status"] == "ok" and run["offers_seen"] == 1 and run["offers_new"] == 1
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="jobwatch.llm.runner"):
        analyze_pending(st, cfg, Settings(_env_file=None), client=FakeLLM())
    assert "nothing to analyse (1 already analysed" in caplog.text


def test_runner_failures_are_visible_in_log_and_runs(tmp_path, caplog):
    import logging

    st, _ = _store()
    cfg = _cfg(tmp_path)
    (tmp_path / "profile.yaml").unlink()  # the Docker bug: profile not found
    with caplog.at_level(logging.ERROR, logger="jobwatch.llm.runner"):
        n, err = analyze_pending(
            st, cfg, Settings(gemini_api_key="k", _env_file=None), client=FakeLLM()
        )
    assert n == 0 and "profile not found" in err and "docker-compose.yml" in err
    assert "profile not found" in caplog.text
    assert st.last_run("llm")["status"] == "error"

    cfg2 = _cfg(tmp_path)

    class Flaky:
        def generate_json(self, *a):
            raise LlmError("503 overloaded")

    st2, _ = _store()
    with caplog.at_level(logging.WARNING, logger="jobwatch.llm.runner"):
        n, err = analyze_pending(st2, cfg2, Settings(_env_file=None), client=Flaky())
    assert n == 0 and "1 failed" in err and "FAILED" in caplog.text
    assert st2.last_run("llm")["status"] == "error"


def test_skip_reason_explains_why_an_offer_is_not_analysed(tmp_path):
    from jobwatch.llm.runner import skip_reason

    cfg = _cfg(tmp_path)
    st = Store(":memory:")
    st.upsert_offers(
        [
            RawOffer(
                id="a",
                source="example_fixture",
                url="u",
                title="T",
                company="c",
                contract_type="CDD",
                location_label="X (91)",
                weekly_hours=37.5,
            )
        ]
    )
    assert "37.5 h/week is above your 20 h limit" in skip_reason(st.all_offers()[0], cfg)
    st.set_hidden("example_fixture", "a")
    assert skip_reason(st.all_offers()[0], cfg) == "hidden by you"


def test_details_say_why_there_is_no_ai_read_and_banner_on_failure(tmp_path):
    from fastapi.testclient import TestClient

    from jobwatch.web.app import create_app

    (tmp_path / "profile.yaml").write_text("summary: x")
    (tmp_path / "c.yaml").write_text(
        f"searches: []\nfilters: {{max_weekly_hours: 20}}\nllm: {{enabled: true, profile_path: {tmp_path / 'profile.yaml'}}}\n"
    )
    st = Store(":memory:")
    st.upsert_offers(
        [
            RawOffer(
                id="1",
                source="example_fixture",
                url="u",
                title="Fresh offer",
                company="c",
                contract_type="CDD",
                location_label="X (91)",
                weekly_hours=5,
            )
        ]
    )
    c = TestClient(create_app(Settings(config_path=tmp_path / "c.yaml", _env_file=None), st))
    page = c.get("/").text
    assert (
        "Fresh offer" in page
        and "AI read" in page
        and "waiting: it is analysed on the next run" in page
    )
    assert "AI analysis is not working" not in page
    rid = st.start_run("llm")
    st.finish_run(rid, "error", error="profile not found or empty: /app/profile.yaml")
    page = c.get("/").text
    assert "AI analysis is not working" in page and "/app/profile.yaml" in page


def test_run_page_lives_at_slash_run(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from jobwatch.web.app import create_app

    (tmp_path / "c.yaml").write_text("searches: []\n")
    c = TestClient(
        create_app(Settings(config_path=tmp_path / "c.yaml", _env_file=None), Store(":memory:"))
    )
    r = c.get("/run")
    assert r.status_code == 200 and "Run now" in r.text and 'href="/run"' in r.text
    old = c.get("/runs", follow_redirects=False)
    assert old.status_code == 307 and old.headers["location"] == "/run"
    monkeypatch.setattr("jobwatch.web.app.run_in_background", lambda *a, **k: True)  # no real run
    assert c.post("/run", follow_redirects=False).headers["location"] == "/run"
