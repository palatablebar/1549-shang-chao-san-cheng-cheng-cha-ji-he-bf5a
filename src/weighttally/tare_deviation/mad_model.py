from collections import defaultdict
from math import expm1
from statistics import median

CHAIN = '__chain__'


def robust_reference(vectors):
    columns = tuple(zip(*vectors, strict=True))
    centres = tuple(median(values) for values in columns)
    mad = tuple(median(abs(point - anchor) for point in values) for values, anchor in zip(columns, centres, strict=True))
    return centres, tuple(max(.11, 1.4826 * value) for value in mad)


def fit_kernel(rows):
    known = tuple(record for record in rows if record.outcome < .5)
    if len(known) < 8:
        known = tuple(rows)
    location = defaultdict(list)
    provenance = defaultdict(list)
    for item in known:
        location[item.cohort].append(item.values)
        provenance[item.cohort].append((item.key, getattr(item, 'revision', 0)))
    overall = robust_reference(tuple(item.values for item in known))
    calibrated = tuple((name, robust_reference(vectors)) for name, vectors in sorted(location.items()) if len(vectors) >= 10)
    local = dict(calibrated)
    basis = ((CHAIN, tuple((item.key, getattr(item, 'revision', 0)) for item in known)),) + tuple((name, tuple(provenance[name])) for name in sorted(local))
    return (overall, calibrated), basis, (('组内标定台', len(calibrated)), ('正常基线票', len(known)))


def reference_basis(basis, cohort):
    """Return (sample keys used, borrowed_from_other_zone).

    A zone with its own calibration uses only its local samples.  Otherwise the
    kernel falls back to the chain reference built from every zone, which means
    the ticket is borrowing other zones' samples.
    """
    mapping = dict(basis)
    chain = mapping.get(CHAIN, ())
    local = mapping.get(cohort)
    if local is not None:
        return tuple(local), False
    return tuple(chain), True


def score_kernel(references, sample):
    chain, local = references
    location, scale = dict(local).get(sample.cohort, chain)
    z = tuple(abs(v - m) / s for v,m,s in zip(sample.values, location, scale, strict=True))
    combined = max(z[0], .44 * max(z[1:]))
    return -expm1(-max(0, combined - 1) / 2.1), z
