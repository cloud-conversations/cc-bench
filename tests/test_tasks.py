from pathlib import Path

import pytest

from cc_bench.config import ConfigError, load_config
from cc_bench.tasks import TaskError, load_rubric, load_task, task_keys

CONFIG = Path(__file__).parent.parent / "etc" / "config.toml"


def test_committed_config_validates() -> None:
    assert load_config(CONFIG).validate.setup_starts >= 1


def test_rejects_an_unknown_setting(tmp_path: Path) -> None:
    (tmp_path / "etc").mkdir()
    bad = tmp_path / "etc" / "config.toml"
    bad.write_text("retries = 3\n" + CONFIG.read_text())

    with pytest.raises(ConfigError, match="unknown setting retries"):
        load_config(bad)


@pytest.mark.parametrize("key", task_keys(load_config(CONFIG)))
def test_task_and_its_rubric_load(key: str) -> None:
    config = load_config(CONFIG)
    if not (config.root / "tasks" / key / "rubric.toml").is_file() and not (
        config.private_tasks / key
    ).is_dir():
        pytest.skip("test tasks need the cc-bench-tasks checkout")
    task = load_task(key, config)

    assert load_rubric(task, f"/home/cc/{task.name}").checks


def test_rejects_a_rubric_in_both_repos(tmp_path: Path) -> None:
    (tmp_path / "etc").mkdir()
    (tmp_path / "etc" / "config.toml").write_text(CONFIG.read_text())
    public = tmp_path / "tasks" / "demo"
    private = tmp_path.parent / "cc-bench-tasks" / "demo"
    for folder in (public, private):
        folder.mkdir(parents=True)
        (folder / "rubric.toml").write_text("")
        (folder / "setup.sh").write_text("")
    (public / "task.toml").write_text(
        'name = "demo"\nartifact_url = "https://example.org/demo"\n'
        'description = "A demo"\ntime_cap_s = 600\n'
    )

    with pytest.raises(TaskError, match="demo has two rubric.toml files"):
        load_task("demo", load_config(tmp_path / "etc" / "config.toml"))


def test_rejects_two_mounts_at_one_path(tmp_path: Path) -> None:
    (tmp_path / "etc").mkdir()
    bad = tmp_path / "etc" / "config.toml"
    mount = '{ src = "/tmp/a", dst = "/home/agent/a" }'
    bad.write_text(CONFIG.read_text().replace(
        "mounts = [", f"mounts = [\n    {mount},\n    {mount},",
    ))

    with pytest.raises(ConfigError, match="container.mounts has two mounts at /home/agent/a"):
        load_config(bad)
