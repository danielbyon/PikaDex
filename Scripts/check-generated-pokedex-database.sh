#!/bin/sh

set -eu

RESOURCE_DIRECTORY="${TARGET_BUILD_DIR}/${UNLOCALIZED_RESOURCES_FOLDER_PATH}"
LEGACY_RESOURCE="${RESOURCE_DIRECTORY}/Pokedex.sqlite"
NATIVE_RESOURCE="${RESOURCE_DIRECTORY}/PokemonReference.sqlite"
PAIR_RESOURCE="${RESOURCE_DIRECTORY}/CatalogPair.json"
EXPLICIT_PAIR=NO

resource_directory_is_safe() {
    /usr/bin/env python3 -I -B - "${TARGET_BUILD_DIR}" "${UNLOCALIZED_RESOURCES_FOLDER_PATH}" <<'PY'
import os
import stat
import sys
from pathlib import Path, PurePosixPath

try:
    build_root = Path(sys.argv[1]).resolve()
    relative = PurePosixPath(sys.argv[2])
    if relative.is_absolute() or not relative.parts or ".." in relative.parts:
        raise ValueError("resource path escapes the product build directory")
    target = build_root.joinpath(*relative.parts)
    current = build_root
    for component in relative.parts:
        current = current / component
        try:
            information = os.lstat(current)
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(information.st_mode):
            raise ValueError(f"resource path contains a symbolic link: {current}")
        if not stat.S_ISDIR(information.st_mode):
            raise ValueError(f"resource path component is not a directory: {current}")
except (OSError, ValueError) as error:
    print(f"error: unsafe catalog resource directory: {error}", file=sys.stderr)
    raise SystemExit(1)
PY
}

remove_resource_pair() {
    /usr/bin/env python3 -I -B - "${TARGET_BUILD_DIR}" "${UNLOCALIZED_RESOURCES_FOLDER_PATH}" <<'PY'
import os
import stat
import sys
from pathlib import Path, PurePosixPath

try:
    # Resolve the root as the resource path check does before opening it without following child links.
    build_root = Path(sys.argv[1]).resolve(strict=True)
    relative = PurePosixPath(sys.argv[2])
    if relative.is_absolute() or not relative.parts or ".." in relative.parts:
        raise ValueError("resource path escapes the product build directory")

    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        current = os.open(build_root, directory_flags)
    except FileNotFoundError:
        raise StopIteration
    try:
        for component in relative.parts:
            try:
                child = os.open(component, directory_flags, dir_fd=current)
            except FileNotFoundError:
                raise StopIteration
            except OSError:
                information = os.stat(component, dir_fd=current, follow_symlinks=False)
                if stat.S_ISLNK(information.st_mode):
                    os.unlink(component, dir_fd=current)
                    raise StopIteration
                raise
            os.close(current)
            current = child

        for name in (
            "CatalogPair.json",
            "Pokedex.sqlite",
            "PokemonReference.sqlite",
            "Pokedex.sqlite-wal",
            "Pokedex.sqlite-shm",
            "Pokedex.sqlite-journal",
            "PokemonReference.sqlite-wal",
            "PokemonReference.sqlite-shm",
            "PokemonReference.sqlite-journal",
        ):
            try:
                information = os.stat(name, dir_fd=current, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if stat.S_ISDIR(information.st_mode):
                raise IsADirectoryError(name)
            os.unlink(name, dir_fd=current)
    finally:
        os.close(current)
except StopIteration:
    pass
except (OSError, ValueError) as error:
    print(f"error: could not safely invalidate catalog resources: {error}", file=sys.stderr)
    raise SystemExit(1)
PY
}

fail_build_phase() {
    exit_status="$1"
    shift
    if ! remove_resource_pair; then
        echo "error: could not invalidate the previously packaged catalog pair." >&2
        exit 1
    fi
    echo "error: $*" >&2
    exit "${exit_status}"
}

if ! resource_directory_is_safe; then
    fail_build_phase 2 "refusing to select catalog resources through an unsafe product path."
fi

if [ "${PIKADEX_GENERATED_DATABASE_PATH+x}" = x ] || \
   [ "${PIKADEX_NATIVE_DATABASE_PATH+x}" = x ] || \
   [ "${PIKADEX_CATALOG_PAIR_DESCRIPTOR_PATH+x}" = x ] || \
   [ "${PIKADEX_GENERATED_DATABASE_SHA256+x}" = x ] || \
   [ "${PIKADEX_NATIVE_DATABASE_SHA256+x}" = x ] || \
   [ "${PIKADEX_CATALOG_PAIR_DESCRIPTOR_SHA256+x}" = x ]; then
    EXPLICIT_PAIR=YES
    LEGACY_DATABASE="${PIKADEX_GENERATED_DATABASE_PATH:-}"
    NATIVE_DATABASE="${PIKADEX_NATIVE_DATABASE_PATH:-}"
    PAIR_DESCRIPTOR="${PIKADEX_CATALOG_PAIR_DESCRIPTOR_PATH:-}"
    EXPECTED_LEGACY_SHA256="${PIKADEX_GENERATED_DATABASE_SHA256:-}"
    EXPECTED_NATIVE_SHA256="${PIKADEX_NATIVE_DATABASE_SHA256:-}"
    EXPECTED_PAIR_SHA256="${PIKADEX_CATALOG_PAIR_DESCRIPTOR_SHA256:-}"
    for value in "${LEGACY_DATABASE}" "${NATIVE_DATABASE}" "${PAIR_DESCRIPTOR}" \
        "${EXPECTED_LEGACY_SHA256}" "${EXPECTED_NATIVE_SHA256}" "${EXPECTED_PAIR_SHA256}"; do
        if [ -z "${value}" ]; then
            fail_build_phase 2 "an explicit catalog build requires both databases, the pair descriptor, and their verified hashes."
        fi
    done
    for path in "${LEGACY_DATABASE}" "${NATIVE_DATABASE}" "${PAIR_DESCRIPTOR}"; do
        case "${path}" in
            /*) ;;
            *)
                fail_build_phase 2 "explicit catalog paths must be absolute."
                ;;
        esac
    done
else
    LEGACY_DATABASE="${SRCROOT}/Modules/PokedexCore/Resources/Database/Pokedex.sqlite"
    NATIVE_DATABASE="${SRCROOT}/Modules/PokedexCore/Resources/Database/PokemonReference.sqlite"
    PAIR_DESCRIPTOR="${SRCROOT}/Modules/PokedexCore/Resources/Database/CatalogPair.json"
    EXPECTED_LEGACY_SHA256="${PIKADEX_GENERATED_DATABASE_SHA256:-}"
    EXPECTED_NATIVE_SHA256="${PIKADEX_NATIVE_DATABASE_SHA256:-}"
    EXPECTED_PAIR_SHA256="${PIKADEX_CATALOG_PAIR_DESCRIPTOR_SHA256:-}"
fi

require_standalone_file() {
    file="$1"
    label="$2"
    if [ ! -f "${file}" ] || [ -L "${file}" ] || [ ! -s "${file}" ]; then
        fail_build_phase 1 "${label} is missing, empty, or not a regular file: ${file}"
    fi
    for suffix in -wal -shm -journal; do
        if [ -e "${file}${suffix}" ] || [ -L "${file}${suffix}" ]; then
            fail_build_phase 1 "${label} has a SQLite sidecar: ${file}${suffix}"
        fi
    done
}

sha256_file() {
    digest=$(/usr/bin/shasum -a 256 < "$1") || fail_build_phase 1 "Could not hash $2."
    printf '%s' "${digest%% *}"
}

source_parent_directory() {
    case "$1" in
        */*) parent_directory="${1%/*}" ;;
        *) parent_directory="." ;;
    esac
    if [ -z "${parent_directory}" ]; then
        parent_directory=/
    fi
    printf '%s' "${parent_directory}"
}

source_directory_identity() {
    /usr/bin/stat -f '%d:%i' "$1" 2>/dev/null
}

validate_pair() {
    legacy_path="$1"
    native_path="$2"
    descriptor_path="$3"
    expected_legacy="$4"
    expected_native="$5"
    expected_descriptor="$6"
    if ! /usr/bin/env python3 -I -B - "${legacy_path}" "${native_path}" "${descriptor_path}" \
        "${expected_legacy}" "${expected_native}" "${expected_descriptor}" <<'PY'
import hashlib
import json
import os
import sqlite3
import stat
import sys
from urllib.parse import quote

legacy_path, native_path, descriptor_path, expected_legacy, expected_native, expected_descriptor = sys.argv[1:]
expected_names = {
    "legacy": (legacy_path, "Pokedex.sqlite", "CoreData"),
    "native": (native_path, "PokemonReference.sqlite", "PokemonReference"),
}

def fail(message):
    raise SystemExit(message)

def unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            fail(f"Catalog pair descriptor has duplicate key {key}")
        value[key] = item
    return value

def digest(path):
    value = hashlib.sha256()
    with open(path, "rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()

try:
    with open(descriptor_path, "rb") as source:
        descriptor_bytes = source.read()
    descriptor = json.loads(descriptor_bytes, object_pairs_hook=unique_object)
except (OSError, UnicodeError, json.JSONDecodeError) as error:
    fail(f"Catalog pair descriptor is unreadable: {error}")

if (
    not isinstance(descriptor, dict)
    or set(descriptor) != {"format", "schemaVersion", "generationID", "inputIdentity", "artifacts"}
    or descriptor.get("format") != "PokedexCatalogPair"
    or type(descriptor.get("schemaVersion")) is not int
    or descriptor["schemaVersion"] != 1
):
    fail("Catalog pair descriptor format or version is unsupported")
if not isinstance(descriptor.get("generationID"), str) or not descriptor["generationID"]:
    fail("Catalog pair descriptor has no generation identity")
if not isinstance(descriptor.get("inputIdentity"), str) or not descriptor["inputIdentity"]:
    fail("Catalog pair descriptor has no reviewed input identity")
if len(descriptor["inputIdentity"]) != 64 or any(c not in "0123456789abcdef" for c in descriptor["inputIdentity"]):
    fail("Catalog pair reviewed input identity is not a lowercase SHA-256 digest")
artifacts = descriptor.get("artifacts")
if not isinstance(artifacts, dict) or set(artifacts) != {"legacy", "native"}:
    fail("Catalog pair descriptor does not name exactly two catalog formats")
descriptor_hash = hashlib.sha256(descriptor_bytes).hexdigest()
if expected_descriptor and descriptor_hash != expected_descriptor:
    fail("Catalog pair descriptor differs from validated evidence")

generation_id = descriptor["generationID"]
for key, (path, file_name, format_name) in expected_names.items():
    artifact = artifacts.get(key)
    if not isinstance(artifact, dict):
        fail(f"Catalog pair descriptor has no {key} artifact")
    expected_keys = (
        {"fileName", "format", "sha256", "bytes", "generationID"}
        if key == "legacy"
        else {"fileName", "format", "schemaVersion", "scope", "sha256", "bytes", "generationID"}
    )
    if set(artifact) != expected_keys:
        fail(f"Catalog pair {key} artifact has an unexpected shape")
    if artifact.get("fileName") != file_name or artifact.get("format") != format_name:
        fail(f"Catalog pair descriptor identifies the wrong {key} artifact")
    if artifact.get("generationID") != generation_id:
        fail(f"Catalog pair mixes {key} and pair generations")
    if key == "native" and (
        type(artifact.get("schemaVersion")) is not int
        or artifact.get("schemaVersion") != 3
        or not isinstance(artifact.get("scope"), str)
        or not artifact["scope"]
    ):
        fail("Catalog pair descriptor has incomplete native schema identity")
    try:
        information = os.lstat(path)
    except OSError as error:
        fail(f"Could not inspect {key} catalog: {error}")
    if not stat.S_ISREG(information.st_mode) or information.st_size <= 0:
        fail(f"{key} catalog is not a nonempty regular file")
    expected_hash = artifact.get("sha256")
    expected_bytes = artifact.get("bytes")
    if (
        not isinstance(expected_hash, str)
        or len(expected_hash) != 64
        or any(character not in "0123456789abcdef" for character in expected_hash)
        or type(expected_bytes) is not int
        or expected_bytes <= 0
    ):
        fail(f"Catalog pair descriptor has an invalid {key} file identity")
    if digest(path) != expected_hash or information.st_size != expected_bytes:
        fail(f"{key} catalog does not match its pair descriptor")
    supplied_hash = expected_legacy if key == "legacy" else expected_native
    if supplied_hash and expected_hash != supplied_hash:
        fail(f"{key} catalog differs from validated build evidence")

native_artifact = artifacts["native"]
native_uri = "file:" + quote(os.path.abspath(native_path), safe="/") + "?mode=ro&immutable=1"
try:
    with sqlite3.connect(native_uri, uri=True) as database:
        metadata_rows = database.execute(
            "SELECT format, version, scope, inputIdentity, generationID FROM catalogMetadata"
        ).fetchall()
except (OSError, sqlite3.Error) as error:
    fail(f"Native catalog metadata is unreadable: {error}")
if len(metadata_rows) != 1:
    fail("Native catalog must contain exactly one metadata record")
native_format, native_version, native_scope, native_identity, native_generation = metadata_rows[0]
if (
    native_format != "PokemonReference"
    or native_version != 3
    or native_version != native_artifact.get("schemaVersion")
    or native_scope != native_artifact.get("scope")
    or native_identity != descriptor["inputIdentity"]
    or native_generation != generation_id
    or native_scope != "dataset,pokemon,formsAndStats,pokedexNumbers,abilities,moves,machines,learnsets,evolutions,locations,maps,encounters,items,bagItems,berryDetails"
):
    fail("Native catalog contents differ from the supported schema or pair identity")
if expected_legacy and expected_native and expected_legacy == expected_native:
    # Equal hashes are possible only for deliberately identical files; the native reader still checks format.
    pass
PY
    then
        fail_build_phase 1 "Catalog files do not form the validated generation described by CatalogPair.json."
    fi
}

if [ "${EXPLICIT_PAIR}" != YES ] && [ ! -f "${LEGACY_DATABASE}" ] && \
   [ "${PIKADEX_SKIP_GENERATED_DATABASE_CHECK:-NO}" = "YES" ]; then
    remove_resource_pair || fail_build_phase 1 "could not remove previous catalog resources."
    exit 0
fi

require_standalone_file "${LEGACY_DATABASE}" "Selected legacy catalog"
require_standalone_file "${NATIVE_DATABASE}" "Selected native catalog"
if [ ! -f "${PAIR_DESCRIPTOR}" ] || [ -L "${PAIR_DESCRIPTOR}" ] || [ ! -s "${PAIR_DESCRIPTOR}" ]; then
    fail_build_phase 1 "Catalog pair descriptor is missing, empty, or not a regular file: ${PAIR_DESCRIPTOR}"
fi

selected_legacy_source_directory=$(source_parent_directory "${LEGACY_DATABASE}")
selected_native_source_directory=$(source_parent_directory "${NATIVE_DATABASE}")
selected_pair_source_directory=$(source_parent_directory "${PAIR_DESCRIPTOR}")
selected_legacy_source_identity=$(source_directory_identity "${selected_legacy_source_directory}") || \
    fail_build_phase 1 "Could not identify the selected legacy catalog source directory."
selected_native_source_identity=$(source_directory_identity "${selected_native_source_directory}") || \
    fail_build_phase 1 "Could not identify the selected native catalog source directory."
selected_pair_source_identity=$(source_directory_identity "${selected_pair_source_directory}") || \
    fail_build_phase 1 "Could not identify the selected pair descriptor source directory."

if [ "${EXPLICIT_PAIR}" = YES ]; then
    for digest in "${EXPECTED_LEGACY_SHA256}" "${EXPECTED_NATIVE_SHA256}" "${EXPECTED_PAIR_SHA256}"; do
        if [ "${#digest}" -ne 64 ]; then
            fail_build_phase 1 "Explicit catalog identity must use a SHA-256 digest."
        fi
    done
fi

selected_legacy_digest=$(sha256_file "${LEGACY_DATABASE}" "the selected legacy catalog")
selected_native_digest=$(sha256_file "${NATIVE_DATABASE}" "the selected native catalog")
selected_pair_digest=$(sha256_file "${PAIR_DESCRIPTOR}" "the selected catalog pair descriptor")
if [ -n "${EXPECTED_LEGACY_SHA256}" ] && [ "${selected_legacy_digest}" != "${EXPECTED_LEGACY_SHA256}" ]; then
    fail_build_phase 1 "Selected Pokedex.sqlite differs from the verified legacy catalog."
fi
if [ -n "${EXPECTED_NATIVE_SHA256}" ] && [ "${selected_native_digest}" != "${EXPECTED_NATIVE_SHA256}" ]; then
    fail_build_phase 1 "Selected PokemonReference.sqlite differs from the verified native catalog."
fi
if [ -n "${EXPECTED_PAIR_SHA256}" ] && [ "${selected_pair_digest}" != "${EXPECTED_PAIR_SHA256}" ]; then
    fail_build_phase 1 "Selected CatalogPair.json differs from validated pair evidence."
fi
validate_pair "${LEGACY_DATABASE}" "${NATIVE_DATABASE}" "${PAIR_DESCRIPTOR}" \
    "${EXPECTED_LEGACY_SHA256}" "${EXPECTED_NATIVE_SHA256}" "${EXPECTED_PAIR_SHA256}"

if ! /usr/bin/osascript -l JavaScript - "${LEGACY_DATABASE}" "${PAIR_DESCRIPTOR}" <<'JXA'
ObjC.import("CoreData")
function run(argv) {
    const url = $.NSURL.fileURLWithPath($(argv[0]))
    const pairURL = $.NSURL.fileURLWithPath($(argv[1]))
    const pairData = $.NSData.dataWithContentsOfURL(pairURL)
    if (!pairData || pairData.isNil()) throw Error("Cannot read catalog pair descriptor")
    const pairError = Ref()
    const pair = $.NSJSONSerialization.JSONObjectWithDataOptionsError(pairData, 0, pairError)
    if (!pair || pair.isNil()) throw Error("Cannot decode catalog pair descriptor")
    const generationID = ObjC.unwrap(pair.objectForKey($("generationID")))
    if (!generationID) throw Error("Catalog pair descriptor has no generation identity")
    const options = $.NSMutableDictionary.alloc.init
    options.setObjectForKey($(true), $.NSReadOnlyPersistentStoreOption)
    const metadata = $.NSPersistentStoreCoordinator.metadataForPersistentStoreOfTypeURLOptionsError(
        $.NSSQLiteStoreType, url, options, Ref()
    )
    if (!metadata || metadata.isNil()) throw Error("Cannot read Core Data store metadata")
    const storeUUID = ObjC.unwrap(metadata.objectForKey($.NSStoreUUIDKey))
    if (!storeUUID || storeUUID !== generationID)
        throw Error("Legacy Core Data store UUID differs from the catalog pair generation")
    const hashes = metadata.objectForKey($.NSStoreModelVersionHashesKey)
    const expected = {
        StoredAbility: "wv7zWY5S88BkYr2JNXjxUMabedL06DDooWGBcViNsW0=",
        StoredBagItemInfo: "fhL2as6mKwuZ+13JzpH4B5vu4nLTDAQ2ohO85v/1Pw8=",
        StoredBerryItemInfo: "Dt1viYNgTYwepPnTjz9V+GO5QfaWbwXYFT0KEGvEYDY=",
        StoredEvolution: "t7nzLxVATVYpHgC3yUSqm3XHHKZ9vT3V0QBETQ1zGDA=",
        StoredItem: "2bfUUl/UJE0tXTv4QHqsOyNKeqJc5kv1dWrUcPUk3Jc=",
        StoredLearnsetEntry: "baT8YXodNn9YWm0JrNYeVLMeBRJaQ1y1V20xf2NFVyo=",
        StoredLocation: "azVCKHU9KpdJ7qBkV7nKVbFAy+IaEMKfRHCRr301+Ao=",
        StoredLocationMap: "WD+pQoB0hDFrSF6a0EFhn41kWFNQcbioVGPr8P0Sb2g=",
        StoredLocationPokemon: "geO7Zd/ylbbDVTIwwzZRk1q90JZoJ1xusbM/2EXjUmI=",
        StoredMachine: "eWHFptwkMlQzk80Or666qFI/IXF92lTDngSCSn/trtk=",
        StoredMove: "jRQSZGNLTlML5jCjgE1OklcFs2XHeRpM7n3gZ7BI8zw=",
        StoredPokedexNumbers: "TaO/xOxn+HfWwrxigT0zoRgQbWt+gID78i7eBkW5YuE=",
        StoredPokemon: "WJy7Whs9BcSx9lfNyMjm+4ufgzkoMW/tBnz5Y6hWWrg=",
        StoredPokemonForm: "YO2+p4NzP8XdAg8oUY91FJJdLGqmhU9vJ14lGxEvN1A=",
        StoredStats: "klfulnH1rs37SDoO/tx2NbpKpQmBpCooSqLiTytgQpo="
    }
    if (!hashes || hashes.isNil() || Number(hashes.count) !== Object.keys(expected).length)
        throw Error("Catalog entity count differs from the Pokedex model")
    for (const name of Object.keys(expected)) {
        const hash = hashes.objectForKey($(name))
        if (hash.isNil() || ObjC.unwrap(hash.base64EncodedStringWithOptions(0)) !== expected[name])
            throw Error("Incompatible Pokedex model version hash for " + name)
    }
}
JXA
then
    fail_build_phase 1 "Selected Pokedex.sqlite lacks the complete legacy Core Data catalog metadata."
fi

recheck_source_directory() {
    source_recheck_directory="$1"
    source_recheck_expected_identity="$2"
    source_recheck_label="$3"
    source_recheck_current_identity=$(source_directory_identity "${source_recheck_directory}") || \
        fail_build_phase 1 "The selected ${source_recheck_label} source directory is no longer available."
    if [ "${source_recheck_current_identity}" != "${source_recheck_expected_identity}" ]; then
        fail_build_phase 1 "The selected ${source_recheck_label} source directory changed after validation."
    fi
}

recheck_source_directory "${selected_pair_source_directory}" "${selected_pair_source_identity}" "pair descriptor"
recheck_source_directory "${selected_legacy_source_directory}" "${selected_legacy_source_identity}" "legacy catalog"
recheck_source_directory "${selected_native_source_directory}" "${selected_native_source_identity}" "native catalog"
rechecked_legacy_digest=$(sha256_file "${LEGACY_DATABASE}" "the rechecked legacy catalog")
if [ "${rechecked_legacy_digest}" != "${selected_legacy_digest}" ]; then
    fail_build_phase 1 "Pokedex.sqlite changed after pair validation."
fi
rechecked_native_digest=$(sha256_file "${NATIVE_DATABASE}" "the rechecked native catalog")
if [ "${rechecked_native_digest}" != "${selected_native_digest}" ]; then
    fail_build_phase 1 "PokemonReference.sqlite changed after pair validation."
fi
rechecked_pair_digest=$(sha256_file "${PAIR_DESCRIPTOR}" "the rechecked catalog pair descriptor")
if [ "${rechecked_pair_digest}" != "${selected_pair_digest}" ]; then
    fail_build_phase 1 "CatalogPair.json changed after pair validation."
fi

if resource_directory_is_safe && mkdir -p "${RESOURCE_DIRECTORY}" && resource_directory_is_safe; then
    :
else
    command_status=$?
    fail_build_phase "${command_status}" "Could not create resource directory at ${RESOURCE_DIRECTORY}."
fi

# Remove the old manifest before replacing either database. The new manifest is copied last.
if [ -e "${PAIR_RESOURCE}" ] || [ -L "${PAIR_RESOURCE}" ]; then
    /bin/rm -f "${PAIR_RESOURCE}" || fail_build_phase 1 "Could not remove the previous catalog pair descriptor."
fi

copy_catalog() {
    source="$1"
    destination="$2"
    label="$3"
    if [ -L "${destination}" ]; then
        /bin/rm -f "${destination}" || fail_build_phase 1 "Could not remove symbolic link at ${destination}."
    fi
    if [ -e "${destination}" ] && [ ! -f "${destination}" ]; then
        fail_build_phase 1 "Packaged ${label} path is not a regular file: ${destination}."
    fi
    if [ ! -f "${destination}" ] || ! /usr/bin/cmp -s "${source}" "${destination}"; then
        /bin/rm -f "${destination}" || fail_build_phase 1 "Could not remove stale ${label} resource."
        /bin/cp "${source}" "${destination}" || fail_build_phase "$?" "Could not copy ${label} into ${destination}."
    fi
}

copy_catalog "${LEGACY_DATABASE}" "${LEGACY_RESOURCE}" "Pokedex.sqlite"
copy_catalog "${NATIVE_DATABASE}" "${NATIVE_RESOURCE}" "PokemonReference.sqlite"
require_standalone_file "${LEGACY_RESOURCE}" "Packaged legacy catalog"
require_standalone_file "${NATIVE_RESOURCE}" "Packaged native catalog"

packaged_legacy_digest=$(sha256_file "${LEGACY_RESOURCE}" "the packaged legacy catalog")
packaged_native_digest=$(sha256_file "${NATIVE_RESOURCE}" "the packaged native catalog")
if [ "${packaged_legacy_digest}" != "${selected_legacy_digest}" ] || \
   [ "${packaged_native_digest}" != "${selected_native_digest}" ]; then
    fail_build_phase 1 "Packaged catalog bytes differ from the selected pair."
fi

/bin/cp "${PAIR_DESCRIPTOR}" "${PAIR_RESOURCE}" || fail_build_phase "$?" "Could not copy CatalogPair.json into ${PAIR_RESOURCE}."
packaged_pair_digest=$(sha256_file "${PAIR_RESOURCE}" "the packaged pair descriptor")
if [ "${packaged_pair_digest}" != "${selected_pair_digest}" ]; then
    fail_build_phase 1 "Packaged CatalogPair.json differs from the selected pair descriptor."
fi
validate_pair "${LEGACY_RESOURCE}" "${NATIVE_RESOURCE}" "${PAIR_RESOURCE}" \
    "${EXPECTED_LEGACY_SHA256}" "${EXPECTED_NATIVE_SHA256}" "${EXPECTED_PAIR_SHA256}"
