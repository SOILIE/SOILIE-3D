"""Quality-blind render selection from the full corrected attempted cohort.

Only scientific matching variables and frozen successful primary identities
enter selection. No checkpoint availability, renderer, reviewer or publication
state is consulted, and no files or provider requests are created.
"""
from collections import Counter
import hashlib
import json

from serverless.benchmark.stimuli import digest, select_pairs
from serverless.cloud_benchmark.corrected_outcomes import verify_measured_rows


BASELINES = ("layoutgpt", "infinigen_controlled")
ROOMS = ("bedroom", "living_room")
PAIR_LIMIT = 120
POLICY = "publication-uniform-v2"


def prepare(cohort, measured_raw):
    if cohort.get("complete") is not True or hashlib.sha256(measured_raw).hexdigest() != cohort.get("measurementsSha256"):
        raise ValueError("Corrected measured evidence differs")
    rows = json.loads(measured_raw)["rows"]
    ledger = verify_measured_rows(cohort["outcomeLedger"], rows)
    if cohort.get("soilieScenes") != ledger["sceneCount"]:
        raise ValueError("Corrected successful layout count differs")
    expected_baselines = {(b,r):PAIR_LIMIT for b in BASELINES for r in ROOMS}
    actual_baselines = Counter((row["scene"]["model"],row["scene"]["roomType"]) for row in rows
                               if row["scene"]["model"] != "soilie")
    if actual_baselines != expected_baselines:
        raise ValueError("Require the exact two canonical 240-room baseline banks")
    originals = {a["sceneId"]:a for a in ledger["attempts"] if a["outcome"]=="complete"}
    pairs, chosen, shortages = [], {}, {}
    for baseline in BASELINES:
        for room in ROOMS:
            subset = [row for row in rows if row["scene"]["roomType"]==room]
            matches = select_pairs(subset,limit=PAIR_LIMIT,minimum_semantic_similarity=1/3,
                                   maximum_density_difference=.25,baselines=(baseline,))
            chosen[(baseline,room)] = matches
            if len(matches) != PAIR_LIMIT:
                shortages[baseline+"/"+room] = PAIR_LIMIT-len(matches)
            for model, key, a, b in matches:
                source = originals[a["id"]]
                pairs.append({"pairId":digest([a,b])[:20],"baseline":model,"roomType":room,
                              "soilieScene":a["id"],"baselineScene":b["id"],"soilieDigest":digest(a),
                              "baselineDigest":digest(b),"matchingStratum":list(key),
                              "platform":source["platform"],"requestId":source["requestId"]})
    if len({p["pairId"] for p in pairs}) != len(pairs):
        raise ValueError("Duplicate corrected pair identity")
    ids = sorted({p["soilieScene"] for p in pairs})
    selected = []
    by_id = {row["scene"]["id"]:row["scene"] for row in rows}
    for sid in ids:
        source = originals[sid]
        selected.append({k:source[k] for k in ("sceneId","platform","requestId","request","planSha256","sourceSha256")}
                        | {"sceneSha256":digest(by_id[sid])})
    manifest = {"policy":POLICY,"originalAttemptCount":ledger["attemptCount"],
                "successfulLayoutCount":ledger["sceneCount"],"outcomeLedgerSha256":ledger["attemptsSha256"],
                "measurementsSha256":cohort["measurementsSha256"],"baselineEvidenceSha256":cohort["baselineEvidenceSha256"],
                "completePairQuotas":not shortages,"missingPairs":shortages,"pairs":pairs,
                "selectedOriginals":selected,"selectedByPlatform":dict(Counter(a["platform"] for a in selected)),
                "pairsByPlatform":dict(Counter(p["platform"] for p in pairs))}
    manifest["selectionSha256"]=digest(manifest)
    return manifest, chosen


def require_full(manifest):
    if not manifest["completePairQuotas"] or len(manifest["pairs"]) != 480:
        raise ValueError("Corrected pair quotas incomplete; do not relax calipers or replace original layouts")
    return manifest


def verify_protocol_pairs(protocols, manifest):
    """Check renderer inputs against exact frozen review packet identities."""
    require_full(manifest)
    expected = {(p["pairId"],p["soilieScene"],p["baselineScene"],p["soilieDigest"],p["baselineDigest"])
                for p in manifest["pairs"]}
    observed = [(r["caseId"],r["soilieScene"],r["baselineScene"],r["soilieDigest"],r["baselineDigest"])
                for protocol in protocols for r in protocol["stimulusEvidence"]]
    if len(observed)!=480 or set(observed)!=expected:
        raise ValueError("Review packet differs from the original corrected matched pairs")
    return True
