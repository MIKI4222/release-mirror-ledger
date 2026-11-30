# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }

"""A versioned record of package metadata observed on GitHub Releases and PyPI."""

import datetime
import json
import re
from dataclasses import dataclass
from typing import Any

from genlayer import TreeMap, allow_storage, gl, u64


GITHUB_API = "https://api.github.com"
PYPI_API = "https://pypi.org/pypi"
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_U64 = (1 << 64) - 1
SHA256 = r"[0-9a-fA-F]{64}"


@allow_storage
@dataclass
class Observation:
    github_sha256: str
    github_size: u64
    pypi_sha256: str
    pypi_size: u64
    pypi_yanked: bool
    first_checked_at: u64

    def evidence(self) -> tuple[str, int, str, int, bool]:
        return (
            self.github_sha256,
            int(self.github_size),
            self.pypi_sha256,
            int(self.pypi_size),
            self.pypi_yanked,
        )

    def verdict(self) -> str:
        if self.pypi_yanked:
            return "yanked"
        if self.github_sha256 != self.pypi_sha256 or self.github_size != self.pypi_size:
            return "divergent"
        return "matched"


@allow_storage
@dataclass
class Head:
    revision: u64
    last_checked_at: u64


def _normalized_project(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _artifact_key(version: str, filename: str) -> str:
    if not re.fullmatch(r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){1,3}", version):
        raise gl.vm.UserError("Expected a final numeric version with 2 to 4 components")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}", filename):
        raise gl.vm.UserError("Invalid distribution filename")
    if not filename.endswith((".whl", ".tar.gz")):
        raise gl.vm.UserError("Expected a wheel or .tar.gz distribution")
    return f"{version}/{filename}"


def _revision_key(key: str, revision: u64) -> str:
    return f"{key}/{revision}"


def _get_json(url: str, source: str, headers: dict[str, str | bytes]) -> dict[str, Any]:
    response = gl.nondet.web.get(url, headers=headers)
    if response.status != 200:
        raise gl.vm.UserError(f"{source}: expected HTTP 200")
    body = response.body
    if body is None or len(body) > MAX_JSON_BYTES:
        raise gl.vm.UserError(f"{source}: missing or oversized response")
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        raise gl.vm.UserError(f"{source}: invalid JSON") from None
    if not isinstance(data, dict):
        raise gl.vm.UserError(f"{source}: expected a JSON object")
    return data


def _find_file(entries: Any, field: str, filename: str, source: str) -> dict[str, Any]:
    if not isinstance(entries, list) or any(not isinstance(item, dict) for item in entries):
        raise gl.vm.UserError(f"{source}: invalid file list")
    matches = [item for item in entries if item.get(field) == filename]
    if len(matches) != 1:
        raise gl.vm.UserError(f"{source}: expected one exact filename match")
    return matches[0]


def _digest_and_size(digest: Any, size: Any, source: str) -> tuple[str, int]:
    if not isinstance(digest, str) or not re.fullmatch(SHA256, digest):
        raise gl.vm.UserError(f"{source}: missing or invalid SHA-256")
    if type(size) is not int or not 0 < size <= MAX_U64:
        raise gl.vm.UserError(f"{source}: invalid artifact size")
    return digest.lower(), size


def _observe_github(repo: str, tag: str, filename: str) -> tuple[str, int]:
    release_url = f"{GITHUB_API}/repos/{repo}/releases"
    release = _get_json(
        f"{release_url}/tags/{tag}",
        "GitHub",
        {
            "Accept": "application/vnd.github+json",
            "User-Agent": "ReleaseMirrorLedger",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    release_id = release.get("id")
    canonical_url = release.get("url")
    if (
        type(release_id) is not int
        or release_id <= 0
        or not isinstance(canonical_url, str)
        or canonical_url.lower() != f"{release_url}/{release_id}"
        or release.get("tag_name") != tag
        or release.get("draft") is not False
        or release.get("prerelease") is not False
    ):
        raise gl.vm.UserError("GitHub: unexpected repository, tag or release state")

    asset = _find_file(release.get("assets"), "name", filename, "GitHub")
    digest = asset.get("digest")
    if (
        asset.get("state") != "uploaded"
        or not isinstance(digest, str)
        or not digest.startswith("sha256:")
    ):
        raise gl.vm.UserError("GitHub: expected an uploaded asset with a SHA-256 digest")
    return _digest_and_size(digest[7:], asset.get("size"), "GitHub")


def _observe_pypi(project: str, version: str, filename: str) -> tuple[str, int, bool]:
    release = _get_json(
        f"{PYPI_API}/{project}/{version}/json", "PyPI", {"Accept": "application/json"}
    )
    info = release.get("info")
    if not isinstance(info, dict):
        raise gl.vm.UserError("PyPI: missing project metadata")
    name = info.get("name")
    if (
        not isinstance(name, str)
        or _normalized_project(name) != project
        or info.get("version") != version
    ):
        raise gl.vm.UserError("PyPI: unexpected project or version")

    file = _find_file(release.get("urls"), "filename", filename, "PyPI")
    yanked = file.get("yanked")
    digests = file.get("digests")
    if type(yanked) is not bool or not isinstance(digests, dict):
        raise gl.vm.UserError("PyPI: missing yank status or digest metadata")
    sha256, size = _digest_and_size(digests.get("sha256"), file.get("size"), "PyPI")
    return sha256, size, yanked


class ReleaseMirrorLedger(gl.Contract):
    github_repo: str
    pypi_project: str
    tag_prefix: str
    heads: TreeMap[str, Head]
    history: TreeMap[str, Observation]

    def __init__(self, github_owner: str, github_repo: str, pypi_project: str, tag_prefix: str):
        if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?", github_owner):
            raise gl.vm.UserError("Invalid GitHub owner")
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,99}", github_repo):
            raise gl.vm.UserError("Invalid GitHub repository")
        if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,98}[A-Za-z0-9])?", pypi_project):
            raise gl.vm.UserError("Invalid PyPI project")
        if tag_prefix not in ("", "v"):
            raise gl.vm.UserError("Tag prefix must be empty or v")
        self.github_repo = f"{github_owner}/{github_repo}".lower()
        self.pypi_project = _normalized_project(pypi_project)
        self.tag_prefix = tag_prefix

    @gl.public.write
    def observe(self, version: str, filename: str, expected_revision: u64) -> u64:
        """Refresh the head and append a revision only when canonical evidence changes."""
        key = _artifact_key(version, filename)
        head = self.heads.get(key)
        revision = head.revision if head is not None else u64(0)
        if revision != expected_revision:
            raise gl.vm.UserError("Stale revision")
        checked_at = u64(int(datetime.datetime.now(datetime.timezone.utc).timestamp()))
        if head is not None and checked_at < head.last_checked_at:
            raise gl.vm.UserError("Observation transaction predates the current head")

        repo, project, tag = self.github_repo, self.pypi_project, self.tag_prefix + version

        def collect() -> tuple[str, int, str, int, bool]:
            github_sha, github_size = _observe_github(repo, tag, filename)
            pypi_sha, pypi_size, yanked = _observe_pypi(project, version, filename)
            return github_sha, github_size, pypi_sha, pypi_size, yanked

        def validate(leader_result: gl.vm.Result) -> bool:
            try:
                local = collect()
            except gl.vm.UserError as error:
                return isinstance(leader_result, gl.vm.UserError) and leader_result.message == error.message

            if not isinstance(leader_result, gl.vm.Return):
                return False
            proposed = leader_result.calldata
            # Calldata decodes sequences as lists. Check scalar types as well as values.
            return (
                isinstance(proposed, (list, tuple))
                and len(proposed) == len(local)
                and all(
                    type(value) is type(expected) and value == expected
                    for value, expected in zip(proposed, local)
                )
            )

        github_sha, github_size, pypi_sha, pypi_size, yanked = gl.vm.run_nondet_unsafe(collect, validate)
        observation = Observation(github_sha, u64(github_size), pypi_sha, u64(pypi_size), yanked, checked_at)

        if head is not None:
            latest = self.history[_revision_key(key, revision)]
            if latest.evidence() == observation.evidence():
                head.last_checked_at = checked_at
                return revision

        if revision == MAX_U64:
            raise gl.vm.UserError("Revision limit reached")
        next_revision = u64(revision + 1)
        self.history[_revision_key(key, next_revision)] = observation
        self.heads[key] = Head(next_revision, checked_at)
        return next_revision

    @gl.public.view
    def get_sources(self) -> dict[str, str]:
        return {
            "github_repo": self.github_repo,
            "pypi_project": self.pypi_project,
            "tag_prefix": self.tag_prefix,
        }

    @gl.public.view
    def get_head(self, version: str, filename: str) -> dict[str, str]:
        head = self.heads.get(_artifact_key(version, filename))
        if head is None:
            return {"revision": "0", "last_checked_at": "0"}
        return {"revision": str(head.revision), "last_checked_at": str(head.last_checked_at)}

    @gl.public.view
    def get_observation(self, version: str, filename: str, revision: u64) -> dict[str, str]:
        observation = self.history.get(_revision_key(_artifact_key(version, filename), revision))
        if observation is None:
            raise gl.vm.UserError("Unknown observation")
        return {
            "github_sha256": observation.github_sha256,
            "github_size": str(observation.github_size),
            "pypi_sha256": observation.pypi_sha256,
            "pypi_size": str(observation.pypi_size),
            "pypi_yanked": "true" if observation.pypi_yanked else "false",
            "first_checked_at": str(observation.first_checked_at),
            "verdict": observation.verdict(),
        }

    @gl.public.view
    def is_current_match(
        self, version: str, filename: str, sha256: str, revision: u64, min_checked_at: u64
    ) -> bool:
        key = _artifact_key(version, filename)
        if not re.fullmatch(SHA256, sha256):
            raise gl.vm.UserError("Invalid expected SHA-256")
        head = self.heads.get(key)
        if head is None or head.revision != revision or head.last_checked_at < min_checked_at:
            return False
        observation = self.history[_revision_key(key, revision)]
        return observation.verdict() == "matched" and observation.github_sha256 == sha256.lower()
