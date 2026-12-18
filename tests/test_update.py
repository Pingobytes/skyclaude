import subprocess

import pytest

from skyclaude import update


def sh(cwd, *args):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def clones(tmp_path, monkeypatch):
    """A GitHub stand-in, the user's copy, and a second copy that makes new commits."""
    hub, mine, dev = tmp_path / "hub.git", tmp_path / "mine", tmp_path / "dev"
    sh(tmp_path, "git", "init", "--quiet", "--bare", "-b", "main", str(hub))
    sh(tmp_path, "git", "clone", "--quiet", str(hub), str(dev))
    for d in (dev,):
        sh(d, "git", "config", "user.email", "t@example.invalid")
        sh(d, "git", "config", "user.name", "t")
    (dev / "a.txt").write_text("1")
    sh(dev, "git", "add", ".")
    sh(dev, "git", "commit", "--quiet", "-m", "first")
    sh(dev, "git", "push", "--quiet", "origin", "main")
    sh(tmp_path, "git", "clone", "--quiet", str(hub), str(mine))
    monkeypatch.setattr(update, "ROOT", mine)
    monkeypatch.setattr(update, "AUTO", tmp_path / "auto")
    installs = []
    monkeypatch.setattr(update, "install", lambda: installs.append(1))
    return dev, mine, installs


def new_commit(dev, name="b.txt", text="2", message="second"):
    (dev / name).write_text(text)
    sh(dev, "git", "add", ".")
    sh(dev, "git", "commit", "--quiet", "-m", message)
    sh(dev, "git", "push", "--quiet", "origin", "main")


def test_up_to_date(clones):
    assert update.check()["behind"] == 0
    assert update.apply()["updated"] is False


def test_update_fast_forwards(clones):
    dev, mine, installs = clones
    new_commit(dev)
    state = update.check()
    assert state["behind"] == 1 and state["news"] == ["second"]
    result = update.apply()
    assert result["updated"] and (mine / "b.txt").read_text() == "2"
    assert installs == []  # no new packages


def test_new_packages_are_installed(clones):
    dev, mine, installs = clones
    new_commit(dev, "pyproject.toml", "[project]", "new package")
    update.apply()
    assert installs == [1]


def test_local_changes_are_kept(clones):
    dev, mine, installs = clones
    new_commit(dev)
    (mine / "a.txt").write_text("mine")
    with pytest.raises(update.UpdateError, match="changes of its own"):
        update.apply()
    assert (mine / "a.txt").read_text() == "mine" and not (mine / "b.txt").exists()


def test_auto_switch(clones):
    assert update.auto() is False
    assert update.auto(True) is True and update.auto() is True
    assert update.auto(False) is False
