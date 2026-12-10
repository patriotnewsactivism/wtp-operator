"""
Main application coordinator for WTP Operator.
Orchestrates OBS, browser, UIA, and planner.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime
from typing import Any
from contextlib import asynccontextmanager

from loguru import logger

from wtp_operator.core.models import (
    RunContext,
    PlannerAction,
    ActionResult,
    ActionStatus,
    ActionKind,
    OBSState,
)
from wtp_operator.core.config import get_settings
from wtp_operator.core.audit import get_audit_logger, shutdown_audit_logger
from wtp_operator.obs.adapter import OBSAdapter, MockOBSAdapter
from wtp_operator.browser.adapter import BrowserAdapter, MockBrowserAdapter
from wtp_operator.uia.adapter import UIAAdapter, MockUIAAdapter
from wtp_operator.planner import create_planner, BasePlanner


class WTPOperator:
    """
    Main coordinator for WTP Operator.
    Manages all adapters, executes actions, handles undo/cancel.
    """

    def __init__(
        self,
        demo_mode: bool | None = None,
        autopilot: bool = False,
        dry_run: bool | None = None,
    ):
        self.settings = get_settings()
        self.demo_mode = demo_mode if demo_mode is not None else self.settings.app.demo_mode
        self.dry_run = dry_run if dry_run is not None else self.settings.app.dry_run
        self.autopilot = autopilot

        # Adapters
        self.obs: OBSAdapter | MockOBSAdapter | None = None
        self.browser: BrowserAdapter | MockBrowserAdapter | None = None
        self.uia: UIAAdapter | MockUIAAdapter | None = None
        self.planner: BasePlanner | None = None

        # State
        self._current_run: RunContext | None = None
        self._cancelled = False
        self._action_history: list[tuple[PlannerAction, ActionResult]] = []

    async def initialize(self) -> bool:
        """Initialize all adapters, verifiers, and approval gate."""
        logger.info(
            f"Initializing WTP Operator (demo_mode={self.demo_mode}, "
            f"dry_run={self.dry_run}, autopilot={self.autopilot})"
        )

        # Initialize OBS
        if self.demo_mode:
            self.obs = MockOBSAdapter()
            await self.obs.connect()
        else:
            self.obs = OBSAdapter()
            connected = await self.obs.connect()
            if not connected:
                logger.warning("OBS connection failed - continuing in degraded mode")

        # Initialize browser
        if self.demo_mode:
            self.browser = MockBrowserAdapter()
            await self.browser.start()
        else:
            self.browser = BrowserAdapter()
            await self.browser.start()

        # Initialize UIA
        if self.demo_mode:
            self.uia = MockUIAAdapter()
            self.uia.start()
        else:
            self.uia = UIAAdapter()
            self.uia.start()

        # Initialize planner
        self.planner = create_planner()

        logger.info("WTP Operator initialized")
        return True

    async def shutdown(self) -> None:
        """Shutdown all adapters."""
        logger.info("Shutting down WTP Operator")

        if self.obs:
            await self.obs.disconnect()
        if self.browser:
            await self.browser.stop()
        if self.uia:
            self.uia.stop()
        if self.planner and hasattr(self.planner, 'close'):
            await self.planner.close()

        shutdown_audit_logger()
        logger.info("WTP Operator shutdown complete")

    # ==================== Command Execution ====================

    async def execute_command(self, user_command: str) -> RunContext:
        """Execute a user command through the full pipeline."""
        self._cancelled = False
        run_context = RunContext(user_command=user_command)
        self._current_run = run_context
        self._action_history.clear()

        logger.info(f"Executing command: {user_command}")

        try:
            # Get current OBS state
            obs_state = None
            if self.obs and self.obs.connected:
                obs_state = await self.obs.get_full_state()
                run_context.obs_state = obs_state

            # Plan actions
            actions = await self.planner.plan(user_command, run_context, obs_state)
            run_context.actions = actions  # Store planned actions

            if not actions:
                logger.warning("No actions planned for command")
                return run_context

            # Execute each action
            for i, action in enumerate(actions):
                if self._cancelled:
                    logger.info("Execution cancelled")
                    break

                run_context.current_action_index = i
                result = await self._execute_action(action, run_context)

                # Update action status from result
                action.status = result.status
                action.error = result.error
                action.result = result.observed_state

                self._action_history.append((action, result))

                if result.status == ActionStatus.FAILED:
                    logger.error(f"Action failed: {result.error}")
                    # Could implement retry logic here
                    break

                elif result.status == ActionStatus.BLOCKED:
                    logger.warning(f"Action blocked: {result.error}")
                    break

            return run_context

        except Exception as e:
            logger.error(f"Command execution failed: {e}")
            run_context.metadata["error"] = str(e)
            return run_context

        finally:
            self._current_run = None

    async def _execute_action(self, action: PlannerAction, run_context: RunContext) -> ActionResult:
        """Execute a single action using the appropriate adapter."""
        if self.dry_run:
            logger.info(f"DRY RUN: Would execute {action.kind.value}")
            # For OBS preview actions, still call adapter to track undo state
            if self.obs and action.kind in (
                ActionKind.OBS_SET_PREVIEW,
                ActionKind.CMD_PREVIEW_HANK_SOLO,
                ActionKind.CMD_PREVIEW_MARCUS,
                ActionKind.CMD_RESTORE_PREVIEW,
                ActionKind.OBS_UNDO_PREVIEW,
            ):
                return await self.obs.execute_action(action, run_context)

            # For browser actions, still call adapter for proper verification
            if self.browser and action.kind in (
                ActionKind.BROWSER_NAVIGATE,
                ActionKind.BROWSER_CLICK,
                ActionKind.BROWSER_TYPE,
                ActionKind.BROWSER_GET_TEXT,
                ActionKind.BROWSER_SCREENSHOT,
            ):
                return await self.browser.execute_action(action, run_context)

            # For UIA actions, still call adapter for proper verification
            if self.uia and action.kind in (
                ActionKind.UIA_FIND_WINDOW,
                ActionKind.UIA_CLICK,
                ActionKind.UIA_TYPE,
                ActionKind.UIA_GET_TEXT,
                ActionKind.UIA_SCREENSHOT,
            ):
                return await self.uia.execute_action(action, run_context)

            return ActionResult(
                action_id=action.action_id,
                run_id=run_context.run_id,
                status=ActionStatus.SUCCESS,
                observed_state={"dry_run": True},
                matches_expected=True,
            )

        # Route to appropriate adapter
        if action.kind in (
            ActionKind.OBS_GET_STATUS,
            ActionKind.OBS_SET_PREVIEW,
            ActionKind.OBS_UNDO_PREVIEW,
            ActionKind.CMD_WHAT_ON_PROGRAM,
            ActionKind.CMD_PREVIEW_HANK_SOLO,
            ActionKind.CMD_PREVIEW_MARCUS,
            ActionKind.CMD_RESTORE_PREVIEW,
        ):
            if not self.obs:
                raise RuntimeError("OBS adapter not initialized")
            return await self.obs.execute_action(action, run_context)

        elif action.kind in (
            ActionKind.BROWSER_NAVIGATE,
            ActionKind.BROWSER_CLICK,
            ActionKind.BROWSER_TYPE,
            ActionKind.BROWSER_GET_TEXT,
            ActionKind.BROWSER_SCREENSHOT,
        ):
            if not self.browser:
                raise RuntimeError("Browser adapter not initialized")
            return await self.browser.execute_action(action, run_context)

        elif action.kind in (
            ActionKind.UIA_FIND_WINDOW,
            ActionKind.UIA_CLICK,
            ActionKind.UIA_TYPE,
            ActionKind.UIA_GET_TEXT,
            ActionKind.UIA_SCREENSHOT,
        ):
            if not self.uia:
                raise RuntimeError("UIA adapter not initialized")
            return self.uia.execute_action(action, run_context)

        else:
            raise ValueError(f"Unknown action kind: {action.kind}")

    def cancel(self) -> bool:
        """Cancel current execution."""
        if self._current_run:
            self._cancelled = True
            logger.info("Cancellation requested")
            return True
        return False

    def can_undo(self) -> bool:
        """Check if last action can be undone."""
        if not self._action_history:
            return False

        last_action, last_result = self._action_history[-1]

        # Only preview changes can be undone
        if last_action.kind not in (
            ActionKind.OBS_SET_PREVIEW,
            ActionKind.CMD_PREVIEW_HANK_SOLO,
            ActionKind.CMD_PREVIEW_MARCUS,
        ):
            return False

        # Check OBS adapter undo availability
        if self.obs:
            return self.obs.can_undo()

        return False

    async def undo_last(self) -> ActionResult | None:
        """Undo the last preview change."""
        if not self.can_undo():
            return None

        last_action, last_result = self._action_history[-1]

        # Create undo action
        undo_action = PlannerAction(
            kind=ActionKind.OBS_UNDO_PREVIEW,
            observed_target_id="Previous Preview",
            run_id=self._current_run.run_id if self._current_run else f"wtp-{uuid.uuid4().hex[:12]}",
        )

        run_context = self._current_run or RunContext()
        result = await self._execute_action(undo_action, run_context)

        if result.status == ActionStatus.SUCCESS:
            self._action_history.append((undo_action, result))

        return result

    def get_history(self) -> list[dict[str, Any]]:
        """Get execution history."""
        return [
            {
                "action": action.model_dump(),
                "result": result.model_dump(),
            }
            for action, result in self._action_history
        ]

    # ==================== Fixed Commands (Bypass Planner) ====================

    async def what_on_program(self) -> dict[str, Any]:
        """Fixed command: What is on Program?"""
        if not self.obs:
            return {"error": "OBS not connected"}

        if self.dry_run:
            return {"program_scene": "MARCUS_INTRO_LIVEDESK", "preview_scene": "STANDBY_HOLDING", "studio_mode": True, "dry_run": True}

        program = await self.obs.get_program_scene()
        preview = await self.obs.get_preview_scene()
        studio_mode = await self.obs.get_studio_mode()

        return {
            "program_scene": program,
            "preview_scene": preview,
            "studio_mode": studio_mode,
        }

    async def preview_hank_solo(self) -> dict[str, Any]:
        """Fixed command: Preview Hank's solo shot."""
        if not self.obs:
            return {"error": "OBS not connected", "success": False}

        if self.dry_run:
            return {"preview_scene": "HANK_SOLO_SHOT", "success": True, "dry_run": True}

        # Map display name to scene name
        scene_name = self.settings.scene_mapping.mapping.get("Hank Solo Shot")
        if not scene_name:
            return {"error": "Hank Solo Shot not mapped in config", "success": False}

        try:
            success = await self.obs.set_preview_scene(scene_name)
            new_preview = await self.obs.get_preview_scene()
            return {
                "preview_scene": new_preview,
                "success": success,
                "target_scene": scene_name,
            }
        except Exception as e:
            return {"error": str(e), "success": False}

    async def preview_marcus(self) -> dict[str, Any]:
        """Fixed command: Preview Marcus Live Desk."""
        if not self.obs:
            return {"error": "OBS not connected", "success": False}

        if self.dry_run:
            return {"preview_scene": "MARCUS_INTRO_LIVEDESK", "success": True, "dry_run": True}

        scene_name = self.settings.scene_mapping.mapping.get("Marcus Live Desk")
        if not scene_name:
            return {"error": "Marcus Live Desk not mapped in config", "success": False}

        try:
            success = await self.obs.set_preview_scene(scene_name)
            new_preview = await self.obs.get_preview_scene()
            return {
                "preview_scene": new_preview,
                "success": success,
                "target_scene": scene_name,
            }
        except Exception as e:
            return {"error": str(e), "success": False}

    async def restore_preview(self) -> dict[str, Any]:
        """Fixed command: Restore previous preview."""
        if not self.obs:
            return {"error": "OBS not connected", "success": False}

        if self.dry_run:
            return {"preview_scene": "STANDBY_HOLDING", "success": True, "dry_run": True}

        if not self.obs.can_undo():
            return {"error": "No previous preview to restore, or preview changed externally", "success": False}

        try:
            success = await self.obs.undo_preview()
            new_preview = await self.obs.get_preview_scene()
            return {
                "preview_scene": new_preview,
                "success": success,
            }
        except Exception as e:
            return {"error": str(e), "success": False}


# Context manager for easy use
@asynccontextmanager
async def wtp_operator(
    demo_mode: bool | None = None,
    autopilot: bool = False,
    dry_run: bool | None = None,
):
    """Async context manager for WTP Operator."""
    operator = WTPOperator(demo_mode=demo_mode, autopilot=autopilot, dry_run=dry_run)
    try:
        await operator.initialize()
        yield operator
    finally:
        await operator.shutdown()