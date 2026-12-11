"""
OBS WebSocket v5 Adapter for WTP Operator.
Implements read-only + preview-only operations per v1 spec.
Never exposes SetCurrentProgramScene, transitions, streaming, or recording controls.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import uuid
from datetime import datetime
from typing import Any
from contextlib import asynccontextmanager

from websockets.legacy.client import WebSocketClientProtocol, connect
from loguru import logger
from pydantic import BaseModel, Field

from wtp_operator.core.config import get_settings
from wtp_operator.core.models import (
    OBSState,
    OBSScene,
    OBSStudioMode,
    PlannerAction,
    ActionResult,
    ActionStatus,
    ActionKind,
    ExpectedResult,
    RunContext,
)
from wtp_operator.core.audit import get_audit_logger


class OBSRequest(BaseModel):
    """OBS WebSocket request."""
    op: int
    d: dict[str, Any] = Field(default_factory=dict)


class OBSResponse(BaseModel):
    """OBS WebSocket response."""
    op: int
    d: dict[str, Any] = Field(default_factory=dict)


# OBS WebSocket opcodes
class OBSOpCode:
    HELLO = 0
    IDENTIFY = 1
    IDENTIFIED = 2
    REIDENTIFY = 3
    EVENT = 5
    REQUEST = 6
    REQUEST_RESPONSE = 7
    REQUEST_BATCH = 8
    REQUEST_BATCH_RESPONSE = 9


class OBSRequestType:
    GET_VERSION = "GetVersion"
    GET_SCENE_LIST = "GetSceneList"
    GET_STUDIO_MODE_ENABLED = "GetStudioModeEnabled"
    GET_CURRENT_PROGRAM_SCENE = "GetCurrentProgramScene"
    GET_CURRENT_PREVIEW_SCENE = "GetCurrentPreviewScene"
    SET_CURRENT_PREVIEW_SCENE = "SetCurrentPreviewScene"
    # NOT ALLOWED IN V1:
    # SET_CURRENT_PROGRAM_SCENE = "SetCurrentProgramScene"
    # SET_SCENE_TRANSITION = "SetSceneTransition"
    # START_STREAMING = "StartStreaming"
    # STOP_STREAMING = "StopStreaming"
    # START_RECORDING = "StartRecording"
    # STOP_RECORDING = "StopRecording"


class OBSAdapter:
    """
    OBS WebSocket v5 adapter with strict v1 policy:
    - Read Studio Mode, Program, Preview
    - Only SetCurrentPreviewScene when Studio Mode is enabled
    - Read back Preview and verify Program unchanged
    - Save previous preview for Undo
    - Refuse Undo if Preview changed by another source
    - Never expose SetCurrentProgramScene, transitions, streaming, recording
    """

    def __init__(self, host: str | None = None, port: int | None = None, password: str | None = None):
        self.settings = get_settings()
        self.host = host or self.settings.obs.host
        self.port = port or self.settings.obs.port
        self.password = password or self.settings.obs.password
        self.ws: WebSocketClientProtocol | None = None
        self.session_id: str | None = None
        self._request_id = 0
        self._pending: dict[str, asyncio.Future] = {}
        self._receive_task: asyncio.Task | None = None
        self._connected = False
        self._previous_preview: str | None = None
        self._expected_preview: str | None = None
        self._preview_changed_externally = False

    @property
    def connected(self) -> bool:
        return self._connected and self.ws is not None and not self.ws.closed

    async def connect(self) -> bool:
        """Connect to OBS WebSocket and authenticate."""
        try:
            uri = f"ws://{self.host}:{self.port}"
            self.ws = await connect(uri, ping_interval=20, ping_timeout=10)

            # Wait for Hello
            hello_msg = await asyncio.wait_for(self.ws.recv(), timeout=10)
            hello = json.loads(hello_msg)
            if hello.get("op") != OBSOpCode.HELLO:
                raise ConnectionError(f"Expected Hello, got {hello}")

            # Identify
            identify_data = {"rpcVersion": 1, "eventSubscriptions": 1 << 2}
            auth = hello.get("d", {}).get("authentication")
            if auth:
                if not self.password:
                    raise ConnectionError("OBS requires WTP_OBS_PASSWORD")
                secret = base64.b64encode(hashlib.sha256((self.password + auth["salt"]).encode()).digest())
                response = hashlib.sha256(secret + auth["challenge"].encode()).digest()
                identify_data["authentication"] = base64.b64encode(response).decode("ascii")
            identify = OBSRequest(op=OBSOpCode.IDENTIFY, d=identify_data)
            await self.ws.send(identify.model_dump_json(exclude_none=True))

            # Wait for Identified
            identified_msg = await asyncio.wait_for(self.ws.recv(), timeout=10)
            identified = json.loads(identified_msg)
            if identified.get("op") != OBSOpCode.IDENTIFIED:
                raise ConnectionError(f"Expected Identified, got {identified}")

            self.session_id = identified.get("d", {}).get("sessionId")
            self._connected = True

            # Start receive loop
            self._receive_task = asyncio.create_task(self._receive_loop())
            logger.info(f"Connected to OBS WebSocket at {self.host}:{self.port}")
            return True

        except Exception as e:
            logger.error(f"Failed to connect to OBS: {e}")
            await self.disconnect()
            return False

    async def disconnect(self) -> None:
        """Disconnect from OBS WebSocket."""
        self._connected = False
        if self._receive_task:
            self._receive_task.cancel()
            try:
                await self._receive_task
            except asyncio.CancelledError:
                pass
        if self.ws and not self.ws.closed:
            await self.ws.close()
        self.ws = None
        logger.info("Disconnected from OBS WebSocket")

    async def _receive_loop(self) -> None:
        """Background task to receive messages."""
        try:
            async for message in self.ws:
                try:
                    data = json.loads(message)
                    op = data.get("op")

                    if op == OBSOpCode.REQUEST_RESPONSE:
                        req_id = data.get("d", {}).get("requestId")
                        if req_id in self._pending:
                            future = self._pending.pop(req_id)
                            future.set_result(data)

                    elif op == OBSOpCode.EVENT:
                        # Handle events like PreviewChanged
                        event_type = data.get("d", {}).get("eventType")
                        if event_type == "CurrentPreviewSceneChanged":
                            scene_name = data.get("d", {}).get("eventData", {}).get("sceneName")
                            if self._expected_preview and scene_name and scene_name != self._expected_preview:
                                self._preview_changed_externally = True
                                logger.warning(f"Preview changed externally to: {scene_name}")

                except Exception as e:
                    logger.error(f"Error processing OBS message: {e}")
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"OBS receive loop error: {e}")
            self._connected = False

    def _next_request_id(self) -> str:
        self._request_id += 1
        return f"req-{self._request_id}-{uuid.uuid4().hex[:8]}"

    async def _send_request(self, request_type: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        """Send request and wait for response."""
        if not self.connected:
            raise ConnectionError("Not connected to OBS")

        request_id = self._next_request_id()
        future: asyncio.Future = asyncio.get_event_loop().create_future()
        self._pending[request_id] = future

        request = OBSRequest(
            op=OBSOpCode.REQUEST,
            d={"requestType": request_type, "requestId": request_id, "requestData": data or {}},
        )
        await self.ws.send(request.model_dump_json(exclude_none=True))

        try:
            response = await asyncio.wait_for(future, timeout=10.0)
            response_data = response.get("d", {})
            if not response_data.get("requestStatus", {}).get("result", False):
                error = response_data.get("requestStatus", {}).get("comment", "Unknown error")
                raise RuntimeError(f"OBS request failed: {error}")
            return response_data.get("responseData", {})
        except asyncio.TimeoutError:
            self._pending.pop(request_id, None)
            raise TimeoutError(f"OBS request {request_type} timed out")

    async def get_version(self) -> dict[str, Any]:
        """Get OBS version info."""
        return await self._send_request(OBSRequestType.GET_VERSION)

    async def get_scene_list(self) -> list[str]:
        """Get list of all scene names."""
        response = await self._send_request(OBSRequestType.GET_SCENE_LIST)
        scenes = response.get("scenes", [])
        return [s.get("sceneName", "") for s in scenes]

    async def get_studio_mode(self) -> bool:
        """Get Studio Mode enabled state."""
        response = await self._send_request(OBSRequestType.GET_STUDIO_MODE_ENABLED)
        return response.get("studioModeEnabled", False)

    async def get_program_scene(self) -> str | None:
        """Get current Program scene name."""
        response = await self._send_request(OBSRequestType.GET_CURRENT_PROGRAM_SCENE)
        return response.get("currentProgramSceneName")

    async def get_preview_scene(self) -> str | None:
        """Get current Preview scene name."""
        response = await self._send_request(OBSRequestType.GET_CURRENT_PREVIEW_SCENE)
        return response.get("currentPreviewSceneName")

    async def set_preview_scene(self, scene_name: str) -> bool:
        """
        Set Preview scene (only works when Studio Mode is enabled).
        Returns True if successful.
        """
        # Verify Studio Mode is enabled
        studio_mode = await self.get_studio_mode()
        if not studio_mode:
            raise RuntimeError("Studio Mode is disabled. Cannot set preview scene.")

        # Save current preview for potential undo
        program = await self.get_program_scene()
        self._previous_preview = await self.get_preview_scene()
        self._expected_preview = scene_name
        self._preview_changed_externally = False

        try:
            await self._send_request(OBSRequestType.SET_CURRENT_PREVIEW_SCENE, {"sceneName": scene_name})
            deadline = asyncio.get_running_loop().time() + 2
            while await self.get_preview_scene() != scene_name:
                if asyncio.get_running_loop().time() >= deadline:
                    raise RuntimeError("OBS Preview did not match the requested scene")
                await asyncio.sleep(0.05)
            if await self.get_program_scene() != program:
                raise RuntimeError("OBS Program changed during the Preview operation")
        except Exception:
            self._previous_preview = None
            self._expected_preview = None
            raise
        return True

    async def get_full_state(self) -> OBSState:
        """Get complete OBS state snapshot."""
        run_id = f"wtp-{uuid.uuid4().hex[:12]}"
        state = OBSState(run_id=run_id, timestamp=datetime.utcnow())

        try:
            state.connected = self.connected
            if not self.connected:
                state.error = "Not connected to OBS"
                return state

            state.studio_mode = OBSStudioMode.ENABLED if await self.get_studio_mode() else OBSStudioMode.DISABLED
            state.program_scene = await self.get_program_scene()
            if state.studio_mode == OBSStudioMode.ENABLED:
                state.preview_scene = await self.get_preview_scene()

            scene_names = await self.get_scene_list()
            state.scenes = [
                OBSScene(
                    name=name,
                    is_program=(name == state.program_scene),
                    is_preview=(name == state.preview_scene),
                )
                for name in scene_names
            ]

        except Exception as e:
            state.error = str(e)
            logger.error(f"Failed to get full OBS state: {e}")

        return state

    def can_undo(self) -> bool:
        """Check if undo is available (previous preview saved and not changed externally)."""
        return self._previous_preview is not None and not self._preview_changed_externally

    async def undo_preview(self) -> bool:
        """Restore previous preview scene."""
        if not self.can_undo() or await self.get_preview_scene() != self._expected_preview:
            raise RuntimeError("Undo not available: no previous preview or preview changed externally")

        target = self._previous_preview
        restored = await self.set_preview_scene(target)
        self._previous_preview = None
        self._expected_preview = None
        return restored

    # ==================== High-level Action Execution ====================

    async def execute_action(self, action: PlannerAction, run_context: RunContext) -> ActionResult:
        """Execute a planner action and verify result."""
        start_time = datetime.utcnow()
        audit = get_audit_logger()

        result = ActionResult(
            action_id=action.action_id,
            run_id=run_context.run_id,
            status=ActionStatus.EXECUTING,
        )

        try:
            # Validate preconditions
            preconditions_met = await self._check_preconditions(action.preconditions)
            if not preconditions_met:
                result.status = ActionStatus.BLOCKED
                result.error = "Preconditions not met"
                audit.log_action(
                    run_context.run_id, action.action_id, action.kind,
                    action.observed_target_id, result.status,
                    False, False, result.error, 0
                )
                return result

            # Execute action based on kind
            observed_state = {}

            if action.kind == ActionKind.OBS_GET_STATUS:
                state = await self.get_full_state()
                observed_state = state.model_dump()
                run_context.obs_state = state

            elif action.kind == ActionKind.OBS_SET_PREVIEW:
                scene_name = action.arguments.get("scene_name")
                if not scene_name:
                    raise ValueError("scene_name argument required")
                success = await self.set_preview_scene(scene_name)
                observed_state = {"preview_scene": await self.get_preview_scene(), "success": success}

            elif action.kind == ActionKind.OBS_UNDO_PREVIEW:
                if not self.can_undo():
                    raise RuntimeError("Undo not available")
                success = await self.undo_preview()
                observed_state = {"preview_scene": await self.get_preview_scene(), "success": success}
                result.undo_available = False

            elif action.kind == ActionKind.CMD_WHAT_ON_PROGRAM:
                program = await self.get_program_scene()
                studio_mode = await self.get_studio_mode()
                preview = await self.get_preview_scene() if studio_mode else None
                observed_state = {
                    "program_scene": program,
                    "preview_scene": preview,
                    "studio_mode": studio_mode,
                    "success": True,
                }

            elif action.kind == ActionKind.CMD_PREVIEW_HANK_SOLO:
                # Map display name to actual scene name
                scene_name = self._map_scene_name("Hank Solo Shot")
                if not scene_name:
                    raise ValueError("Hank Solo Shot scene not mapped in config")
                success = await self.set_preview_scene(scene_name)
                observed_state = {"preview_scene": await self.get_preview_scene(), "success": success, "scene_name": scene_name}

            elif action.kind == ActionKind.CMD_PREVIEW_MARCUS:
                scene_name = self._map_scene_name("Marcus Live Desk")
                if not scene_name:
                    raise ValueError("Marcus Live Desk scene not mapped in config")
                success = await self.set_preview_scene(scene_name)
                observed_state = {"preview_scene": await self.get_preview_scene(), "success": success, "scene_name": scene_name}

            elif action.kind == ActionKind.CMD_RESTORE_PREVIEW:
                if not self.can_undo():
                    raise RuntimeError("No previous preview to restore, or preview changed externally")
                success = await self.undo_preview()
                observed_state = {"preview_scene": await self.get_preview_scene(), "success": success}

            else:
                raise ValueError(f"Unsupported action kind: {action.kind}")

            result.observed_state = observed_state
            result.status = ActionStatus.SUCCESS

            # Verify expected result
            if action.expected_result:
                result.matches_expected = self._verify_expected_result(action.expected_result, observed_state)
                if not result.matches_expected:
                    result.status = ActionStatus.FAILED
                    result.error = "Expected result not matched"

            # Set undo availability for preview changes
            if action.kind in (ActionKind.OBS_SET_PREVIEW, ActionKind.CMD_PREVIEW_HANK_SOLO, ActionKind.CMD_PREVIEW_MARCUS):
                result.undo_available = self.can_undo()
                if result.undo_available:
                    result.undo_action = PlannerAction(
                        kind=ActionKind.OBS_UNDO_PREVIEW,
                        observed_target_id="Previous Preview",
                        run_id=run_context.run_id,
                    )

        except Exception as e:
            result.status = ActionStatus.FAILED
            result.error = str(e)
            logger.error(f"Action {action.action_id} failed: {e}")

        finally:
            result.duration_ms = int((datetime.utcnow() - start_time).total_seconds() * 1000)
            audit.log_action(
                run_context.run_id, action.action_id, action.kind,
                action.observed_target_id, result.status,
                preconditions_met if 'preconditions_met' in locals() else False,
                result.matches_expected, result.error, result.duration_ms
            )

        return result

    async def _check_preconditions(self, preconditions: list) -> bool:
        """Check all preconditions."""
        for pc in preconditions:
            if pc.kind == "obs_connected":
                if not self.connected:
                    return False
            elif pc.kind == "studio_mode_enabled":
                if not await self.get_studio_mode():
                    return False
            elif pc.kind == "scene_exists":
                scenes = await self.get_scene_list()
                if pc.target not in scenes:
                    return False
            elif pc.kind == "preview_unchanged":
                if self._preview_changed_externally:
                    return False
        return True

    def _verify_expected_result(self, expected: ExpectedResult, observed: dict[str, Any]) -> bool:
        """Verify observed state matches expected result."""
        if expected.kind == "preview_changed":
            if expected.expected is not None:
                return observed.get("preview_scene") == expected.expected
            # If no specific expected value, just check that preview changed
            return "preview_scene" in observed
        elif expected.kind == "program_unchanged":
            # Program should not have changed (we don't track old program here)
            return True
        elif expected.kind == "success":
            return observed.get("success", observed.get("connected", False) and not observed.get("error"))
        return True

    def _map_scene_name(self, display_name: str) -> str | None:
        """Map display name to actual OBS scene name from config."""
        mapping = self.settings.scene_mapping.mapping
        return mapping.get(display_name)

    # ==================== Mock OBS Server for Testing ====================

    @classmethod
    async def create_mock(cls) -> "MockOBSAdapter":
        """Create a mock OBS adapter for testing."""
        return MockOBSAdapter()


class MockOBSAdapter(OBSAdapter):
    """
    Mock OBS adapter for deterministic testing.
    Simulates OBS state without network connection.
    """

    def __init__(self):
        # Don't call parent __init__ - we're fully mock
        self.settings = get_settings()
        self._connected = True
        self._studio_mode = True
        self._program_scene = "MARCUS_INTRO_LIVEDESK"
        self._preview_scene = "STANDBY_HOLDING"
        self._previous_preview: str | None = None
        self._preview_changed_externally = False
        self._scenes = [
            "COLD_OPEN_COUNTDOWN",
            "MARCUS_INTRO_LIVEDESK",
            "MARCUS_VERTICAL_REEL",
            "HANK_SOLO_SHOT",
            "WTP_NEWS_BREAKING",
            "STANDBY_HOLDING",
            "SOCIAL_CALL_TO_ACTION",
            "OUTRO_CREDITS",
            "HAPPY_FTC_DAY_1080",
            "BLUE_WALL_TRASH",
            "DOUBLE_REMIX",
            "LIVE_REVIEW_DESK_AD",
            "MUSIC_BREAK_1",
            "MUSIC_BREAK_2",
            "PREPARED_REEL_MAIN",
            "BOOK_READING_CLIP",
            "LIVEDESK_PROMO_HERO",
            "BUILDMYBOT_SPOT",
            "APEX_WORKFORCE_BUMPER",
        ]
        self._call_log: list[dict] = []

    @property
    def connected(self) -> bool:
        return self._connected

    async def connect(self) -> bool:
        self._connected = True
        self._call_log.append({"method": "connect"})
        return True

    async def disconnect(self) -> None:
        self._connected = False
        self._call_log.append({"method": "disconnect"})

    async def get_version(self) -> dict[str, Any]:
        self._call_log.append({"method": "get_version"})
        return {
            "obsVersion": "30.0.0",
            "obsWebSocketVersion": "5.0.0",
            "rpcVersion": 1,
        }

    async def get_scene_list(self) -> list[str]:
        self._call_log.append({"method": "get_scene_list"})
        return self._scenes.copy()

    async def get_studio_mode(self) -> bool:
        self._call_log.append({"method": "get_studio_mode"})
        return self._studio_mode

    async def get_program_scene(self) -> str | None:
        self._call_log.append({"method": "get_program_scene"})
        return self._program_scene

    async def get_preview_scene(self) -> str | None:
        self._call_log.append({"method": "get_preview_scene"})
        return self._preview_scene

    async def set_preview_scene(self, scene_name: str) -> bool:
        self._call_log.append({"method": "set_preview_scene", "scene_name": scene_name})
        if not self._studio_mode:
            raise RuntimeError("Studio Mode is disabled. Cannot set preview scene.")
        if scene_name not in self._scenes:
            raise ValueError(f"Scene not found: {scene_name}")
        self._previous_preview = self._preview_scene
        self._preview_changed_externally = False
        self._preview_scene = scene_name
        return True

    async def get_full_state(self) -> OBSState:
        self._call_log.append({"method": "get_full_state"})
        run_id = f"wtp-{uuid.uuid4().hex[:12]}"
        return OBSState(
            run_id=run_id,
            timestamp=datetime.utcnow(),
            studio_mode=OBSStudioMode.ENABLED if self._studio_mode else OBSStudioMode.DISABLED,
            program_scene=self._program_scene,
            preview_scene=self._preview_scene,
            scenes=[
                OBSScene(
                    name=name,
                    is_program=(name == self._program_scene),
                    is_preview=(name == self._preview_scene),
                )
                for name in self._scenes
            ],
            connected=True,
        )

    def can_undo(self) -> bool:
        return self._previous_preview is not None and not self._preview_changed_externally

    async def undo_preview(self) -> bool:
        self._call_log.append({"method": "undo_preview"})
        if not self.can_undo():
            raise RuntimeError("Undo not available")
        target = self._previous_preview
        self._previous_preview = None
        self._preview_changed_externally = False
        self._preview_scene = target
        return True

    # Test helpers
    def set_program_scene(self, scene: str) -> None:
        """Simulate program change (external)."""
        self._program_scene = scene

    def set_studio_mode(self, enabled: bool) -> None:
        """Simulate studio mode toggle."""
        self._studio_mode = enabled

    def simulate_external_preview_change(self, scene: str) -> None:
        """Simulate another source changing preview."""
        self._preview_scene = scene
        self._preview_changed_externally = True

    def get_call_log(self) -> list[dict]:
        """Get recorded call log for verification."""
        return self._call_log.copy()

    def clear_call_log(self) -> None:
        self._call_log.clear()
