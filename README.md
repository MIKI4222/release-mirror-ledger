# Release Mirror Ledger

An Intelligent Contract that records whether GitHub Releases and PyPI report the same SHA-256 and byte size for a particular wheel or source distribution. CI systems, artifact registries, and other contracts can check a pinned hash against a recent attestation and inspect earlier revisions when the mirrors diverge or PyPI yanks a file.

The contract deploys from a single Python file. Each instance binds one GitHub repository, one PyPI project, and a tag prefix (`v` or an empty string). Anyone can submit an observation for those bindings. Deployment sets the bindings permanently and creates no privileged role.

## Equivalence rule

1. `observe(version, filename, expected_revision)` checks the current revision before making web requests. The contract constructs both API URLs from its bindings and the validated version. The filename selects one exact entry in each response.
2. The leader reads two HTTPS endpoints. GitHub must return a published, stable release under the bound repository and exact tag, with an uploaded asset and a SHA-256 digest. PyPI must return the bound project and exact version, with a digest, byte size, and boolean yank flag for the file.
3. The validator callback passed to `gl.vm.run_nondet_unsafe` independently reads both endpoints. It compares the exact types and values of `(github_sha256, github_size, pypi_sha256, pypi_size, pypi_yanked)`. Hash casing is normalized. Changes to descriptions, asset order, download counters, and other unrelated metadata cannot affect the vote. Two validators observing different digests disagree even when both observations would be labeled `divergent`. A validator agrees with a handled leader error only if its own fetch yields the same contract-defined error.
4. A successful observation updates storage on the deterministic path. An HTTP error, missing or duplicate asset, malformed field, or failed consensus cannot refresh the head or append history.

| Verdict | Rule |
| --- | --- |
| `matched` | Both digests and sizes match and PyPI has `yanked=false`. |
| `divergent` | One or both of the digest and size differ and PyPI has `yanked=false`. |
| `yanked` | PyPI reports `yanked=true`. Both source digests and sizes are still recorded. |

Both kinds of agreement matter. GitHub and PyPI must agree about the file for a `matched` verdict. GenLayer validators must agree about the exact evidence to record **any** verdict, including a mismatch.

## State and interface

The artifact key is `(version, filename)`. The head holds the latest revision and the time of its last successful check. History holds immutable evidence at `(version, filename, revision)` with the transaction time when that revision was first recorded. The first observation creates revision `1`. Evidence changes, including transitions back to earlier values, append a revision. Identical evidence refreshes the head timestamp without growing history. A stale `expected_revision` or an earlier transaction timestamp fails before web access.

| Method | Purpose |
| --- | --- |
| `get_sources()` | Read the bound GitHub repository, canonical PyPI project name, and tag prefix. |
| `get_head(version, filename)` | Read the current revision and last successful check, or zeros before the first observation. |
| `observe(version, filename, expected_revision)` | Fetch both sources through consensus and return the resulting revision. Use `0` for a new artifact. |
| `get_observation(version, filename, revision)` | Read the evidence and verdict for an existing revision. An unknown revision reverts. |
| `is_current_match(version, filename, sha256, revision, min_checked_at)` | Returns `true` if the current revision matches the caller's hash, its verdict is `matched`, and its check timestamp meets the caller's minimum. |

Write and check arguments for revisions and timestamps are `u64`. The dictionary views encode all values as strings. Timestamps are Unix seconds from the GenVM transaction context. Versions use two to four canonical numeric components, each at most six digits. File names are case-sensitive, at most 200 ASCII characters, and must end in `.whl` or `.tar.gz`.

## Run the tests

Run these commands from the project directory with Python 3.12 or newer.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
genvm-lint check contracts/release_mirror_ledger.py
```

The Direct Mode suite mocks web responses and exercises the GenLayer validator independently of the leader. It covers initial attestation, refresh, versioned divergence and recovery, yanked files, stale revisions, timestamp regression, isolation between artifacts, malformed evidence, and failure to refresh after an upstream error. It pins the Direct Mode tooling and its GenVM bundle to versions compatible with the contract's runner. The tooling may download this bundle on the first run.

Set `GENLAYER_LIVE_EXAMPLES=1` before running `python -m pytest -q` to also fetch the two example releases over HTTPS. Those cases feed separately fetched responses to the leader and validator in Direct Mode. They compare the resulting observations with the documented fingerprints and require live access to both APIs. Direct Mode runs locally in Python.

## Try in GenLayer Studio

Open stable GenLayer Studio, load the contract source, and deploy using its four constructor fields. Use test GEN and wait for successful finalization of deployment and writes. Each row below represents a distinct contract instance. The expected outputs were checked against the public APIs on 2026-11-30 and reflect those observations. [Stable GenLayer Studio](https://studio.genlayer.com)

| Constructor arguments in order | First `observe` call | Expected revision 1 |
| --- | --- | --- |
| `python-poetry`, `poetry`, `poetry`, empty string | `2.3.2`, `poetry-2.3.2-py3-none-any.whl`, `0` | `matched`, 287764 bytes in both sources, SHA-256 `4b64412c61b4de2c7268ffebbde7d564b655a37d29c2cd82bf1b52f15c8066b4` |
| `oop7`, `YTSage`, `ytsage`, `v` | `5.6.5`, `ytsage-5.6.5-py3-none-any.whl`, `0` | `divergent`, GitHub 395891 bytes and PyPI 396855 bytes |

Read `get_observation` with revision `1`. For the Poetry instance, call `is_current_match` with the digest above, revision `1`, and `min_checked_at=0` to check the example. In an integration, supply a meaningful freshness threshold and read finalized state.

YTSage SHA-256 from GitHub is `2ecf3451e4d33bf7e96e43e3f0cfb34a3ec177544ec5b2a1e2289bcc249be48b`. PyPI reports `31c5590d5e8638f8688d0a86ed8a4b90806e7f99dbf3316868b297b35336fb44`. The discrepancy describes published metadata for these files.

The public endpoints reproduce the evidence. [Poetry GitHub API](https://api.github.com/repos/python-poetry/poetry/releases/tags/2.3.2), [Poetry PyPI API](https://pypi.org/pypi/poetry/2.3.2/json), [YTSage GitHub API](https://api.github.com/repos/oop7/YTSage/releases/tags/v5.6.5), [YTSage PyPI API](https://pypi.org/pypi/ytsage/5.6.5/json).

## Trust and availability

- The contract attests metadata reported by two publication channels. Consumers still need to hash downloaded bytes and decide which project and repository bindings to trust. Build provenance and code review are separate assurances.
- If both publishers report the same incorrect information, validator agreement can still record it. The two channels can share a maintainer or build pipeline. The deployment binds project and repository names, whose ownership can change upstream.
- A rate limit, missing file, deleted release, absent digest, or non-200 is treated as unsuccessful evidence. Existing history remains readable, and its check timestamp ages until a successful refresh. The API offers no automatic polling.
- Upstream responses can be cached or change during consensus. The recorded timestamp is the transaction time. It provides a freshness policy for accepted observations and does not establish the time the mirrors last changed.

## References

- [GenLayer Equivalence Principle](https://docs.genlayer.com/developers/intelligent-contracts/equivalence-principle), [GenLayer testing](https://docs.genlayer.com/developers/intelligent-contracts/testing), [GenLayer Studio](https://docs.genlayer.com/developers/intelligent-contracts/tools/genlayer-studio)
- [GitHub Releases API](https://docs.github.com/en/rest/releases/releases#get-a-release-by-tag-name), [PyPI release JSON API](https://docs.pypi.org/api/json/#get-a-release)
