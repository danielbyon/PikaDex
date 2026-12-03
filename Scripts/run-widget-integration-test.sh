#!/usr/bin/env bash
# A fresh simulator keeps widget and team fixtures isolated between runs.
set -euo pipefail

# Optional build roots let task verification reuse its pinned package checkout.
if [[ "$#" -lt 1 || "$#" -gt 3 ]]; then
    echo "Usage: $0 <new-evidence-directory> [derived-data-directory] [cloned-package-directory]" >&2
    exit 64
fi

evidence_root=$1
if [[ -z "$evidence_root" || -e "$evidence_root" || -L "$evidence_root" ]]; then
    echo "Evidence directory must be a new, non-root path." >&2
    exit 73
fi
evidence_root=$(python3 -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).resolve())' "$evidence_root")
if [[ "$evidence_root" == "/" || -e "$evidence_root" || -L "$evidence_root" ]]; then
    echo "Evidence directory must be a new, non-root path." >&2
    exit 73
fi

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
repo_root=$(cd "$script_dir/.." && pwd -P)

paths_overlap() {
    local left=$1
    local right=$2
    [[ "$left" == "$right" || "$left" == "$right/"* || "$right" == "$left/"* ]]
}

validate_external_root() {
    local description=$1
    local path=$2
    local resolved

    if [[ -z "$path" || "$path" == *$'\n'* || "$path" == *$'\r'* || -L "$path" ]]; then
        echo "$description must be a safe directory path." >&2
        return 73
    fi

    resolved=$(python3 -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).expanduser().resolve())' "$path")
    if [[ "$resolved" == "/" || ( -e "$resolved" && ! -d "$resolved" ) ]]; then
        echo "$description must be a non-root directory." >&2
        return 73
    fi
    if paths_overlap "$resolved" "$repo_root" || paths_overlap "$resolved" "$evidence_root"; then
        echo "$description must not overlap the repository or evidence directory." >&2
        return 73
    fi

    printf '%s' "$resolved"
}

# Validate Xcode's default package subdirectory before using it for pinned verification.
validate_derived_source_packages_root() {
    local path="$derived_data_root/SourcePackages"
    local resolved

    if [[ -L "$path" ]]; then
        echo "Cloned package checkout must not be a symbolic link." >&2
        return 73
    fi

    resolved=$(python3 -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).expanduser().resolve())' "$path")
    if [[ "$resolved" != "$path" || "$resolved" == "/" || ( -e "$resolved" && ! -d "$resolved" ) ]]; then
        echo "Cloned package checkout must stay within DerivedData and name a directory." >&2
        return 73
    fi
    if [[ "$resolved" != "$derived_data_root/"* ]] || paths_overlap "$resolved" "$repo_root" || paths_overlap "$resolved" "$evidence_root"; then
        echo "Cloned package checkout must not overlap the repository or evidence directory." >&2
        return 73
    fi

    printf '%s' "$resolved"
}

# Keep one-argument calls on Xcode's default package resolution. Explicit roots select pinned verification.
derived_data_root="$evidence_root/DerivedData"
cloned_packages_root="$derived_data_root/SourcePackages"
explicit_verification=0
if [[ "$#" -ge 2 ]]; then
    explicit_verification=1
    derived_data_root=$(validate_external_root "DerivedData" "$2")
    cloned_packages_root="$derived_data_root/SourcePackages"
fi
if [[ "$#" -ge 3 ]]; then
    cloned_packages_root=$(validate_external_root "Cloned package checkout" "$3")
    if paths_overlap "$derived_data_root" "$cloned_packages_root"; then
        echo "DerivedData and cloned package directories must not overlap." >&2
        exit 73
    fi
elif [[ "$explicit_verification" -eq 1 ]]; then
    cloned_packages_root=$(validate_derived_source_packages_root)
fi

database_build_setting=
if [[ "$explicit_verification" -eq 1 ]]; then
    if [[ ${PIKADEX_GENERATED_DATABASE_PATH+x} != x ]]; then
        echo "PIKADEX_GENERATED_DATABASE_PATH is required for explicit verification." >&2
        exit 73
    fi
    database_path=$PIKADEX_GENERATED_DATABASE_PATH
    if [[ "$database_path" == *$'\n'* || "$database_path" == *$'\r'* || "$database_path" != /* || ! -f "$database_path" || -L "$database_path" || ! -s "$database_path" ]]; then
        echo "PIKADEX_GENERATED_DATABASE_PATH must name an existing, non-empty database file by an absolute path." >&2
        exit 73
    fi
    database_path=$(python3 -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).resolve())' "$database_path")
    if paths_overlap "$derived_data_root" "$database_path"; then
        echo "DerivedData must not overlap the database input." >&2
        exit 73
    fi
    if paths_overlap "$cloned_packages_root" "$database_path"; then
        echo "Cloned package directory must not overlap the database input." >&2
        exit 73
    fi
    database_build_setting="PIKADEX_GENERATED_DATABASE_PATH=$database_path"
fi

mkdir -p "$(dirname "$evidence_root")"
mkdir "$evidence_root"
cd "$repo_root"

simulator_destination=${PIKADEX_SIMULATOR_DESTINATION:-platform=iOS Simulator,name=iPhone 17,OS=27.0}
simulator_inventory=$(xcrun simctl list devices available --json)
simulator_template=$(printf '%s' "$simulator_inventory" | python3 -c '
import json
import sys

sys.path.insert(0, sys.argv[1])
import release_verification

descriptor = release_verification.resolve_simulator_descriptor(sys.argv[2], json.load(sys.stdin))
print(descriptor["deviceTypeIdentifier"])
print(descriptor["runtime"])
' "$script_dir" "$simulator_destination")
simulator_device_type=${simulator_template%%$'\n'*}
simulator_runtime=${simulator_template#*$'\n'}
if [[ -z "$simulator_device_type" || -z "$simulator_runtime" ]]; then
    echo "Resolved simulator destination did not provide a device type and runtime." >&2
    exit 1
fi

profile_token=$(uuidgen)
simulator_name="PikaDex Widget Integration Disposable $(uuidgen)"
simulator_id=
baseline="$evidence_root/simulators-before-create.json"
xcrun simctl list devices --json > "$baseline"

verify_owned_simulator() {
    xcrun simctl list devices --json | python3 -c '
import json
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from release_verification import VerificationRunner

identities = VerificationRunner._simulator_inventory_identities
before = identities(json.loads(Path(sys.argv[2]).read_text()))
after = identities(json.load(sys.stdin))
identifier, name, runtime, device_type = sys.argv[3:]
if any(d["identifierKey"] == identifier.lower() or d["name"] == name for d in before):
    raise SystemExit("Disposable simulator identity already existed before creation")
matches = [d for d in after if d["name"] == name]
if len(matches) != 1 or (matches[0]["identifier"], matches[0]["runtime"], matches[0]["deviceTypeIdentifier"]) != (
    identifier, runtime, device_type
):
    raise SystemExit("Disposable simulator ownership could not be verified")
' "$script_dir" "$baseline" "$simulator_id" "$simulator_name" "$simulator_runtime" "$simulator_device_type"
}

cleanup_simulator() {
    local exit_status=$?
    trap - EXIT
    if [[ -n "$simulator_id" ]]; then
        if ! verify_owned_simulator || ! xcrun simctl delete "$simulator_id"; then
            echo "Could not safely remove disposable simulator $simulator_id." >&2
            if [[ "$exit_status" -eq 0 ]]; then exit_status=1; fi
        fi
    fi
    exit "$exit_status"
}
trap cleanup_simulator EXIT

if ! simulator_id=$(xcrun simctl create "$simulator_name" "$simulator_device_type" "$simulator_runtime"); then
    echo "Could not create the disposable simulator." >&2
    exit 1
fi

verify_owned_simulator
xcrun simctl boot "$simulator_id"
xcrun simctl bootstatus "$simulator_id" -b
verify_owned_simulator

xcrun simctl spawn "$simulator_id" launchctl setenv \
    PIKADEX_WIDGET_TEST_SIMULATOR_NAME "$simulator_name"
xcrun simctl spawn "$simulator_id" launchctl setenv \
    PIKADEX_WIDGET_TEST_SIMULATOR_UDID "$simulator_id"
xcrun simctl spawn "$simulator_id" launchctl setenv \
    PIKADEX_TEST_PROFILE isolated
xcrun simctl spawn "$simulator_id" launchctl setenv \
    PIKADEX_TEST_PROFILE_TOKEN "$profile_token"
xcrun simctl spawn "$simulator_id" launchctl setenv \
    PIKADEX_TEST_SIMULATOR_NAME "$simulator_name"
xcrun simctl spawn "$simulator_id" launchctl setenv \
    PIKADEX_TEST_SIMULATOR_UDID "$simulator_id"

test "$(xcrun simctl spawn "$simulator_id" launchctl getenv PIKADEX_WIDGET_TEST_SIMULATOR_NAME)" \
    = "$simulator_name"
test "$(xcrun simctl spawn "$simulator_id" launchctl getenv PIKADEX_WIDGET_TEST_SIMULATOR_UDID)" \
    = "$simulator_id"
test "$(xcrun simctl spawn "$simulator_id" launchctl getenv PIKADEX_TEST_PROFILE)" \
    = "isolated"
test "$(xcrun simctl spawn "$simulator_id" launchctl getenv PIKADEX_TEST_PROFILE_TOKEN)" \
    = "$profile_token"
test "$(xcrun simctl spawn "$simulator_id" launchctl getenv PIKADEX_TEST_SIMULATOR_NAME)" \
    = "$simulator_name"
test "$(xcrun simctl spawn "$simulator_id" launchctl getenv PIKADEX_TEST_SIMULATOR_UDID)" \
    = "$simulator_id"

export PIKADEX_TEST_PROFILE=isolated
export PIKADEX_TEST_PROFILE_TOKEN="$profile_token"
export PIKADEX_TEST_SIMULATOR_NAME="$simulator_name"
export PIKADEX_TEST_SIMULATOR_UDID="$simulator_id"
export PIKADEX_WIDGET_TEST_SIMULATOR_NAME="$simulator_name"
export PIKADEX_WIDGET_TEST_SIMULATOR_UDID="$simulator_id"

xcodebuild_args=(
    test
    -project Pokedex.xcodeproj
    -scheme UserJourneyUITests
    -destination "platform=iOS Simulator,id=$simulator_id"
    -only-testing:PokedexUITests/WidgetIntegrationTests/testWidgetRendersSelectedTeamAndOpensTeamsSection \
    -parallel-testing-enabled NO \
    -derivedDataPath "$derived_data_root"
    -resultBundlePath "$evidence_root/widget-integration.xcresult"
)
if [[ "$explicit_verification" -eq 1 ]]; then
    xcodebuild_args+=(
        -disableAutomaticPackageResolution
        -onlyUsePackageVersionsFromResolvedFile
        -skipPackageUpdates
        -clonedSourcePackagesDirPath "$cloned_packages_root"
    )
fi
if [[ -n "$database_build_setting" ]]; then
    xcodebuild_args+=("$database_build_setting")
fi

xcodebuild "${xcodebuild_args[@]}" \
    2>&1 | tee "$evidence_root/widget-integration.log"

xcrun xcresulttool get test-results summary \
    --path "$evidence_root/widget-integration.xcresult" \
    | tee "$evidence_root/widget-integration-summary.json" \
    | python3 -c '
import json
import sys

summary = json.load(sys.stdin)
passed = summary.get("passedTests", 0)
failed = summary.get("failedTests", 0)
skipped = summary.get("skippedTests", 0)
result = summary.get("result")
if result != "Passed" or passed != 1 or failed != 0 or skipped != 0:
    print(
        f"Expected one passed widget test and no failures or skips; "
        f"got result={result}, "
        f"passed={passed}, failed={failed}, skipped={skipped}.",
        file=sys.stderr,
    )
    sys.exit(1)
print("Widget integration passed once with no skips.")
'
