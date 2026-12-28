"""
CLI entry point for WTP Operator.
"""
import asyncio
import os
import sys
from pathlib import Path
from typing import Any

import click
from loguru import logger
from rich.console import Console
from rich.table import Table
from rich.panel import Panel

from wtp_operator.core.config import get_settings
from wtp_operator.core.operator import WTPOperator, wtp_operator
from wtp_operator.core.models import ActionKind, ActionStatus, RunContext
from wtp_operator.doctor import run_doctor

console = Console()


def setup_logging(level: str = "INFO") -> None:
    """Configure logging."""
    logger.remove()
    logger.add(sys.stderr, level=level, format="<green>{time:HH:mm:ss}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - <level>{message}</level>")


@click.group()
@click.option("--config", "-c", type=click.Path(exists=True), help="Path to config YAML")
@click.option("--demo/--no-demo", default=None, help="Run in demo mode (mock adapters)")
@click.option("--dry-run/--no-dry-run", default=None, help="Simulate actions without executing")
@click.option("--log-level", default="INFO", help="Log level")
@click.pass_context
def cli(ctx, config, demo, dry_run, log_level):
    """WTP Operator - Local-first Windows studio automation."""
    setup_logging(log_level)

    # Load config
    if config:
        os.environ["WTP_CONFIG_PATH"] = str(Path(config).resolve())
        get_settings.cache_clear()
    settings = get_settings().model_copy(deep=True)

    # Override from CLI
    if demo is not None:
        settings.app.demo_mode = demo
    if dry_run is not None:
        settings.app.dry_run = dry_run

    ctx.ensure_object(dict)
    ctx.obj["settings"] = settings


@cli.command()
@click.argument("command", required=False)
@click.option("--interactive", "-i", is_flag=True, help="Interactive mode")
@click.pass_context
def run(ctx, command, interactive):
    """Execute a command or enter interactive mode."""
    settings = ctx.obj["settings"]

    async def _run():
        async with wtp_operator(demo_mode=settings.app.demo_mode, dry_run=settings.app.dry_run) as op:
            if command:
                result = await op.execute_command(command)
                _print_result(result)
            elif interactive:
                await _interactive_loop(op)
            else:
                console.print(Panel.fit("No command provided. Use --interactive or provide a command.", title="WTP Operator"))

    asyncio.run(_run())


async def _interactive_loop(op: WTPOperator):
    """Interactive command loop."""
    console.print(Panel.fit("WTP Operator Interactive Mode\nType 'help' for commands, 'quit' to exit", title="Interactive"))

    while True:
        try:
            user_input = console.input("[bold cyan]wtp>[/bold cyan] ").strip()

            if not user_input:
                continue

            if user_input.lower() in ("quit", "exit", "q"):
                break

            if user_input.lower() in ("help", "h", "?"):
                _print_help()
                continue

            if user_input.lower() == "history":
                _print_history(op)
                continue

            if user_input.lower() == "undo":
                result = await op.undo_last()
                if result:
                    console.print(f"[green]Undo result:[/green] {result.observed_state}")
                else:
                    console.print("[yellow]Nothing to undo[/yellow]")
                continue

            # Execute command
            result = await op.execute_command(user_input)
            _print_result(result)

        except KeyboardInterrupt:
            console.print("\n[yellow]Cancelled[/yellow]")
            break
        except EOFError:
            break


@cli.command()
@click.argument("request", required=False)
@click.option("--interactive", "-i", is_flag=True, help="Interactive skydive loop")
@click.option("--platform", "target_platform", default=None, help="Shortcut OS: windows/macos/linux (default: detect)")
@click.option("--app", default=None, help="Target app name; enables browser-only shortcuts (find/back/reload/new tab)")
@click.option("--width", default=1920, show_default=True, help="Frame width in pixels")
@click.option("--height", default=1080, show_default=True, help="Frame height in pixels")
@click.option("--live", is_flag=True, help="Execute instant commands for real (requires the skydive extra + a screen/act backend)")
@click.option(
    "--provider",
    default=None,
    envvar="WTP_SKYDIVE_PROVIDER",
    help="Model provider for non-instant requests: openrouter:<model>, nvidia:<model>, "
    "openai-compatible:<model> for a local server, or fake:demo offline. "
    "The CLI uses this flag or WTP_SKYDIVE_PROVIDER only; it does not auto-pick a key. "
    "OpenAI, Anthropic, Gemini and Grok specs are refused.",
)
@click.pass_context
def skydive(ctx, request, interactive, target_platform, app, width, height, live, provider):
    """Skydive mode: instant voice/screen commands via the freefall engine.

    Instant commands ("scroll down", "type hello", "open Firefox", "press
    control+s", "zoom in", "again") run with no model and no network. So do
    router templates, which read one phrase with a slot ("google best pizza in
    chicago", "go to news.ycombinator.com", "scroll to the top") as a single
    gesture. Anything else goes to the planner: with --provider it is planned
    into freefall command lines by that model, without one it is reported as
    needing a model. Dry-run by default; pass --live to execute for real once a
    capture/act backend is wired.
    """
    from wtp_operator.skydive import (
        DryRunExecutor,
        FreefallActExecutor,
        SkydiveEngine,
        SkydiveSession,
    )

    if live:
        try:
            executor = FreefallActExecutor(live=True)
        except Exception as exc:  # no input backend on this OS / extra not installed
            console.print(Panel.fit(
                f"[red]Live mode unavailable:[/red] {exc}\n"
                "Install the skydive extra and run on Windows/macOS, or drop --live "
                "for a dry run.",
                title="Skydive",
            ))
            return
    else:
        executor = DryRunExecutor()

    engine = SkydiveEngine(
        width=width,
        height=height,
        platform=target_platform,
        app=app,
        executor=executor,
    )

    planner = None
    if provider:
        from wtp_operator.skydive_planner import ModelPlanner

        planner = ModelPlanner(provider, width=width, height=height, platform=target_platform)
    session = SkydiveSession(engine=engine, planner=planner) if planner is not None else None

    def handle(text: str) -> None:
        try:
            result = session.handle(text) if session is not None else engine.process(text)
        except Exception as exc:  # a provider that cannot be reached, a bad key, a bad spec
            console.print(f"[red]planner error[/red] [bold]{text!r}[/bold]: {exc}")
            return
        if result.mode in ("instant", "routed", "planned"):
            ran = ", ".join(result.executed) if result.executed else "; ".join(result.lines)
            tag = "[green]ran[/green]" if live else f"[green]{result.mode} (dry-run)[/green]"
            console.print(f"{tag} [bold]{text!r}[/bold] -> {ran}")
        elif result.mode == "needs_model":
            why = "planner returned no command lines" if planner is not None else "send to planner"
            console.print(f"[yellow]needs model[/yellow] [bold]{text!r}[/bold] -> {why}")
        else:
            console.print(f"[red]error[/red] [bold]{text!r}[/bold]: {result.error}")

    if request:
        handle(request)
    elif interactive:
        console.print(Panel.fit(
            "Skydive interactive mode (freefall engine).\n"
            "Type a request; instant commands run, the rest go to the planner.\n"
            "Type 'quit' to exit.",
            title="Skydive",
        ))
        while True:
            try:
                user_input = console.input("[bold cyan]skydive>[/bold cyan] ").strip()
            except (KeyboardInterrupt, EOFError):
                break
            if not user_input:
                continue
            if user_input.lower() in ("quit", "exit", "q"):
                break
            handle(user_input)
    else:
        console.print(Panel.fit(
            "No request provided. Use --interactive or pass a request, e.g.\n"
            "  wtp-operator skydive \"scroll down\"",
            title="Skydive",
        ))

    if planner is not None:
        planner.close()


@cli.command()
@click.pass_context
def status(ctx):
    """Show current OBS status."""
    settings = ctx.obj["settings"]

    async def _status():
        async with wtp_operator(demo_mode=settings.app.demo_mode) as op:
            result = await op.what_on_program()
            _print_status(result)

    asyncio.run(_status())


@cli.command()
@click.pass_context
def preview_hank(ctx):
    """Preview Hank's solo shot."""
    settings = ctx.obj["settings"]

    async def _preview():
        async with wtp_operator(demo_mode=settings.app.demo_mode, dry_run=settings.app.dry_run) as op:
            result = await op.preview_hank_solo()
            _print_action_result("Preview Hank Solo", result)

    asyncio.run(_preview())


@cli.command()
@click.pass_context
def preview_marcus(ctx):
    """Preview Marcus Live Desk."""
    settings = ctx.obj["settings"]

    async def _preview():
        async with wtp_operator(demo_mode=settings.app.demo_mode, dry_run=settings.app.dry_run) as op:
            result = await op.preview_marcus()
            _print_action_result("Preview Marcus", result)

    asyncio.run(_preview())


@cli.command()
@click.pass_context
def restore(ctx):
    """Restore previous preview."""
    settings = ctx.obj["settings"]

    async def _restore():
        async with wtp_operator(demo_mode=settings.app.demo_mode, dry_run=settings.app.dry_run) as op:
            result = await op.restore_preview()
            _print_action_result("Restore Preview", result)

    asyncio.run(_restore())


@cli.command()
@click.pass_context
def config_show(ctx):
    """Show current configuration (secrets redacted)."""
    from wtp_operator.core.config import get_config_dict
    import json

    config = get_config_dict()
    console.print(Panel.fit(json.dumps(config, indent=2), title="Configuration"))


@cli.command()
@click.pass_context
def discover_scenes(ctx):
    """Discover available OBS scenes."""
    settings = ctx.obj["settings"]

    async def _discover():
        async with wtp_operator(demo_mode=settings.app.demo_mode) as op:
            if op.obs and op.obs.connected:
                scenes = await op.obs.get_scene_list()
                table = Table(title="Available OBS Scenes")
                table.add_column("Scene Name", style="cyan")
                for scene in scenes:
                    table.add_row(scene)
                console.print(table)
            else:
                console.print("[red]OBS not connected[/red]")

    asyncio.run(_discover())


@cli.group()
def fleet():
    """List, probe, and run approval-gated commands on the shared SSH fleet."""


@fleet.command("list")
@click.option("--json", "json_output", is_flag=True, help="Output as JSON")
def fleet_list(json_output):
    """Show computers from the shared computers.json registry."""
    from wtp_operator.remote.ssh import FleetError, load_registry, registry_path

    try:
        hosts = load_registry()
    except FleetError as exc:
        console.print(Panel.fit(f"[red]{exc}[/red]", title="Fleet"))
        sys.exit(1)

    if json_output:
        payload = [
            {
                "name": host.name,
                "system": host.system,
                "address": host.address,
                "user": host.user,
                "port": host.port,
            }
            for host in hosts
        ]
        console.print_json(data=payload)
        return

    table = Table(title=f"SSH fleet ({registry_path()})")
    table.add_column("Name", style="cyan")
    table.add_column("System")
    table.add_column("Address")
    table.add_column("User")
    table.add_column("Port")
    for host in hosts:
        table.add_row(host.name, host.system, host.address, host.user, str(host.port))
    if hosts:
        console.print(table)
    else:
        console.print(Panel.fit("No computers in the shared registry.", title="Fleet"))


@fleet.command("test")
@click.argument("name")
@click.pass_context
def fleet_test(ctx, name):
    """Check key-based SSH connectivity to a named fleet computer."""
    from wtp_operator.remote.fleet import run_fleet_probe

    dry_run = ctx.find_root().params.get("dry_run") is True
    result = run_fleet_probe(name, dry_run=dry_run)
    _print_fleet_result(result)
    if result["status"] != "success":
        sys.exit(1)


@fleet.command("run")
@click.argument("name")
@click.argument("command", nargs=-1, required=True)
@click.option("--approve", is_flag=True, help="Confirm this command without an interactive prompt")
@click.option("--timeout", default=60, show_default=True, type=float, help="Seconds to wait")
@click.pass_context
def fleet_run(ctx, name, command, approve, timeout):
    """Run one audited command on a named fleet computer after approval."""
    from wtp_operator.remote.fleet import run_fleet_command

    dry_run = ctx.find_root().params.get("dry_run") is True
    remote = " ".join(command)
    approved = approve
    if not approved and not dry_run and sys.stdin.isatty():
        approved = click.confirm(f"Run this command on {name}?\n  {remote}", default=False)
    result = run_fleet_command(
        name,
        remote,
        approved=approved,
        dry_run=dry_run,
        timeout=timeout,
    )
    _print_fleet_result(result)
    if result["status"] != "success":
        sys.exit(1)


@cli.command()
@click.option("--verbose", "-v", is_flag=True, help="Verbose output")
@click.option("--json", "json_output", is_flag=True, help="Output as JSON")
@click.pass_context
def doctor(ctx, verbose, json_output):
    """Run diagnostics and health checks."""
    settings = ctx.obj["settings"]

    async def _doctor():
        exit_code = await run_doctor(verbose=verbose, json_output=json_output)
        sys.exit(exit_code)

    asyncio.run(_doctor())


def _print_result(result: RunContext) -> None:
    """Print command execution result."""
    if result.metadata.get("error"):
        console.print(Panel.fit(f"[red]Error:[/red] {result.metadata['error']}", title="Error"))
        return

    console.print(f"\n[bold]Run ID:[/bold] {result.run_id}")
    console.print(f"[bold]Command:[/bold] {result.user_command}")

    if result.actions:
        table = Table(title="Actions Executed")
        table.add_column("#", style="dim")
        table.add_column("Action", style="cyan")
        table.add_column("Target", style="white")
        table.add_column("Status", style="bold")
        table.add_column("Matches Expected", style="green")

        for i, action in enumerate(result.actions):
            status_color = {
                "success": "green",
                "failed": "red",
                "blocked": "yellow",
                "pending": "dim",
            }.get(action.status.value, "white")

            table.add_row(
                str(i + 1),
                action.kind.value,
                action.observed_target_id,
                f"[{status_color}]{action.status.value}[/{status_color}]",
                "✓" if action.status == ActionStatus.SUCCESS else "✗",
            )
        console.print(table)
    else:
        console.print("[yellow]No actions executed[/yellow]")


def _print_status(result: dict[str, Any]) -> None:
    """Print OBS status."""
    if "error" in result:
        console.print(Panel.fit(f"[red]Error:[/red] {result['error']}", title="Status"))
        return

    table = Table(title="OBS Status")
    table.add_column("Property", style="cyan")
    table.add_column("Value", style="white")

    for key, value in result.items():
        table.add_row(key.replace("_", " ").title(), str(value))

    console.print(table)


def _print_action_result(title: str, result: dict[str, Any]) -> None:
    """Print action result."""
    if "error" in result:
        console.print(Panel.fit(f"[red]Error:[/red] {result['error']}", title=title))
        return

    table = Table(title=title)
    table.add_column("Property", style="cyan")
    table.add_column("Value", style="white")

    for key, value in result.items():
        table.add_row(key.replace("_", " ").title(), str(value))

    console.print(table)


def _print_fleet_result(result: dict[str, Any]) -> None:
    """Print a fleet list/test/run result."""
    if result.get("error"):
        console.print(Panel.fit(f"[red]Error:[/red] {result['error']}", title="Fleet"))
        if result.get("output"):
            console.print(result["output"])
        return
    title = result.get("title") or "Fleet"
    body = result.get("output") or result.get("status", "")
    console.print(Panel.fit(str(body), title=title))


def _print_help() -> None:
    """Print help text."""
    help_text = """
[bold]Fixed Commands (bypass planner):[/bold]
  what on program        - Show current Program/Preview/Studio Mode
  preview hank solo      - Set Preview to Hank Solo Shot
  preview marcus         - Set Preview to Marcus Live Desk
  restore preview        - Restore previous Preview

[bold]Special Commands:[/bold]
  help                   - Show this help
  history                - Show action history
  undo                   - Undo last preview change
  quit / exit            - Exit interactive mode

[bold]Planner Commands (novel requests):[/bold]
  Any natural language request will be sent to the planner.
  Examples: "Navigate to wtpnews.com", "Click the submit button", etc.
"""
    console.print(Panel.fit(help_text, title="WTP Operator Help"))


def _print_history(op: WTPOperator) -> None:
    """Print action history."""
    history = op.get_history()
    if not history:
        console.print("[dim]No history[/dim]")
        return

    table = Table(title="Action History")
    table.add_column("#", style="dim")
    table.add_column("Action", style="cyan")
    table.add_column("Target", style="white")
    table.add_column("Status", style="bold")
    table.add_column("Duration (ms)", style="green")

    for i, entry in enumerate(history):
        action = entry["action"]
        result = entry["result"]
        status_color = {
            "success": "green",
            "failed": "red",
            "blocked": "yellow",
        }.get(result["status"], "white")

        table.add_row(
            str(i + 1),
            action["kind"],
            action["observed_target_id"],
            f"[{status_color}]{result['status']}[/{status_color}]",
            str(result["duration_ms"]),
        )
    console.print(table)


def main():
    """Main entry point."""
    cli(obj={})


if __name__ == "__main__":
    main()
