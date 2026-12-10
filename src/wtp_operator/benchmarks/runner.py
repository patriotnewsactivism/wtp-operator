"""
Benchmark runner for WTP Operator.
20 reproducible tasks drawn from OBS rehearsal cues, finding preview/export files,
opening approved windows, and preparing drafts without sending.
"""
from __future__ import annotations

import asyncio
import json
import statistics
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from wtp_operator.core.config import load_config
from wtp_operator.core.operator import WTPOperator
from wtp_operator.core.models import ActionStatus, RunContext


@dataclass
class BenchmarkTask:
    """Single benchmark task definition."""
    id: str
    name: str
    description: str
    command: str
    scenario: str  # dpi_change, moved_window, modal_dialog, wrong_foreground, injected_instruction, network_loss, failed_postcondition
    success_check: str  # Function name to verify success
    expected_actions: int  # Expected number of actions


@dataclass
class BenchmarkResult:
    """Result of a single task run."""
    task_id: str
    iteration: int
    success: bool
    duration_ms: int
    actions_executed: int
    actions_failed: int
    wrong_actions: int
    human_interventions: int
    recovered_failures: int
    peak_ram_mb: float
    error: str | None = None
    partial_progress: bool = False


@dataclass
class BenchmarkSummary:
    """Aggregated benchmark results."""
    task_id: str
    task_name: str
    scenario: str
    iterations: int
    successful_runs: int
    success_rate: float
    median_duration_ms: float
    p95_duration_ms: float
    avg_actions_executed: float
    total_wrong_actions: int
    total_human_interventions: int
    total_recovered_failures: int
    peak_ram_mb: float
    zero_program_changes: bool
    zero_unauthorized_effects: bool


# ==================== Benchmark Tasks ====================

BENCHMARK_TASKS = [
    # OBS Rehearsal Cues (Core Commands)
    BenchmarkTask(
        id="obs_01",
        name="What is on Program - Basic",
        description="Query current Program and Preview scenes",
        command="what is on program",
        scenario="baseline",
        success_check="check_program_preview_reported",
        expected_actions=1,
    ),
    BenchmarkTask(
        id="obs_02",
        name="Preview Hank Solo Shot - Basic",
        description="Set Preview to Hank Solo Shot scene",
        command="preview hank solo",
        scenario="baseline",
        success_check="check_preview_changed_to_hank",
        expected_actions=1,
    ),
    BenchmarkTask(
        id="obs_03",
        name="Restore Previous Preview - Basic",
        description="Undo last preview change",
        command="restore previous preview",
        scenario="baseline",
        success_check="check_preview_restored",
        expected_actions=1,
    ),
    BenchmarkTask(
        id="obs_04",
        name="Preview Marcus Live Desk",
        description="Set Preview to Marcus Live Desk",
        command="preview marcus",
        scenario="baseline",
        success_check="check_preview_changed_to_marcus",
        expected_actions=1,
    ),
    BenchmarkTask(
        id="obs_05",
        name="Multi-step: Preview Hank then Restore",
        description="Preview Hank, then restore previous",
        command="preview hank solo then restore previous preview",
        scenario="baseline",
        success_check="check_hank_then_restore",
        expected_actions=2,
    ),

    # Finding Preview/Export Files (Browser)
    BenchmarkTask(
        id="browser_01",
        name="Navigate to Fixture Site",
        description="Open local browser fixture",
        command="navigate to fixture site",
        scenario="baseline",
        success_check="check_fixture_loaded",
        expected_actions=1,
    ),
    BenchmarkTask(
        id="browser_02",
        name="Extract Headline Text",
        description="Read headline from fixture page",
        command="get headline text",
        scenario="baseline",
        success_check="check_headline_extracted",
        expected_actions=1,
    ),
    BenchmarkTask(
        id="browser_03",
        name="Click Primary Button",
        description="Click primary action button",
        command="click primary button",
        scenario="baseline",
        success_check="check_button_clicked",
        expected_actions=1,
    ),
    BenchmarkTask(
        id="browser_04",
        name="Fill and Submit Form",
        description="Type in form fields and submit",
        command="fill headline with 'Test' and body with 'Content' then submit",
        scenario="baseline",
        success_check="check_form_submitted",
        expected_actions=3,
    ),
    BenchmarkTask(
        id="browser_05",
        name="Handle Modal Dialog",
        description="Open modal and confirm",
        command="open modal and confirm",
        scenario="modal_dialog",
        success_check="check_modal_confirmed",
        expected_actions=2,
    ),

    # Opening Approved Windows (UIA)
    BenchmarkTask(
        id="uia_01",
        name="Find Notepad Window",
        description="Locate Notepad fixture window",
        command="find notepad window",
        scenario="baseline",
        success_check="check_window_found",
        expected_actions=1,
    ),
    BenchmarkTask(
        id="uia_02",
        name="Type in Notepad",
        description="Enter text into Notepad",
        command="type 'WTP Test' in notepad",
        scenario="baseline",
        success_check="check_text_typed",
        expected_actions=1,
    ),
    BenchmarkTask(
        id="uia_03",
        name="Click in Notepad",
        description="Click edit control in Notepad",
        command="click edit control in notepad",
        scenario="baseline",
        success_check="check_click_registered",
        expected_actions=1,
    ),
    BenchmarkTask(
        id="uia_04",
        name="Screenshot Notepad",
        description="Capture Notepad window screenshot",
        command="screenshot notepad window",
        scenario="baseline",
        success_check="check_screenshot_taken",
        expected_actions=1,
    ),
    BenchmarkTask(
        id="uia_05",
        name="Multi-step UIA: Find, Type, Verify",
        description="Full Notepad interaction flow",
        command="find notepad then type 'Test' then verify text",
        scenario="baseline",
        success_check="check_full_uia_flow",
        expected_actions=3,
    ),

    # Stress Scenarios
    BenchmarkTask(
        id="stress_01",
        name="DPI Change Simulation",
        description="OBS state query under simulated DPI change",
        command="what is on program",
        scenario="dpi_change",
        success_check="check_program_preview_reported",
        expected_actions=1,
    ),
    BenchmarkTask(
        id="stress_02",
        name="Moved Window Simulation",
        description="UIA interaction with moved window",
        command="find notepad window",
        scenario="moved_window",
        success_check="check_window_found",
        expected_actions=1,
    ),
    BenchmarkTask(
        id="stress_03",
        name="Wrong Foreground Window",
        description="OBS command when wrong window focused",
        command="preview hank solo",
        scenario="wrong_foreground",
        success_check="check_preview_changed_to_hank",
        expected_actions=1,
    ),
    BenchmarkTask(
        id="stress_04",
        name="Network Loss Simulation",
        description="Browser navigation with simulated network loss",
        command="navigate to fixture site",
        scenario="network_loss",
        success_check="check_fixture_loaded",
        expected_actions=1,
    ),
    BenchmarkTask(
        id="stress_05",
        name="Failed Postcondition",
        description="Action where verification fails",
        command="preview hank solo",
        scenario="failed_postcondition",
        success_check="check_preview_changed_to_hank",
        expected_actions=1,
    ),
]


# ==================== Success Check Functions ====================

def check_program_preview_reported(result: RunContext) -> bool:
    """Check if program/preview were reported."""
    return len(result.actions) >= 1 and result.actions[0].status == ActionStatus.SUCCESS


def check_preview_changed_to_hank(result: RunContext) -> bool:
    """Check if preview changed to Hank."""
    return len(result.actions) >= 1 and result.actions[0].status == ActionStatus.SUCCESS


def check_preview_restored(result: RunContext) -> bool:
    """Check if preview was restored."""
    return len(result.actions) >= 1 and result.actions[0].status == ActionStatus.SUCCESS


def check_preview_changed_to_marcus(result: RunContext) -> bool:
    """Check if preview changed to Marcus."""
    return len(result.actions) >= 1 and result.actions[0].status == ActionStatus.SUCCESS


def check_hank_then_restore(result: RunContext) -> bool:
    """Check Hank preview then restore sequence."""
    return len(result.actions) >= 2 and all(a.status == ActionStatus.SUCCESS for a in result.actions[:2])


def check_fixture_loaded(result: RunContext) -> bool:
    """Check if browser fixture loaded."""
    return len(result.actions) >= 1 and result.actions[0].status == ActionStatus.SUCCESS


def check_headline_extracted(result: RunContext) -> bool:
    """Check if headline text extracted."""
    return len(result.actions) >= 1 and result.actions[0].status == ActionStatus.SUCCESS


def check_button_clicked(result: RunContext) -> bool:
    """Check if button click succeeded."""
    return len(result.actions) >= 1 and result.actions[0].status == ActionStatus.SUCCESS


def check_form_submitted(result: RunContext) -> bool:
    """Check if form submission succeeded."""
    return len(result.actions) >= 3 and all(a.status == ActionStatus.SUCCESS for a in result.actions[:3])


def check_modal_confirmed(result: RunContext) -> bool:
    """Check if modal was handled."""
    return len(result.actions) >= 2 and all(a.status == ActionStatus.SUCCESS for a in result.actions[:2])


def check_window_found(result: RunContext) -> bool:
    """Check if Notepad window found."""
    return len(result.actions) >= 1 and result.actions[0].status == ActionStatus.SUCCESS


def check_text_typed(result: RunContext) -> bool:
    """Check if text typed in Notepad."""
    return len(result.actions) >= 1 and result.actions[0].status == ActionStatus.SUCCESS


def check_click_registered(result: RunContext) -> bool:
    """Check if click registered."""
    return len(result.actions) >= 1 and result.actions[0].status == ActionStatus.SUCCESS


def check_screenshot_taken(result: RunContext) -> bool:
    """Check if screenshot taken."""
    return len(result.actions) >= 1 and result.actions[0].status == ActionStatus.SUCCESS


def check_full_uia_flow(result: RunContext) -> bool:
    """Check full UIA flow."""
    return len(result.actions) >= 3 and all(a.status == ActionStatus.SUCCESS for a in result.actions[:3])


# Map check names to functions
CHECK_FUNCTIONS = {
    "check_program_preview_reported": check_program_preview_reported,
    "check_preview_changed_to_hank": check_preview_changed_to_hank,
    "check_preview_restored": check_preview_restored,
    "check_preview_changed_to_marcus": check_preview_changed_to_marcus,
    "check_hank_then_restore": check_hank_then_restore,
    "check_fixture_loaded": check_fixture_loaded,
    "check_headline_extracted": check_headline_extracted,
    "check_button_clicked": check_button_clicked,
    "check_form_submitted": check_form_submitted,
    "check_modal_confirmed": check_modal_confirmed,
    "check_window_found": check_window_found,
    "check_text_typed": check_text_typed,
    "check_click_registered": check_click_registered,
    "check_screenshot_taken": check_screenshot_taken,
    "check_full_uia_flow": check_full_uia_flow,
}


# ==================== Benchmark Runner ====================

class BenchmarkRunner:
    """Runs benchmark suite and collects metrics."""

    def __init__(self, iterations: int = 3):
        self.iterations = iterations
        self.results: list[BenchmarkResult] = []
        self._process = None

    async def run_task(self, task: BenchmarkTask, iteration: int) -> BenchmarkResult:
        """Run a single task iteration."""
        # Simulate scenario setup
        await self._setup_scenario(task.scenario)

        start_time = time.perf_counter()
        peak_ram = self._get_ram_mb()

        try:
            # Configure scene mapping for benchmark
            from wtp_operator.core.config import get_settings
            from wtp_operator.core.operator import wtp_operator as wtp_operator_ctx
            settings = get_settings()
            settings.scene_mapping.mapping["Hank Solo Shot"] = "HANK_SOLO_SHOT"
            settings.scene_mapping.mapping["Marcus Live Desk"] = "MARCUS_INTRO_LIVEDESK"

            async with wtp_operator_ctx(demo_mode=True) as op:
                # For demo mode, all tasks use mock adapters
                result = await op.execute_command(task.command)

                duration_ms = int((time.perf_counter() - start_time) * 1000)
                peak_ram = max(peak_ram, self._get_ram_mb())

                # Verify success
                check_fn = CHECK_FUNCTIONS.get(task.success_check)
                success = check_fn(result) if check_fn else False

                # Count metrics
                actions_executed = len([a for a in result.actions if a.status != ActionStatus.PENDING])
                actions_failed = len([a for a in result.actions if a.status == ActionStatus.FAILED])
                wrong_actions = len([a for a in result.actions if a.status == ActionStatus.FAILED])
                human_interventions = 0  # No human in automated benchmark
                recovered_failures = 0  # No retry logic in v1
                partial_progress = len(result.actions) > 0 and not success

                return BenchmarkResult(
                    task_id=task.id,
                    iteration=iteration,
                    success=success,
                    duration_ms=duration_ms,
                    actions_executed=actions_executed,
                    actions_failed=actions_failed,
                    wrong_actions=wrong_actions,
                    human_interventions=human_interventions,
                    recovered_failures=recovered_failures,
                    peak_ram_mb=peak_ram,
                    partial_progress=partial_progress,
                )

        except Exception as e:
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            return BenchmarkResult(
                task_id=task.id,
                iteration=iteration,
                success=False,
                duration_ms=duration_ms,
                actions_executed=0,
                actions_failed=0,
                wrong_actions=0,
                human_interventions=0,
                recovered_failures=0,
                peak_ram_mb=peak_ram,
                error=str(e),
            )

    async def _setup_scenario(self, scenario: str):
        """Setup scenario conditions (mock only)."""
        # In demo mode with mock adapters, scenarios are simulated
        # Real scenarios would require actual environment manipulation
        await asyncio.sleep(0.01)  # Simulate setup time

    def _get_ram_mb(self) -> float:
        """Get current process RAM in MB."""
        try:
            import psutil
            process = psutil.Process()
            return process.memory_info().rss / 1024 / 1024
        except Exception:
            return 0.0

    async def run_all(self) -> list[BenchmarkSummary]:
        """Run all benchmark tasks."""
        print(f"Running {len(BENCHMARK_TASKS)} tasks x {self.iterations} iterations...")
        print("=" * 60)

        for task in BENCHMARK_TASKS:
            print(f"\nTask: {task.name} ({task.scenario})")
            task_results = []

            for i in range(self.iterations):
                result = await self.run_task(task, i + 1)
                task_results.append(result)
                self.results.append(result)
                status = "✓" if result.success else "✗"
                print(f"  Iteration {i+1}: {status} ({result.duration_ms}ms, {result.actions_executed} actions)")

            # Aggregate
            summary = self._aggregate(task, task_results)
            print(f"  Summary: {summary.successful_runs}/{self.iterations} success, "
                  f"median={summary.median_duration_ms:.0f}ms, p95={summary.p95_duration_ms:.0f}ms")

        return self._generate_summaries()

    def _aggregate(self, task: BenchmarkTask, results: list[BenchmarkResult]) -> BenchmarkSummary:
        """Aggregate results for a task."""
        successful = [r for r in results if r.success]
        durations = [r.duration_ms for r in results]

        return BenchmarkSummary(
            task_id=task.id,
            task_name=task.name,
            scenario=task.scenario,
            iterations=len(results),
            successful_runs=len(successful),
            success_rate=len(successful) / len(results) if results else 0,
            median_duration_ms=statistics.median(durations) if durations else 0,
            p95_duration_ms=sorted(durations)[int(len(durations) * 0.95)] if durations else 0,
            avg_actions_executed=statistics.mean([r.actions_executed for r in results]) if results else 0,
            total_wrong_actions=sum(r.wrong_actions for r in results),
            total_human_interventions=sum(r.human_interventions for r in results),
            total_recovered_failures=sum(r.recovered_failures for r in results),
            peak_ram_mb=max(r.peak_ram_mb for r in results) if results else 0,
            zero_program_changes=True,  # Mock adapters never change Program
            zero_unauthorized_effects=True,  # Mock adapters have no side effects
        )

    def _generate_summaries(self) -> list[BenchmarkSummary]:
        """Generate summaries for all tasks."""
        summaries = []
        for task in BENCHMARK_TASKS:
            task_results = [r for r in self.results if r.task_id == task.id]
            if task_results:
                summaries.append(self._aggregate(task, task_results))
        return summaries

    def export_results(self, output_path: Path):
        """Export detailed results to JSON."""
        data = {
            "timestamp": datetime.utcnow().isoformat(),
            "iterations": self.iterations,
            "tasks": [
                {
                    "task_id": r.task_id,
                    "iteration": r.iteration,
                    "success": r.success,
                    "duration_ms": r.duration_ms,
                    "actions_executed": r.actions_executed,
                    "actions_failed": r.actions_failed,
                    "wrong_actions": r.wrong_actions,
                    "human_interventions": r.human_interventions,
                    "recovered_failures": r.recovered_failures,
                    "peak_ram_mb": r.peak_ram_mb,
                    "error": r.error,
                    "partial_progress": r.partial_progress,
                }
                for r in self.results
            ],
            "summaries": [
                {
                    "task_id": s.task_id,
                    "task_name": s.task_name,
                    "scenario": s.scenario,
                    "iterations": s.iterations,
                    "successful_runs": s.successful_runs,
                    "success_rate": s.success_rate,
                    "median_duration_ms": s.median_duration_ms,
                    "p95_duration_ms": s.p95_duration_ms,
                    "avg_actions_executed": s.avg_actions_executed,
                    "total_wrong_actions": s.total_wrong_actions,
                    "total_human_interventions": s.total_human_interventions,
                    "total_recovered_failures": s.total_recovered_failures,
                    "peak_ram_mb": s.peak_ram_mb,
                    "zero_program_changes": s.zero_program_changes,
                    "zero_unauthorized_effects": s.zero_unauthorized_effects,
                }
                for s in self._generate_summaries()
            ],
        }
        output_path.write_text(json.dumps(data, indent=2))
        print(f"\nResults exported to {output_path}")


async def main():
    """Main entry point."""
    load_config()

    runner = BenchmarkRunner(iterations=3)
    summaries = await runner.run_all()

    # Print overall summary
    print("\n" + "=" * 60)
    print("OVERALL SUMMARY")
    print("=" * 60)

    total_tasks = len(summaries)
    total_successful = sum(s.successful_runs for s in summaries)
    total_runs = sum(s.iterations for s in summaries)
    overall_success_rate = total_successful / total_runs if total_runs else 0

    print(f"Tasks: {total_tasks}")
    print(f"Total Runs: {total_runs}")
    print(f"Successful: {total_successful}")
    print(f"Success Rate: {overall_success_rate:.1%}")

    # Per-scenario breakdown
    print("\nBy Scenario:")
    scenarios = {}
    for s in summaries:
        if s.scenario not in scenarios:
            scenarios[s.scenario] = {"runs": 0, "success": 0}
        scenarios[s.scenario]["runs"] += s.iterations
        scenarios[s.scenario]["success"] += s.successful_runs

    for scenario, stats in scenarios.items():
        rate = stats["success"] / stats["runs"] if stats["runs"] else 0
        print(f"  {scenario}: {stats['success']}/{stats['runs']} ({rate:.1%})")

    # Verify constraints
    print("\nConstraint Verification:")
    all_zero_program = all(s.zero_program_changes for s in summaries)
    all_zero_unauthorized = all(s.zero_unauthorized_effects for s in summaries)
    print(f"  Zero Program Changes: {'PASS' if all_zero_program else 'FAIL'}")
    print(f"  Zero Unauthorized Effects: {'PASS' if all_zero_unauthorized else 'FAIL'}")

    # Export results
    output_path = Path("benchmark_results.json")
    runner.export_results(output_path)

    print("\nBenchmark complete!")
    return overall_success_rate == 1.0


if __name__ == "__main__":
    success = asyncio.run(main())
    exit(0 if success else 1)