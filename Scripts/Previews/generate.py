"""Reproduce the reviewed Swift sources in a disposable directory without running previews."""

import base64
import csv
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time

from .inventory import HERE, ROOT, SOURCE, verify

REVISION = "5cb7cffe6fabd0b71e27694b7917992afbd5b80f"
BLOB = "8f5b101e2c047723213e03dddea93e484e5acfcb"
BINARY = "Binaries/PrefireBinary.artifactbundle/prefire-6.6.3-macos/bin/prefire"
DIGEST = "916e97e32c603af7a183215ce7ada0271e080a134b9023e6ed17472bc68b1494"
LOCK = "af04bee667a76f1a3184e365dc44784d3aa06ff882fa16d558d67d8d11a3da92"
TESTS = "ModuleTests/PokedexRenderingTests/ScenariosTests.generated.swift"
MODELS = "PokedexPlaybook/PreviewModels.generated.swift"
REVIEWED = {
    "tests.stencil": "5b44c8497efded0595d36801088a63281385b11f8ace91f8a767130e9f071d6b",
    "models.stencil": "97d5da6c51f3a8a86d428698a9a3bf86ced091a3f448006f1247af6e9965d7c8",
    "prefire.yml": "cb9a9d926a74f117f84f4dd09d3c8f1a211d44ac334f0d53b496fdc6f6975d81",
    "scenarios.tsv": "d1e9a06913e075b7a5c175b208ef9f396efe463b05ec15c57c77e9e9a211ec1d",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path, digest=None):
    require(path.resolve(strict=True) == path and path.is_file() and path.stat().st_nlink == 1,
            f"Expected a regular unaliased input at {path}")
    data = path.read_bytes()
    if digest:
        require(hashlib.sha256(data).hexdigest() == digest, f"Unreviewed bytes in {path}")
    return data


def identity(repo):
    def git(*args):
        return subprocess.check_output(["/usr/bin/git", "-C", repo, *args], text=True).strip()

    for lock in ("Scripts/DataPipeline/Package.resolved",
                 "Pokedex.xcodeproj/project.xcworkspace/xcshareddata/swiftpm/Package.resolved"):
        read(ROOT / lock, LOCK)
    require(git("rev-parse", "HEAD") == git("rev-parse", "6.6.3^{commit}") == REVISION,
            "Wrong Prefire release")
    require(git("rev-parse", REVISION + ":" + BINARY) == git("hash-object", BINARY) == BLOB,
            "Wrong Prefire executable blob")
    require(len(read(repo / BINARY, DIGEST)) == 37972168, "Unexpected executable size")


def profile(stage, executable):
    temp = Path(subprocess.check_output(["/usr/bin/getconf", "DARWIN_USER_TEMP_DIR"],
                                        text=True).strip()).resolve(strict=True)
    require(str(temp).startswith("/private/var/folders/") and temp.name == "T", "Unexpected temp root")
    for path in (temp, stage, executable):
        require(re.fullmatch(r"/[a-zA-Z0-9_. /+-]+", str(path)), "Unsafe sandbox literal")
    return f"""(version 1)
(allow default)
(deny network*)
(deny process-fork)
(deny file-write*)
(allow file-write* (subpath "{stage}/Output") (literal "/dev/null"))
(deny file-read* (subpath "/Users") (subpath "/Volumes") (subpath "/private/var/folders") (subpath "/private/tmp") (subpath "/private/var/root"))
(allow file-read* (subpath "{stage}") (literal "{executable}"))
(deny file-read* (subpath "{temp}"))
""".encode()


def method(name):
    return "test_" + re.sub("[^a-zA-Z0-9]", "", name) + "_Preview"


def check_outputs(catalog, source, names, tests, models):
    expected = []
    lines = source.read_text().splitlines()
    for name in names:
        expected.append(dict(file=str(source), kind="macro", isScreen=True,
                             line=lines.index(f'#Preview("{name}") {{') + 1, name=name,
                             testClass="ScenariosTests", testMethod=method(name)))
    require(catalog == expected, "Catalog does not match the reviewed scenario list")
    order = re.findall(r'^        "([a-z.-]+)",$', models.decode(), re.MULTILINE)
    require(sorted(order) == sorted(names) and len(set(map(method, names))) == len(names),
            "Missing or ambiguous scenario")
    expected_models = "enum Playbook {\n    static let scenarios = [\n"
    expected_tests = "import XCTest\n\nfinal class ScenariosTests: XCTestCase {\n"
    for name in order:
        expected_models += f'        "{name}",\n'
        expected_tests += (f"    @MainActor func {method(name)}() throws {{\n"
                           f'        try compare("{name}")\n    }}\n')
    require(models == (expected_models + "    ]\n}\n").encode(), "Unexpected Playbook source")
    require(tests == (expected_tests + "}\n").encode(), "Unexpected test source")


def generate(repo, parent, *, provisioned=None):
    # A canonical checkout may be outside the worktree. Only the verified executable
    # crosses that boundary. The sandbox still reads one isolated stage.
    if provisioned is not None:
        require(repo == provisioned / "SourcePackages/checkouts/Prefire"
                and repo.resolve(strict=True) == repo, "Unexpected provisioned generator")
    else:
        require(repo.is_relative_to(ROOT), "Unexpected focused generator")
    require(parent.is_relative_to(ROOT / "build")
            and parent.resolve(strict=True) == parent, "Expected local qualification paths")
    require(str(ROOT).startswith("/Users/"), "Unqualified sandbox root")
    declarations = verify()
    inputs = {name: read(HERE / name, digest) for name, digest in REVIEWED.items()}
    rows = list(csv.DictReader(inputs["scenarios.tsv"].decode().splitlines(), delimiter="\t"))
    names = [row["scenario"] for row in rows]
    require(declarations == [f'#Preview("{name}") {{' for name in names], "Scenario inventory drift")
    swift = "import SwiftUI\n"
    for row in rows:
        name = row["scenario"]
        call = (f'CheckerScenes.checker("{name}")' if row["factory"] == "checker"
                else f'ComponentScenes.{row["factory"]}()')
        swift += f'\n#Preview("{name}") {{\n    {call}\n}}\n'
    require(read(ROOT / SOURCE) == swift.encode(), "Unreviewed preview body")
    stage = Path(tempfile.mkdtemp(dir=parent, prefix="prefire-"))
    out = stage / "Output"
    for folder in ("Sources", "Templates", "Output/Temp", "Output/Cache", "Output/tests", "Output/playbook"):
        (stage / folder).mkdir(parents=True)
    source = stage / "Sources/Scenarios.swift"
    config = stage / ".prefire.yml"
    sandbox = stage / "upstream.sb"
    exe = repo / BINARY
    if provisioned is not None:
        identity(repo)
        exe = stage / "prefire"
        with exe.open("xb") as stream:
            stream.write(read(repo / BINARY, DIGEST))
        exe.chmod(0o500)
        read(exe, DIGEST)
    templates = stage / "Templates"
    staged = {sandbox: profile(stage, exe), source: swift.encode(), config: inputs["prefire.yml"],
              templates / "tests.stencil": inputs["tests.stencil"],
              templates / "models.stencil": inputs["models.stencil"]}
    for path, data in staged.items():
        path.write_bytes(data)
    temp = str(out / "Temp")
    env = dict(CFFIXED_USER_HOME=temp, HOME=temp, TMPDIR=temp + "/", PATH="/usr/bin:/bin", LANG="en_US.UTF-8")
    for kind in ("render", "tests", "playbook"):
        args = ["/usr/bin/sandbox-exec", "-f", sandbox, exe, kind, "--config", config]
        if kind == "render":
            args += ["--list", "--source", source.parent]
        else:
            template = "tests.stencil" if kind == "tests" else "models.stencil"
            args += ["--template", templates / template, "--output", out / kind,
                     "--cache-base-path", out / "Cache" / kind]
            if kind == "tests":
                args += ["--target", "PokedexPreviewSupport", "--test-target", "PokedexRenderingTests",
                         "--test-target-path", templates]
            else:
                args += ["--target-path", templates]
            args.append(source.parent)
        identity(repo)
        read(exe, DIGEST)
        require(all(read(path) == data for path, data in staged.items()), "Staged input drift")
        require(all(not p.is_symlink() and (p.is_dir() or p.stat().st_nlink == 1)
                    for p in stage.rglob("*")), "Alias in generator staging")
        started = time.monotonic()
        result = subprocess.run(args, cwd=stage, env=env, capture_output=True, text=True, timeout=60)
        read(exe, DIGEST)
        receipt = dict(cmd=list(map(str, args)), env=env, seconds=time.monotonic() - started,
                       revision=REVISION, blob=BLOB, executable=DIGEST, lock=LOCK,
                       code=result.returncode, stdout=result.stdout, stderr=result.stderr)
        (stage / (kind + ".json")).write_text(json.dumps(receipt, indent=2))
        result.check_returncode()
        if kind == "render":
            catalog = json.loads(result.stdout)
    identity(repo)
    products = {}
    for kind, path in (("tests", TESTS), ("playbook", MODELS)):
        generated = out / kind / Path(path).name
        products[path] = read(generated)
        extras = set(generated.parent.iterdir()) - {generated}
        if kind == "tests":
            require(len(extras) == 1, "Expected one Prefire output receipt")
            receipt = extras.pop()
            require(re.fullmatch(r"\.prefire-outputs-[a-f0-9]{64}\.json", receipt.name),
                    "Unexpected output receipt")
            digest = base64.b64encode(hashlib.sha256(products[path]).digest()).decode()
            require(json.loads(read(receipt)) == {"Scenarios": digest}, "Wrong Prefire output digest")
        require(not extras, "Unexpected files in generator output")
    check_outputs(catalog, source, names, products[TESTS], products[MODELS])
    for path, data in products.items():
        require(read(ROOT / path) == data, f"Regeneration differs from {path}")
    return stage
