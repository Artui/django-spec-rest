from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

from drfs_codemod.follow import Unreadable, read_sources, rewrite_files
from drfs_codemod.rewrite import Finding, rewrite_source

_SKIPPED = {"node_modules", "site-packages", "__pycache__"}


def python_files(paths: list[Path]) -> Iterator[Path]:
    """Each ``.py`` file named or under a directory named, outside hidden and installed trees."""
    for path in paths:
        if path.is_file():
            yield path
            continue
        for file in sorted(path.rglob("*.py")):
            parts = file.relative_to(path).parts
            if not any(part.startswith(".") or part in _SKIPPED for part in parts):
                yield file


def _stage(target: Path, text: str) -> Path:
    """``text`` in a new file beside ``target``, with ``target``'s mode and line ends as given."""
    if not os.access(target, os.W_OK):
        raise PermissionError(f"{target}: not writable; nothing was written")
    descriptor, name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    staged = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        shutil.copymode(target, staged)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise
    return staged


def _write_all(outputs: list[tuple[Path, str]]) -> None:
    """Write every file, or (when one cannot be staged) none: see the module docstring."""
    staged: list[tuple[Path, Path]] = []
    try:
        for target, text in outputs:
            staged.append((_stage(target, text), target))
    except BaseException:
        for temporary, _ in staged:
            temporary.unlink(missing_ok=True)
        raise
    for index, (temporary, target) in enumerate(staged):
        try:
            os.replace(temporary, target)
        except BaseException as error:
            for rest, _ in staged[index:]:
                rest.unlink(missing_ok=True)
            if isinstance(error, OSError):
                raise OSError(
                    f"{target}: {error}; {index} of {len(staged)} changed files were"
                    " written before it"
                ) from error
            raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="drfs_codemod", description="Rewrite each file in place and report each site left."
    )
    parser.add_argument("paths", nargs="+", type=Path, help="files or directories to rewrite")
    parser.add_argument(
        "--root",
        action="append",
        type=Path,
        default=[],
        help=(
            "where a dotted module is looked up, to read a selector's signature or to follow a "
            "view's import of its spec (repeatable; default: .)"
        ),
    )
    parser.add_argument(
        "--check", action="store_true", help="write nothing; exit 1 if a file would change"
    )
    parser.add_argument("--report", type=Path, help="write the report here instead of to stdout")
    args = parser.parse_args(argv)
    roots = args.root or [Path.cwd()]
    files = {file.resolve(): file for file in python_files(args.paths)}
    try:
        sources = read_sources(list(files.values()))
        results = rewrite_files(sources, roots)
    except Unreadable as error:
        sys.stderr.write(f"{error}\n")
        return 2
    changed = [file for file, result in results.items() if result.output != sources[file]]
    if not args.check:
        # Through a symlink, as a plain write would.
        try:
            _write_all(
                [
                    (file.resolve(), results[file].output)
                    for file in sorted(changed, key=lambda file: not results[file].receives)
                ]
            )
        except OSError as error:
            sys.stderr.write(f"{error}\n")
            return 2
    findings: list[Finding] = []
    for file, result in results.items():
        left = result.findings
        if file in changed and not args.check:
            _, left = rewrite_source(result.output, file, roots)
        findings.extend(left)
    lines = [str(finding) for finding in findings]
    lines.append(f"{len(findings)} sites left in {len({f.path for f in findings})} files")
    report = "\n".join(lines) + "\n"
    if args.report is not None:
        args.report.write_text(report, encoding="utf-8")
    else:
        sys.stdout.write(report)
    verb = "would change" if args.check else "changed"
    sys.stderr.write(f"{len(changed)} files {verb}\n")
    return 1 if args.check and changed else 0


if __name__ == "__main__":
    raise SystemExit(main())
