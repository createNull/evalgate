"""Results schema (Pydantic model) and loader. Imports nothing else from evalgate."""

from evalgate.contract.loader import ResultsValidationError, ValidationIssue, load_results
from evalgate.contract.model import SCHEMA_ID, ResultRecord

__all__ = ["SCHEMA_ID", "ResultRecord", "ResultsValidationError", "ValidationIssue", "load_results"]
