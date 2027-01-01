"""Backward-compatible re-export shim for legacy imports of HospitalState.

New code should import `CallState` from `backend.states.call_state`.
"""

from backend.states.call_state import CallState

HospitalState = CallState

__all__ = ["CallState", "HospitalState"]
