"""Commits and separate working copies made from the phone, against real repositories."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from kumanda_bridge import gitview, gitwrite
from kumanda_bridge import schema as s
from kumanda_bridge.config import PathNotAllowed
from kumanda_bridge.filepolicy import Blocked, FileContext
from kumanda_bridge.files import FileChanged
from kumanda_bridge.gitview import GitError

from server_harness import Harness, connected
from test_gitview import GIT, git

pytestmark = pytest.mark.skipif(GIT is None, reason="git is not installed")


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "projects" / "app"
    path.mkdir(parents=True)
    init(path)
    return os.path.realpath(path)


def init(path):
    git(path, "init", "-q")
    for key, value in (("user.name", "Tester"), ("user.email", "t@example.invalid"), ("core.autocrlf", "false"),
                       ("commit.gpgsign", "false")):
        git(path, "config", key, value)
    for name in ("a.txt", "b.txt", "eski.txt"):
        (Path(path) / name).write_text(f"{name}\n" * 5, encoding="utf-8")
    git(path, "add", ".")
    git(path, "commit", "-q", "-m", "ilk")


def write(repo, name, text="yeni\n"):
    file = Path(repo) / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")


def head(repo):
    return git(repo, "rev-parse", "HEAD").strip()


def commit(repo, files, message="mesaj", at=None):
    return gitwrite.commit(GIT, repo, files=files, message=message, head=(at or head(repo))[:12],
                           ctx=FileContext(roots=(repo,)))


def names(repo, rev="HEAD"):
    out = subprocess.run([GIT, "show", "--name-only", "--no-renames", "--format=", "-z", rev], cwd=repo, check=True,
                         capture_output=True).stdout.decode("utf-8")
    return sorted(out.strip("\0").split("\0"))


def test_only_the_chosen_files_go_in_whatever_else_was_staged(repo):
    write(repo, "a.txt")
    write(repo, "b.txt")
    write(repo, "ek/yeni [1] dosya.txt")
    git(repo, "add", "b.txt")
    result = commit(repo, ["a.txt", "ek/yeni [1] dosya.txt"], "--amend değil, sıradan mesaj")
    assert result["commit"]["subject"] == "--amend değil, sıradan mesaj" and result["commit"]["author"] == "Tester"
    assert names(repo) == ["a.txt", "ek/yeni [1] dosya.txt"]
    assert git(repo, "rev-list", "--count", "HEAD").strip() == "2"
    assert git(repo, "diff", "--cached", "--name-only").split() == ["b.txt"]


def test_a_delete_and_a_rename_are_whole(repo):
    os.remove(os.path.join(repo, "b.txt"))
    git(repo, "mv", "eski.txt", "adı değişen.txt")
    commit(repo, ["b.txt", "adı değişen.txt"])
    assert names(repo) == sorted(["adı değişen.txt", "b.txt", "eski.txt"])
    assert gitview.status(GIT, repo)["clean"]


def test_one_secret_file_refuses_the_whole_commit(repo):
    write(repo, "a.txt")
    write(repo, ".env", "TOKEN=x\n")
    before = head(repo)
    with pytest.raises(Blocked):
        commit(repo, ["a.txt", ".env"])
    with pytest.raises(ValueError):
        commit(repo, ["../disari.txt"])
    with pytest.raises(ValueError):
        commit(repo, ["a.txt"], "  ")
    assert head(repo) == before and git(repo, "diff", "--cached", "--name-only") == ""


@pytest.mark.skipif(sys.platform != "win32", reason="junctions")
def test_a_file_reached_through_a_junction_is_refused(repo, tmp_path):
    import _winapi

    outside = tmp_path / "disari"
    outside.mkdir()
    (outside / "x.txt").write_text("gizli", encoding="utf-8")
    _winapi.CreateJunction(str(outside), os.path.join(repo, "bag"))
    with pytest.raises((PathNotAllowed, FileChanged, ValueError)):
        commit(repo, ["bag/x.txt"])


def test_a_repository_that_moved_on_is_not_committed_to(repo):
    old = head(repo)
    write(repo, "a.txt")
    commit(repo, ["a.txt"])
    write(repo, "b.txt")
    with pytest.raises(FileChanged):
        commit(repo, ["b.txt"], at=old)  # the same request sent twice
    with pytest.raises(FileChanged):
        commit(repo, ["a.txt"])  # no longer changed


@pytest.mark.parametrize("where", ["default", "in_tree", "config"])
def test_hooks_never_run_and_are_not_skipped_in_silence(repo, tmp_path, where):
    mark = (tmp_path / "calisti").as_posix()
    script = f"#!/bin/sh\ntouch '{mark}'\n"
    if where == "default":
        write(repo, ".git/hooks/pre-commit", script)
    elif where == "in_tree":
        write(repo, ".husky/commit-msg", script)
        git(repo, "config", "core.hooksPath", ".husky")
    else:
        git(repo, "config", "hook.x.command", f"touch '{mark}'")
        git(repo, "config", "hook.x.event", "pre-commit")
    write(repo, "a.txt")
    before = head(repo)
    with pytest.raises(GitError, match="hook"):
        commit(repo, ["a.txt"])
    assert head(repo) == before and not os.path.exists(mark)


def test_a_separate_copy_has_its_own_branch_and_leaves_the_project_clean(repo, tmp_path):
    mark = (tmp_path / "calisti").as_posix()
    write(repo, ".git/hooks/post-checkout", f"#!/bin/sh\ntouch '{mark}'\n")
    branch = git(repo, "branch", "--show-current").strip()
    copy = gitwrite.add_worktree(GIT, repo, "Girişi Düzelt!")
    assert copy["branch"].startswith("kumanda/girisi-duzelt-") and os.path.isfile(os.path.join(copy["path"], "a.txt"))
    assert not os.path.exists(mark)
    assert gitview.status(GIT, repo)["clean"] and git(repo, "branch", "--show-current").strip() == branch

    path = os.path.realpath(copy["path"])
    write(path, "a.txt")
    with pytest.raises(GitError, match="commit edilmemiş"):
        gitwrite.remove_worktree(GIT, path)
    commit(path, ["a.txt"])
    assert Path(repo, "a.txt").read_text(encoding="utf-8").startswith("a.txt")
    gitwrite.remove_worktree(GIT, path)
    assert not os.path.exists(path)
    assert names(repo, copy["branch"]) == ["a.txt"]  # the work is still on its branch
    with pytest.raises(ValueError):
        gitwrite.remove_worktree(GIT, repo)


@pytest.fixture
def harness(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    yield h
    h.store.close()


def test_the_switch_gates_every_git_change(harness):
    path = harness.root / "app"
    path.mkdir()
    init(path)
    write(path, "a.txt")
    request = {"path": str(path), "files": ["a.txt"], "message": "telefondan", "head": head(path)[:12]}
    with harness.client() as client, connected(client) as phone:
        for method, params in (("git/commit", request), ("git/worktree_add", {"path": str(path)}),
                               ("git/worktree_remove", {"path": str(path)})):
            assert phone.error(method, **params)["code"] == s.FEATURE_DISABLED
        assert not (path / ".kumanda").exists()
        harness.switch(write=True)
        assert phone.ok("git/commit", **request)["commit"]["subject"] == "telefondan"
        assert phone.error("git/commit", **request)["code"] == s.FILE_CHANGED

        copy = phone.ok("git/worktree_add", path=str(path), name="deneme")
        session = phone.ok("session/new", cwd=copy["path"], agent="claude")
        assert phone.error("git/worktree_remove", path=copy["path"])["code"] == s.GIT_FAILED
        phone.ok("session/close", sessionId=session["sessionId"])
        phone.ok("git/worktree_remove", path=copy["path"])
    assert [r["result"] for r in harness.audit("git/commit")] == ["refused", "ok", "refused"]
