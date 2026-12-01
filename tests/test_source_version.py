import subprocess
from pathlib import Path
from phaseeval.source_version import git_output, source_identity


def _repo(path):
    for cmd in (['init', '-q'], ['config', 'user.email', 't@example.invalid'], ['config', 'user.name', 't']):
        subprocess.run(['git', '-C', str(path), *cmd], check=True)


def test_source_archives_do_not_inherit_parent_repository(tmp_path):
    root = Path(__file__).resolve().parents[1]
    in_git = subprocess.run(
        ['git', '-C', str(root), 'rev-parse', '--is-inside-work-tree'],
        capture_output=True, text=True, check=False,
    ).returncode == 0
    if in_git:
        assert git_output(root, 'rev-parse', 'HEAD')  # its own repository, or a member the monorepo tracks
    else:
        assert git_output(root, 'rev-parse', 'HEAD') is None  # archive/export without .git
    assert git_output(tmp_path, 'rev-parse', 'HEAD') is None
    _repo(tmp_path)
    extracted = tmp_path / 'phaseeval-archive'
    (extracted / 'src').mkdir(parents=True)
    (extracted / 'src' / 'app.py').write_text('x')
    (tmp_path / 'other.txt').write_text('y')
    subprocess.run(['git', '-C', str(tmp_path), 'add', 'other.txt'], check=True)
    subprocess.run(['git', '-C', str(tmp_path), 'commit', '-qm', 'other'], check=True)
    assert git_output(extracted, 'rev-parse', 'HEAD') is None  # untracked inside an unrelated repository
    subprocess.run(['git', '-C', str(tmp_path), 'add', 'phaseeval-archive'], check=True)
    subprocess.run(['git', '-C', str(tmp_path), 'commit', '-qm', 'member'], check=True)
    head = subprocess.run(['git', '-C', str(tmp_path), 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
    assert git_output(extracted, 'rev-parse', 'HEAD') == head  # a tracked member reports the enclosing commit


def test_identity_captures_python_and_browser_edits_without_a_commit(tmp_path):
    source = tmp_path / 'src' / 'phaseeval'
    source.mkdir(parents=True)
    (source / 'app.py').write_text('original')
    asset = source / 'page.html'
    asset.write_text('original page')
    first = source_identity(tmp_path)
    assert first['commit'] is None
    assert first == source_identity(tmp_path)
    asset.write_text('changed page')
    second = source_identity(tmp_path)
    assert first['source_sha256'] != second['source_sha256']
    (source / 'app.py').write_text('changed')
    assert source_identity(tmp_path)['source_sha256'] != second['source_sha256']
    cache = source / '__pycache__'
    cache.mkdir()
    before_cache = source_identity(tmp_path)
    (cache / 'app.pyc').write_bytes(b'compiled')
    assert source_identity(tmp_path) == before_cache
