from dataclasses import dataclass
from hashlib import sha256
import json


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def fingerprint(value):
    return sha256(canonical(value).encode()).hexdigest()[:16]


def signing_version(feature_stamp, model_stamp, calibration_stamp):
    """One version shared by score, interval and signing basis.

    Every installed artifact (frozen feature state, fitted model and the
    calibration that supplies both the probability curve and the two-sided
    interval) contributes to the stamp.  A ticket may only be signed when all
    three of its evidence fields carry this same value.
    """
    return fingerprint(('weighttally.signoff.v1', feature_stamp, model_stamp, calibration_stamp))


@dataclass(frozen=True, slots=True)
class Revocation:
    key: str
    revision: int | None = None

    def __post_init__(self):
        if not isinstance(self.key, str) or not self.key or len(self.key) > 64 or not self.key.isprintable():
            raise ValueError('撤证单号无效')
        if self.revision is not None and (type(self.revision) is not int or not 1 <= self.revision <= 1000):
            raise ValueError('撤证版次无效')

    def matches(self, record):
        if self.key != getattr(record, 'key', None):
            return False
        return self.revision is None or self.revision == getattr(record, 'revision', None)

    def identity(self):
        return (self.key, self.revision)

    def evidence(self):
        return {'单号': self.key, '版次': self.revision if self.revision is not None else '全部'}

    def machine(self):
        return {'key': self.key, 'revision': self.revision}


@dataclass(frozen=True, slots=True)
class SignedTicket:
    """A ticket exactly as it was scored, interval-bounded and signed."""

    key: str
    revision: int
    state: str
    cost: int
    estimate: float
    lower: float | None
    upper: float | None
    score_version: str
    interval_version: str
    basis_version: str
    basis: tuple[tuple[str, int], ...] = ()
    borrowed: bool = False
    reason: str = ''

    @property
    def signed(self):
        return self.state == '已分派'

    def affected(self, revoked):
        """A prediction dies when any reference sample it used is revoked.

        A borrowed ticket lists the other zone's samples in ``basis``, so the
        same intersection invalidates it without a separate code path.
        """
        for item in revoked:
            for key, revision in self.basis:
                if item.key == key and (item.revision is None or item.revision == revision):
                    return True
        return False

    def version_consistent(self):
        return (bool(self.score_version)
                and self.score_version == self.interval_version == self.basis_version)

    def evidence(self):
        return {'单号': self.key, '版次': self.revision, '处置': self.state, '用量': self.cost,
                '估计': self.estimate, '区间下界': self.lower, '区间上界': self.upper,
                '分数版本': self.score_version or '—', '区间版本': self.interval_version or '—',
                '签发依据版本': self.basis_version or '—',
                '借用别区样本': self.borrowed,
                '引用样本': [f'{key}@{revision}' for key, revision in self.basis], '原因码': self.reason,
                '同版': self.version_consistent()}

    def machine(self):
        return {'key': self.key, 'revision': self.revision, 'state': self.state, 'cost': self.cost,
                'estimate': self.estimate, 'lower': self.lower, 'upper': self.upper,
                'score_version': self.score_version, 'interval_version': self.interval_version,
                'basis_version': self.basis_version,
                'basis': [[key, revision] for key, revision in self.basis],
                'borrowed': self.borrowed, 'reason': self.reason}


@dataclass(frozen=True, slots=True)
class SigningLedger:
    run_id: str
    version: str
    capacity: int
    revocation_stamp: str
    revocations: tuple[Revocation, ...] = ()
    tickets: tuple[SignedTicket, ...] = ()
    blocked: tuple[str, ...] = ()

    def used(self):
        return sum(ticket.cost for ticket in self.tickets if ticket.signed)

    def balance(self):
        return self.capacity - self.used()

    def states(self):
        tally = {}
        for ticket in self.tickets:
            tally[ticket.state] = tally.get(ticket.state, 0) + 1
        return tuple(sorted(tally.items()))

    def check(self, blocked=()):
        if self.capacity < 0 or self.used() > self.capacity:
            raise ArithmeticError('签发工位超过本班额度')
        barred = set(self.blocked) | set(blocked)
        seen = set()
        for ticket in self.tickets:
            if ticket.key in seen:
                raise ArithmeticError('签发凭证的单号不唯一')
            seen.add(ticket.key)
            if ticket.signed and ticket.key in barred:
                raise ArithmeticError(f'{ticket.key} 受撤证影响，不能重新签发')
            if ticket.signed and not ticket.version_consistent():
                raise ArithmeticError(f'{ticket.key} 的分数、区间和签发依据不是同一版本，不能签发')
        return self

    def evidence(self):
        return {'run_id': self.run_id, 'version': self.version, 'capacity': self.capacity,
                'revocation_stamp': self.revocation_stamp,
                'revocations': [item.machine() for item in self.revocations],
                'blocked': list(self.blocked),
                'used': self.used(), 'balance': self.balance(),
                'tickets': [item.machine() for item in self.tickets]}

    @classmethod
    def from_evidence(cls, payload):
        """Rebuild a ledger from its JSON evidence, e.g. across a failed rerun."""
        if not isinstance(payload, dict):
            raise ValueError('签发台账须为对象')
        try:
            tickets = tuple(
                SignedTicket(
                    key=row['key'], revision=row['revision'], state=row['state'], cost=row['cost'],
                    estimate=row['estimate'], lower=row['lower'], upper=row['upper'],
                    score_version=row['score_version'], interval_version=row['interval_version'],
                    basis_version=row['basis_version'],
                    basis=tuple((key, revision) for key, revision in row.get('basis', ())),
                    borrowed=bool(row.get('borrowed', False)), reason=row.get('reason', ''))
                for row in payload['tickets'])
            revocations = tuple(Revocation(row['key'], row['revision'])
                                for row in payload.get('revocations', ()))
            return cls(payload['run_id'], payload['version'], payload['capacity'],
                       payload.get('revocation_stamp', ''), revocations, tickets,
                       tuple(payload.get('blocked', ())))
        except (KeyError, TypeError) as error:
            raise ValueError('签发台账字段不完整') from error
