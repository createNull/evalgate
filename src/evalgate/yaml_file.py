"""Read a YAML file into a Pydantic model, with errors that name the file and the field."""

from collections.abc import Hashable
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ValidationError


class _UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that rejects duplicate keys; plain `safe_load` silently keeps the last one,
    so a second entry for a metric could quietly replace (or disable) its rule."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Hashable, Any]:
        seen: set[Hashable] = set()
        for key_node, _ in node.value:
            if key_node.tag == "tag:yaml.org,2002:merge":
                continue  # `<<: *anchor` merges are resolved by the parent class
            key = self.construct_object(key_node, deep=deep)
            if isinstance(key, Hashable) and key in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f"duplicate key {key!r}", key_node.start_mark
                )
            if isinstance(key, Hashable):
                seen.add(key)
        return super().construct_mapping(node, deep=deep)


def _format_validation_error(path: Path, what: str, exc: ValidationError) -> str:
    lines = [f"{path}: invalid {what}"]
    for err in exc.errors():
        loc = ".".join(str(part) for part in err["loc"]) or "(root)"
        lines.append(f"  {loc}: {err['msg']}")
    return "\n".join(lines)


def load_yaml_model[ModelT: BaseModel](
    path: Path,
    model: type[ModelT],
    *,
    what: str,
    error: type[ValueError],
    context: object = None,
) -> ModelT:
    """Read, parse and validate a YAML file; raise `error` naming the file on any problem.

    `what` names the kind of file in the message, for example "policy". `context` is
    Pydantic's validation context, for validators of the model.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise error(f"{path}: cannot read {what} file: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise error(f"{path}: {what} file is not valid UTF-8: {exc}") from exc
    try:
        raw: object = yaml.load(text, Loader=_UniqueKeyLoader)  # a SafeLoader subclass
    except yaml.YAMLError as exc:
        raise error(f"{path}: invalid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise error(f"{path}: {what} must be a mapping at the top level")
    try:
        return model.model_validate(raw, context=context)
    except ValidationError as exc:
        raise error(_format_validation_error(path, what, exc)) from exc
