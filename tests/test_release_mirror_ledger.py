import json
import re
from pathlib import Path

import pytest


CONTRACT = str(Path(__file__).resolve().parents[1] / "contracts" / "release_mirror_ledger.py")
VERSION = "1.2.3"
WHEEL = "sample_pkg-1.2.3-py3-none-any.whl"
SDIST = "sample_pkg-1.2.3.tar.gz"
SHA_A = "a1" * 32
SHA_B = "b2" * 32
SIZE = 1200
GITHUB_RELEASE = "https://api.github.com/repos/example/repo/releases"
GITHUB_URL = GITHUB_RELEASE + "/tags/v1.2.3"
PYPI_URL = "https://pypi.org/pypi/sample-pkg/1.2.3/json"
INITIAL_TIME = "2026-11-30T08:00:00+00:00"
INITIAL_UNIX = 1796025600


@pytest.fixture
def ledger(direct_vm, direct_deploy):
    direct_vm.warp(INITIAL_TIME)
    return direct_deploy(CONTRACT, "Example", "Repo", "Sample_Pkg", "v", sdk_version="v0.2.16")


def github_data(filename=WHEEL, sha=SHA_A, size=SIZE):
    return {
        "id": 31,
        "url": "https://api.github.com/repos/Example/Repo/releases/31",
        "tag_name": "v1.2.3",
        "draft": False,
        "prerelease": False,
        "assets": [{"name": filename, "size": size, "digest": f"sha256:{sha}", "state": "uploaded"}],
    }


def pypi_data(filename=WHEEL, sha=SHA_A, size=SIZE, yanked=False):
    return {
        "info": {"name": "Sample.Pkg", "version": VERSION},
        "urls": [{"filename": filename, "size": size, "digests": {"sha256": sha}, "yanked": yanked}],
    }


def mock_response(vm, url, body, status=200):
    vm.mock_web(
        "^" + re.escape(url) + "$",
        {"method": "GET", "status": status, "body": body if isinstance(body, str) else json.dumps(body)},
    )


def mock_sources(vm, github=None, pypi=None):
    vm.clear_mocks()
    mock_response(vm, GITHUB_URL, github_data() if github is None else github)
    mock_response(vm, PYPI_URL, pypi_data() if pypi is None else pypi)


def test_bindings_and_empty_head(ledger, direct_vm):
    assert ledger.get_sources() == {"github_repo": "example/repo", "pypi_project": "sample-pkg", "tag_prefix": "v"}
    assert ledger.get_head(VERSION, WHEEL) == {"revision": "0", "last_checked_at": "0"}
    assert not ledger.is_current_match(VERSION, WHEEL, SHA_A, 0, 0)
    with direct_vm.expect_revert("Unknown observation"):
        ledger.get_observation(VERSION, WHEEL, 1)


def test_match_refreshes_freshness_without_rewriting_history(ledger, direct_vm, direct_bob):
    mock_sources(direct_vm, github=github_data(sha=SHA_A.upper()))
    assert ledger.observe(VERSION, WHEEL, 0) == 1
    first = ledger.get_observation(VERSION, WHEEL, 1)
    assert first == {
        "github_sha256": SHA_A,
        "github_size": str(SIZE),
        "pypi_sha256": SHA_A,
        "pypi_size": str(SIZE),
        "pypi_yanked": "false",
        "first_checked_at": str(INITIAL_UNIX),
        "verdict": "matched",
    }
    assert ledger.is_current_match(VERSION, WHEEL, SHA_A.upper(), 1, INITIAL_UNIX)
    assert not ledger.is_current_match(VERSION, WHEEL, SHA_B, 1, INITIAL_UNIX)
    assert not ledger.is_current_match(VERSION, WHEEL, SHA_A, 1, INITIAL_UNIX + 1)

    direct_vm.sender = direct_bob
    direct_vm.warp("2026-11-30T08:00:10+00:00")
    assert ledger.observe(VERSION, WHEEL, 1) == 1
    assert ledger.get_head(VERSION, WHEEL) == {"revision": "1", "last_checked_at": str(INITIAL_UNIX + 10)}
    assert ledger.is_current_match(VERSION, WHEEL, SHA_A, 1, INITIAL_UNIX + 10)
    assert ledger.get_observation(VERSION, WHEEL, 1) == first
    with direct_vm.expect_revert("Unknown observation"):
        ledger.get_observation(VERSION, WHEEL, 2)


def test_divergence_yank_and_recovery_preserve_all_revisions(ledger, direct_vm):
    mock_sources(direct_vm)
    assert ledger.observe(VERSION, WHEEL, 0) == 1
    mock_sources(direct_vm, pypi=pypi_data(sha=SHA_B))
    assert ledger.observe(VERSION, WHEEL, 1) == 2
    assert not ledger.is_current_match(VERSION, WHEEL, SHA_A, 2, 0)

    mock_sources(direct_vm, pypi=pypi_data(sha=SHA_B, yanked=True))
    assert ledger.observe(VERSION, WHEEL, 2) == 3
    assert not ledger.is_current_match(VERSION, WHEEL, SHA_A, 3, 0)

    mock_sources(direct_vm)
    assert ledger.observe(VERSION, WHEEL, 3) == 4
    assert not ledger.is_current_match(VERSION, WHEEL, SHA_A, 1, 0)
    assert ledger.is_current_match(VERSION, WHEEL, SHA_A, 4, 0)
    assert [ledger.get_observation(VERSION, WHEEL, i)["verdict"] for i in range(1, 5)] == [
        "matched", "divergent", "yanked", "matched"
    ]


def test_same_hash_with_different_sizes_is_divergent(ledger, direct_vm):
    mock_sources(direct_vm, pypi=pypi_data(size=SIZE + 1))
    assert ledger.observe(VERSION, WHEEL, 0) == 1
    assert ledger.get_observation(VERSION, WHEEL, 1)["verdict"] == "divergent"


def test_artifacts_have_separate_histories(ledger, direct_vm):
    mock_sources(direct_vm)
    ledger.observe(VERSION, WHEEL, 0)
    mock_sources(direct_vm, github_data(SDIST, SHA_B), pypi_data(SDIST, SHA_B))
    assert ledger.observe(VERSION, SDIST, 0) == 1
    assert ledger.is_current_match(VERSION, WHEEL, SHA_A, 1, 0)
    assert ledger.is_current_match(VERSION, SDIST, SHA_B, 1, 0)


def test_stale_revision_and_backdated_transaction_are_rejected_before_web_access(ledger, direct_vm):
    mock_sources(direct_vm)
    ledger.observe(VERSION, WHEEL, 0)
    direct_vm.clear_mocks()
    with direct_vm.expect_revert("Stale revision"):
        ledger.observe(VERSION, WHEEL, 0)
    direct_vm.warp("2026-11-30T07:59:59+00:00")
    with direct_vm.expect_revert("predates the current head"):
        ledger.observe(VERSION, WHEEL, 1)
    assert ledger.get_head(VERSION, WHEEL)["revision"] == "1"


def test_unavailable_source_does_not_refresh_or_create_history(ledger, direct_vm):
    mock_sources(direct_vm)
    ledger.observe(VERSION, WHEEL, 0)
    direct_vm.warp("2026-11-30T08:00:15+00:00")
    direct_vm.clear_mocks()
    mock_response(direct_vm, GITHUB_URL, github_data())
    mock_response(direct_vm, PYPI_URL, {"detail": "unavailable"}, status=503)
    with direct_vm.expect_revert("PyPI: expected HTTP 200"):
        ledger.observe(VERSION, WHEEL, 1)
    assert ledger.get_head(VERSION, WHEEL) == {"revision": "1", "last_checked_at": str(INITIAL_UNIX)}
    assert not ledger.is_current_match(VERSION, WHEEL, SHA_A, 1, INITIAL_UNIX + 15)


@pytest.mark.parametrize("bad_response, error", [
    ("not JSON", "invalid JSON"),
    ([], "expected a JSON object"),
    ({**github_data(), "tag_name": "v9.9.9"}, "unexpected repository, tag or release state"),
    ({**github_data(), "url": GITHUB_RELEASE.replace("example/repo", "different/repo") + "/31"},
     "unexpected repository, tag or release state"),
    ({**github_data(), "draft": True}, "unexpected repository, tag or release state"),
    ({**github_data(), "prerelease": True}, "unexpected repository, tag or release state"),
    ({**github_data(), "assets": github_data()["assets"] * 2}, "expected one exact filename match"),
    (github_data(sha="z" * 64), "missing or invalid SHA-256"),
    (github_data(size=True), "invalid artifact size"),
])
def test_invalid_github_evidence_does_not_create_history(ledger, direct_vm, bad_response, error):
    mock_response(direct_vm, GITHUB_URL, bad_response)
    with direct_vm.expect_revert(error):
        ledger.observe(VERSION, WHEEL, 0)
    assert ledger.get_head(VERSION, WHEEL)["revision"] == "0"


@pytest.mark.parametrize("bad_response, error", [
    ({**pypi_data(), "info": {"name": "other", "version": VERSION}}, "unexpected project or version"),
    (pypi_data(filename=WHEEL.upper()), "expected one exact filename match"),
    (pypi_data(yanked="false"), "missing yank status or digest metadata"),
    (pypi_data(size=1 << 64), "invalid artifact size"),
])
def test_invalid_pypi_evidence_does_not_create_history(ledger, direct_vm, bad_response, error):
    mock_sources(direct_vm, pypi=bad_response)
    with direct_vm.expect_revert(error):
        ledger.observe(VERSION, WHEEL, 0)
    assert ledger.get_head(VERSION, WHEEL)["revision"] == "0"


@pytest.mark.parametrize("version, filename", [("1.02.3", WHEEL), ("1.2.3rc1", WHEEL), (VERSION, "../file.whl")])
def test_rejects_unsupported_input_before_web_access(ledger, direct_vm, version, filename):
    with direct_vm.expect_revert():
        ledger.observe(version, filename, 0)


def test_validator_ignores_unrelated_metadata_but_rejects_changed_evidence(ledger, direct_vm):
    mock_sources(direct_vm)
    ledger.observe(VERSION, WHEEL, 0)

    github = github_data(sha=SHA_A.upper())
    github["body"] = "Edited release note"
    github["assets"].insert(0, {"name": "checksums.txt", "download_count": 500})
    github["assets"][1]["download_count"] = 42
    mock_sources(direct_vm, github=github)
    assert direct_vm.run_validator() is True

    mock_sources(direct_vm, pypi=pypi_data(sha=SHA_B))
    assert direct_vm.run_validator() is False
    mock_sources(direct_vm, pypi=pypi_data(yanked=True))
    assert direct_vm.run_validator() is False


def test_two_distinct_divergences_are_not_equivalent(ledger, direct_vm):
    mock_sources(direct_vm, pypi=pypi_data(sha=SHA_B))
    ledger.observe(VERSION, WHEEL, 0)
    mock_sources(direct_vm, pypi=pypi_data(sha="c3" * 32))
    assert direct_vm.run_validator() is False


def test_validator_rejects_wrong_types_and_arity_in_leader_calldata(ledger, direct_vm):
    mock_sources(direct_vm)
    ledger.observe(VERSION, WHEEL, 0)
    assert direct_vm.run_validator(leader_result=[SHA_A, SIZE, SHA_A, SIZE, False]) is True
    assert direct_vm.run_validator(leader_result=[SHA_A, SIZE, SHA_A, SIZE, 0]) is False
    assert direct_vm.run_validator(leader_result=[SHA_A, SIZE, SHA_A, SIZE, False, "extra"]) is False


def test_validator_requires_matching_source_errors(ledger, direct_vm):
    mock_sources(direct_vm)
    ledger.observe(VERSION, WHEEL, 0)
    error = ValueError("PyPI: expected HTTP 200")
    assert direct_vm.run_validator(leader_error=error) is False

    direct_vm.clear_mocks()
    mock_response(direct_vm, GITHUB_URL, github_data())
    mock_response(direct_vm, PYPI_URL, {}, status=429)
    assert direct_vm.run_validator() is False
    assert direct_vm.run_validator(leader_error=error) is True
    assert direct_vm.run_validator(leader_error=ValueError("GitHub: expected HTTP 200")) is False
