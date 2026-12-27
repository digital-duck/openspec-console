import pytest

from openspec_ui.destructive import looks_destructive


@pytest.mark.parametrize("command", [
    "rm -rf src", "cd x && rm a.txt", "/bin/rm a", "ls | xargs rm", "rtk proxy rm a", "git rm -q f", "rmdir d",
    "sudo apt remove x", "find . -name '*.pyc' -delete", "dd if=/dev/zero of=disk", "truncate -s0 log",
    "git reset --hard HEAD~1", "git -C repo clean -fdx", "git restore .", "git checkout -- a.py", "git checkout .",
    "git push --force", "git push -f origin main", "git push origin --delete x", "git push origin :x", "git branch -D x",
    "git stash drop", "sqlite3 a.db 'DELETE FROM runs'", "psql -c \"drop table users\"", "echo 'TRUNCATE TABLE t' | mysql",
    "python -c 'import shutil; shutil.rmtree(\"d\")'", "python - <<'E'\nimport os\nos.remove('x')\nE",
    "node -e 'fs.rmSync(\"d\")'", "docker system prune -af", "kubectl delete pod x", "gh repo delete o/r",
    "terraform destroy -auto-approve",
])
def test_destructive_commands(command):
    assert looks_destructive("Bash", {"command": command})


@pytest.mark.parametrize("command", [
    "pytest -q", "ls -la", "docker run --rm img", "cat rm.txt", "grep -n format a.py", "git status", "git push",
    "git push origin main", "git checkout main", "git checkout -b new", "git commit -m 'update docs'",
    "git log --diff-filter=D", "SELECT * FROM deleted_items", "sed -n 1,9p transform.py", "npm run build",
])
def test_ordinary_commands(command):
    assert looks_destructive("Bash", {"command": command}) is None


def test_other_tools_are_judged_by_name():
    assert looks_destructive("mcp__db__delete_rows", {}) and looks_destructive("mcp__drive__trash_file", {})
    assert looks_destructive("Write", {"file_path": "a", "content": "rm -rf /"}) is None
    assert looks_destructive("Edit", {}) is None


@pytest.mark.parametrize("command", [
    'd=$(mktemp -d)\nrm -rf "$d"',
    'd=$(mktemp -d); cd "$d" && make test; rm -rf "$d"',
    'tmp="$(mktemp -d /tmp/x.XXXX)"; rm -rf "$tmp"/sub "${tmp}"',
    "t=`mktemp`; rm -f $t",
    "rm -rf /tmp/demo-1",
    "rm -rf /var/tmp/demo /tmp/other 2>/dev/null || true",
    'rm -rf "$TMPDIR/demo"',
    "rmdir /tmp/demo",
])
def test_cleaning_up_a_scratch_folder_is_not_destructive(command):
    assert looks_destructive("Bash", {"command": command}) is None


@pytest.mark.parametrize("command", [
    'rm -rf "$d"',                                   # not known to be temp
    'd=$(mktemp -d); d=$HOME; rm -rf "$d"',          # set again
    'd=$(mktemp -d); rm -rf "$d"/..',
    'd=$(mktemp -d); rm -rf "$d"; rm -rf ~/work',
    'd=$(mktemp -d); rm -rf "$d" ~/work',
    "rm -rf /tmp",
    "rm -rf /tmp/",
    "rm -rf /tmp/*",
    "rm -rf /tmp/../home/me",
    "rm -rf /tmp/$X",
    "rm -rf /tmp/x --no-preserve-root",
    "rm /tmp/x; sudo rm /tmp/y",
    "git rm -rf /tmp/x",
    "ls /tmp | xargs rm -rf",
    "rm -rf $(mktemp -d)/../..",
])
def test_anything_beyond_scratch_cleanup_is_still_destructive(command):
    assert looks_destructive("Bash", {"command": command})


@pytest.mark.parametrize("command", [
    "docker rm -f test-db", "docker rm test-db other_1", "docker container rm -f a1b2c3", "docker network rm test-net",
    "docker rm --force db 2>/dev/null || true", "pytest -q; docker rm -f db",
    "rm -rf .pytest_cache", "rm -rf .pytest_cache build dist", "rm -rf src/pkg/__pycache__", "rm -rf ./build/",
    "rm -rf tests/__pycache__ .mypy_cache .ruff_cache .tox htmlcov", "rm -f .coverage", "rm -rf pkg.egg-info",
    "rm -rf tmp/run-1", "pytest && rm -rf .pytest_cache",
])
def test_routine_cleanup_of_a_test_run_is_not_destructive(command):
    assert looks_destructive("Bash", {"command": command}) is None


@pytest.mark.parametrize("command", [
    "docker volume rm data", "docker rm -v db", "docker rm -fv db", "docker rm -f $(docker ps -aq)", "docker rm -f `docker ps -aq`",
    "docker rm -f *", "docker rm -f", "docker image rm img", "docker system prune -f", "docker volume prune",
    "docker exec db rm -rf /var/lib/data", "docker compose down -v", "docker-compose down --volumes", "docker compose down --remove-orphans -v",
    "docker rm -f db; rm -rf ~/work", "docker -H tcp://host rm -f db",
    "rm -rf src", "rm -rf build src", "rm -rf ../build", "rm -rf build/../src", "rm -rf ~/build", "rm -rf /home/me/build",
    "rm -rf /build", "rm -rf build/*", "rm -rf $HOME/build", "rm -rf $(pwd)/build", "rm -rf .git", "rm -rf node_modules",
    "cd /home/me/other && rm -rf build", "cd .. && rm -rf .pytest_cache", "(cd x; rm -rf build)", "pushd ~/x; rm -rf dist",
    "git rm -rf build", "sudo rm -rf build", "rm -rf build --no-preserve-root", "ls build | xargs rm -rf",
    "rm -rf mybuild", "rm -rf builds", "rm -rf .pytest_cache_x",
])
def test_cleanup_that_could_reach_further_still_waits(command):
    assert looks_destructive("Bash", {"command": command})


@pytest.mark.parametrize("command", [
    "docker compose down", "docker compose up -d", "docker run --rm img", "docker ps -a", "docker logs db", "docker compose down --remove-orphans",
])
def test_ordinary_docker_commands_are_not_destructive(command):
    assert looks_destructive("Bash", {"command": command}) is None


@pytest.mark.parametrize("command", [
    "find / -name x | xargs rm -rf build", "ls | xargs -n1 rm -rf /tmp/x", "ls | xargs \\\n rm -rf build",
    "docker ps -aq | xargs docker rm -f dummy", "find . -exec rm -rf build {} +",
    "docker exec db rm -rf build", "docker exec db rm -rf /tmp/x", "kubectl exec p -- rm -rf build",
    "ssh prod rm -rf build", "ssh prod 'true; rm -rf build; ls'", "ssh prod <<E\nrm -rf build\nE",
    "git -C x rm -r build", "git --no-pager rm -r build", "DOCKER_HOST=tcp://prod docker rm -f db"])
def test_an_rm_run_by_another_command_still_waits(command):
    assert looks_destructive("Bash", {"command": command})


@pytest.mark.parametrize("command", [
    "docker exec db pg_isready; pytest -q; docker rm -f db; rm -rf build", "if true; then rm -rf build; fi",
    "for i in 1 2; do rm -rf /tmp/x; done", "/bin/rm -rf build", "pytest || true && rm -rf .pytest_cache"])
def test_a_cleanup_that_is_its_own_command_runs(command):
    assert looks_destructive("Bash", {"command": command}) is None
