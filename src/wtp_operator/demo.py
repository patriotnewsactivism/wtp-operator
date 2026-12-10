"""
Demo script for WTP Operator.
Runs a series of demonstration commands against mock adapters.
"""
from __future__ import annotations

import asyncio
from wtp_operator.core.config import load_config
from wtp_operator.core.operator import wtp_operator
from wtp_operator.core.models import ActionKind


async def run_demo():
    """Run demonstration sequence."""
    print("=" * 60)
    print("WTP Operator Demo")
    print("=" * 60)

    # Load config in demo mode
    from wtp_operator.core.config import get_settings
    settings = get_settings()
    settings.app.demo_mode = True
    settings.app.dry_run = True
    # Set up scene mapping for demo
    settings.scene_mapping.mapping["Hank Solo Shot"] = "HANK_SOLO_SHOT"
    settings.scene_mapping.mapping["Marcus Live Desk"] = "MARCUS_INTRO_LIVEDESK"

    async with wtp_operator(demo_mode=True) as op:
        # Demo 1: What is on Program?
        print("\n[1] What is on Program?")
        result = await op.what_on_program()
        print(f"    Program: {result.get('program_scene')}")
        print(f"    Preview: {result.get('preview_scene')}")
        print(f"    Studio Mode: {result.get('studio_mode')}")

        # Demo 2: Preview Hank's solo shot
        print("\n[2] Preview Hank's solo shot")
        result = await op.preview_hank_solo()
        print(f"    Success: {result.get('success')}")
        print(f"    Preview: {result.get('preview_scene')}")

        # Demo 3: What is on Program? (verify preview changed)
        print("\n[3] What is on Program? (verify)")
        result = await op.what_on_program()
        print(f"    Program: {result.get('program_scene')}")
        print(f"    Preview: {result.get('preview_scene')}")

        # Demo 4: Preview Marcus
        print("\n[4] Preview Marcus Live Desk")
        result = await op.preview_marcus()
        print(f"    Success: {result.get('success')}")
        print(f"    Preview: {result.get('preview_scene')}")

        # Demo 5: Restore previous preview
        print("\n[5] Restore previous preview")
        result = await op.restore_preview()
        print(f"    Success: {result.get('success')}")
        print(f"    Preview: {result.get('preview_scene')}")

        # Demo 6: Full command pipeline
        print("\n[6] Full command pipeline: 'what is on program'")
        result = await op.execute_command("what is on program")
        print(f"    Run ID: {result.run_id}")
        print(f"    Actions: {len(result.actions)}")
        for i, action in enumerate(result.actions):
            print(f"      {i+1}. {action.kind.value} → {action.status.value}")

        # Demo 7: Full command pipeline
        print("\n[7] Full command pipeline: 'preview hank solo'")
        result = await op.execute_command("preview hank solo")
        print(f"    Run ID: {result.run_id}")
        print(f"    Actions: {len(result.actions)}")
        for i, action in enumerate(result.actions):
            print(f"      {i+1}. {action.kind.value} → {action.status.value}")

        # Demo 8: Undo via pipeline
        print("\n[8] Full command pipeline: 'restore previous preview'")
        result = await op.execute_command("restore previous preview")
        print(f"    Run ID: {result.run_id}")
        print(f"    Actions: {len(result.actions)}")
        for i, action in enumerate(result.actions):
            print(f"      {i+1}. {action.kind.value} → {action.status.value}")

        # Demo 9: Show history
        print("\n[9] Action History")
        history = op.get_history()
        for i, entry in enumerate(history):
            action = entry["action"]
            result = entry["result"]
            print(f"    {i+1}. {action['kind']} → {result['status']} ({result['duration_ms']}ms)")

        # Demo 10: Test error handling - unknown command
        print("\n[10] Unknown command handling")
        result = await op.execute_command("do something completely unknown")
        print(f"    Run ID: {result.run_id}")
        print(f"    Actions: {len(result.actions)}")
        print(f"    Error: {result.metadata.get('error', 'none')}")

        # Demo 11: Test OBS state discovery
        print("\n[11] Discover scenes")
        scenes = await op.obs.get_scene_list()
        print(f"    Found {len(scenes)} scenes:")
        for scene in scenes[:5]:
            print(f"      - {scene}")
        print(f"      ... and {len(scenes) - 5} more")

        # Demo 12: Test browser fixture
        print("\n[12] Browser fixture test")
        await op.browser.load_fixture()
        text = await op.browser.get_text("#headline")
        print(f"    Headline: {text}")

        # Demo 13: Test UIA fixture
        print("\n[13] UIA fixture test (Notepad)")
        text = op.uia.get_text({"control_type": "Edit"})
        print(f"    Notepad text: {text}")

    print("\n" + "=" * 60)
    print("Demo completed successfully!")
    print("=" * 60)


def main():
    """Entry point."""
    asyncio.run(run_demo())


if __name__ == "__main__":
    main()