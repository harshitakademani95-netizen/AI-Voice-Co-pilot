"""Week 4 Milestone 3: OpenAPI Specification Examples & Content Schema Validation Tests."""
from typing import Any, Dict, List, Set

from src.app import app


def _collect_schema_examples(
    schema: Dict[str, Any],
    schemas_map: Dict[str, Any],
    seen_refs: Set[str],
) -> List[Any]:
    """Recursively extracts examples from direct schemas, $ref targets, and composition branches."""
    found: List[Any] = []
    if not isinstance(schema, dict):
        return found

    if "example" in schema:
        found.append(schema["example"])
    if isinstance(schema.get("examples"), list):
        found.extend(schema["examples"])

    if "$ref" in schema:
        ref_name = schema["$ref"].split("/")[-1]
        if ref_name not in seen_refs:
            seen_refs.add(ref_name)
            found.extend(_collect_schema_examples(schemas_map.get(ref_name, {}), schemas_map, seen_refs))

    for key in ("anyOf", "oneOf", "allOf"):
        branches = schema.get(key)
        if isinstance(branches, list):
            for branch in branches:
                found.extend(_collect_schema_examples(branch, schemas_map, seen_refs))

    return found


def _extract_examples_from_media(media_obj: Dict[str, Any], schemas_map: Dict[str, Any]) -> List[Any]:
    """Collects explicit examples from a media-type object or referenced/composed schemas."""
    found: List[Any] = []
    if not isinstance(media_obj, dict):
        return found

    if "example" in media_obj:
        found.append(media_obj["example"])
    if isinstance(media_obj.get("examples"), dict):
        for ex_entry in media_obj["examples"].values():
            if isinstance(ex_entry, dict) and "value" in ex_entry:
                found.append(ex_entry["value"])
    elif isinstance(media_obj.get("examples"), list):
        found.extend(media_obj["examples"])

    schema = media_obj.get("schema")
    if isinstance(schema, dict):
        found.extend(_collect_schema_examples(schema, schemas_map, set()))
    return found


def _validate_against_schema(value: Any, schema: Dict[str, Any], schemas_map: Dict[str, Any], path: str) -> List[str]:
    """Validates an example payload recursively against OpenAPI 3.x / JSON Schema definitions."""
    if not isinstance(schema, dict) or not schema:
        return []

    if "$ref" in schema:
        target = schemas_map.get(schema["$ref"].split("/")[-1])
        if target is None:
            return [f"{path}: unresolved schema $ref '{schema['$ref']}'"]
        return _validate_against_schema(value, target, schemas_map, path)

    if schema.get("nullable") and value is None:
        return []

    if "allOf" in schema:
        errs: List[str] = []
        for sub in schema["allOf"]:
            errs.extend(_validate_against_schema(value, sub, schemas_map, path))
        return errs

    if "anyOf" in schema:
        branch_errors = [_validate_against_schema(value, sub, schemas_map, path) for sub in schema["anyOf"]]
        if any(not b for b in branch_errors):
            return []
        return [f"{path}: value {value!r} matched none of anyOf branches ({branch_errors})"]

    if "oneOf" in schema:
        branch_errors = [_validate_against_schema(value, sub, schemas_map, path) for sub in schema["oneOf"]]
        matches = sum(1 for b in branch_errors if not b)
        if matches == 1:
            return []
        return [f"{path}: value {value!r} matched {matches} of oneOf branches (expected 1)"]

    if "enum" in schema and value not in schema["enum"]:
        return [f"{path}: value {value!r} not in enum {schema['enum']}"]

    expected_type = schema.get("type")
    if expected_type is not None:
        types = expected_type if isinstance(expected_type, list) else [expected_type]
        type_ok = False
        for t in types:
            if t == "null" and value is None:
                type_ok = True
            elif t == "string" and isinstance(value, str):
                type_ok = True
            elif t == "integer" and isinstance(value, int) and not isinstance(value, bool):
                type_ok = True
            elif t == "number" and isinstance(value, (int, float)) and not isinstance(value, bool):
                type_ok = True
            elif t == "boolean" and isinstance(value, bool):
                type_ok = True
            elif t == "object" and isinstance(value, dict):
                type_ok = True
            elif t == "array" and isinstance(value, list):
                type_ok = True
        if not type_ok:
            return [f"{path}: expected type {expected_type}, got {type(value).__name__} ({value!r})"]

    errs = []
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errs.append(f"{path}: string length {len(value)} < minLength {schema['minLength']}")
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errs.append(f"{path}: value {value} < minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errs.append(f"{path}: value {value} > maximum {schema['maximum']}")
    elif isinstance(value, list) and "items" in schema:
        for idx, item in enumerate(value):
            errs.extend(_validate_against_schema(item, schema["items"], schemas_map, f"{path}[{idx}]"))
    elif isinstance(value, dict):
        props = schema.get("properties", {})
        for req in schema.get("required", []):
            if req not in value:
                errs.append(f"{path}: missing required field '{req}'")
        for k, v in value.items():
            if k in props:
                errs.extend(_validate_against_schema(v, props[k], schemas_map, f"{path}.{k}"))

    return errs


def test_openapi_every_operation_examples_exist_and_validate_schemas():
    """Enumerates every OpenAPI operation and validates request, success, and error examples against schemas."""
    app.openapi_schema = None
    spec = app.openapi()
    paths = spec.get("paths", {})
    schemas = spec.get("components", {}).get("schemas", {})
    assert paths, "Generated OpenAPI specification contains no paths"

    failures: List[str] = []
    checked_operations = 0

    for path, path_item in paths.items():
        if path in ("/docs", "/redoc", "/openapi.json", "/"):
            continue
        for method in ("get", "post", "put", "delete", "patch"):
            if method not in path_item:
                continue
            checked_operations += 1
            op = path_item[method]
            label = f"{method.upper()} {path}"

            if not (op.get("summary") or op.get("description")):
                failures.append(f"{label}: missing summary/description")

            # 1. Request body examples + schema content validation
            if "requestBody" in op:
                req_content = op["requestBody"].get("content", {})
                json_media = req_content.get("application/json")
                if not json_media:
                    failures.append(f"{label}: requestBody missing application/json media definition")
                else:
                    req_examples = _extract_examples_from_media(json_media, schemas)
                    if not req_examples:
                        failures.append(f"{label}: requestBody missing example payload")
                    else:
                        req_schema = json_media.get("schema", {})
                        for idx, ex in enumerate(req_examples):
                            failures.extend(
                                _validate_against_schema(ex, req_schema, schemas, f"{label} requestBody.example[{idx}]")
                            )

            responses = op.get("responses", {})
            # 2. Successful response examples + schema content validation
            success_codes = [c for c in responses if c in ("200", "201")]
            if not success_codes:
                failures.append(f"{label}: missing 200/201 success response")
            else:
                has_valid_success = False
                for code in success_codes:
                    content = responses[code].get("content", {})
                    for media_type, media_obj in content.items():
                        examples = _extract_examples_from_media(media_obj, schemas)
                        if examples:
                            has_valid_success = True
                            if media_type == "application/json":
                                resp_schema = media_obj.get("schema", {})
                                for idx, ex in enumerate(examples):
                                    failures.extend(
                                        _validate_against_schema(
                                            ex, resp_schema, schemas, f"{label} response[{code}].example[{idx}]"
                                        )
                                    )
                if not has_valid_success:
                    failures.append(f"{label}: missing 200/201 response example")

            # 3. Error response examples + schema content validation
            error_codes = [c for c in responses if c.startswith("4") or c.startswith("5")]
            if not error_codes:
                failures.append(f"{label}: missing 4xx/5xx error response documentation")
            else:
                has_valid_error = False
                for code in error_codes:
                    content = responses[code].get("content", {})
                    json_media = content.get("application/json")
                    if json_media:
                        examples = _extract_examples_from_media(json_media, schemas)
                        if examples:
                            has_valid_error = True
                            err_schema = json_media.get("schema", {})
                            for idx, ex in enumerate(examples):
                                failures.extend(
                                    _validate_against_schema(
                                        ex, err_schema, schemas, f"{label} error[{code}].example[{idx}]"
                                    )
                                )
                if not has_valid_error:
                    failures.append(f"{label}: missing 4xx/5xx JSON error response example")

    assert checked_operations >= 50, f"Expected >= 50 documented operations, found {checked_operations}"
    assert not failures, "OpenAPI example validation failures:\n" + "\n".join(failures)
