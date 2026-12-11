"""
Remote Desk - control your studio computers from your phone.

The hub is a small web app you open on your phone. Each computer runs the
agent, which polls the hub and executes the same validated desktop actions
the local operator already supports (see ``wtp_operator.desktop_actions``).

Nothing else is reachable: the hub can only ever request actions from the
fixed catalog in :mod:`wtp_operator.remote.actions`.
"""
from wtp_operator.remote.actions import (
    ALL_ACTIONS,
    CAPABILITIES,
    TARGET_LABELS,
    actions_for,
    build_request,
    simulate_execution,
)

__all__ = [
    "ALL_ACTIONS",
    "CAPABILITIES",
    "TARGET_LABELS",
    "actions_for",
    "build_request",
    "simulate_execution",
]
