"""CI must run PostgreSQL integration tests and must not silently skip regressions."""
import os
import pytest
from test_hosted import hosted_database as hosted_database


def integration_required():
    return os.environ.get("WEALTHLENS_REQUIRE_INTEGRATION") == "1" or os.environ.get("CI") == "true"


def pytest_sessionstart(session):
    if integration_required() and not os.environ.get("WEALTHLENS_TEST_DATABASE_URL"):
        raise pytest.UsageError("WEALTHLENS_TEST_DATABASE_URL is required for CI integration tests.")


def pytest_sessionfinish(session, exitstatus):
    reporter = session.config.pluginmanager.getplugin("terminalreporter")
    if integration_required() and reporter and reporter.stats.get("skipped"):
        reporter.write_sep("!", "Skipped tests are forbidden in required integration mode")
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
