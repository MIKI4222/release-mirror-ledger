import os
import re
from pathlib import Path
from urllib.request import Request, urlopen

import pytest


CONTRACT = str(Path(__file__).resolve().parents[1] / "contracts" / "release_mirror_ledger.py")


@pytest.mark.skipif(
    os.environ.get("GENLAYER_LIVE_EXAMPLES") != "1",
    reason="enable with GENLAYER_LIVE_EXAMPLES=1 to read GitHub and PyPI",
)
@pytest.mark.parametrize(
    "owner,repo,project,prefix,version,github_sha,pypi_sha,github_size,pypi_size,verdict",
    [
        (
            "python-poetry", "poetry", "poetry", "", "2.3.2",
            "4b64412c61b4de2c7268ffebbde7d564b655a37d29c2cd82bf1b52f15c8066b4",
            "4b64412c61b4de2c7268ffebbde7d564b655a37d29c2cd82bf1b52f15c8066b4",
            287764, 287764, "matched",
        ),
        (
            "oop7", "ytsage", "ytsage", "v", "5.6.5",
            "2ecf3451e4d33bf7e96e43e3f0cfb34a3ec177544ec5b2a1e2289bcc249be48b",
            "31c5590d5e8638f8688d0a86ed8a4b90806e7f99dbf3316868b297b35336fb44",
            395891, 396855, "divergent",
        ),
    ],
)
def test_live_api_evidence(
    direct_vm, direct_deploy, owner, repo, project, prefix, version,
    github_sha, pypi_sha, github_size, pypi_size, verdict,
):
    ledger = direct_deploy(CONTRACT, owner, repo, project, prefix, sdk_version="v0.2.16")
    urls = {
        f"https://api.github.com/repos/{owner}/{repo}/releases/tags/{prefix}{version}": {
            "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
        },
        f"https://pypi.org/pypi/{project}/{version}/json": {"Accept": "application/json"},
    }
    filename = f"{project}-{version}-py3-none-any.whl"

    def fetch_sources():
        direct_vm.clear_mocks()
        for url, headers in urls.items():
            request = Request(url, headers={"User-Agent": "ReleaseMirrorLedger", **headers})
            with urlopen(request, timeout=15) as response:
                body = response.read().decode("utf-8")
                direct_vm.mock_web("^" + re.escape(url) + "$", {
                    "method": "GET", "status": response.status, "body": body,
                })

    fetch_sources()
    assert ledger.observe(version, filename, 0) == 1
    evidence = ledger.get_observation(version, filename, 1)
    assert evidence["verdict"] == verdict
    assert evidence["github_sha256"] == github_sha
    assert evidence["pypi_sha256"] == pypi_sha
    assert evidence["github_size"] == str(github_size)
    assert evidence["pypi_size"] == str(pypi_size)
    assert ledger.is_current_match(version, filename, github_sha, 1, 0) == (verdict == "matched")
    fetch_sources()
    assert direct_vm.run_validator() is True
