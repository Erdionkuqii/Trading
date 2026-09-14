"""Setup detection models."""

from .base import (
    BaseDetector,
    Candidate,
    Direction,
    MarketContext,
    SetupState,
    Signal,
    SweepInfo,
)
from .continuation import ContinuationDetector
from .mech import MechDetector

DETECTORS = {
    MechDetector.name: MechDetector,
    ContinuationDetector.name: ContinuationDetector,
}

__all__ = [
    "BaseDetector",
    "Candidate",
    "ContinuationDetector",
    "DETECTORS",
    "Direction",
    "MarketContext",
    "MechDetector",
    "SetupState",
    "Signal",
    "SweepInfo",
]
