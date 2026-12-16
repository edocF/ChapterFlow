"""共享 JSON Schema 校验，加上元素图与互动关联检查；不评价教学事实。"""

import json
from functools import lru_cache
from importlib.resources import files
from typing import Any, cast

from jsonschema import Draft202012Validator, FormatChecker
from pydantic import AnyUrl, TypeAdapter, ValidationError


@lru_cache(maxsize=1)
def _validator():
    schema = json.loads(files("chapterflow.livingbook").joinpath("chapter-package.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    checker = FormatChecker()
    url = TypeAdapter(AnyUrl)

    @checker.checks("uri")
    def valid_url(value):
        if not isinstance(value, str):
            return True
        try:
            url.validate_python(value)
            return True
        except ValidationError:
            return False

    return Draft202012Validator(schema, format_checker=checker)


def validate_chapter(package: Any) -> list[dict]:
    validator = _validator()
    issues = []

    def fail(path, message, code="invalid_spec"):
        issues.append({"path": path, "code": code, "message": message})

    for error in validator.iter_errors(package):
        path = ".".join(map(str, error.absolute_path))
        fail(path, error.message, "invalid_props" if ".props" in path else "invalid_package")
    if issues:
        return issues
    assert isinstance(package, dict)  # Guaranteed by the generated schema.
    spec = package["render_spec"]
    elements, root = spec["elements"], spec["root"]
    if root not in elements:
        fail("render_spec.root", "Root element does not exist")
    elif elements[root]["type"] != "ChapterRoot":
        fail("render_spec.root", "Root must be ChapterRoot", "invalid_root_type")
    schema = cast(dict, validator.schema)
    protected = schema["x-protected-assessment-props"]
    graded = schema["x-graded-components"]
    interactions, hints = {}, []
    for key, element in elements.items():
        path = f"render_spec.elements.{key}"
        props = element["props"]
        for name in protected:
            if name in props:
                fail(f"{path}.props.{name}", "Assessment answers must not appear in renderer props", "protected_assessment_data")
        for child in element.get("children", []):
            if child not in elements:
                fail(f"{path}.children", f"Missing child: {child}", "missing_child")
        interaction = props.get("interaction_id")
        if element["type"] == "Hint":
            hints.append((path, interaction))
        elif interaction is not None and element["type"] not in schema["x-interaction-containers"]:
            if interaction in interactions:
                fail(f"{path}.props.interaction_id", "Duplicate interaction ID", "invalid_assessment")
            interactions[interaction] = element
        for field in ("options", "items", "left", "right"):
            if field in props:
                ids = [item["id"] for item in props[field]]
                if len(set(ids)) != len(ids):
                    fail(f"{path}.props.{field}", "Duplicate item ID", "invalid_assessment")
    # Iterative DFS also handles long generated chapters without recursion overflow.
    colors, reachable = {}, set()
    stack = [(root, False)] if root in elements else []
    while stack:
        key, leaving = stack.pop()
        if key not in elements:
            continue
        if leaving:
            colors[key] = 2
            continue
        if colors.get(key) == 1:
            fail(f"render_spec.elements.{key}.children", "Circular children", "circular_children")
            continue
        if colors.get(key) == 2:
            continue
        colors[key] = 1
        reachable.add(key)
        stack.append((key, True))
        stack.extend((child, False) for child in reversed(elements[key].get("children", [])))
    for key in elements.keys() - reachable:
        fail(f"render_spec.elements.{key}", "Orphan element")
    for path, interaction in hints:
        if interaction not in interactions:
            fail(f"{path}.props.interaction_id", "Hint references a missing interaction", "invalid_assessment")
    assessment = package["assessment"]
    for identity, element in interactions.items():
        expected = graded.get(element["type"])
        if expected and assessment.get(identity, {}).get("kind") != expected:
            fail(f"assessment.{identity}", "Missing assessment of the corresponding kind", "invalid_assessment")

    def same_set(first, second):
        return len(first) == len(second) == len(set(first)) == len(set(second)) and set(first) == set(second)

    for identity, entry in assessment.items():
        path = f"assessment.{identity}"
        element = interactions.get(identity)
        if element is None or graded.get(element["type"]) != entry["kind"]:
            fail(path, "Assessment must reference a matching graded interaction", "invalid_assessment")
            continue
        props = element["props"]
        kind = entry["kind"]
        if kind == "choice":
            options = {item["id"] for item in props["options"]}
            correct = entry["correct_option_ids"]
            if len(set(correct)) != len(correct) or not set(correct) <= options or (props["selection"] == "single" and len(correct) != 1):
                fail(path + ".correct_option_ids", "Invalid choice answer", "invalid_assessment")
        elif kind == "ordering":
            if not same_set(entry["correct_item_ids"], [item["id"] for item in props["items"]]):
                fail(path + ".correct_item_ids", "Ordering must contain every item exactly once", "invalid_assessment")
        elif kind == "matching":
            pairs = entry["correct_pairs"]
            if not same_set(list(pairs), [item["id"] for item in props["left"]]) or not set(pairs.values()) <= {item["id"] for item in props["right"]}:
                fail(path + ".correct_pairs", "Matching must cover the left side and reference existing right items; many-to-one is allowed", "invalid_assessment")
    return issues
