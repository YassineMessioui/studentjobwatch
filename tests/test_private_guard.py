import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "guard", Path(__file__).parent.parent / "scripts" / "check_no_private_files.py"
)
guard = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
spec.loader.exec_module(guard)  # type: ignore[union-attr]


def test_private_files_are_refused():
    for path in (
        "config.yaml",
        ".env",
        "profile.yaml",
        "data/jobwatch.db",
        "data/logs/x.log",
        "sources_local/mysite.py",
        "app.sqlite",
        "backup.sqlite3",
        "x/y.db",
        ".env.production",
        "nested/config.yaml",
        "logs/run.log",
    ):
        assert guard.is_private(path), path


def test_examples_and_code_are_allowed():
    for path in (
        ".env.example",
        "config.example.yaml",
        "profile.example.yaml",
        "jobwatch/store.py",
        "examples/fixtures/offers.json",
        "docs/writing-a-source.md",
        "tests/test_store.py",
        "jobwatch/sources/example_fixture.py",
    ):
        assert not guard.is_private(path), path


def test_main_reports_and_fails(capsys):
    assert guard.main(["README.md", "jobwatch/cli.py"]) == 0
    assert guard.main(["README.md", "config.yaml", "data/x.db"]) == 1
    err = capsys.readouterr().err
    assert "config.yaml" in err and "data/x.db" in err
