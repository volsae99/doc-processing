from dataclasses import dataclass, field

AUTO_APPROVE_THRESHOLD = 0.82

# Weights must sum to 1.0
WEIGHTS = {
    "pydantic_valid":       0.30,
    "required_fields":      0.20,
    "business_rules":       0.20,
    "anomaly_free":         0.15,
    "llm_self_review":      0.10,
    "retrieval_confidence": 0.05,
}


@dataclass
class ConfidenceReport:
    score:            float
    passed:           bool
    checks:           dict[str, bool]
    flags:            list[str] = field(default_factory=list)
    retrieval_level:  int = 5

    @property
    def label(self) -> str:
        if self.score >= 0.90:
            return "high"
        if self.score >= 0.75:
            return "medium"
        return "low"
