#!/bin/sh

set -eu

if [ "${PIKADEX_GENERATED_DATABASE_PATH+x}" = x ]; then
    DATABASE_PATH="${PIKADEX_GENERATED_DATABASE_PATH}"
    if [ -z "${DATABASE_PATH}" ]; then
        echo "error: PIKADEX_GENERATED_DATABASE_PATH is set but empty." >&2
        exit 2
    fi
    case "${DATABASE_PATH}" in
        /*) ;;
        *)
            echo "error: PIKADEX_GENERATED_DATABASE_PATH must be an absolute path." >&2
            exit 2
            ;;
    esac
else
    DATABASE_PATH="${SRCROOT}/Modules/PokedexCore/Resources/Database/Pokedex.sqlite"
fi
RESOURCE_DIRECTORY="${TARGET_BUILD_DIR}/${UNLOCALIZED_RESOURCES_FOLDER_PATH}"
RESOURCE_PATH="${RESOURCE_DIRECTORY}/Pokedex.sqlite"

fail_build_phase() {
    exit_status="$1"
    shift
    if [ -f "${RESOURCE_PATH}" ] || [ -L "${RESOURCE_PATH}" ]; then
        rm -f "${RESOURCE_PATH}" || true
    fi
    echo "error: $*" >&2
    exit "${exit_status}"
}

require_clean_destination() {
    for suffix in -wal -shm -journal; do
        if [ -e "${RESOURCE_PATH}${suffix}" ] || [ -L "${RESOURCE_PATH}${suffix}" ]; then
            fail_build_phase 1 "Packaged legacy catalog has a SQLite sidecar: ${RESOURCE_PATH}${suffix}"
        fi
    done
}

require_clean_destination

if [ ! -f "${DATABASE_PATH}" ] || [ -L "${DATABASE_PATH}" ] || [ ! -s "${DATABASE_PATH}" ]; then
    if [ "${PIKADEX_GENERATED_DATABASE_PATH+x}" != x ] && [ "${PIKADEX_SKIP_GENERATED_DATABASE_CHECK:-NO}" = "YES" ]; then
        rm -f "${RESOURCE_PATH}"
        exit 0
    fi

    fail_build_phase 1 "Generated Pokedex.sqlite is missing, empty, or not a regular file at ${DATABASE_PATH}. Run Scripts/pokedex-data-pipeline generate, then build again."
fi

for suffix in -wal -shm -journal; do
    if [ -e "${DATABASE_PATH}${suffix}" ] || [ -L "${DATABASE_PATH}${suffix}" ]; then
        fail_build_phase 1 "Selected legacy catalog has a SQLite sidecar: ${DATABASE_PATH}${suffix}"
    fi
done

# Check the selected file before accepting a matching resource from a previous build.
digest=$(/usr/bin/shasum -a 256 < "${DATABASE_PATH}") || fail_build_phase 1 "Could not hash the selected catalog."
selected_digest=${digest%% *}
if [ "${PIKADEX_GENERATED_DATABASE_SHA256+x}" = x ] && [ "${selected_digest}" != "${PIKADEX_GENERATED_DATABASE_SHA256}" ]; then
    fail_build_phase 1 "Selected Pokedex.sqlite differs from the verified legacy catalog."
fi

if ! /usr/bin/osascript -l JavaScript - "${DATABASE_PATH}" <<'JXA'
ObjC.import("CoreData")
function run(argv) {
    const url = $.NSURL.fileURLWithPath($(argv[0]))
    const options = $.NSMutableDictionary.alloc.init
    options.setObjectForKey($(true), $.NSReadOnlyPersistentStoreOption)
    const metadata = $.NSPersistentStoreCoordinator.metadataForPersistentStoreOfTypeURLOptionsError(
        $.NSSQLiteStoreType, url, options, Ref()
    )
    if (!metadata || metadata.isNil()) throw Error("Cannot read Core Data store metadata")
    const hashes = metadata.objectForKey($.NSStoreModelVersionHashesKey)
    // The build phase runs before the framework's compiled model is available.
    // These are the public entityVersionHashesByName from the current Pokedex.mom.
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

if mkdir -p "${RESOURCE_DIRECTORY}"; then
    :
else
    command_status=$?
    fail_build_phase "${command_status}" "Could not create resource directory at ${RESOURCE_DIRECTORY}."
fi

# Compare bytes rather than timestamps so reused build products cannot retain a
# catalog from a different candidate, while unchanged resources avoid a rewrite.
if [ -L "${RESOURCE_PATH}" ]; then
    if ! /bin/rm -f "${RESOURCE_PATH}"; then
        fail_build_phase 1 "Could not remove symbolic link at ${RESOURCE_PATH}."
    fi
fi
if [ -e "${RESOURCE_PATH}" ] && [ ! -f "${RESOURCE_PATH}" ]; then
    fail_build_phase 1 "Packaged Pokedex.sqlite path is not a regular file: ${RESOURCE_PATH}."
fi
if [ ! -f "${RESOURCE_PATH}" ] || ! /usr/bin/cmp -s "${DATABASE_PATH}" "${RESOURCE_PATH}"; then
    /bin/cp "${DATABASE_PATH}" "${RESOURCE_PATH}" || fail_build_phase "$?" "Could not copy generated Pokedex.sqlite into ${RESOURCE_PATH}."
fi

packaged=$(/usr/bin/shasum -a 256 < "${RESOURCE_PATH}") || fail_build_phase 1 "Could not hash the packaged catalog."
if [ "${packaged%% *}" != "${selected_digest}" ]; then
    fail_build_phase 1 "Packaged Pokedex.sqlite differs from the selected legacy catalog."
fi
require_clean_destination
