"""
Approval Gates - Safety layer for irreversible actions.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Callable, Optional

from wtp_operator.core.models import ActionKind


class ApprovalLevel(Enum):
    """Level of approval required."""
    NONE = "none"           # No approval needed (read-only, dry-run)
    NOTIFY = "notify"       # Notify user but proceed automatically
    CONFIRM = "confirm"     # Require explicit confirmation
    ADMIN = "admin"         # Require admin/sudo authorization


class ActionCategory(Enum):
    """Category of action for approval routing."""
    READ_ONLY = "read_only"           # what on program, get status
    PREVIEW_CHANGE = "preview_change"  # preview hank, preview marcus, restore
    BROWSER_NAV = "browser_nav"        # navigate, click, type in browser
    UIA_INTERACTION = "uia_interaction"  # find window, click, type in apps
    FILE_OPERATION = "file_operation"   # copy, move, delete files
    EXTERNAL_SEND = "external_send"     # email, webhook, publish, post
    IRREVERSIBLE = "irreversible"       # delete, format, spend money
    FLEET_COMMAND = "fleet_command"     # SSH command on a registered computer


# Mapping of action kinds to approval requirements
APPROVAL_RULES = {
    # Read-only - no approval
    ActionKind.OBS_GET_STATUS: (ApprovalLevel.NONE, ActionCategory.READ_ONLY),
    ActionKind.CMD_WHAT_ON_PROGRAM: (ApprovalLevel.NONE, ActionCategory.READ_ONLY),

    # Preview changes - notify by default, confirm in autopilot
    ActionKind.OBS_SET_PREVIEW: (ApprovalLevel.NOTIFY, ActionCategory.PREVIEW_CHANGE),
    ActionKind.CMD_PREVIEW_HANK_SOLO: (ApprovalLevel.NOTIFY, ActionCategory.PREVIEW_CHANGE),
    ActionKind.CMD_PREVIEW_MARCUS: (ApprovalLevel.NOTIFY, ActionCategory.PREVIEW_CHANGE),
    ActionKind.OBS_UNDO_PREVIEW: (ApprovalLevel.NOTIFY, ActionCategory.PREVIEW_CHANGE),
    ActionKind.CMD_RESTORE_PREVIEW: (ApprovalLevel.NOTIFY, ActionCategory.PREVIEW_CHANGE),

    # Browser actions - confirm for navigation/form submit
    ActionKind.BROWSER_NAVIGATE: (ApprovalLevel.CONFIRM, ActionCategory.BROWSER_NAV),
    ActionKind.BROWSER_CLICK: (ApprovalLevel.CONFIRM, ActionCategory.BROWSER_NAV),
    ActionKind.BROWSER_TYPE: (ApprovalLevel.CONFIRM, ActionCategory.BROWSER_NAV),
    ActionKind.BROWSER_GET_TEXT: (ApprovalLevel.NOTIFY, ActionCategory.BROWSER_NAV),
    ActionKind.BROWSER_SCREENSHOT: (ApprovalLevel.NOTIFY, ActionCategory.BROWSER_NAV),

    # UIA actions - confirm for interactions
    ActionKind.UIA_FIND_WINDOW: (ApprovalLevel.NOTIFY, ActionCategory.UIA_INTERACTION),
    ActionKind.UIA_CLICK: (ApprovalLevel.CONFIRM, ActionCategory.UIA_INTERACTION),
    ActionKind.UIA_TYPE: (ApprovalLevel.CONFIRM, ActionCategory.UIA_INTERACTION),
    ActionKind.UIA_GET_TEXT: (ApprovalLevel.NOTIFY, ActionCategory.UIA_INTERACTION),
    ActionKind.UIA_SCREENSHOT: (ApprovalLevel.NOTIFY, ActionCategory.UIA_INTERACTION),

    # Fleet SSH: listing and connectivity checks are read-only; a command needs confirmation.
    ActionKind.FLEET_LIST: (ApprovalLevel.NONE, ActionCategory.READ_ONLY),
    ActionKind.FLEET_TEST: (ApprovalLevel.NONE, ActionCategory.READ_ONLY),
    ActionKind.FLEET_RUN: (ApprovalLevel.CONFIRM, ActionCategory.FLEET_COMMAND),
}


@dataclass
class ApprovalRequest:
    """Request for approval."""
    action_id: str
    action_kind: ActionKind
    target: str
    category: ActionCategory
    level: ApprovalLevel
    details: dict
    timestamp: datetime = field(default_factory=datetime.utcnow)
    approved: Optional[bool] = None
    approved_by: Optional[str] = None
    approved_at: Optional[datetime] = None


class ApprovalGate:
    """Manages approval workflow for actions."""

    def __init__(self, autopilot: bool = False, dry_run: bool = True):
        self.autopilot = autopilot
        self.dry_run = dry_run
        self.pending: dict[str, ApprovalRequest] = {}
        self.history: list[ApprovalRequest] = []
        self._notify_callback: Optional[Callable[[ApprovalRequest], None]] = None
        self._confirm_callback: Optional[Callable[[ApprovalRequest], asyncio.Future]] = None

    def set_notify_callback(self, callback: Callable[[ApprovalRequest], None]) -> None:
        """Set callback for notifications."""
        self._notify_callback = callback

    def set_confirm_callback(self, callback: Callable[[ApprovalRequest], asyncio.Future]) -> None:
        """Set callback for confirmation prompts."""
        self._confirm_callback = callback

    def get_approval_rule(self, action_kind: ActionKind) -> tuple[ApprovalLevel, ActionCategory]:
        """Get approval rule for action kind."""
        return APPROVAL_RULES.get(action_kind, (ApprovalLevel.CONFIRM, ActionCategory.READ_ONLY))

    async def request_approval(self, action: PlannerAction, context: dict) -> bool:
        """Request approval for an action. Returns True if approved."""
        level, category = self.get_approval_rule(action.kind)

        # Dry run never needs approval
        if self.dry_run:
            return True

        # Read-only never needs approval
        if category == ActionCategory.READ_ONLY:
            return True

        # In autopilot mode, NOTIFY actions proceed automatically
        if self.autopilot and level == ApprovalLevel.NOTIFY:
            return True

        # In autopilot mode, CONFIRM actions still need confirmation unless explicitly set to notify
        if self.autopilot and level == ApprovalLevel.CONFIRM:
            # Could have a config for "autopilot_confirm_all" = False
            pass

        request = ApprovalRequest(
            action_id=action.action_id,
            action_kind=action.kind,
            target=action.observed_target_id,
            category=category,
            level=level,
            details={
                "arguments": action.arguments,
                "preconditions": [p.__dict__ for p in action.preconditions],
                "expected_result": action.expected_result.__dict__ if action.expected_result else None,
            },
        )

        self.pending[action.action_id] = request

        try:
            if level == ApprovalLevel.NOTIFY:
                # Just notify, don't wait
                if self._notify_callback:
                    self._notify_callback(request)
                return True

            elif level == ApprovalLevel.CONFIRM:
                # Wait for confirmation
                if self._confirm_callback:
                    future = self._confirm_callback(request)
                    approved = await future
                    request.approved = approved
                    request.approved_at = datetime.utcnow()
                    if approved:
                        self.history.append(request)
                        del self.pending[action.action_id]
                        return True
                    else:
                        self.history.append(request)
                        del self.pending[action.action_id]
                        return False
                else:
                    # No callback - auto-approve in autopilot, deny otherwise
                    if self.autopilot:
                        request.approved = True
                        request.approved_at = datetime.utcnow()
                        self.history.append(request)
                        del self.pending[action.action_id]
                        return True
                    return False

            elif level == ApprovalLevel.ADMIN:
                # Require admin approval - same as confirm but with higher bar
                if self._confirm_callback:
                    future = self._confirm_callback(request)
                    approved = await future
                    request.approved = approved
                    request.approved_at = datetime.utcnow()
                    if approved:
                        self.history.append(request)
                        del self.pending[action.action_id]
                        return True
                    else:
                        self.history.append(request)
                        del self.pending[action.action_id]
                        return False
                return False

        except Exception as e:
            request.approved = False
            self.history.append(request)
            if action.action_id in self.pending:
                del self.pending[action.action_id]
            return False

        return False


# Global approval gate instance
_approval_gate: Optional[ApprovalGate] = None


def get_approval_gate(autopilot: bool = False, dry_run: bool = True) -> ApprovalGate:
    """Get or create global approval gate."""
    global _approval_gate
    if _approval_gate is None:
        _approval_gate = ApprovalGate(autopilot=autopilot, dry_run=dry_run)
    return _approval_gate


def set_approval_gate(gate: ApprovalGate) -> None:
    """Set global approval gate (for testing)."""
    global _approval_gate
    _approval_gate = gate