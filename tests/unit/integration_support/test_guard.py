"""
Tests for the guard of the integration tests (QUALITY-S03) in tests/integration/conftest.py, run
as child pytest runs against ports nothing listens on, so that a broken guard finds no database
whose tables it could drop
"""

import os
import subprocess
import sys
from pathlib import Path

_DIRPATH_REPOSITORY = Path(__file__).resolve().parents[3]
# Integration tests the child runs; every test in it uses fresh_db, so the guard runs before the
# first one
_TESTS_GUARDED = "tests/integration/setup/test_main.py"
# Seconds a child run may take, well within the time limit of a unit test, so that a hanging
# child fails its test alone, e.g. one waiting for a Docker host that doesn't answer
_CHILD_TIMEOUT_IN_SECS = 20


def _run_integration_tests(**variables: str) -> subprocess.CompletedProcess:
    """
    Runs integration tests in a child pytest run, with the environment of this process minus
    every QUESTDB_* and EODHD_* variable and the options in PYTEST_ADDOPTS, plus *variables*.

    :param variables: Variables of the case; the guard reads any other it needs from .env
    :return: The finished run, its output captured as text
    """
    environment = {name: value for name, value in os.environ.items()
                   if not name.startswith(("QUESTDB_", "EODHD_")) and name != "PYTEST_ADDOPTS"}
    return subprocess.run([sys.executable, "-m", "pytest", "-m", "integration", "-p", "no:cacheprovider",
                           _TESTS_GUARDED], cwd=_DIRPATH_REPOSITORY, env=environment | variables,
                          capture_output=True, text=True, check=False, timeout=_CHILD_TIMEOUT_IN_SECS)


def test_a_test_instance_that_is_the_application_s_stops_the_run_with_exit_code_3():
    run = _run_integration_tests(QUESTDB_TEST_HOST="127.0.0.1", QUESTDB_TEST_PG_PORT="1",
                                 QUESTDB_TEST_HTTP_PORT="2", QUESTDB_HOST="127.0.0.1",
                                 QUESTDB_PG_PORT="1", QUESTDB_HTTP_PORT="2")
    assert run.returncode == 3, run.stdout
    assert "Refusing to run the integration tests" in run.stdout
    assert " passed" not in run.stdout and " skipped" not in run.stdout

def test_a_test_database_that_does_not_answer_skips_the_integration_tests():
    run = _run_integration_tests(QUESTDB_TEST_HOST="127.0.0.1", QUESTDB_TEST_PG_PORT="1",
                                 QUESTDB_TEST_HTTP_PORT="2", QUESTDB_HOST="127.0.0.1",
                                 QUESTDB_PG_PORT="3", QUESTDB_HTTP_PORT="4")
    assert run.returncode == 0, run.stdout
    assert "Test QuestDB at 127.0.0.1:1 is not reachable" in run.stdout
    summary = run.stdout.strip().splitlines()[-1]
    assert " skipped" in summary and " passed" not in summary and " failed" not in summary
