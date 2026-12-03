"""Presentation of the email digest: labels, plurals, reason sentences, subject, rendering.

Logic lives here (unit tested); layout lives in ``jobwatch/templates/email/``.
Scoring is not touched: sentences are derived from the same row fields and the public
``slot_fit`` helper.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader, select_autoescape

from jobwatch.config import AppConfig, Settings
from jobwatch.scoring import slot_fit
from jobwatch.text import days_ago

MAX_CARDS = 5
TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates" / "email"

_env = Environment(
    loader=FileSystemLoader(str(TEMPLATE_DIR)),
    autoescape=select_autoescape(enabled_extensions=("html.j2",)),
    trim_blocks=True,
    lstrip_blocks=True,
)

# --- wording ------------------------------------------------------------------------------
T: dict[str, dict[str, Any]] = {
    "en": {
        "job": ("job", "jobs"),
        "offer": ("offer", "offers"),
        "subject_one": "New job: {title}{extra}",
        "subject_many": "{n} new jobs · best: {title}{commute}",
        "header_count": "{n} new {offers} matching your filters",
        "preheader_match": "{label} match",
        "hours_week": "{h} h/week",
        "part_time": "Part-time",
        "hours_unknown": "Hours not stated",
        "commute_unknown": "Commute n/a",
        "min": "min",
        "by_transit": "by transit",
        "approx": "approx.",
        "match": {"great": "Great", "good": "Good", "fair": "Fair", "weak": "Weak"},
        "view": "View offer →",
        "found": "Found a job? Stop these emails with: jobwatch pause",
        "ai": "AI read",
        "contact": "Contact",
        "ai_labels": {"fits": "fits you", "check": "worth checking", "unlikely": "unlikely"},
        "skipped": "{n} {offers} skipped: not a fit for your profile (see JobWatch, Show ALL)",
        "see_all": "See all in JobWatch →",
        "more": "More new jobs",
        "posted": "Posted {when}",
        "filters": "Filters",
        "max": "max {n} min",
        "hrs_limit": "≤{n} h/week",
        "run_at": "Run at {t}",
        "today": "today",
        "yesterday": "yesterday",
        "days_ago": "{n} days ago",
        "interest": " Matches your interest: {kw}.",
        "names": {
            "soir": "evenings",
            "week-end": "weekends",
            "samedi": "Saturdays",
            "dimanche": "Sundays",
            "matin": "mornings",
            "journée": "weekday daytime",
            "nuit": "nights",
            "horaires flexibles": "flexible hours",
            "temps partiel": "part-time",
        },
        "r_night": "Night work is mentioned, which conflicts with your availability.",
        "r_pt_unknown": "Part-time, hours not stated: check if evenings/weekends are possible.",
        "r_unknown_hints": "Hours not stated; the schedule mentions {names}: check it fits your slots.",
        "r_unknown": "Hours and schedule not stated: check before applying.",
        "r_over": "{h} h/week is above your {max} h/week limit.",
        "r_fits": "The schedule ({names}) fits your free slots.",
        "r_conflict": "The schedule ({names}) conflicts with your free slots.",
        "r_flex": "Flexible schedule: should fit your slots.",
        "r_partial": "Part of the schedule ({names}) fits your slots, check the rest.",
        "r_nohints": "Schedule not stated: check it fits your slots.",
        "date": "%-d %b %Y",
    },
    "fr": {
        "job": ("offre", "offres"),
        "offer": ("offre", "offres"),
        "subject_one": "Nouvelle offre : {title}{extra}",
        "subject_many": "{n} nouvelles offres · la meilleure : {title}{commute}",
        "header_count": "{n} {offers} correspondant à vos filtres",
        "preheader_match": "correspondance {label}",
        "hours_week": "{h} h/semaine",
        "part_time": "Temps partiel",
        "hours_unknown": "Horaires non précisés",
        "commute_unknown": "Trajet n/d",
        "min": "min",
        "by_transit": "en transports",
        "approx": "approx.",
        "match": {"great": "Excellente", "good": "Bonne", "fair": "Moyenne", "weak": "Faible"},
        "view": "Voir l'offre →",
        "found": "Vous avez trouvé un emploi ? Arrêtez ces e-mails avec : jobwatch pause",
        "ai": "Analyse IA",
        "contact": "Contact",
        "ai_labels": {"fits": "vous convient", "check": "à vérifier", "unlikely": "peu probable"},
        "skipped": "{n} {offers} ignorée(s) : ne correspond pas à votre profil (voir JobWatch, Tout afficher)",
        "see_all": "Tout voir dans JobWatch →",
        "more": "Autres nouvelles offres",
        "posted": "Publiée {when}",
        "filters": "Filtres",
        "max": "max {n} min",
        "hrs_limit": "≤{n} h/semaine",
        "run_at": "Exécution à {t}",
        "today": "aujourd'hui",
        "yesterday": "hier",
        "days_ago": "il y a {n} jours",
        "interest": " Correspond à votre intérêt : {kw}.",
        "names": {
            "soir": "soirées",
            "week-end": "week-ends",
            "samedi": "samedis",
            "dimanche": "dimanches",
            "matin": "matinées",
            "journée": "journée en semaine",
            "nuit": "nuits",
            "horaires flexibles": "horaires flexibles",
            "temps partiel": "temps partiel",
        },
        "r_night": "Travail de nuit mentionné, ce qui est incompatible avec vos disponibilités.",
        "r_pt_unknown": "Temps partiel, horaires non précisés : vérifiez si soirs/week-ends sont possibles.",
        "r_unknown_hints": "Horaires non précisés ; l'offre mentionne {names} : vérifiez que cela convient.",
        "r_unknown": "Horaires non précisés : à vérifier avant de postuler.",
        "r_over": "{h} h/semaine dépasse votre limite de {max} h/semaine.",
        "r_fits": "Le planning ({names}) correspond à vos créneaux.",
        "r_conflict": "Le planning ({names}) est incompatible avec vos créneaux.",
        "r_flex": "Horaires flexibles : devrait convenir.",
        "r_partial": "Une partie du planning ({names}) convient, vérifiez le reste.",
        "r_nohints": "Planning non précisé : vérifiez qu'il convient.",
        "date": "%-d %b %Y",
    },
}


def plural(n: int, lang: str, key: str = "offer") -> str:
    one, many = T[lang][key]
    return one if n == 1 else many


# --- small helpers ------------------------------------------------------------------------
def match_key(score: float) -> str:
    """Great >= 0.75, Good >= 0.5, Fair >= 0.3, else Weak (combined score)."""
    return (
        "great" if score >= 0.75 else "good" if score >= 0.5 else "fair" if score >= 0.3 else "weak"
    )


def split_town(label: str) -> tuple[str, str]:
    """'GOMETZ LA VILLE (91)' -> ('Gometz La Ville', '91')."""
    label = (label or "").strip()
    dept = ""
    if label.endswith(")") and "(" in label:
        label, _, rest = label.rpartition("(")
        dept = rest.rstrip(")").strip()
        label = label.strip()
    if label.isupper():
        label = label.title()
    return label, dept


def _num(x: float) -> str:
    return f"{round(x, 1):g}"


def commute_text(s, lang: str, plain: bool = False) -> str:
    t = T[lang]
    if s.commute_minutes is None:
        return t["commute_unknown"]
    m = f"{round(s.commute_minutes):d} {t['min']}"
    if plain:
        m += f" {t['by_transit']}"
    return m + (f" ({t['approx']})" if s.commute_estimate else "")


def _hints(row) -> list[str]:
    try:
        return json.loads(row["schedule_hints"] or "[]")
    except (TypeError, ValueError):
        return []


def hours_text(row, lang: str) -> str:
    t = T[lang]
    if row["weekly_hours"] is not None:
        return t["hours_week"].format(h=_num(row["weekly_hours"]))
    if "temps partiel" in _hints(row):
        return t["part_time"]
    return t["hours_unknown"]


def reason_sentence(s, cfg: AppConfig, lang: str) -> str:
    """One plain sentence about hours/schedule fit, built from fields (no raw tokens)."""
    t, row = T[lang], s.row
    hints = _hints(row)
    weekly = row["weekly_hours"]
    max_h = cfg.filters.max_weekly_hours
    shown = [t["names"][h] for h in hints if h in t["names"] and h != "temps partiel"]
    names = ", ".join(shown)
    sf, _ = slot_fit(hints, cfg.availability)
    if weekly is None:
        if "nuit" in hints:
            out = t["r_night"]
        elif "temps partiel" in hints and not shown:
            out = t["r_pt_unknown"]
        elif shown:
            out = t["r_unknown_hints"].format(names=names)
        else:
            out = t["r_unknown"]
    elif weekly > max_h:
        out = t["r_over"].format(h=_num(weekly), max=_num(max_h))
    else:
        h = _num(weekly)
        if not shown:
            out = t["r_nohints"].format(h=h) if sf < 0.79 else t["r_flex"].format(h=h)
        elif sf >= 0.99:
            out = t["r_fits"].format(h=h, names=names)
        elif sf <= 0.2:
            out = t["r_conflict"].format(h=h, names=names)
        elif sf >= 0.79:
            out = t["r_flex"].format(h=h)
        else:
            out = t["r_partial"].format(h=h, names=names)
    if getattr(s, "matched_keywords", None):
        out += t["interest"].format(kw=", ".join(s.matched_keywords))
    return out


def posted_text(row, lang: str) -> str:
    if not row["published_at"]:
        return ""
    when = days_ago(row["published_at"])
    t = T[lang]
    when = (
        t["today"]
        if when == "today"
        else t["yesterday"]
        if when == "yesterday"
        else t["days_ago"].format(n=when.split()[0])
    )
    return t["posted"].format(when=when)


@dataclass
class Card:
    title: str
    url: str
    company_line: str
    town: str
    commute: str
    commute_plain: str
    hours: str
    match_key: str
    match_label: str
    reason: str
    salary: str = ""
    posted: str = ""
    minutes: str = ""
    ai_label: str = ""
    ai_summary: str = ""
    ai_contact: str = ""


@dataclass
class Digest:
    subject: str
    preheader: str
    header_title: str
    header_count: str
    n: int
    cards: list[Card]
    rest: list[Card]
    see_all_url: str
    footer: str
    lang: str
    skipped_text: str = ""
    labels: dict = field(default_factory=dict)


def _contact_line(analysis: dict | None) -> str:
    """'0612345678 · hr@acme.fr · acme.fr/jobs' from the AI-extracted (verified) contact info."""
    ct = (analysis or {}).get("contact") or {}
    return " · ".join([*ct.get("phones", []), *ct.get("emails", []), *ct.get("websites", [])])


def _card(s, cfg: AppConfig, lang: str) -> Card:
    t, r = T[lang], s.row
    town, dept = split_town(r["location_label"])
    place = f"{town} ({dept})" if dept else town
    key = match_key(s.combined)
    link = r["origin_url"] or r["url"]
    return Card(
        title=r["title"],
        url=link,
        company_line=f"{r['company']} · {place}" if r["company"] else place,
        town=town,
        commute=commute_text(s, lang),
        commute_plain=commute_text(s, lang, plain=True),
        hours=hours_text(r, lang),
        match_key=key,
        match_label=t["match"][key],
        reason=reason_sentence(s, cfg, lang),
        salary=r["salary_label"] or "",
        posted=posted_text(r, lang),
        minutes=f"{round(s.commute_minutes):d} {t['min']}" if s.commute_minutes is not None else "",
        ai_label=t["ai_labels"].get((s.analysis or {}).get("verdict"), ""),
        ai_summary=(s.analysis or {}).get("summary", ""),
        ai_contact=_contact_line(s.analysis),
    )


def _trim(text: str, n: int = 70) -> str:
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def build_subject(cards: list[Card], lang: str) -> str:
    t = T[lang]
    top = cards[0]
    if len(cards) == 1:
        extra = "".join(f" · {x}" for x in (top.town, top.minutes) if x)
        return t["subject_one"].format(title=_trim(top.title), extra=extra)
    commute = f" ({top.minutes})" if top.minutes else ""
    return t["subject_many"].format(n=len(cards), title=_trim(top.title), commute=commute)


def build_digest(
    scored: list,
    cfg: AppConfig,
    settings: Settings | None = None,
    now: datetime | None = None,
    skipped: int = 0,
) -> Digest:
    lang = cfg.notify.language
    t = T[lang]
    ordered = sorted(scored, key=lambda s: -s.combined)
    cards_all = [_card(s, cfg, lang) for s in ordered]
    now = now or datetime.now(ZoneInfo(cfg.timezone))
    top = cards_all[0]
    n = len(cards_all)
    searches = " · ".join(s.name for s in cfg.searches) or "-"
    footer = " · ".join(
        [
            f"{t['filters']}: {searches}",
            t["max"].format(n=_num(cfg.filters.max_commute_minutes)),
            t["hrs_limit"].format(n=_num(cfg.filters.max_weekly_hours)),
            t["run_at"].format(t=now.strftime("%H:%M")),
        ]
    )
    public = settings.public_url.rstrip("/") if settings and settings.public_url else ""
    return Digest(
        subject=build_subject(cards_all, lang),
        preheader=" · ".join(
            [
                top.company_line.split(" · ")[0],
                top.hours,
                t["preheader_match"].format(label=top.match_label),
            ]
        ),
        header_title=f"JobWatch · {now.strftime(t['date'])}",
        header_count=t["header_count"].format(n=n, offers=plural(n, lang)),
        n=n,
        cards=cards_all[:MAX_CARDS],
        rest=cards_all[MAX_CARDS:],
        see_all_url=public,
        footer=footer,
        lang=lang,
        skipped_text=t["skipped"].format(n=skipped, offers=plural(skipped, lang))
        if skipped
        else "",
        labels={
            "view": t["view"],
            "see_all": t["see_all"],
            "more": t["more"],
            "found": t["found"],
            "ai": t["ai"],
            "contact": t["contact"],
        },
    )


def render(d: Digest) -> tuple[str, str]:
    html = _env.get_template("digest.html.j2").render(d=d)
    text = _env.get_template("digest.txt.j2").render(d=d)
    return html, text


def build_message(
    scored: list,
    cfg: AppConfig,
    settings: Settings,
    to: str,
    now: datetime | None = None,
    skipped: int = 0,
) -> EmailMessage:
    d = build_digest(scored, cfg, settings, now, skipped)
    html, text = render(d)
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = d.subject, settings.mail_from, to
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    return msg
