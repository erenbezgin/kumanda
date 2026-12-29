"""Read-only git views against real temporary repositories."""

import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from kumanda_bridge import gitview
from kumanda_bridge.config import PathNotAllowed

GIT = gitview.find_git()
pytestmark = pytest.mark.skipif(GIT is None, reason="git is not installed")


def git(repo, *args, date="2026-11-30T10:00:00+03:00"):
    env = {**os.environ, "GIT_AUTHOR_NAME": "Tester", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "Tester", "GIT_COMMITTER_EMAIL": "t@example.invalid",
           "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
    return subprocess.run([GIT, "-c", "init.defaultBranch=main", "-c", "core.autocrlf=false", *args], cwd=repo,
                          env=env, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "projects"
    path = root / "app"
    path.mkdir(parents=True)
    git(path, "init", "-q")
    git(path, "config", "core.autocrlf", "false")
    (path / "a.txt").write_text("bir\niki\nüç\n", encoding="utf-8")
    (path / "old.txt").write_text("taşınacak\n" * 5, encoding="utf-8")
    git(path, "add", ".")
    git(path, "commit", "-q", "-m", "ilk commit", date="2026-11-30T10:00:00+03:00")
    (path / "a.txt").write_text("bir\nIKI\nüç\ndört\n", encoding="utf-8")
    git(path, "mv", "old.txt", "new.txt")
    (path / "logo.bin").write_bytes(b"\0\1\2" * 10)
    git(path, "add", ".")
    git(path, "commit", "-q", "-m", "ikinci: düzenle, taşı, ikili ekle", date="2026-11-30T12:00:00+03:00")
    return root, os.path.realpath(path)


def test_status_lists_changes_with_counts(repo):
    root, path = repo
    with open(os.path.join(path, "a.txt"), "a", encoding="utf-8") as f:
        f.write("beş\n")
    os.remove(os.path.join(path, "new.txt"))
    with open(os.path.join(path, "yeni dosya.txt"), "w", encoding="utf-8") as f:
        f.write("x\ny\n")
    os.makedirs(os.path.join(path, "sub"))
    with open(os.path.join(path, "sub", "s.txt"), "w", encoding="utf-8") as f:
        f.write("s\n")
    git(path, "add", "sub/s.txt")
    top = gitview.repo_root(GIT, path, [str(root)])
    assert top == path
    result = gitview.status(GIT, top)
    assert result["branch"] == "main" and result["head"] and not result["clean"]
    by_path = {f["path"]: f for f in result["files"]}
    assert by_path["a.txt"]["kind"] == "modified" and by_path["a.txt"]["additions"] == 1
    assert by_path["new.txt"]["kind"] == "deleted" and by_path["new.txt"]["deletions"] == 5
    assert by_path["yeni dosya.txt"]["kind"] == "untracked" and by_path["yeni dosya.txt"]["additions"] == 2
    assert by_path["sub/s.txt"]["kind"] == "added" and by_path["sub/s.txt"]["index"] == "A"


def test_clean_repo_and_repo_without_commits(tmp_path, repo):
    root, path = repo
    assert gitview.status(GIT, path)["clean"]
    empty = tmp_path / "projects" / "empty"
    empty.mkdir()
    git(empty, "init", "-q")
    (empty / "f.txt").write_text("a\n", encoding="utf-8")
    top = gitview.repo_root(GIT, str(empty), [str(root)])
    assert gitview.status(GIT, top)["head"] is None
    assert gitview.log(GIT, top) == {"root": top, "commits": [], "hasMore": False}
    assert [f["path"] for f in gitview.diff(GIT, top)["files"]] == ["f.txt"]


def test_log_has_subject_author_time_and_counts(repo):
    _, path = repo
    result = gitview.log(GIT, path, limit=1)
    assert result["hasMore"] is True
    [last] = result["commits"]
    assert last["subject"] == "ikinci: düzenle, taşı, ikili ekle" and last["author"] == "Tester"
    assert last["committedAt"] == "2026-11-30T12:00:00+03:00"
    assert last["files"] == 3  # a.txt, the rename, logo.bin
    assert (last["additions"], last["deletions"]) == (2, 1)
    older = gitview.log(GIT, path, limit=5, skip=1)
    assert [c["subject"] for c in older["commits"]] == ["ilk commit"] and not older["hasMore"]


def test_commit_diff_has_files_statuses_and_hunks(repo):
    _, path = repo
    sha = gitview.log(GIT, path)["commits"][0]["hash"]
    result = gitview.diff(GIT, path, commit=sha)
    assert result["commit"]["hash"] == sha
    by_path = {f["path"]: f for f in result["files"]}
    a = by_path["a.txt"]
    assert a["status"] == "modified" and (a["additions"], a["deletions"]) == (2, 1)
    assert a["patch"].startswith("@@") and "-iki" in a["patch"] and "+IKI" in a["patch"]
    assert by_path["new.txt"]["status"] == "renamed" and by_path["new.txt"]["oldPath"] == "old.txt"
    assert by_path["logo.bin"]["binary"] and by_path["logo.bin"]["status"] == "added"
    # One file only.
    one = gitview.diff(GIT, path, commit=sha, file="a.txt")
    assert [f["path"] for f in one["files"]] == ["a.txt"]


def test_working_tree_diff_includes_untracked_files(repo):
    _, path = repo
    with open(os.path.join(path, "a.txt"), "a", encoding="utf-8") as f:
        f.write("beş\n")
    with open(os.path.join(path, "u.txt"), "w", encoding="utf-8") as f:
        f.write("u1\nu2\n")
    result = gitview.diff(GIT, path)
    by_path = {f["path"]: f for f in result["files"]}
    assert by_path["a.txt"]["additions"] == 1 and "+beş" in by_path["a.txt"]["patch"]
    assert by_path["u.txt"]["status"] == "untracked" and by_path["u.txt"]["patch"] == "@@ -0,0 +1,2 @@\n+u1\n+u2"


def test_big_diffs_are_cut(repo, monkeypatch):
    _, path = repo
    with open(os.path.join(path, "a.txt"), "w", encoding="utf-8") as f:
        f.write("".join(f"satır {i}\n" for i in range(500)))
    monkeypatch.setattr(gitview, "MAX_FILE_PATCH_LINES", 50)
    result = gitview.diff(GIT, path, file="a.txt")
    [entry] = result["files"]
    assert entry["truncated"] and result["truncated"]
    assert len(entry["patch"].splitlines()) == 50
    assert entry["additions"] == 500  # counts are exact even when the text is cut
    monkeypatch.setattr(gitview, "MAX_DIFF_CHARS", 10)
    assert gitview.diff(GIT, path, file="a.txt")["files"][0]["patch"] is None


@pytest.mark.parametrize("commit", ["HEAD", "--output=x", "main", "zz12", "12", 5])
def test_commit_must_be_a_hash(repo, commit):
    _, path = repo
    with pytest.raises(ValueError):
        gitview.diff(GIT, path, commit=commit)


@pytest.mark.parametrize("file", ["../outside.txt", "C:/Windows/win.ini", "/etc/passwd", "a\0b", "sub/../../x"])
def test_file_must_stay_inside_the_repository(repo, file):
    _, path = repo
    with pytest.raises(ValueError):
        gitview.diff(GIT, path, file=file)


def test_pathspec_magic_is_literal(repo):
    _, path = repo
    # ":(glob)*" would match everything if it were read as magic.
    assert gitview.diff(GIT, path, file=":(glob)*")["files"] == []


def test_repositories_must_be_inside_the_roots(tmp_path, repo):
    root, path = repo
    with pytest.raises(PathNotAllowed):
        gitview.repo_root(GIT, path, [str(tmp_path / "elsewhere")])
    # An allowed folder inside a repo that starts above the roots is refused too.
    sub = os.path.join(path, "inner")
    os.makedirs(sub)
    with pytest.raises(PathNotAllowed, match="deponun kökü"):
        gitview.repo_root(GIT, sub, [sub])
    plain = tmp_path / "projects" / "plain"
    plain.mkdir()
    if shutil.which("git") and not _inside_a_repo(tmp_path):
        with pytest.raises(gitview.NotARepository):
            gitview.repo_root(GIT, str(plain), [str(root)])


def _inside_a_repo(path):
    return subprocess.run([GIT, "rev-parse", "--show-toplevel"], cwd=path, capture_output=True).returncode == 0


def test_repo_config_cannot_run_programs(repo):
    _, path = repo
    marker = os.path.join(path, "ran.txt")
    command = f'cmd /c echo x > "{marker}"' if os.name == "nt" else f'sh -c "echo x > {marker}"'
    git(path, "config", "diff.external", command)
    git(path, "config", "core.fsmonitor", command)
    git(path, "config", "core.pager", command)
    with open(os.path.join(path, "a.txt"), "a", encoding="utf-8") as f:
        f.write("x\n")
    gitview.status(GIT, path)
    gitview.diff(GIT, path)
    gitview.log(GIT, path)
    assert not os.path.exists(marker)


def test_commits_are_marked_with_the_sessions_open_at_the_time(repo):
    root, path = repo
    commits = gitview.log(GIT, path)["commits"]  # 12:00 and 10:00 (+03:00) = 09:00 and 07:00 UTC
    sessions = [
        {"id": "s1", "agent": "codex", "cwd": path, "created_at": "2026-11-30T08:30:00.000Z",
         "closed_at": "2026-11-30T09:30:00.000Z"},
        {"id": "s2", "agent": "claude", "cwd": os.path.join(path, "sub"), "created_at": "2026-11-30T06:00:00.000Z",
         "closed_at": None},
        {"id": "s3", "agent": "gemini", "cwd": str(root), "created_at": "2026-11-30T06:00:00.000Z", "closed_at": None},
    ]
    gitview.mark_sessions(commits, sessions, path, now=datetime(2026, 11, 30, 12, tzinfo=timezone.utc))
    assert commits[0]["sessions"] == [{"sessionId": "s1", "agent": "codex"}, {"sessionId": "s2", "agent": "claude"}]
    assert commits[1]["sessions"] == [{"sessionId": "s2", "agent": "claude"}]  # s3 is outside the repo


def test_parse_status_handles_renames_and_conflicts():
    data = "\0".join([
        "# branch.oid 1234567890abcdef", "# branch.head main", "# branch.upstream origin/main", "# branch.ab +2 -1",
        "2 R. N... 100644 100644 100644 aaa bbb R100 yeni ad.txt", "eski ad.txt",
        "u UU N... 100644 100644 100644 100644 h1 h2 h3 çakışma.txt",
        "? notlar.md", "",
    ])
    info = gitview.parse_status(data)
    assert (info["branch"], info["ahead"], info["behind"]) == ("main", 2, 1)
    assert info["files"][0] == {"path": "yeni ad.txt", "oldPath": "eski ad.txt", "index": "R", "worktree": ".",
                                "kind": "renamed"}
    assert info["files"][1]["kind"] == "conflicted" and info["files"][1]["path"] == "çakışma.txt"
    assert info["files"][2]["kind"] == "untracked"


def test_secret_files_are_listed_without_their_content(repo):
    root = Path(repo[1])
    (root / "my dir").mkdir()
    (root / ".env").write_text("KEY=tracked-old\n", encoding="utf-8")
    (root / "my dir" / "id_rsa").write_text("spaced-secret\n", encoding="utf-8")
    git(root, "add", "-A", "-f")
    git(root, "commit", "-m", "secrets")
    (root / ".env").write_text("KEY=tracked-new\n", encoding="utf-8")
    (root / ".env.local").write_text("KEY=untracked\n", encoding="utf-8")
    (root / "plain.txt").write_text("visible\n", encoding="utf-8")
    exe = gitview.find_git()

    work = gitview.diff(exe, str(root))
    single = gitview.diff(exe, str(root), file=".env")
    commit = gitview.diff(exe, str(root), commit=gitview.log(exe, str(root))["commits"][0]["hash"])

    for result, names in ((work, {".env", ".env.local"}), (single, {".env"}), (commit, {".env", "my dir/id_rsa"})):
        hidden = {f["path"] for f in result["files"] if f["blocked"] == "secret_file"}
        assert hidden == names
        for secret in ("tracked-old", "tracked-new", "KEY=", "spaced-secret"):
            assert secret not in repr(result["files"])
    assert "visible" in next(f for f in work["files"] if f["path"] == "plain.txt")["patch"]


def test_renaming_a_secret_file_does_not_reveal_it(repo):
    root = Path(repo[1])
    (root / ".env").write_text("".join(f"KEY{i}=secret\n" for i in range(20)), encoding="utf-8")
    git(root, "add", "-A", "-f")
    git(root, "commit", "-m", "env")
    git(root, "mv", ".env", "notes.txt")
    with open(root / "notes.txt", "a", encoding="utf-8") as f:
        f.write("KEY99=secret\n")
    files = gitview.diff(gitview.find_git(), str(root))["files"]
    assert "KEY" not in repr(files)
    assert files and all(f["blocked"] for f in files)


def test_status_does_not_read_untracked_secret_files(repo, monkeypatch):
    root = Path(repo[1])
    (root / ".env").write_text("KEY=1\n", encoding="utf-8")
    read = []
    monkeypatch.setattr(gitview, "_read_untracked", lambda _root, path: read.append(path))
    entry = next(f for f in gitview.status(GIT, str(root))["files"] if f["path"] == ".env")
    assert read == []
    assert (entry["additions"], entry["binary"]) == (0, False)
