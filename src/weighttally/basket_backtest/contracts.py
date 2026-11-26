from dataclasses import dataclass
from ..tare_deviation.contracts import Prediction

RISK_MODE = True


@dataclass(frozen=True, slots=True)
class Verification:
    method: str
    parameters: tuple
    size: int
    positives: int | None
    version: str = ''
    interval: float | None = None
    coverage: float = .85

    def __post_init__(self):
        if self.size < 0 or self.positives is not None and not 0 <= self.positives <= self.size:
            raise ValueError('校准回查计数失衡')

    @property
    def has_interval(self):
        return bool(self.version) and self.interval is not None


@dataclass(frozen=True, slots=True)
class Assessment:
    raw: Prediction
    estimate: float
    lower: float | None
    upper: float | None
    uncertain: bool
    interval_version: str = ''

    def same_version(self, version):
        return bool(self.interval_version) and self.interval_version == version


@dataclass(frozen=True, slots=True)
class CalibrationRow:
    index: int
    predicted: float | None
    observed: float | None
    count: int


@dataclass(frozen=True, slots=True)
class ModelReport:
    status: str
    count: int
    mae: float | None
    error: float | None
    buckets: tuple[CalibrationRow, ...]
    auxiliary: int | float | None
