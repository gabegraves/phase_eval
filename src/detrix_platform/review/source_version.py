"""Attribute a source tree to a Git commit only when that repository holds the tree.

A tree that is its own repository root reports its HEAD. A tree inside a larger repository (a monorepo
member) reports the enclosing HEAD only when that repository tracks files under the tree; an extracted
archive dropped inside some unrelated repository is untracked there and reports no commit."""
import hashlib
import subprocess
from pathlib import Path


def _git(root: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(['git', '-C', str(root), *args], capture_output=True,
                                text=True, check=False, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def git_output(root: Path, *args: str) -> str | None:
    if not root.is_dir():
        return None
    if not (root / '.git').exists() and not _git(root, 'ls-files', '--', '.'):
        return None  # not a repository root, and the enclosing repository (if any) tracks nothing here
    return _git(root, *args)


def source_identity(root: Path) -> dict[str, str | None]:
    root = root.resolve()
    digest = hashlib.sha256()
    paths = [path for path in (root / 'src').rglob('*')
             if path.is_file() and '__pycache__' not in path.parts and path.suffix not in ('.pyc', '.pyo')]
    paths += [root / name for name in ('launcher/run.py', 'phaseeval.sh', 'PhaseEval.command', 'PhaseEval.bat')
              if (root / name).is_file()]
    for path in sorted(paths):
        digest.update(path.relative_to(root).as_posix().encode() + b'\0')
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return {'root': str(root), 'commit': git_output(root, 'rev-parse', 'HEAD'), 'source_sha256': digest.hexdigest()}
