from pathlib import Path

from jobwatch.sources.registry import discover


def test_builtin_example_source_is_discovered():
    found = discover(None)
    assert "example_fixture" in found
    assert found["example_fixture"]({}).name == "example_fixture"
    assert not {"base", "polite", "registry"} & set(found)  # infrastructure is not a source


def test_local_adapters_are_loaded_from_the_private_folder(tmp_path: Path):
    (tmp_path / "mysite.py").write_text(
        'NAME = "mysite"\nclass S:\n    name = "mysite"\n    def fetch(self, q, f, k): return []\n'
        "def create(options):\n    s = S(); s.opts = options; return s\n"
    )
    found = discover(tmp_path)
    assert "mysite" in found and found["mysite"]({"a": 1}).opts == {"a": 1}


def test_name_defaults_to_the_file_name_and_underscored_files_are_ignored(tmp_path: Path):
    (tmp_path / "plain.py").write_text("def create(options):\n    return object()\n")
    (tmp_path / "_hidden.py").write_text("def create(options):\n    return object()\n")
    found = discover(tmp_path)
    assert "plain" in found and "hidden" not in found and "_hidden" not in found


def test_a_broken_local_module_is_skipped_not_fatal(tmp_path: Path, caplog):
    (tmp_path / "broken.py").write_text("raise RuntimeError('boom')\n")
    (tmp_path / "nocreate.py").write_text("X = 1\n")
    (tmp_path / "good.py").write_text("def create(options):\n    return object()\n")
    found = discover(tmp_path)
    assert "good" in found and "broken" not in found and "nocreate" not in found
    assert "could not load local source" in caplog.text


def test_missing_local_folder_is_fine(tmp_path: Path):
    assert "example_fixture" in discover(tmp_path / "nope")


def test_a_local_adapter_can_replace_a_builtin_one(tmp_path: Path):
    (tmp_path / "example_fixture.py").write_text(
        'NAME = "example_fixture"\ndef create(options):\n    return "mine"\n'
    )
    assert discover(tmp_path)["example_fixture"]({}) == "mine"
