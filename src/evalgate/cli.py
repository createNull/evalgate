"""Command-line entry point for evalgate."""

import typer

app = typer.Typer()


@app.callback()
def main() -> None:
    """Statistical CI gate for LLM evals."""
