"""Wedge A: FIDC Delinquency, Subordination & Restatement Monitor.

Read-only analytical wedge built on SILO-BZ public FIDC and FNET primitives,
porting deterministic review-lead detectors from PedroDnT/fund-screens.

Every emitted flag is strictly a **review lead** (a statistical or structural
signal for analyst triage), never an allegation of fraud or misconduct.
"""

from wedges.fidc_monitor.detectors import (
    REVIEW_LEAD_DISCLAIMER,
    SIGNAL_REGISTRY,
    ConcentrationAnalyzer,
    DelinquencySpikeDetector,
    ReciprocalExposureAnalyzer,
    ReviewLeadRecord,
    SignalDefinition,
    SubordinationCushionMonitor,
    ValuationSmoothingAnalyzer,
)

__all__ = [
    "REVIEW_LEAD_DISCLAIMER",
    "SIGNAL_REGISTRY",
    "ConcentrationAnalyzer",
    "DelinquencySpikeDetector",
    "ReciprocalExposureAnalyzer",
    "ReviewLeadRecord",
    "SignalDefinition",
    "SubordinationCushionMonitor",
    "ValuationSmoothingAnalyzer",
]
