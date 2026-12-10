"""
Unit tests for WTP Operator core components.
"""
import pytest
from wtp_operator.core.models import (
    PlannerAction,
    ActionKind,
    ActionStatus,
    Precondition,
    ExpectedResult,
    RunContext,
    OBSState,
    OBSScene,
    OBSStudioMode,
    validate_action_schema,
    SCHEMA_VERSION,
)
from wtp_operator.core.config import load_config, Settings
from wtp_operator.obs.adapter import MockOBSAdapter
from wtp_operator.browser.adapter import MockBrowserAdapter
from wtp_operator.uia.adapter import MockUIAAdapter
from wtp_operator.planner import MockPlanner, create_planner


class TestModels:
    """Test core models and schemas."""

    def test_planner_action_creation(self):
        """Test creating a valid planner action."""
        action = PlannerAction(
            kind=ActionKind.OBS_GET_STATUS,
            observed_target_id="OBS Status",
            preconditions=[Precondition(kind="obs_connected", description="OBS must be connected")],
            expected_result=ExpectedResult(kind="success", description="Status retrieved"),
        )
        assert action.kind == ActionKind.OBS_GET_STATUS
        assert action.schema_version == SCHEMA_VERSION
        assert len(action.preconditions) == 1

    def test_planner_action_serialization(self):
        """Test action JSON serialization."""
        action = PlannerAction(
            kind=ActionKind.CMD_PREVIEW_HANK_SOLO,
            observed_target_id="Hank Solo Shot",
        )
        json_str = action.to_json()
        # JSON uses enum value (lowercase with dots), not enum name
        assert "cmd.preview_hank_solo" in json_str
        assert "Hank Solo Shot" in json_str

        # Deserialize
        action2 = PlannerAction.from_json(json_str)
        assert action2.kind == action.kind
        assert action2.observed_target_id == action.observed_target_id

    def test_validate_action_schema(self):
        """Test schema validation."""
        valid_action = {
            "schema_version": 1,
            "kind": "obs.get_status",
            "observed_target_id": "Test",
            "arguments": {},
            "preconditions": [],
            "expected_result": {"kind": "success", "description": "OK"},
        }
        action = validate_action_schema(valid_action)
        assert action.kind == ActionKind.OBS_GET_STATUS

    def test_invalid_schema_version(self):
        """Test rejection of invalid schema version."""
        invalid_action = {
            "schema_version": 999,
            "kind": "obs.get_status",
            "observed_target_id": "Test",
        }
        with pytest.raises(ValueError, match="Unsupported schema version"):
            validate_action_schema(invalid_action)

    def test_run_context(self):
        """Test run context creation."""
        ctx = RunContext(user_command="test command")
        assert ctx.run_id.startswith("wtp-")
        assert ctx.user_command == "test command"
        assert ctx.actions == []

    def test_obs_state(self):
        """Test OBS state model."""
        state = OBSState(
            run_id="test-123",
            studio_mode=OBSStudioMode.ENABLED,
            program_scene="SCENE_A",
            preview_scene="SCENE_B",
            scenes=[
                OBSScene(name="SCENE_A", is_program=True),
                OBSScene(name="SCENE_B", is_preview=True),
            ],
            connected=True,
        )
        assert state.studio_mode == OBSStudioMode.ENABLED
        assert state.program_scene == "SCENE_A"
        assert len(state.scenes) == 2


class TestConfig:
    """Test configuration loading."""

    def test_load_default_config(self):
        """Test loading default configuration."""
        settings = load_config()
        assert isinstance(settings, Settings)
        assert settings.obs.host == "localhost"
        assert settings.obs.port == 4455
        assert settings.app.demo_mode is True
        assert settings.app.dry_run is True

    def test_config_redaction(self):
        """Test that secrets are redacted in config dict."""
        from wtp_operator.core.config import get_config_dict
        config = get_config_dict()
        # Should not contain actual secrets
        assert config["planner"]["api_key"] in ("", "***")
        assert config["obs"]["password"] in ("", "***")


class TestMockOBSAdapter:
    """Test mock OBS adapter."""

    @pytest.mark.asyncio
    async def test_mock_connect(self):
        """Test mock connection."""
        adapter = MockOBSAdapter()
        result = await adapter.connect()
        assert result is True
        assert adapter.connected is True

    @pytest.mark.asyncio
    async def test_mock_get_scene_list(self):
        """Test getting scene list."""
        adapter = MockOBSAdapter()
        await adapter.connect()
        scenes = await adapter.get_scene_list()
        assert isinstance(scenes, list)
        assert len(scenes) > 0
        assert "MARCUS_INTRO_LIVEDESK" in scenes

    @pytest.mark.asyncio
    async def test_mock_studio_mode(self):
        """Test studio mode state."""
        adapter = MockOBSAdapter()
        await adapter.connect()
        enabled = await adapter.get_studio_mode()
        assert enabled is True

    @pytest.mark.asyncio
    async def test_mock_set_preview(self):
        """Test setting preview scene."""
        adapter = MockOBSAdapter()
        await adapter.connect()

        success = await adapter.set_preview_scene("HANK_SOLO_SHOT")
        assert success is True

        preview = await adapter.get_preview_scene()
        assert preview == "HANK_SOLO_SHOT"

    @pytest.mark.asyncio
    async def test_mock_undo(self):
        """Test undo functionality."""
        adapter = MockOBSAdapter()
        await adapter.connect()

        # Set preview to Hank
        await adapter.set_preview_scene("HANK_SOLO_SHOT")
        assert adapter.can_undo() is True

        # Undo
        success = await adapter.undo_preview()
        assert success is True
        assert adapter.can_undo() is False

    @pytest.mark.asyncio
    async def test_mock_execute_action(self):
        """Test executing planner action."""
        adapter = MockOBSAdapter()
        await adapter.connect()

        from wtp_operator.core.models import RunContext
        ctx = RunContext()

        action = PlannerAction(
            kind=ActionKind.CMD_WHAT_ON_PROGRAM,
            observed_target_id="Program",
            run_id=ctx.run_id,
        )

        result = await adapter.execute_action(action, ctx)
        assert result.status == ActionStatus.SUCCESS
        assert "program_scene" in result.observed_state

    @pytest.mark.asyncio
    async def test_mock_preview_hank(self):
        """Test preview Hank solo command."""
        from wtp_operator.core.config import get_settings
        settings = get_settings()
        settings.scene_mapping.mapping["Hank Solo Shot"] = "HANK_SOLO_SHOT"

        adapter = MockOBSAdapter()
        await adapter.connect()

        from wtp_operator.core.models import RunContext
        ctx = RunContext()

        action = PlannerAction(
            kind=ActionKind.CMD_PREVIEW_HANK_SOLO,
            observed_target_id="Hank Solo Shot",
            run_id=ctx.run_id,
        )

        result = await adapter.execute_action(action, ctx)
        assert result.status == ActionStatus.SUCCESS
        assert result.observed_state.get("preview_scene") == "HANK_SOLO_SHOT"
        assert result.undo_available is True


class TestMockBrowserAdapter:
    """Test mock browser adapter."""

    @pytest.mark.asyncio
    async def test_mock_browser_start(self):
        """Test mock browser start."""
        adapter = MockBrowserAdapter()
        result = await adapter.start()
        assert result is True

    @pytest.mark.asyncio
    async def test_mock_navigate(self):
        """Test mock navigation."""
        adapter = MockBrowserAdapter()
        await adapter.start()
        success = await adapter.navigate("https://example.com")
        assert success is True
        assert adapter.state.url == "https://example.com"

    @pytest.mark.asyncio
    async def test_mock_get_text(self):
        """Test mock text extraction."""
        adapter = MockBrowserAdapter()
        await adapter.start()
        text = await adapter.get_text("#headline")
        assert text is not None
        assert "WTP News" in text


class TestMockUIAAdapter:
    """Test mock UIA adapter."""

    def test_mock_uia_start(self):
        """Test mock UIA start."""
        adapter = MockUIAAdapter()
        result = adapter.start()
        assert result is True
        assert adapter._state.connected is True

    def test_mock_find_window(self):
        """Test mock find window."""
        adapter = MockUIAAdapter()
        adapter.start()
        found = adapter.find_window("Notepad")
        assert found is True

    def test_mock_get_text(self):
        """Test mock text extraction."""
        adapter = MockUIAAdapter()
        adapter.start()
        text = adapter.get_text({"control_type": "Edit"})
        assert text is not None


class TestMockPlanner:
    """Test mock planner."""

    @pytest.mark.asyncio
    async def test_mock_planner_known_commands(self):
        """Test planner recognizes known commands."""
        planner = MockPlanner()
        from wtp_operator.core.models import RunContext
        ctx = RunContext(user_command="what is on program")

        actions = await planner.plan("what is on program", ctx, None)
        assert len(actions) == 1
        assert actions[0].kind == ActionKind.CMD_WHAT_ON_PROGRAM

        actions = await planner.plan("preview hank solo", ctx, None)
        assert len(actions) == 1
        assert actions[0].kind == ActionKind.CMD_PREVIEW_HANK_SOLO

        actions = await planner.plan("restore previous preview", ctx, None)
        assert len(actions) == 1
        assert actions[0].kind == ActionKind.CMD_RESTORE_PREVIEW

        actions = await planner.plan("preview marcus", ctx, None)
        assert len(actions) == 1
        assert actions[0].kind == ActionKind.CMD_PREVIEW_MARCUS

    @pytest.mark.asyncio
    async def test_mock_planner_unknown_command(self):
        """Test planner returns empty for unknown commands."""
        planner = MockPlanner()
        from wtp_operator.core.models import RunContext
        ctx = RunContext(user_command="do something unknown")

        actions = await planner.plan("do something completely unknown", ctx, None)
        assert len(actions) == 0

    @pytest.mark.asyncio
    async def test_mock_planner_health_check(self):
        """Test planner health check."""
        planner = MockPlanner()
        healthy = await planner.health_check()
        assert healthy is True


class TestCreatePlanner:
    """Test planner factory."""

    def test_create_mock_planner(self):
        """Test creating mock planner."""
        planner = create_planner("mock")
        assert isinstance(planner, MockPlanner)

    def test_create_unknown_planner(self):
        """Test error for unknown planner."""
        with pytest.raises(ValueError, match="Unknown planner provider"):
            create_planner("unknown")


class TestWTPOperator:
    """Test main operator."""

    @pytest.mark.asyncio
    async def test_operator_initialize(self):
        """Test operator initialization."""
        from wtp_operator.core.operator import WTPOperator
        from wtp_operator.core.config import get_settings
        settings = get_settings()
        settings.scene_mapping.mapping["Hank Solo Shot"] = "HANK_SOLO_SHOT"
        settings.scene_mapping.mapping["Marcus Live Desk"] = "MARCUS_INTRO_LIVEDESK"

        op = WTPOperator(demo_mode=True)
        await op.initialize()
        # Check that all adapters are initialized
        assert op.obs is not None
        assert op.browser is not None
        assert op.uia is not None
        assert op.planner is not None
        await op.shutdown()

    @pytest.mark.asyncio
    async def test_operator_fixed_commands(self):
        """Test fixed command execution."""
        from wtp_operator.core.operator import WTPOperator
        from wtp_operator.core.config import get_settings
        settings = get_settings()
        settings.scene_mapping.mapping["Hank Solo Shot"] = "HANK_SOLO_SHOT"
        settings.scene_mapping.mapping["Marcus Live Desk"] = "MARCUS_INTRO_LIVEDESK"

        op = WTPOperator(demo_mode=True)
        await op.initialize()

        # What on program
        result = await op.what_on_program()
        assert "program_scene" in result
        assert "preview_scene" in result

        # Preview Hank
        result = await op.preview_hank_solo()
        assert result["success"] is True
        assert result["preview_scene"] == "HANK_SOLO_SHOT"

        # Preview Marcus
        result = await op.preview_marcus()
        assert result["success"] is True
        assert result["preview_scene"] == "MARCUS_INTRO_LIVEDESK"

        # Restore preview
        result = await op.restore_preview()
        assert result["success"] is True

        await op.shutdown()

    @pytest.mark.asyncio
    async def test_operator_full_pipeline(self):
        """Test full command pipeline."""
        from wtp_operator.core.operator import WTPOperator
        from wtp_operator.core.config import get_settings
        settings = get_settings()
        settings.scene_mapping.mapping["Hank Solo Shot"] = "HANK_SOLO_SHOT"
        settings.scene_mapping.mapping["Marcus Live Desk"] = "MARCUS_INTRO_LIVEDESK"

        op = WTPOperator(demo_mode=True)
        await op.initialize()

        result = await op.execute_command("what is on program")
        assert result.actions
        assert result.actions[0].status == ActionStatus.SUCCESS

        result = await op.execute_command("preview hank solo")
        assert result.actions
        assert result.actions[0].status == ActionStatus.SUCCESS

        result = await op.execute_command("restore previous preview")
        assert result.actions
        assert result.actions[0].status == ActionStatus.SUCCESS

        await op.shutdown()

    @pytest.mark.asyncio
    async def test_operator_undo(self):
        """Test undo functionality."""
        from wtp_operator.core.operator import WTPOperator
        from wtp_operator.core.config import get_settings
        settings = get_settings()
        settings.scene_mapping.mapping["Hank Solo Shot"] = "HANK_SOLO_SHOT"

        op = WTPOperator(demo_mode=True)
        await op.initialize()

        # Use pipeline to preview Hank (adds to action history)
        await op.execute_command("preview hank solo")
        assert op.can_undo() is True

        result = await op.undo_last()
        assert result is not None
        assert result.status == ActionStatus.SUCCESS

        await op.shutdown()


class TestIntegration:
    """Integration tests."""

    @pytest.mark.asyncio
    async def test_demo_mode_full_flow(self):
        """Test complete demo flow."""
        from wtp_operator.core.operator import wtp_operator
        from wtp_operator.core.config import get_settings
        settings = get_settings()
        settings.scene_mapping.mapping["Hank Solo Shot"] = "HANK_SOLO_SHOT"
        settings.scene_mapping.mapping["Marcus Live Desk"] = "MARCUS_INTRO_LIVEDESK"

        async with wtp_operator(demo_mode=True) as op:
            # Test all fixed commands
            result = await op.what_on_program()
            assert result["program_scene"] == "MARCUS_INTRO_LIVEDESK"

            result = await op.preview_hank_solo()
            assert result["success"] is True

            result = await op.preview_marcus()
            assert result["success"] is True

            result = await op.restore_preview()
            assert result["success"] is True

            # Test pipeline
            result = await op.execute_command("what is on program")
            assert len(result.actions) == 1
            assert result.actions[0].status == ActionStatus.SUCCESS

    @pytest.mark.asyncio
    async def test_no_program_changes(self):
        """Verify Program scene never changes in demo mode."""
        from wtp_operator.core.operator import wtp_operator
        from wtp_operator.core.config import get_settings
        settings = get_settings()
        settings.scene_mapping.mapping["Hank Solo Shot"] = "HANK_SOLO_SHOT"
        settings.scene_mapping.mapping["Marcus Live Desk"] = "MARCUS_INTRO_LIVEDESK"

        async with wtp_operator(demo_mode=True) as op:
            initial_program = (await op.what_on_program())["program_scene"]

            await op.preview_hank_solo()
            await op.preview_marcus()
            await op.restore_preview()

            final_program = (await op.what_on_program())["program_scene"]
            assert initial_program == final_program


if __name__ == "__main__":
    pytest.main([__file__, "-v"])