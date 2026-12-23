from __future__ import annotations

from pathlib import Path

from drfs_codemod.generate_import_map import DEFAULT_DROP_REASON, build


def _tree(root: Path, files: dict[str, str]) -> Path:
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    return root


def test_a_check_split_out_of_its_module_keeps_its_old_path(tmp_path: Path) -> None:
    mapped, dropped = build(
        _tree(tmp_path / "drfs", {"views/checks.py": "def check(): ...\n"}),
        _tree(tmp_path / "kernel", {"__init__.py": ""}),
        _tree(
            tmp_path / "rest",
            {
                "__init__.py": "",
                "views/checks/__init__.py": (
                    "from django_spec_rest.views.checks.check import check\n"
                ),
                "views/checks/check.py": "def check(): ...\n",
            },
        ),
    )
    assert mapped == {
        ("rest_framework_services.views.checks", "check"): (
            "django_spec_rest.views.checks",
            "check",
        )
    }
    assert dropped == {}


def test_a_kernel_name_the_root_re_exports_goes_to_the_root(tmp_path: Path) -> None:
    mapped, dropped = build(
        _tree(tmp_path / "drfs", {"types/registry.py": "class Registry: ...\n"}),
        _tree(tmp_path / "kernel", {"__init__.py": "class Registry: ...\n"}),
        _tree(
            tmp_path / "rest",
            {"__init__.py": "from django_service_specs import Registry\n"},
        ),
    )
    assert mapped == {
        ("rest_framework_services.types.registry", "Registry"): ("django_spec_rest", "Registry")
    }
    assert dropped == {}


def test_a_name_the_old_path_does_not_export_goes_to_its_module_or_is_dropped(
    tmp_path: Path,
) -> None:
    mapped, dropped = build(
        _tree(tmp_path / "drfs", {"checks.py": "def check(): ...\ndef gone(): ...\n"}),
        _tree(tmp_path / "kernel", {"__init__.py": ""}),
        _tree(
            tmp_path / "rest",
            {
                "__init__.py": "",
                "checks/__init__.py": "",
                "checks/check.py": "def check(): ...\n",
            },
        ),
    )
    assert mapped == {
        ("rest_framework_services.checks", "check"): ("django_spec_rest.checks.check", "check")
    }
    assert dropped == {("rest_framework_services.checks", "gone"): DEFAULT_DROP_REASON}
