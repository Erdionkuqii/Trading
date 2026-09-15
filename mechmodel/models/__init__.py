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
from .fourstep import FourStepDetector
from .mech import MechDetector

DETECTORS = {
    FourStepDetector.name: FourStepDetector,
    MechDetector.name: MechDetector,
    ContinuationDetector.name: ContinuationDetector,
}

__all__ = [
    "BaseDetector",
    "Candidate",
    "ContinuationDetector",
    "DETECTORS",
    "FourStepDetector",
    "Direction",
    "MarketContext",
    "MechDetector",
    "SetupState",
    "Signal",
    "SweepInfo",
]
