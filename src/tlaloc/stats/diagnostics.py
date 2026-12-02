"""Estructuras para documentar la validez estadística de un análisis."""
from dataclasses import asdict, dataclass, field
from typing import Any, Optional


@dataclass
class TestResult:
    name: str
    category: str
    null_hypothesis: str
    statistic: Optional[float]
    p_value: Optional[float]
    alpha: float
    # True = se rechaza H0; None = prueba no aplicable
    reject: Optional[bool]
    # True si rechazar H0 es un problema para la validez del análisis
    reject_is_problem: bool
    conclusion: str
    detail: dict = field(default_factory=dict)
    reference: str = ""

    @property
    def status(self):
        if self.reject is None:
            return "n/a"
        if self.reject and self.reject_is_problem:
            return "advertencia"
        return "ok"


@dataclass
class Interval:
    name: str
    level: float
    estimate: Optional[float]
    lower: Optional[float]
    upper: Optional[float]
    unit: str = ""
    method: str = ""


class Diagnostics:
    """Reúne pruebas, intervalos de confianza y advertencias de un análisis."""

    def __init__(self):
        self.tests: list[TestResult] = []
        self.intervals: list[Interval] = []
        self.warnings: list[str] = []
        self.assumptions: list[str] = []
        self.metrics: dict[str, Any] = {}

    def add_test(self, test):
        self.tests.append(test)
        if test.status == "advertencia":
            self.warn(f"{test.name}: {test.conclusion}")
        return test

    def add_interval(self, interval):
        self.intervals.append(interval)

    def warn(self, message):
        if message not in self.warnings:
            self.warnings.append(message)

    def merge(self, other):
        self.tests.extend(other.tests)
        self.intervals.extend(other.intervals)
        for message in other.warnings:
            self.warn(message)
        self.assumptions.extend(a for a in other.assumptions if a not in self.assumptions)
        self.metrics.update(other.metrics)

    @property
    def validity(self):
        """Resumen: valido, con_reservas, no_concluyente, solo_intervalos o sin_pruebas."""
        applicable = [t for t in self.tests if t.reject is not None]
        if self.warnings:
            return "con_reservas"
        if applicable:
            return "valido"
        if self.tests:
            return "no_concluyente"
        return "solo_intervalos" if self.intervals else "sin_pruebas"

    def to_dict(self):
        return {
            "validez": self.validity,
            "pruebas": [{**asdict(t), "estado": t.status} for t in self.tests],
            "intervalos": [asdict(i) for i in self.intervals],
            "advertencias": list(self.warnings),
            "supuestos": list(self.assumptions),
            "metricas": self.metrics,
        }
