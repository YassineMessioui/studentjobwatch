"""The demo path end to end through the real CLI, and the SMTP sender with a fake server."""

import smtplib
from pathlib import Path

import yaml

from jobwatch.cli import main
from jobwatch.config import AppConfig, Settings
from jobwatch.notify.email import EmailNotifier
from jobwatch.notify.preview import fixture_scored

ROOT = Path(__file__).parent.parent


def test_demo_run_through_the_cli_is_idempotent_and_needs_no_network(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(ROOT)  # the fixture path in the default source options is relative
    cfg = yaml.safe_load((ROOT / "config.example.yaml").read_text())
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(cfg))
    monkeypatch.setenv("CONFIG_PATH", str(tmp_path / "config.yaml"))
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    assert main(["run"]) == 0
    first = capsys.readouterr().out
    assert "new=11" in first and "error=None" in first  # 12 fake offers, one is a CDI (filtered)
    assert main(["run"]) == 0
    assert "new=0" in capsys.readouterr().out  # second run: nothing new
    assert (tmp_path / "data" / "jobwatch.db").exists()

    assert main(["preview-email", "--offers", "2", "--no-open"]) == 0
    assert (tmp_path / "data" / "preview.html").read_text().startswith("<!doctype html>")
    assert main(["pause"]) == 0
    assert main(["run"]) == 0 and "paused: skipping" in capsys.readouterr().out
    assert main(["resume"]) == 0


class FakeSMTP:
    sent: list = []

    def __init__(self, host, port, timeout=0):
        self.args = (host, port)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self):
        self.tls = True

    def login(self, user, password):
        self.creds = (user, password)

    def send_message(self, msg):
        FakeSMTP.sent.append((self.args, getattr(self, "creds", None), msg))


def test_smtp_delivery_digest_and_alert_without_a_real_server(monkeypatch):
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    FakeSMTP.sent = []
    s = Settings(
        smtp_host="smtp.test",
        smtp_port=2525,
        smtp_user="u",
        smtp_password="p",
        mail_from="from@mail.test",
        _env_file=None,
    )
    cfg = AppConfig()
    n = EmailNotifier(s, "to@mail.test", cfg)
    n.send(fixture_scored(2, cfg))
    n.alert("0 offers parsed", "The page structure may have changed.")
    (args, creds, digest), (_, _, alert) = FakeSMTP.sent
    assert args == ("smtp.test", 2525) and creds == ("u", "p")
    assert digest["To"] == "to@mail.test" and digest["Subject"].startswith("2 new jobs")
    assert {p.get_content_type() for p in digest.iter_parts()} == {"text/plain", "text/html"}
    assert alert["Subject"] == "JobWatch ALERT: 0 offers parsed"
