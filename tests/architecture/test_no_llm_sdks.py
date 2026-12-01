"""Architecture rule: no LLM SDK is imported anywhere under src/evalgate/."""

import ast
from pathlib import Path

import pytest

LLM_SDK_PACKAGES: tuple[str, ...] = (
    "openai",
    "anthropic",
    "google.generativeai",
    "google.genai",
    "mistralai",
    "cohere",
    "groq",
    "together",
    "litellm",
    "langchain",
    "langchain_core",
    "langchain_community",
    "langchain_openai",
    "langchain_anthropic",
    "langchain_google_genai",
    "langchain_mistralai",
    "langgraph",
    "llama_index",
    "vertexai",
    "google.cloud.aiplatform",
    "azure.ai.inference",
    "replicate",
    "pydantic_ai",
    "instructor",
    "dspy",
    "claude_agent_sdk",
    "ollama",
    "llama_cpp",
    "mlx_lm",
    "vllm",
    "lmstudio",
    "transformers",
    "huggingface_hub",
)

REPO_ROOT = Path(__file__).resolve().parents[2]
EVALGATE_SRC = REPO_ROOT / "src" / "evalgate"


def imported_modules(source: str) -> list[str]:
    """Return the absolute module names imported by `source` (relative imports ignored).

    `from a import b` yields both `a` and `a.b`, because `b` may be a submodule
    (for example `from google import genai`).
    """
    modules: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module is not None:
            modules.append(node.module)
            modules.extend(f"{node.module}.{alias.name}" for alias in node.names)
    return modules


def sdk_imports(source: str) -> list[str]:
    """Return the LLM SDK packages that `source` imports, or imports from, sorted."""
    return sorted(
        {
            sdk
            for module in imported_modules(source)
            for sdk in LLM_SDK_PACKAGES
            if module == sdk or module.startswith(sdk + ".")
        }
    )


@pytest.mark.unit
def test_evalgate_source_imports_no_llm_sdk() -> None:
    files = sorted(EVALGATE_SRC.rglob("*.py"))
    assert files, f"no Python files found under {EVALGATE_SRC}"

    failures: list[str] = []
    for path in files:
        for module in sdk_imports(path.read_text(encoding="utf-8")):
            failures.append(f"{path.relative_to(REPO_ROOT)}: {module}")

    assert not failures, "LLM SDK imports under src/evalgate/:\n" + "\n".join(failures)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("import openai", ["openai"]),
        ("from anthropic import Anthropic", ["anthropic"]),
        ("import google.genai as g", ["google.genai"]),
        ("from google import genai", ["google.genai"]),
        ("from langchain_core.messages import HumanMessage", ["langchain_core"]),
        ("from ollama import chat", ["ollama"]),
        ("from google import auth", []),
        ("import json", []),
        ("from evalgate import stats", []),
        ("import openai_utils_not_sdk", []),
    ],
)
def test_sdk_checker_flags_only_sdk_imports(source: str, expected: list[str]) -> None:
    assert sdk_imports(source) == expected
