"""Project the retained schema-v2 snapshot into the Issue 71 comparison format."""
import collections
import csv
import hashlib
import json
import mmap
import re
from pathlib import Path

root = Path(__file__).resolve().parent
issue = root.parent
def read(path):
    return json.loads(path.read_bytes())

def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()

def save(name, value):
    (root / name).write_bytes(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode() + b"\n")

manifest = read(root / "manifest.json")
snapshot = root / "canonical-snapshot.json"
assert digest(snapshot) == manifest["semanticDigest"]
fh = snapshot.open("rb")
data = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
headers = list(re.finditer(rb'\{"name":"(Stored\w+)","records":\[', data))
offsets = {h[1].decode(): (h.end(), headers[i+1].start()-3 if i+1 < len(headers) else data.rfind(b'],"modelFingerprint"')-2) for i,h in enumerate(headers)}
games = json.loads(data[12:data.find(b',"entities"')])
schemas = {}
def records(entity):
    start, stop = offsets[entity]
    count = 0
    while start < stop:
        pos = data.find(b'},{"attributes":[', start, stop)
        if pos < 0:
            # Decode the final record up to the entity's closing array.
            raw = json.JSONDecoder().raw_decode(data[start:stop+5].decode('utf-8'))[0]
        else:
            raw = json.loads(data[start:pos+1])
        attrs = {a["name"]:a["value"] for a in raw["attributes"]}
        rels = {r["name"]:r["targetKeys"] for r in raw["relationships"]}
        signature = (sorted(attrs), sorted(rels))
        assert schemas.setdefault(entity,signature) == signature
        yield raw["key"], attrs, rels
        count += 1
        if pos < 0: break
        start = pos+2
    assert count == manifest["rowCounts"][entity], (entity,count)

families = ["dataset","pokemon","formsAndStats","pokedexNumbers","abilities"]
rows = collections.defaultdict(list)
seen = set()
def emit(family, game, kind, key, value):
    ident = encode([family,game,kind,key])
    assert ident not in seen, (family,game,kind,key)
    seen.add(ident)
    rows[family,game,kind].append(encode([family,game,key,value])+b"\n")

def fields(attrs, exclude=()):
    return {k[2:]:v for k,v in attrs.items() if k.startswith("z_") and k not in exclude}

def number(v):
    assert v.startswith("number:")
    return int(v[7:])

def string(v):
    assert v.startswith("string:")
    return v[7:]

def one(rels,k):
    v=rels[k]
    assert len(v)==1
    return v[0]

abilities = {}
for key,a,r in records("StoredAbility"):
    name = string(a["z_name"])
    abilities[key]=name
    desc = {"z_"+g for g in games}
    emit("abilities","global","records",["ability",name],fields(a,desc))
    for g in games:
        emit("abilities",g,"records",["description",name],a.get("z_"+g,"null"))

pokemon, dex, forms, stats, orders = {}, {}, {}, {}, {}
indices = {}
for key,a,r in records("StoredPokemon"):
    g = string(a["z_game"])
    species = number(a["z_index"])
    ident = [g,species]
    assert indices.setdefault(g,number(a["i_gameIndex"])) == number(a["i_gameIndex"])
    pokemon[key]=ident
    dexkey = one(r,"z_pokedexNumbers")
    assert dexkey not in dex
    dex[dexkey]=ident
    orders[key] = r["z_forms"]
    emit("pokemon",g,"records",ident,fields(a))
    emit("pokemon",g,"relationships",[ident,"pokedexNumbers"],ident)
assert set(indices)==set(games) and len(set(indices.values()))==len(games)
for g in games:
    emit("dataset",g,"records",[g],{"databaseIndex":indices[g]})

doduo = {}
for key,a,r in records("StoredPokemonForm"):
    g=string(a["z_game"])
    ident=[g,number(a["z_index"]),number(a["z_formIndex"]),string(a["z_name"])]
    parent=pokemon[one(r,"z_pokemon")]
    assert ident[:2]==parent
    forms[key]=ident
    emit("formsAndStats",g,"records",["form",*ident],fields(a))
    emit("formsAndStats",g,"relationships",[ident,"pokemon"],parent)
    for role in ["baseStats","evYield"]:
        dest=one(r,"z_"+role)
        assert dest not in stats
        stats[dest]=(ident,role)
        emit("formsAndStats",g,"relationships",[ident,role],[*ident,role])
    for role in ["primary","secondary","hidden"]:
        targets=[abilities[t] for t in r["z_"+role+"Ability"]]
        assert len(targets)<=1
        emit("abilities",g,"relationships",[ident,role],targets)
        if ident==["scarlet",84,0,"Doduo"]:
            doduo[role]=targets
for key, targets in orders.items():
    parent=pokemon[key]
    children=[forms[t] for t in targets]
    assert all(c[:2]==parent for c in children)
    assert len({c[2] for c in children})==len(children)==len({c[3] for c in children})
    emit("pokemon",parent[0],"relationships",[parent,"forms"],sorted(children,key=lambda c:c[2]))
assert sum(map(len,orders.values()))==len(forms)
for key,a,r in records("StoredStats"):
    ident,role=stats[key]
    emit("formsAndStats",ident[0],"records",["stats",*ident,role],fields(a))
assert len(stats)==manifest["rowCounts"]["StoredStats"]
dex_counts=collections.Counter()
for key,a,r in records("StoredPokedexNumbers"):
    owner=dex[key]
    assert owner==pokemon[one(r,"z_pokemon")]
    assert len(a)==31 and "z_newSinnoh" in a
    values={k[2:]:number(v) for k,v in a.items()}
    for name,n in values.items():
        dex_counts["absent" if n==-1 else "zero" if n==0 else "otherPresent"]+=1
    emit("pokedexNumbers",owner[0],"records",owner,{k:None if v==-1 else v for k,v in values.items()})
    emit("pokedexNumbers",owner[0],"relationships",[owner,"pokemon"],owner)
    if owner==["scarlet",84]: doduo["dex"]=values
assert len(dex)==manifest["rowCounts"]["StoredPokedexNumbers"]

def metrics(families, datasets):
    result={}
    for kind in ["records","relationships"]:
        ordered=sorted(line for f in families for g in datasets for line in rows[f,g,kind])
        h=hashlib.sha256()
        for line in ordered: h.update(line)
        result[kind]={"count":len(ordered),"sha256":h.hexdigest()}
    return result

buckets=["global",*games]
definition = {
    "version":1,"families":families,"datasetIndex":indices,
    "encoding":"For each records or relationships bucket, serialize [family,dataset,key,value] as compact UTF-8 JSON with recursively sorted object keys, literal Unicode, and LF terminator. Sort lines by unsigned UTF-8 bytes. SHA-256 the concatenation. An empty bucket hashes zero bytes. Keys must be unique within family, dataset and stream.",
    "values":"Pokemon, form, stats and global ability payloads use original schema-v2 typed scalar strings. Strip z_ from field names. Dataset indices, species indices, ordinals and dex numbers in keys or structured payloads are JSON integers. All identifiers are semantic. The global bucket contains exact-name ability records shared across games.",
    "recordShapes":{"dataset":"key [game], value {databaseIndex} derived from consistent stored Pokemon game indices.","pokemon":"key [game,speciesIndex], all z_ attributes.","formsAndStats":"Form key [form,game,speciesIndex,ordinal,formName], all z_ attributes. Stats key [stats,game,speciesIndex,ordinal,formName,role], six z_ attributes for baseStats or evYield.","pokedexNumbers":"key [game,speciesIndex], value object with all 31 stored dex kinds. -1 becomes JSON null; zero remains numeric zero. Each row covers every kind independently of game visibility.","abilities":"Global key [ability,exactName], all non-description z_ attributes. Per-game key [description,exactName] with canonical typed text or canonical null for absent description, including games without a description column."},
    "relationshipShapes":"Each relationship is one named field per owner, including empty collections. Pokemon: [parent,forms] = form identities in numeric ordinal order; [parent,pokedexNumbers] = dex owner identity. Forms: [form,pokemon] = parent; [form,baseStats|evYield] = form identity plus role. Dex: [owner,pokemon] = parent. Abilities: [form,primary|secondary|hidden] = [] or [exact ability name]. Reverse membership is derivable from these form slots.",
    "exclusions":"Non-scoped families and edges, all local row IDs, ability indices and caches, form lookup caches, and duplicated game index caches are excluded. Game databaseIndex is retained once per dataset. Native migration, format and physical storage metadata are outside the semantic comparison.",
    "retainedSchemaV2ScalarFields":{k:[f for f in v[0] if f.startswith("z_")] for k,v in schemas.items()},
    "dexKinds":sorted(k[2:] for k in schemas["StoredPokedexNumbers"][0]),
}
save("projection-definition.json",definition)
provenance=read(issue/"original-inputs-and-tools.json")
review=issue/"legacy/normalized-inputs/Research"
def table(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f,delimiter="\t"))
blue=review/"PokedexNumbers/Blueberry-Table 1.tsv"
national=review/"PokedexNumbers/National-Table 1.tsv"
formfile=review/"PokemonForms.tsv"
b=[r for r in table(blue) if r["name"]=="Doduo"]
n=[r for r in table(national) if r["name"]=="Doduo"]
f=[r for r in table(formfile) if r["game"]=="Scarlet" and r["formName"]=="Doduo"]
assert len(b)==len(n)==len(f)==1
reviewed_pair=[int(n[0]["national"]),int(b[0]["blueberry"])]
stored_pair=[doduo["dex"]["national"],doduo["dex"]["blueberry"]]
assert int(b[0]["national"])==int(f[0]["number"])==84 and reviewed_pair==[84,1]
assert reviewed_pair==stored_pair
assert all(doduo[k]==[f[0]["ability"+k.title()]] for k in ("primary","secondary","hidden"))
save("scarlet-doduo.json",{"identity":["scarlet",84,0,"Doduo"],"reviewedNationalBlueberry":reviewed_pair,"generatedNationalBlueberry":stored_pair,"matches":reviewed_pair==stored_pair,"generated":doduo,"reviewedRows":[n[0],b[0],f[0]],"sourceFiles":[{"normalizedPath":str(p.relative_to(issue)),"normalizedSHA256":digest(p),"originalInputSHA256":provenance["inputs"]["Research/"+str(p.relative_to(review))]} for p in (national,blue,formfile)],"dexCoverage":{"rows":len(dex),"fieldsPerRow":31,**dex_counts}})
pre=read(issue/"legacy/reports/preflight.json")["findings"]
validation=read(root/"validation-findings.json")
multiset=collections.Counter()
for phase,items in (("preflight",pre),("database",validation)):
    for item in items:
        k=item["key"]
        scoped=(k in {"Research/Pokemon.tsv","Research/PokemonForms.tsv","Research/AbilityExternalLinks.tsv","Research/AbilitiesGeneration9.json","Crawlers/Data/Abilities.json"} or k.startswith("Research/PokedexNumbers/")) if phase=="preflight" else item["entity"] in schemas
        multiset[encode({"phase":phase,"scope":"projected" if scoped else "outsideProjection",**item})]+=1
save("finding-multisets.json",{"entries":[{**json.loads(key),"occurrences":multiset[key]} for key in sorted(multiset)],"phaseCounts":{"preflight":len(pre),"database":len(validation),"originalAbilityLookup":0},"originalAbilityLookup":read(root/"lookup-discrepancies.json")})
save("projection-manifest.json",{"projectionVersion":1,"originalCommit":manifest["sourceCommit"],"crawlerRevision":provenance["crawler"],"inputIdentitySHA256":digest(issue/"original-inputs-and-tools.json"),"baselineManifestSHA256":digest(root/"manifest.json"),"semanticDigest":manifest["semanticDigest"],"byFamily":{f:metrics([f],buckets) for f in families},"byDataset":{g:metrics(families,[g]) for g in buckets},"byFamilyAndDataset":{f:{g:metrics([f],[g]) for g in buckets} for f in families},"total":metrics(families,buckets),"artifactSHA256":{p:digest(root/p) for p in ["projection-definition.json","finding-multisets.json","scarlet-doduo.json","project.py"]}})
