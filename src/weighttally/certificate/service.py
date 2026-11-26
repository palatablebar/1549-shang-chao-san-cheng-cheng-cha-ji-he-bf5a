from .contracts import Revocation, SignedTicket, SigningLedger, fingerprint


def read_revocations(payload):
    """Normalise and de-duplicate a revocation list.

    Submitting the same revocation twice is a retry, not two withdrawals: the
    identity set keeps it from occupying a station twice or shifting the ledger.
    """
    if payload is None:
        return ()
    if not isinstance(payload, (tuple, list)):
        raise ValueError('撤证清单必须是数组')
    seen = set()
    items = []
    for entry in payload:
        if isinstance(entry, Revocation):
            candidate = entry
        elif isinstance(entry, str):
            candidate = Revocation(entry)
        elif isinstance(entry, dict):
            if entry.keys() - {'key', 'revision'}:
                raise ValueError('撤证字段无效')
            candidate = Revocation(entry.get('key'), entry.get('revision'))
        else:
            raise ValueError('撤证须为单号或对象')
        if candidate.identity() in seen:
            continue
        seen.add(candidate.identity())
        items.append(candidate)
    return tuple(items)


def revocation_stamp(revocations):
    return fingerprint(sorted(item.identity() for item in revocations))


def drop_revoked(records, revocations):
    """Remove withdrawn samples before any fitting, training or calibration."""
    if not revocations:
        return tuple(records), ()
    kept = []
    removed = []
    for record in records:
        if any(item.matches(record) for item in revocations):
            removed.append(record)
        else:
            kept.append(record)
    return tuple(kept), tuple(removed)


def build_tickets(jobs, predictions, version):
    indexed = {point.key: point for point in predictions}
    tickets = []
    for job in jobs:
        point = indexed[job.key]
        interval_version = getattr(job, 'interval_version', '')
        has_interval = interval_version and job.lower is not None and job.upper is not None
        tickets.append(SignedTicket(
            key=job.key, revision=point.revision, state=job.state, cost=job.cost,
            estimate=job.estimate, lower=job.lower, upper=job.upper,
            score_version=version, interval_version=interval_version if has_interval else '',
            basis_version=version,
            basis=tuple(point.basis), borrowed=point.borrowed, reason=job.reason))
    return tuple(tickets)


def sign_ledger(run_id, version, capacity, revocations, jobs, predictions, blocked=()):
    tickets = build_tickets(jobs, predictions, version)
    for ticket in tickets:
        if ticket.signed and not ticket.version_consistent():
            raise ArithmeticError(f'{ticket.key} 缺少同版校准区间，不能签发')
    return SigningLedger(run_id, version, capacity, revocation_stamp(revocations),
                         tuple(revocations), tickets, tuple(sorted(set(blocked)))).check()


def invalidate(ledger, revocations):
    """List the previously signed tickets whose reference basis was withdrawn."""
    if ledger is None:
        return ()
    revoked = read_revocations(revocations)
    return tuple(ticket.key for ticket in ledger.tickets if ticket.affected(revoked))


def restore(ledger, revocations, blocked=()):
    """Restore the still-usable tickets of an older ledger after a failed rerun.

    Affected tickets are dropped and permanently barred from re-signing.  Every
    untouched ticket keeps its original version and is counted once, so the same
    withdrawal retried any number of times neither shifts the ledger nor
    occupies a station twice.
    """
    if isinstance(ledger, dict):
        ledger = SigningLedger.from_evidence(ledger)
    revoked = read_revocations(revocations)
    barred = set(ledger.blocked) | set(blocked)
    survivors = []
    dropped = []
    for ticket in ledger.tickets:
        if ticket.affected(revoked) or ticket.key in barred:
            dropped.append(ticket)
            barred.add(ticket.key)
        else:
            survivors.append(ticket)
    restored = SigningLedger(ledger.run_id, ledger.version, ledger.capacity,
                             revocation_stamp(revoked), revoked, tuple(survivors),
                             tuple(sorted(barred)))
    restored.check()
    return restored, tuple(ticket.key for ticket in dropped)


def version_rows(tickets):
    return [{'单号': ticket.key, '分数版本': ticket.score_version or '—',
             '区间版本': ticket.interval_version or '—', '签发依据版本': ticket.basis_version or '—',
             '同版': ticket.version_consistent(), '处置': ticket.state}
            for ticket in tickets]
