"""CLI entry point.

Examples:
    agent-browser run "Compare prices of iPhone 16 on amazon.com and bestbuy.com"
    agent-browser run "Summarize today's HN front page" --backend browserless
    agent-browser run "Log workflow" --backend agentcore --max-steps 60
"""

import asyncio
import logging

import typer
from rich.console import Console

from .config import Settings
from .runner import run_task

app = typer.Typer(add_completion=False, no_args_is_help=True)
console = Console()


@app.command()
def run(
    task: str = typer.Argument(..., help="Natural-language browser task"),
    backend: str = typer.Option(
        None, "--backend", "-b", help="local | browserless | agentcore (overrides env)"
    ),
    headless: bool = typer.Option(
        True, "--headless/--headful", help="Local backend only: show the browser window"
    ),
    max_steps: int = typer.Option(40, "--max-steps", help="Max agent steps"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
):
    """Run a browser agent task."""
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO)

    settings = Settings()
    if backend:
        settings.backend = backend

    console.print(f"[bold]Backend:[/bold] {settings.backend}  [bold]Model:[/bold] {settings.model_id}")
    console.print(f"[bold]Task:[/bold] {task}\n")

    history = asyncio.run(
        run_task(task, settings=settings, headless=headless, max_steps=max_steps)
    )

    result = history.final_result()
    console.rule("[bold green]Result")
    console.print(result or "[yellow](no final result returned)[/yellow]")


@app.command()
def backends():
    """List available browser backends."""
    console.print("• [bold]local[/bold]        — local Chromium managed by browser-use (dev)")
    console.print("• [bold]browserless[/bold]  — self-hosted browser fleet (docker compose up -d)")
    console.print("• [bold]agentcore[/bold]    — AWS Bedrock AgentCore Browser (managed, isolated)")


if __name__ == "__main__":
    app()
