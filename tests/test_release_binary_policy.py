"""What a policy's release binaries compile to, and what policy.lock records.

Each test copies the bundled policy and edits it as a team would: a second
release binary with a choice between two of its hooks, or a stale
policy.lock. policy.lock is written as gateseal policy lock writes it, so
loading the policy needs no upstream.
"""

import hashlib
import json
import shlex
import shutil
from dataclasses import replace

import pytest
from archives import tar_gz, zipped
from conftest import BUNDLED_TOOLS, PIN
from gateseal.diagnostics import GatesealError
from gateseal.lock import compile_lock, compile_outputs
from gateseal.manifest import BundledSource, parse_manifest, render, resolve
from gateseal.policy import bundled_root, load_bundled_policy, load_policy_tree
from gateseal.tools import built_in_tools
from gateseal.tools.model import Catalog, ToolUse
from gateseal.validation import canonical

CATALOG = Catalog("1.9.0", {"1.9.0": {}}, {})
USE = ToolUse("secrets", (), None)

GITLEAKS = """\
kind = "release-binary"
stages = ["commit", "run", "ci"]
scope = "files"

[source]
repository = "https://github.com/gitleaks/gitleaks"
tag = "v{version}"
archive = "gitleaks_{version}_{platform}.tar.gz"
checksums = "gitleaks_{version}_checksums.txt"

[source.platforms]
linux-x64 = "linux_x64"

[configuration]
format = "toml"

[executable]
name = "gitleaks"

[hooks.gitleaks]
name = "Detect secrets with Gitleaks"
args = ["dir", "--config", "{configuration}"]
output = "concise"

[hooks.gitleaks-deep]
name = "Detect encoded secrets with Gitleaks"
args = ["dir", "--config", "{configuration}", "--max-decode-depth", "3"]
output = "concise"
"""

GITLEAKS_URL = (
    "https://github.com/gitleaks/gitleaks/releases/download/v8.30.0/"
    "gitleaks_8.30.0_linux_x64.tar.gz"
)
GITLEAKS_SHA = "1" * 64
BETTERLEAKS = "https://github.com/betterleaks/betterleaks/releases/download/v1.9.0/"
MISE = ["mise", "--no-config", "exec", "--deny-env"]
BETTERLEAKS_PIN = BUNDLED_TOOLS["betterleaks"].pin


def bundled_archives():
    """Return the bundled policy.lock's archives of the Betterleaks pin by platform."""
    lock = json.loads((bundled_root() / "policy.lock").read_bytes())
    return lock["components"]["betterleaks"]["versions"][BETTERLEAKS_PIN]["platforms"]


def copied(tmp_path):
    root = tmp_path / "policy"
    shutil.copytree(bundled_root(), root, ignore=shutil.ignore_patterns("*.md"))
    return root


def edit(path, *replacements):
    text = path.read_text()
    for old, new in replacements:
        assert old in text, old
        text = text.replace(old, new, 1)
    path.write_text(text)


def edit_lock(root, change):
    lock = json.loads((root / "policy.lock").read_bytes())
    change(lock["components"])
    (root / "policy.lock").write_bytes(canonical(lock))


def with_gitleaks(tmp_path):
    """Return the bundled policy whose secrets also runs a team Gitleaks.

    Its choice deep_scan picks one of Gitleaks's two hooks.
    """
    root = copied(tmp_path)
    (root / "tools").mkdir()
    (root / "tools/gitleaks.toml").write_text(GITLEAKS)
    (root / "rules/gitleaks.toml").write_text('title = "Team rules"\n')
    with (root / "policy.toml").open("a") as policy:
        policy.write(
            "\n[capabilities.secrets.tools.gitleaks]\n"
            'configuration = "rules/gitleaks.toml"\npin = "8.30.0"\n'
            'reviewed = ["8.30.0"]\n'
            "\n[capabilities.secrets.alternatives]\n"
            'deep_scan = ["gitleaks", "gitleaks-deep"]\n'
            '\n[capabilities.secrets.choices]\ndeep_scan = "gitleaks"\n'
        )
    archive = {"executable": "gitleaks", "sha256": GITLEAKS_SHA, "url": GITLEAKS_URL}
    edit_lock(
        root,
        lambda components: components.update(
            gitleaks={"versions": {"8.30.0": {"platforms": {"linux-x64": archive}}}}
        ),
    )
    return load_policy_tree(root)


def compiled(policy, capabilities, extra=""):
    """Return the Lock and the outputs that configure compiles for capabilities."""
    source = BundledSource(policy.release)
    manifest = render(capabilities, source) + extra.encode()
    selection = resolve(parse_manifest(manifest), policy)
    lock = compile_lock(manifest, source, policy, PIN, selection)
    return lock, compile_outputs(selection, PIN, source)


def entries(outputs):
    """Return each hook's entry in the native configuration, split into words."""
    repositories = json.loads(outputs[".pre-commit-config.yaml"])["repos"]
    return {
        hook["id"]: shlex.split(hook["entry"])
        for repository in repositories
        if repository["repo"] == "local"
        for hook in repository["hooks"]
    }


def request(name, options, version):
    """Return mise's request: the tool name ends in a digest of the archives."""
    digest = hashlib.sha256(options.encode()).hexdigest()[:12]
    return f"http:{name}-{digest}[{options}]@{version}"


def test_a_hook_starts_its_release_binary_through_mise_with_every_archive(tmp_path):
    _, outputs = compiled(with_gitleaks(tmp_path), ("hygiene", "secrets"))
    assert ".gateseal/mise.toml" not in outputs
    found = entries(outputs)
    [local] = [
        repository
        for repository in json.loads(outputs[".pre-commit-config.yaml"])["repos"]
        if repository["repo"] == "local" and repository["hooks"][0]["id"] == "gitleaks"
    ]
    assert [(hook["language"], hook["require_serial"]) for hook in local["hooks"]] == [
        ("unsupported", True)
    ]
    archives = bundled_archives()
    arm, linux = archives["linux-arm64"], archives["linux-x64"]
    macos, windows = archives["macos-arm64"], archives["windows-x64"]
    betterleaks = request(
        "betterleaks",
        f"platforms_linux_arm64_url={arm['url']},"
        f"platforms_linux_arm64_checksum=sha256:{arm['sha256']},"
        f"platforms_linux_x64_url={linux['url']},"
        f"platforms_linux_x64_checksum=sha256:{linux['sha256']},"
        f"platforms_macos_arm64_url={macos['url']},"
        f"platforms_macos_arm64_checksum=sha256:{macos['sha256']},"
        f"platforms_windows_x64_url={windows['url']},"
        f"platforms_windows_x64_checksum=sha256:{windows['sha256']}",
        BETTERLEAKS_PIN,
    )
    assert found["betterleaks"][:7] == [*MISE, betterleaks, "--", "betterleaks"]
    gitleaks = request(
        "gitleaks",
        f"platforms_linux_x64_url={GITLEAKS_URL},"
        f"platforms_linux_x64_checksum=sha256:{GITLEAKS_SHA}",
        "8.30.0",
    )
    arguments = ["dir", "--config", ".gateseal/gitleaks.toml"]
    assert found["gitleaks"] == [*MISE, gitleaks, "--", "gitleaks", *arguments]


def test_requests_share_a_mise_install_only_when_their_archives_are_equal():
    """mise installs a tool name and version once and never reads the options again."""
    tool = load_bundled_policy().tools["betterleaks"]
    platform, archive = next(iter(tool.release.platforms.items()))
    mirror = replace(archive, url=archive.url.replace("github.com", "mirror.example"))
    mirrored = replace(
        tool.release, platforms={**tool.release.platforms, platform: mirror}
    )
    other = replace(tool, versions={**tool.versions, tool.version: mirrored})
    installed = [t.mise_request.split("[")[0] for t in (tool, replace(tool), other)]
    assert installed[0] == installed[1] != installed[2]
    assert all(name.startswith("http:betterleaks-") for name in installed)


@pytest.mark.parametrize(
    "chosen,arguments",
    [
        ("gitleaks", []),
        ("gitleaks-deep", ["--max-decode-depth", "3"]),
    ],
)
def test_a_choice_between_two_hooks_of_a_release_binary_runs_one(
    tmp_path, chosen, arguments
):
    choice = f'\n[choices.secrets]\ndeep_scan = "{chosen}"\n'
    lock, outputs = compiled(with_gitleaks(tmp_path), ("hygiene", "secrets"), choice)
    found = {name: entry for name, entry in entries(outputs).items() if "gitl" in name}
    assert list(found) == [chosen]
    assert found[chosen][6:] == [
        "gitleaks",
        "dir",
        "--config",
        ".gateseal/gitleaks.toml",
        *arguments,
    ]
    assert lock["native_artifacts"]["gitleaks"]["version"] == "8.30.0"


def with_betterleaks_platforms(tmp_path, change):
    """Return the bundled policy's copy with Betterleaks 1.9.0's records changed."""
    root = copied(tmp_path)

    def edit_platforms(components):
        change(components["betterleaks"]["versions"]["1.9.0"]["platforms"])

    edit_lock(root, edit_platforms)
    return root


@pytest.mark.parametrize(
    "change,recorded",
    [
        (lambda platforms: platforms.clear(), "no platform"),
        (
            lambda platforms: platforms.update(plan9=platforms["linux-x64"]),
            "linux-arm64, linux-x64, macos-arm64, plan9, windows-x64",
        ),
    ],
    ids=["none", "unknown platform"],
)
def test_a_record_of_no_platform_or_another_one_is_stale(tmp_path, change, recorded):
    with pytest.raises(GatesealError) as failure:
        load_policy_tree(with_betterleaks_platforms(tmp_path, change))
    assert failure.value.code == "policy_lock_stale"
    assert f"records betterleaks 1.9.0 for {recorded}, but" in str(failure.value)
    assert "gateseal policy lock" in failure.value.next_step


def test_a_record_locked_before_a_machine_had_a_row_still_loads(tmp_path):
    root = with_betterleaks_platforms(
        tmp_path, lambda platforms: platforms.pop("linux-arm64")
    )
    tool = load_policy_tree(root).tools["betterleaks"].select("1.9.0")
    assert set(tool.release.platforms) == {"linux-x64", "macos-arm64", "windows-x64"}


def test_a_capability_of_release_binaries_alone_records_no_component(tmp_path):
    root = copied(tmp_path)
    text = (root / "policy.toml").read_text()
    hygiene = text[
        text.index("# pre-commit-hooks") : text.index("[capabilities.python")
    ]
    edit(root / "policy.toml", (hygiene, ""))
    edit_lock(root, lambda components: components.pop("pre-commit-hooks"))
    policy = load_policy_tree(root)
    secrets, _ = compiled(policy, ("secrets",))
    python, _ = compiled(policy, ("python", "secrets"))
    assert (set(secrets["components"]), set(secrets["native_artifacts"])) == (
        set(),
        {"betterleaks"},
    )
    assert set(python["components"]) == {"ruff"}


class Releases:
    """Release files by URL, where gateseal policy lock would download them."""

    def __init__(self, files):
        self.files = files

    def tagged(self, repository, tag):
        return None

    def download(self, url):
        return self.files.get(url)


def release_files(line):
    """Return Betterleaks 1.9.0's archives and a listing of line for each.

    Each archive's program is the bytes of the archive's name.
    """
    archives = {
        name: tar_gz(("betterleaks", name.encode()))
        for name in (
            "betterleaks_1.9.0_darwin_arm64.tar.gz",
            "betterleaks_1.9.0_linux_arm64.tar.gz",
            "betterleaks_1.9.0_linux_x64.tar.gz",
        )
    }
    windows = "betterleaks_1.9.0_windows_x64.zip"
    archives[windows] = zipped(("betterleaks.exe", windows.encode()))
    text = "".join(line(name, data) for name, data in archives.items())
    return {BETTERLEAKS + "checksums.txt": text.encode()} | {
        BETTERLEAKS + name: data for name, data in archives.items()
    }


def sha(data):
    return hashlib.sha256(data).hexdigest()


def test_a_listing_line_as_sha256sum_writes_it_locks_its_archive():
    tool = built_in_tools()["betterleaks"]
    files = release_files(lambda name, data: f"{sha(data)} *{name}\n")
    assert tool.source.lock(tool, USE, CATALOG, "1.9.0", None, Releases(files)) == {
        "platforms": {
            platform: {
                "executable": executable,
                "executable_sha256": sha(f"betterleaks_1.9.0_{name}".encode()),
                "sha256": sha(files[f"{BETTERLEAKS}betterleaks_1.9.0_{name}"]),
                "url": f"{BETTERLEAKS}betterleaks_1.9.0_{name}",
            }
            for platform, name, executable in (
                ("linux-arm64", "linux_arm64.tar.gz", "betterleaks"),
                ("linux-x64", "linux_x64.tar.gz", "betterleaks"),
                ("macos-arm64", "darwin_arm64.tar.gz", "betterleaks"),
                ("windows-x64", "windows_x64.zip", "betterleaks.exe"),
            )
        }
    }


def test_a_listing_line_without_a_sha256_lists_no_archive():
    tool = built_in_tools()["betterleaks"]
    files = release_files(
        lambda name, data: (
            f"{sha(data).upper() if 'linux_x64' in name else sha(data)}  {name}\n"
        )
    )
    with pytest.raises(GatesealError) as failure:
        tool.source.lock(tool, USE, CATALOG, "1.9.0", None, Releases(files))
    assert failure.value.code == "upstream_checksum_missing"
    named = ("checksums.txt", "betterleaks_1.9.0_linux_x64.tar.gz", "linux-x64")
    assert all(value in str(failure.value) for value in named)
