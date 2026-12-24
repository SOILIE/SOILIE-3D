"""Source-only metric distance sensitivity; never consult evaluation judgments."""
from pathlib import Path
import argparse
import hashlib
import json
import zlib
import numpy as np
import pandas as pd


def audit(path):
    d = pd.read_csv(path)
    total = len(d)
    keys = ["objectA", "objectB", "objectC"]
    columns = ["distanceAB", "distanceAC", "distanceAO"]
    values = d[columns]
    if not np.isfinite(values).all().all() or not (values > 0).all().all():
        raise ValueError("Expected finite positive source distances")
    d = d[d.groupby(keys).distanceAB.transform("size") >= 20].copy()
    d[["x", "y", "z"]] = np.log(d[columns].values)
    residual = d[["x", "y", "z"]] - d.groupby(keys)[["x", "y", "z"]].transform("mean")
    anchors = d.objectA.astype(str) + "|" + d.objectB.astype(str)
    fold = np.array([zlib.crc32(q.encode()) % 5 for q in anchors])
    x = residual.x.to_numpy()
    sums = np.zeros((2, 3))
    exponents = []
    for f in range(5):
        train = fold != f
        test = ~train
        a = x[train]
        b = []
        for i,c in enumerate(["y","z"]):
            y = residual[c].to_numpy()
            beta = np.dot(a,y[train])/np.dot(a,a)
            b.append(float(beta))
            t,v = y[test],x[test]
            sums[i] += [np.sum(t*t),np.sum((t-v)**2),np.sum((t-beta*v)**2)]
        exponents.append(b)
    rmse = np.sqrt(2*sums/len(d))
    fingerprint=hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b""):
            fingerprint.update(chunk)
    return {"sourceSha256":fingerprint.hexdigest(),"sourceRows":total,
            "eligibleRows":len(d),"minimumRowsPerOrderedTriple":20,
            "eligibleOrderedTriples":d.groupby(keys).ngroups,"orderedAnchorPairs":anchors.nunique(),
            "folds":"CRC32 of ordered anchor class pair modulo 5",
            "distanceOrder":["AC","AO"],"methodOrder":["absolute","proportional","partial"],
            "partialFitExponentsByFold":exponents,"expectedPairLogRmse":rmse.tolist(),
            "partialRelativeSquaredErrorImprovement":(1-sums[:,2]/sums[:,0]).tolist()}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",type=Path,default=Path("data/triplets.csv"))
    args=p.parse_args()
    print(json.dumps(audit(args.source),indent=2))
