"""Run reviewed rendering tests on a disposable simulator with the verified local catalog pair."""

import argparse
from contextlib import contextmanager
import fcntl
from collections import Counter
import csv
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
import uuid

from Scripts import release_verification as rv
from .generate import BINARY, BLOB, REVISION, REVIEWED, DIGEST, HERE, LOCK, MODELS, ROOT, SOURCE, TESTS, generate, identity, method, read, require

BUILD = ROOT / "build/qualification"
TARGET = "PokedexRenderingTests"
SCHEME = "Modules"
ENVIRONMENT = dict(language="en", region="US", locale="en_US", calendar="gregorian", timeZone="UTC")
TEST_LOCALE = ["-testLanguage", ENVIRONMENT["language"], "-testRegion", ENVIRONMENT["region"]]
GRAPH = BUILD / "DerivedData/graph/SourcePackages"
PREFIRE = GRAPH / "checkouts/Prefire"


def digest(path):
    return hashlib.sha256(read(path)).hexdigest()


def candidate():
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT)

    head = git("rev-parse", "HEAD").decode().strip()
    diff = hashlib.sha256(git("diff", "--no-ext-diff", "--binary", "HEAD")).hexdigest()
    untracked = git("ls-files", "--others", "--exclude-standard", "-z").decode().split("\0")
    files = {path: digest(ROOT / path) for path in untracked if path}
    body = dict(head=head, diff=diff, files=files)
    return body, hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def inputs():
    require(Path.cwd() == ROOT and ROOT.resolve() == ROOT, "Run from the project root")
    require(subprocess.check_output(["/usr/bin/xcodebuild", "-version"], text=True).strip()
            == "Xcode 27.2\nBuild version 27B52", "Unexpected toolchain")
    require(not any(any(key in name for key in ("PREFIRE_RENDER", "SNAPSHOT_TESTING_RECORD",
            "PIKADEX_CAPTURE_")) for name in os.environ), "Inherited snapshot mode")
    identity(PREFIRE)
    base = BUILD / "focused"
    pair = base / "reference/CatalogPair.json"
    verification = json.loads(read(base / "reference/verification.json"))
    require(digest(pair) == verification["catalogPair"]["descriptorSha256"], "Catalog pair changed")
    artifacts = json.loads(read(pair))["artifacts"]
    args = []
    for key, path, item in [
        ("GENERATED_DATABASE", base / "PipelineOutput/candidate/Pokedex.sqlite", "legacy"),
        ("NATIVE_DATABASE", base / "reference/PokemonReference.sqlite", "native"),
        ("CATALOG_PAIR_DESCRIPTOR", pair, None),
    ]:
        sha = digest(path)
        require(not item or artifacts[item]["sha256"] == sha, "Catalog changed")
        args.extend([f"PIKADEX_{key}_PATH={path}", f"PIKADEX_{key}_SHA256={sha}"])
    return args


def ownership(rows):
    suite, = [s for s in rv._load_config()["suites"] if s["name"] == SCHEME]
    require(suite["scheme"] == SCHEME, "Wrong scheme")
    inventory = rv.verify_scheme_and_target_membership(ROOT, suite)
    target, = [t for t in inventory["targets"] if t["targetName"] == TARGET]
    require(len(target["sourceTests"]) == len(rows) + 1, "Unexpected rendering test count")
    project = rv._plist_json(ROOT / "Pokedex.xcodeproj/project.pbxproj")
    objects = project["objects"]
    host = "A59A00000000000000000033"
    target = objects["C5900000000000000000000E"]
    require(objects[host]["name"] == "PokedexPlaybook" and target["name"] == TARGET
            and [objects[k].get("target") for k in target["dependencies"]].count(host) == 1,
            "Wrong host dependency")
    configs = objects[target["buildConfigurationList"]]["buildConfigurations"]
    debug, = [objects[k]["buildSettings"] for k in configs if objects[k]["name"] == "Debug"]
    require(debug.get("TEST_HOST[sdk=iphonesimulator*]") == "$(BUILT_PRODUCTS_DIR)/PokedexPlaybook.app/PokedexPlaybook"
            and debug.get("BUNDLE_LOADER[sdk=iphonesimulator*]") == "$(TEST_HOST)", "Unexpected simulator host")
    paths = rv._project_file_paths(project)
    owners = {SOURCE: [], TESTS: [], MODELS: [], "ModuleTests/PokedexRenderingTests/Comparison.swift": []}
    for obj in objects.values():
        if obj["isa"] != "PBXNativeTarget":
            continue
        for key in obj["buildPhases"]:
            phase = objects[key]
            if obj["name"] in (TARGET, "PokedexPreviewSupport", "PokedexPlaybook"):
                require(phase["isa"] in ("PBXSourcesBuildPhase", "PBXFrameworksBuildPhase",
                                         "PBXCopyFilesBuildPhase", "PBXResourcesBuildPhase"),
                        "Unexpected executable phase")
            if phase["isa"] == "PBXSourcesBuildPhase":
                for item in phase["files"]:
                    path = paths.get(objects[item].get("fileRef"))
                    if path in owners:
                        owners[path].append(obj["name"])
    require(owners[SOURCE] == ["PokedexPreviewSupport"] and owners[TESTS] == [TARGET]
            and owners["ModuleTests/PokedexRenderingTests/Comparison.swift"] == [TARGET]
            and owners[MODELS] == ["PokedexPlaybook"], "Wrong preview ownership")


@contextmanager
def compilation(run, catalog, focused):
    if not focused:
        yield run / "DerivedData"
        return
    require(not os.environ.get("CI") and not os.environ.get("GITHUB_ACTIONS"), "Focused cache is local only")
    parent = BUILD / "DerivedData"
    require(parent.resolve(strict=True) == parent, "Invalid cache parent")
    cache = parent / "focused-rendering"
    subprocess.run(["git", "check-ignore", "-q", str(cache / "Build")], check=True)
    with open(parent / "focused-rendering.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        def check(*args):
            return subprocess.check_output(args, text=True).strip()

        pins = {}
        for pin in json.loads(read(ROOT / "Scripts/DataPipeline/Package.resolved", LOCK))["pins"]:
            repo, = [p for p in (GRAPH / "checkouts").iterdir() if p.name.lower() == pin["identity"]]
            revision = check("git", "-C", repo, "rev-parse", "HEAD")
            require(repo.resolve() == repo and revision == pin["state"]["revision"]
                    and not check("git", "-C", repo, "status", "--porcelain"), "Dependency drift " + repo.name)
            pins[repo.name] = revision
        project = ROOT / "Pokedex.xcodeproj"
        files = [project / "project.pbxproj", project / "xcshareddata/xcschemes/Modules.xcscheme",
                 ROOT / TESTS, ROOT / MODELS, ROOT / SOURCE, *HERE.glob("*.stencil"),
                 HERE / "prefire.yml", HERE / "scenarios.tsv", HERE / "generate.py",
                 *[ROOT / item for item in check("git", "ls-files", "*.xcconfig").splitlines()]]
        info = dict(root=str(ROOT), git=check("git", "rev-parse", "--absolute-git-dir"),
                    branch=check("git", "branch", "--show-current"), arch=check("uname", "-m"),
                    sdk=check("xcrun", "--sdk", "iphonesimulator", "--show-sdk-build-version"),
                    tools=check("xcode-select", "-p"), xcode=check("xcodebuild", "-version"),
                    scheme=SCHEME, target=TARGET, configuration="Debug", signing="NO", pins=pins,
                    runtime=rv.DEFAULT_SIMULATOR_DESTINATION, lock=LOCK, generator=DIGEST, catalog=catalog,
                    files={str(p): digest(p) for p in files})
        require(cache.resolve() == cache and not cache.is_symlink(), "Invalid cache path")
        stamp = cache / ".compilation.json"
        clean = cache / ".completed"
        if cache.exists():
            require(cache.stat().st_uid == os.getuid() and not cache.stat().st_mode & 0o022
                    and stamp.is_file() and json.loads(read(stamp))["root"] == str(ROOT), "Unknown cache owner")
            if not clean.exists() or read(clean) != b"ok" or json.loads(read(stamp)) != info:
                cache.rename(parent / ("invalid-" + run.name))
        warm = cache.exists()
        if warm:
            clean.unlink()
        else:
            cache.mkdir(mode=0o700)
            stamp.write_text(json.dumps(info, sort_keys=True))
        (run / "compilation.json").write_text(json.dumps(dict(path=str(cache), reused=warm, **info), indent=2))
        try:
            yield cache
        finally:
            log = run / "xcode.log"
            if log.exists() and "Test Suite 'Selected tests' started" in log.read_text(errors="replace"):
                clean.write_bytes(b"ok")


def execute(run, rows, mode, binding, catalog, derived):
    os.environ["PIKADEX_RELEASE_BUILD_ROOT"] = str(run)
    os.environ["PIKADEX_SIMULATOR_DESTINATION"] = rv.DEFAULT_SIMULATOR_DESTINATION
    runner = rv.VerificationRunner()
    runner.manifest = {"task": "PikaDex preview " + mode}
    runner.evidence.mkdir()
    log = run / "simulator.log"
    runner._resolve_simulator(log)
    require(runner.simulator_info["runtime"].endswith("iOS-27-0")
            and runner.simulator_info["deviceTypeIdentifier"].endswith(".iPhone-17"), "Wrong device")
    try:
        runner._provision_modules(log)
        owner = runner._read_ui_simulator_ownership(modules=True)
        runner._verify_owned_simulator_identity(owner, runner._simulator_inventory(log), require_booted=True)
        destination = "platform=iOS Simulator,id=" + owner["deviceIdentifier"]
        command = ["/usr/bin/xcodebuild", "test", "-project", "Pokedex.xcodeproj", "-scheme", SCHEME,
                   "-configuration", "Debug", "-destination", destination, "-derivedDataPath", str(derived),
                   "-clonedSourcePackagesDirPath", str(GRAPH), "-disableAutomaticPackageResolution",
                   "-onlyUsePackageVersionsFromResolvedFile", "-skipPackageUpdates", "-showBuildTimingSummary",
                   "-parallel-testing-enabled", "NO", *TEST_LOCALE,
                   "-resultBundlePath", str(run / "test.xcresult"), "CODE_SIGNING_ALLOWED=NO", *catalog]
        command.extend(f"-only-testing:{TARGET}/ScenariosTests/{method(r['scenario'])}" for r in rows)
        env = {k: os.environ[k] for k in ("HOME", "USER", "TMPDIR", "LOGNAME") if k in os.environ}
        env.update(PATH="/usr/bin:/bin:/usr/sbin:/sbin", LANG="en_US.UTF-8", TEST_RUNNER_TZ=ENVIRONMENT["timeZone"],
                   TEST_RUNNER_PIKADEX_CAPTURE_MODE=mode, TEST_RUNNER_PIKADEX_CAPTURE_CANDIDATE=binding,
                   TEST_RUNNER_PIKADEX_CAPTURE_ID=run.name)
        require(candidate()[1] == binding and not any((run / "outputs").iterdir()), "Input or output drift")
        started = time.time()
        receipt = dict(testEnvironment=ENVIRONMENT, products=str(derived / "Build/Products/Debug-iphonesimulator"), command=command, start=started, mode=mode, candidate=binding, run=run.name,
                       device=owner["deviceIdentifier"], scenarios=rows, lock=LOCK, generator=DIGEST)
        (run / "invocation.json").write_text(json.dumps(receipt, indent=2))
        with (run / "xcode.log").open("w") as stream:
            result = subprocess.run(command, env=env, stdout=stream, stderr=subprocess.STDOUT)
        receipt.update(seconds=time.time() - started, exit=result.returncode)
        (run / "invocation.json").write_text(json.dumps(receipt, indent=2))
        for kind in ("tests", "summary"):
            data = subprocess.check_output(["/usr/bin/xcrun", "xcresulttool", "get", "test-results", kind,
                                            "--path", run / "test.xcresult"])
            (run / (kind + ".json")).write_bytes(data)
        result.check_returncode()
        return receipt
    finally:
        runner._cleanup_modules(log)


def presentation_evidence(folder, receipt):
    """Check the two live captures in every mode, independently of reference files."""
    control, alert = [read(folder / ("native-" + k + ".png")) for k in ("control", "alert")]
    negative, positive = [read(folder / ("native-" + k + ".txt")).decode() for k in ("control", "alert")]
    title = "Couldn’t open Pokémon"
    require("Charizard" in negative and title not in negative and "OK. Button" not in negative
            and title in positive and "OK. Button" in positive and "Charizard" not in positive, "Native semantics")
    metadata = json.loads(read(folder / "native.json"))
    require(metadata == dict(candidate=receipt["candidate"], run=receipt["run"], scenario="dual.destination.failure",
            control="dual.default.compact", geometry="402x874@3", insets="62,0,34,0", appearance="light",
            locale="en_US", typeSize="large", alertSHA256=hashlib.sha256(alert).hexdigest(),
            controlSHA256=hashlib.sha256(control).hexdigest()), "Native metadata")
    require(alert != control and all(data.startswith(b"\x89PNG\r\n\x1a\n") and
            data[16:24] == bytes.fromhex("000004b600000a3e") for data in (alert, control)), "Invalid native images")
    if receipt["mode"] == "verify":
        return metadata
    import io
    from PIL import Image, ImageChops
    images = [Image.open(io.BytesIO(data)) for data in (control, alert)]
    require(all(im.format == "PNG" and im.size == (1206, 2622) and im.getcolors(16) is None for im in images),
            "Native viewport or content")
    diff = ImageChops.difference(*(im.convert("RGB") for im in images)).convert("L")
    require(sum(diff.histogram()[10:]) > diff.width * diff.height // 100, "Indistinguishable native captures")
    return metadata


def runtime_evidence(folder, name, products, device):
    """Compare loaded simulator products with the bytes built by this invocation."""
    inventory = json.loads(read(folder / (name + ".runtime.json")))
    app = "PokedexPlaybook.app"
    prefix = "/CoreSimulator/Devices/" + device + "/data/Containers/Bundle/Application/"
    verified = {}
    containers = set()
    for path, sha in inventory.items():
        if "/" + app + "/" in path:
            base, relative = path.split("/" + app + "/")
            require(prefix in base and str(uuid.UUID(base.split(prefix)[1])).upper() == base.split(prefix)[1].upper(),
                    "Unexpected simulator installation")
            containers.add(base)
            built = products / app / relative
        elif "/Build/Products/" in path:
            built = Path(path)
        else:
            require(not sha and not path.startswith("/Users/") and "/Pokedex" not in path and "Prefire" not in path, "Unexpected runtime product")
            continue
        require(built.resolve().is_relative_to(products.resolve()) and digest(built) == sha
                and built.name not in verified and "Prefire" not in built.name, "Runtime product mismatch " + path)
        verified[built.name] = sha
    app_root, = containers
    app_root += "/" + app + "/"
    require(app_root + "PokedexPlaybook" in inventory and
            app_root + "PlugIns/" + TARGET + ".xctest/" + TARGET in inventory, "Wrong host or bundle path")
    require(len(containers) == 1 and {"PokedexPlaybook", TARGET, "PokedexPreviewSupport", "PokedexFeatures", "PokedexCore", "PokedexUI", "PokedexResources", "DesignSystem"} <= verified.keys()
            and any(p.endswith("/PlugIns/" + TARGET + ".xctest/" + TARGET) for p in inventory), "Missing host products")
    return verified


def reconcile(run, receipt, stage):
    def load(path):
        return json.loads(read(path))

    def cases(nodes):
        for node in nodes:
            if node["nodeType"] == "Test Case":
                yield node
            yield from cases(node.get("children", []))

    token = run.name
    require(run.resolve() == BUILD / "rendering" / token and str(uuid.UUID(token)) == token
            and receipt["run"] == token and receipt["exit"] == 0, "Wrong run")
    log = read(run / "xcode.log").decode(errors="replace")
    for line in log.splitlines():
        if "is implemented in both" in line:
            require("Class UIAccessibilityLoaderWebShared is implemented in both" in line
                    and "/AccessibilityBundles/WebKit.axbundle/WebKit " in line
                    and "/AccessibilityBundles/WebCore.axbundle/WebCore " in line, "Duplicate product")
    require(not any(text in log for text in ("removedFromContainer", "failed to demangle superclass",
                                             "-skipMacroValidation", "-skipPackagePluginValidation",
                                             "Fetching from", "Run build tool plug-in")), "Unsafe build or runtime")
    tests = load(run / "tests.json")
    summary = load(run / "summary.json")
    owner = load(run / "evidence/inventory/modules-simulator-ownership.json")
    device, = tests["devices"]
    require(owner["state"] == "deleted" and device["deviceId"] == owner["deviceIdentifier"] == receipt["device"]
            and device["osBuildNumber"] == "24A434", "Simulator mismatch")
    rows = receipt["scenarios"]
    require(summary["result"] == "Passed" and summary["passedTests"] == summary["totalTestCount"] == len(rows)
            and summary["skippedTests"] == 0, "Incomplete execution")
    actual = Counter((n["nodeIdentifierURL"], n["result"]) for n in cases(tests["testNodes"]))
    expected = Counter((f"test://com.apple.xcode/Pokedex/{TARGET}/ScenariosTests/{method(r['scenario'])}", "Passed")
                       for r in rows)
    require(actual == expected, "Wrong executable cases")
    artifacts = reconcile_outputs(run, receipt)
    receipt.update(artifacts=artifacts, environment=device,
                   generation=str(stage), evidence={f: digest(run / f) for f in
                   ("summary.json", "tests.json", "xcode.log", "candidate.json", "invocation.json")})
    (run / "manifest.json").write_text(json.dumps(receipt, indent=2))


def reconcile_outputs(run, receipt):
    token = run.name
    rows = receipt["scenarios"]
    require(receipt["mode"] in ("verify", "record", "inspect") and receipt["run"] == token, "Mismatched run")
    def load(path):
        return json.loads(read(path))

    folder = run / "outputs"
    require(folder.resolve() == folder, "Unexpected output location")
    mode = receipt["mode"]
    products = Path(receipt["products"])
    receipt["runtime"] = {row["scenario"]: runtime_evidence(folder, row["scenario"], products, receipt["device"])
                          for row in rows}
    require(all(value == receipt["runtime"][rows[0]["scenario"]] for value in receipt["runtime"].values()),
            "Runtime products changed between scenarios")
    files = {row["scenario"] + ".runtime.json" for row in rows}
    direct = {"dual.destination.failure"}
    if any(row["scenario"] in direct for row in rows):
        receipt["presentations"] = presentation_evidence(folder, receipt)
        files.update(["native.json", "native-alert.png", "native-alert.txt", "native-control.png", "native-control.txt"])
    dimensions = dict(native=(402, 874), narrow=(320, 844), regular=(1024, 768), compact=(390, 844), inner=(951, 669), outer=(466, 678))
    for row in rows:
        name = row["scenario"]
        for strategy in row["comparisons"].split(","):
            ext = "txt" if strategy == "text" else "png"
            filename = name.replace(".", "-") + "." + strategy + "." + ext
            if mode == "verify":
                report = load(folder / (filename + ".json"))
                # XCTest reports the local class. The result URL and loaded bundle establish the target.
                require(report == dict(run=token, candidate=receipt["candidate"], scenario=name, strategy=strategy,
                                       test=f"-[ScenariosTests {method(name)}]",
                                       reference=filename, sha256=digest((ROOT / TESTS).parent / "References" / filename)),
                        "Comparison receipt mismatch")
                files.add(filename + ".json")
                continue
            data = read(folder / filename)
            if strategy == "text":
                transcript = data.decode().strip()
                require(transcript, "Empty transcript")
                if name in ("dual.forms.narrow", "dual.accessibility.compact", "dual.water-ground.regular"):
                    require("West Sea Form" in transcript and "East Sea Form" in transcript,
                            "Missing Gastrodon form in " + name)
                if name == "dual.destination.failure":
                    require("Couldn’t open Pokémon" in transcript, "Missing destination error")
                if name.startswith("dual.failure."):
                    require("Try Again" in transcript, "Missing retry")
            else:
                import io
                from PIL import Image
                with Image.open(io.BytesIO(data)) as image:
                    require(image.format == "PNG" and image.getcolors(maxcolors=3) is None, "Empty image")
                    if strategy == "image":
                        require(image.size == tuple(3 * n for n in dimensions[row["viewport"]]), "Wrong viewport")
            if name == "dual.destination.failure":
                require(data == read(folder / ("native-alert." + ext)), "Native comparison diverged from presentation")
            files.add(filename)
    require({p.name for p in folder.iterdir()} == files and all(
        (folder / f).stat().st_mtime >= receipt["start"] for f in files), "Missing, stale or extra artifacts")
    return {f: digest(folder / f) for f in sorted(files)}


def verify_mode():
    for key in os.environ:
        require(not any(word in key for word in ("PIKADEX_CAPTURE_", "PREFIRE_RENDER", "SNAPSHOT_TESTING_RECORD",
                                                "PIKADEX_TEST_PROFILE", "PIKADEX_TEST_SIMULATOR")), "Inherited test mode")


def provisioned_inputs(derived):
    from .inventory import verify
    verify_mode()
    for lock in ("Scripts/DataPipeline/Package.resolved",
                 "Pokedex.xcodeproj/project.xcworkspace/xcshareddata/swiftpm/Package.resolved"):
        pins = json.loads(read(ROOT / lock, LOCK))["pins"]
    checkouts = derived / "SourcePackages/checkouts"
    require(len(pins) == 25 and checkouts.resolve(strict=True) == checkouts, "Unexpected dependency graph")
    revisions = {}
    for pin in pins:
        package, = [p for p in checkouts.iterdir() if p.name.lower() == pin["identity"]]
        require(package.resolve() == package, "Aliased checkout")
        def git(*args):
            return subprocess.check_output(["/usr/bin/git", "-C", package, *args], text=True).strip()
        revision = git("rev-parse", "HEAD")
        require(revision == pin["state"]["revision"] and not git("status", "--porcelain"),
                "Dependency drift " + package.name)
        revisions[package.name] = revision
    repo = checkouts / "Prefire"
    identity(repo)
    rows = list(csv.DictReader(read(HERE / "scenarios.tsv", REVIEWED["scenarios.tsv"]).decode().splitlines(),
                               delimiter="\t"))
    ownership(rows)
    eligible = verify()
    require(eligible == [f'#Preview("{r["scenario"]}") {{' for r in rows], "Eligibility mismatch")
    hashes = {str(path.relative_to(ROOT)): digest(path) for path in
              [HERE / "eligibility.tsv", ROOT / SOURCE, ROOT / TESTS, ROOT / MODELS, HERE / "generate.py",
               HERE / "inventory.py", HERE / "render.py", *[HERE / name for name in REVIEWED]]}
    return dict(candidate=candidate()[1], scenarios=rows, eligible=eligible, inputs=hashes, pins=revisions,
                generator=digest(repo / BINARY), revision=revisions["Prefire"], blob=BLOB, lock=LOCK)


def prepare_modules(derived, evidence, device):
    """Prove checked-in sources match fresh isolated generation before enumeration builds them."""
    context = provisioned_inputs(derived)
    parent = BUILD / "generated"
    require(parent.resolve() == parent, "Unsafe generator staging root")
    parent.mkdir(parents=True, exist_ok=True)
    repo = derived / "SourcePackages/checkouts/Prefire"
    stage = generate(repo, parent, provisioned=derived)
    require(stage.parent == parent and stage.resolve() == stage, "Wrong generator stage")
    require(provisioned_inputs(derived) == context, "Inputs changed during generation")
    commands = {}
    for kind in ("render", "tests", "playbook"):
        item = json.loads(read(stage / (kind + ".json")))
        require(item["code"] == 0 and item["executable"] == context["generator"] == DIGEST
                and item["revision"] == REVISION and item["blob"] == BLOB and item["lock"] == LOCK
                and item["cmd"][:5] == ["/usr/bin/sandbox-exec", "-f", str(stage / "upstream.sb"),
                                        str(stage / "prefire"), kind], "Missing confined generation evidence")
        commands[kind] = item
    outputs = {path: digest(stage / "Output" / kind / Path(path).name)
               for kind, path in (("tests", TESTS), ("playbook", MODELS))}
    require(all(context["inputs"][path] == value for path, value in outputs.items()), "Generated bytes differ")
    context.update(run=str(uuid.uuid4()), mode="verify", device=device, products=str(derived / "Build/Products/Debug-iphonesimulator"),
                   generation=dict(commands=commands, outputs=outputs, checkout=str(repo), sandbox=read(stage / "upstream.sb").decode(),
                                   copy=digest(stage / "prefire")), environment=ENVIRONMENT)
    rv.atomic_json(evidence / "inventory/modules-generation.json", context)
    return context


def verification_environment(context):
    verify_mode()
    return dict(os.environ, TEST_RUNNER_PIKADEX_CAPTURE_MODE="verify",
                TEST_RUNNER_PIKADEX_CAPTURE_CANDIDATE=context["candidate"],
                TEST_RUNNER_PIKADEX_CAPTURE_ID=context["run"], TEST_RUNNER_TZ=ENVIRONMENT["timeZone"])


def check_modules(context, derived, evidence, device):
    saved = json.loads(read(evidence / "inventory/modules-generation.json"))
    require(saved == context and saved["device"] == device and saved["mode"] == "verify"
            and saved["environment"] == ENVIRONMENT and saved["generation"]["copy"] == DIGEST,
            "Stale generation context")
    require(all(saved[key] == value for key, value in provisioned_inputs(derived).items()),
            "Modules inputs changed")


def verification_context(context, derived, evidence, device):
    check_modules(context, derived, evidence, device)
    parent = BUILD / "rendering"
    require(parent.resolve() == parent, "Unsafe receipt root")
    run = parent / context["run"]
    (run / "outputs").mkdir(parents=True, exist_ok=False)
    return dict(context, start=time.time()), verification_environment(context)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--focused", action="store_true")
    parser.add_argument("mode", choices=["inspect", "verify", "record"])
    parser.add_argument("scenarios", nargs="*")
    options = parser.parse_args()
    catalog = inputs()
    rows = list(csv.DictReader((HERE / "scenarios.tsv").read_text().splitlines(), delimiter="\t"))
    selected = [r for r in rows if not options.scenarios or r["scenario"] in options.scenarios]
    require(selected and (not options.scenarios or len(selected) == len(options.scenarios)), "Invalid selection")
    if any(r["scenario"] == "dual.destination.failure" for r in selected):
        selected = [r for r in rows if r in selected or r["scenario"] in ("dual.destination.failure", "dual.default.compact")]
    ownership(rows)
    for folder in (BUILD, BUILD / "generated", BUILD / "rendering"):
        require(folder.resolve() == folder, "Unsafe build location")
        folder.mkdir(exist_ok=True)
    run = BUILD / "rendering" / str(uuid.uuid4())
    run.mkdir()
    (run / "outputs").mkdir()
    print(run, flush=True)
    initial, binding = candidate()
    (run / "candidate.json").write_text(json.dumps(initial, indent=2))
    stage = generate(PREFIRE, BUILD / "generated")
    with compilation(run, catalog, options.focused) as derived:
        receipt = execute(run, selected, options.mode, binding, catalog, derived)
    require(inputs() == catalog and candidate()[1] == binding, "Candidate changed")
    reconcile(run, receipt, stage)


if __name__ == "__main__":
    main()
