"""The release workflow: image tags, the parts list, the signature, and the
runners and Node the tests and releases use. Each workflow is read as YAML,
so a check is about one job's own steps, not a line anywhere in the file."""

import importlib.util
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
FLOWS = ROOT / ".github" / "workflows"


def _flow(name: str) -> str:
    return (FLOWS / name).read_text(encoding="utf-8")


def _jobs(name: str) -> dict:
    return yaml.safe_load(_flow(name))["jobs"]


def _step(job: dict, name: str) -> dict:
    found = [step for step in job["steps"] if step.get("name") == name]
    assert len(found) == 1, name
    return found[0]


def _step_names(job: dict) -> list[str]:
    return [step.get("name") or step.get("uses", "").split("@")[0] for step in job["steps"]]


def test_a_release_tag_makes_the_release_and_moves_tags_after_signing():
    flow = yaml.safe_load(_flow("release.yml"))
    jobs = flow["jobs"]
    # Only the public repository releases; a tag in a copy does nothing.
    assert jobs["check"]["if"] == "github.repository == 'mrjustinstudio/requestarr'"
    # Every run step is bash with pipefail, so a failing command in a pipe fails it.
    assert flow["defaults"] == {"run": {"shell": "bash"}}
    check = jobs["check"]
    named = _step(check, "Image name, version, and whether it's a full release")["run"]
    # A hyphen in the tag (v1.0.0-rc.1) makes a pre-release, and a version the tag
    # script can't read (1.0.0rc1) stops here.
    assert 'case "$version" in *-*) final=false ;; *) final=true ;; esac' in named
    assert 'if ! python3 .github/scripts/image_tags.py "$version" > /dev/null; then' in named
    # Only a commit on main is released, and a version's image is never rebuilt.
    assert (
        'git merge-base --is-ancestor "${GITHUB_SHA}" FETCH_HEAD'
        in _step(check, "The tagged commit is on main")["run"]
    )
    published = _step(check, "This version has no image yet")["run"]
    assert 'imagetools inspect "${IMAGE}:${VERSION}"' in published and "exit 1" in published
    # Releases queue, so each one moves its tags after the one before it.
    assert flow["concurrency"] == {"group": "${{ github.workflow }}", "cancel-in-progress": False}
    # Image tags have no "v": the git tag name is used only for the GitHub release.
    for line in _flow("release.yml").splitlines():
        if "${IMAGE}:" in line or "image }}:" in line:
            assert "GITHUB_REF_NAME" not in line and "github.ref_name" not in line, line
    # The other tags move in the signing job, after the signature, to that image's digest,
    # and which ones is worked out right then from the GitHub releases there are, so a
    # run done again later can't take a tag back from a newer release.
    manifest = jobs["manifest"]
    names = _step_names(manifest)
    assert (
        names.index("Sign the image")
        < names.index("Whether it's signed")
        < names.index("Move the other tags")
    )
    move = _step(manifest, "Move the other tags")
    assert "if" not in move
    assert (
        'gh release list --repo "$GITHUB_REPOSITORY" --limit 1000 --exclude-drafts --json tagName'
        in move["run"]
    )
    assert 'python3 .github/scripts/image_tags.py "$VERSION" $released' in move["run"]
    assert 'if [ -z "${tags// /}" ]; then' in move["run"]
    assert 'docker buildx imagetools create --tag "${IMAGE}:${tag}" "${IMAGE}@${DIGEST}"' in move["run"]
    assert manifest["outputs"]["tags"] == "${{ steps.move.outputs.tags }}"
    # Nothing else moves a tag, and no job names :latest itself.
    for job_name, job in jobs.items():
        for step in job.get("steps", []):
            text = str(step.get("run", "")) + str(step.get("with", ""))
            assert not re.search(r"\S:latest\b", text), (job_name, step.get("name"))
            if step is not move:
                assert '--tag "${IMAGE}:${tag}"' not in text, (job_name, step.get("name"))
    # Every test runs first, and the GitHub release waits for the signed image.
    assert jobs["test"] == {"name": "Tests", "needs": "check", "uses": "./.github/workflows/test.yml"}
    assert jobs["docker"]["needs"] == ["check", "test"]
    assert jobs["manifest"]["needs"] == ["check", "docker"]
    assert jobs["github-release"]["needs"] == ["check", "manifest"]
    assert jobs["github-release"]["env"]["TAGS"] == "${{ needs.manifest.outputs.tags }}"
    made = _step(jobs["github-release"], "Make the release")["run"]
    assert "flags=(--latest --prerelease=false)" in made
    assert "flags=(--prerelease --latest=false)" in made
    assert "flags=(--latest=false --prerelease=false)" in made
    assert "--notes-file notes.md" in made
    notes = _step(jobs["github-release"], "This version's notes from CHANGELOG.md")["run"]
    assert "' CHANGELOG.md > notes.md" in notes
    # The least each job needs: only the GitHub release writes to the repository, and
    # only the image jobs write packages.
    assert flow["permissions"] == {"contents": "read"}
    for job_name, job in jobs.items():
        if job_name == "test":
            continue
        rights = job["permissions"]
        assert rights["contents"] == ("write" if job_name == "github-release" else "read"), job_name
        assert rights.get("packages") == ("write" if job_name in ("docker", "manifest") else "read"), job_name
        signs = job_name == "manifest"
        assert ("id-token" in rights, "attestations" in rights) == (signs, signs), job_name


def _image_tags():
    script = ROOT / ".github" / "scripts" / "image_tags.py"
    spec = importlib.util.spec_from_file_location("image_tags", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.tags


@pytest.mark.parametrize(
    ("version", "released", "expected"),
    [
        # The first stable, and the first release of all (the git tag keeps its v).
        ("1.0.0", ["v0.9.0", "v1.0.0-beta.1", "v1.0.0"], ["1.0.0", "1.0", "1", "latest", "beta"]),
        ("v0.9.0", ["v0.9.0"], ["0.9.0", "0.9", "0", "latest", "beta"]),
        # A beta moves only :beta.
        ("1.1.0-beta.1", ["v0.9.0", "v1.0.0"], ["1.1.0-beta.1", "beta"]),
        ("1.1.0-beta.10", ["v1.1.0-beta.9", "v1.1.0-beta.2"], ["1.1.0-beta.10", "beta"]),
        # A stable after its own betas takes :beta back.
        ("1.1.0", ["v1.0.0", "v1.1.0-beta.1", "v1.1.0-beta.2"], ["1.1.0", "1.1", "1", "latest", "beta"]),
        # An older fix moves nothing a newer release holds.
        ("0.9.1", ["v0.9.0", "v1.0.0"], ["0.9.1", "0.9", "0"]),
        ("1.0.1", ["v1.0.0", "v1.1.0"], ["1.0.1", "1.0"]),
        ("1.1.1", ["v1.1.0", "v1.2.0-beta.1"], ["1.1.1", "1.1", "1", "latest"]),
        # An old beta after a newer stable leaves :beta where it is.
        ("1.0.0-beta.3", ["v1.0.0"], ["1.0.0-beta.3"]),
        # Tags that aren't versions are ignored.
        ("1.0.0", ["nightly", "v1.0.0"], ["1.0.0", "1.0", "1", "latest", "beta"]),
    ],
)
def test_which_image_tags_a_release_moves(version, released, expected):
    assert _image_tags()(version, released) == expected


def test_a_version_that_isnt_one_is_refused():
    with pytest.raises(ValueError):
        _image_tags()("1.0", [])


def test_a_release_has_a_parts_list_and_a_signature_from_pinned_tools():
    release = _flow("release.yml")
    jobs = _jobs("release.yml")
    # The parts list: Docker's scanner, pinned to one exact image by digest.
    built = jobs["docker"]["steps"][-1]["with"]
    assert re.fullmatch(r"generator=docker/buildkit-syft-scanner:[\d.]+@sha256:[0-9a-f]{64}", built["sbom"])
    assert built["provenance"] == "mode=max"
    # The images the builders run are pinned by digest too: QEMU (arm64) and BuildKit.
    pinned = r"[\w./-]+:[\w.-]+@sha256:[0-9a-f]{64}"
    for job_name, job in jobs.items():
        for step in job.get("steps", []):
            uses = step.get("uses", "")
            if uses.startswith("docker/setup-qemu-action@"):
                assert re.fullmatch(pinned, step["with"]["image"]), job_name
            if uses.startswith("docker/setup-buildx-action@"):
                assert re.fullmatch(f"image={pinned}", step["with"]["driver-opts"]), job_name
    # The signature: GitHub's action pinned to a full commit, signing the image's digest,
    # in the job that holds the right to sign.
    sign = _step(jobs["manifest"], "Sign the image")
    assert re.fullmatch(r"actions/attest-build-provenance@[0-9a-f]{40}", sign["uses"])
    assert sign["with"]["subject-digest"] == "${{ steps.manifest.outputs.digest }}"
    assert sign["with"]["push-to-registry"] is True
    assert jobs["manifest"]["permissions"]["id-token"] == "write"
    assert jobs["manifest"]["permissions"]["attestations"] == "write"
    # Missing: a full release stops there; a pre-release only warns.
    assert sign["continue-on-error"] == "${{ needs.check.outputs.final != 'true' }}"
    # Both files go on the release when they can be read.
    assert "{{ json .SBOM }}" in release and "{{ json .Provenance }}" in release
    assert (
        'for f in "requestarr-${VERSION}-provenance.json" "requestarr-${VERSION}-amd64.spdx.json"'
        ' "requestarr-${VERSION}-arm64.spdx.json"; do' in release
    )
    # Each parts list is one platform's own SPDX document.
    assert "'.[$p].SPDX | select(.spdxVersion != null)'" in release


def test_every_action_is_pinned_to_a_commit():
    # A moved version tag can't change what runs: every outside action is at a
    # full commit, with its version beside it, and comes from GitHub or Docker.
    for name in ("test.yml", "release.yml"):
        for used, note in re.findall(r"uses: (\S+)(.*)", _flow(name)):
            if used.startswith("./"):
                continue
            assert re.search(r"@[0-9a-f]{40}$", used) and re.match(r" # v\d", note), (name, used)
            assert used.split("/")[0] in {"actions", "docker"}, (name, used)


def test_tests_and_releases_run_on_the_same_runner_and_node():
    # A release must never meet a machine the tests didn't: one runner and one exact
    # Node everywhere, apart from test.yml's frontend-newest job, which runs on the
    # newest runner and Node 26 on purpose, so a newer machine shows up there first.
    runners, nodes = set(), set()
    for name in ("test.yml", "security.yml", "release.yml", "quality.yml"):
        if not (FLOWS / name).exists():
            assert name in ("security.yml", "quality.yml"), name
            continue
        text = _flow(name)
        if name == "test.yml":
            newest = text.split("  frontend-newest:\n", 1)[1].split("\n  docker:\n", 1)[0]
            assert "runs-on: ubuntu-latest" in newest and "check-latest: true" in newest
            assert "node-version: '26'" in newest
            # Only in the public repository, and a release (a tag) doesn't wait on it.
            assert (
                "if: ${{ github.repository == 'mrjustinstudio/requestarr'"
                " && !startsWith(github.ref, 'refs/tags/') }}" in newest
            )
            text = text.replace(newest, "")
        runners |= set(re.findall(r"runs-on: (\S+)", text))
        nodes |= set(re.findall(r"node-version: '([^']+)'", text))
    assert runners == {"ubuntu-24.04"}
    assert len(nodes) == 1 and re.fullmatch(r"\d+\.\d+\.\d+", next(iter(nodes))), nodes


def test_changing_a_workflow_or_its_script_runs_the_tests():
    # These tests read the workflows, so a change to them must run the tests.
    test = _flow("test.yml")
    for path in (".github/workflows/release.yml", ".github/scripts/**"):
        assert test.count(f"- '{path}'") == 2, path
