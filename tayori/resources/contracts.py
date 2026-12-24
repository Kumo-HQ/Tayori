"""Bounded, local JSON Schema contracts and independent revision history.

Only a deliberately small Draft 2020-12 profile is admitted: no remote or
recursive references, regex evaluation, combinators or custom vocabularies.
"""
import json
import re
from jsonschema import Draft202012Validator, exceptions
from ..core.inline_binary import reject

DRAFT = "https://json-schema.org/draft/2020-12/schema"
MAX_BYTES = 16 * 1024
HISTORY = 20
MAX_NODES = 128
TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}
SCALARS = TYPES - {"object", "array"}
JSON_BIND = "x-tayori-bind"
KEYWORDS = {"$schema", "type", "title", "description", "properties", "required",
            "additionalProperties", "items", "enum", "const", "minimum", "maximum",
            "exclusiveMinimum", "exclusiveMaximum", "minLength", "maxLength",
            "minItems", "maxItems", "minProperties", "maxProperties", JSON_BIND}
PATH_PART = re.compile(r"[A-Za-z0-9_-]+\Z")

def serialize(schema):
    if schema is None:
        return None
    try:
        raw = json.dumps(schema, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
        if len(raw.encode()) > MAX_BYTES:
            raise ValueError("Schema exceeds 16 KiB")
        reject(schema)
        count = 0
        def visit(node, depth, named=False, projectable=True):
            nonlocal count
            count += 1
            if not isinstance(node, dict) or depth > 8 or count > MAX_NODES:
                raise ValueError("Schema must use explicit types, at most 128 nodes and 8 levels of nesting")
            if set(node) - KEYWORDS:
                raise ValueError("Unsupported schema keyword: " + sorted(set(node)-KEYWORDS)[0][:80])
            if "$schema" in node and (depth or node["$schema"] != DRAFT):
                raise ValueError("Only the local JSON Schema Draft 2020-12 profile is supported")
            typ = node.get("type")
            types = [typ] if isinstance(typ, str) else typ
            if not isinstance(types,list) or not types or any(not isinstance(t,str) or t not in TYPES for t in types):
                raise ValueError("Each schema node must have an explicit JSON type")
            if JSON_BIND in node and (not named or not projectable or len(types)!=1 or types[0] not in ("object","array") or node[JSON_BIND]!="json"):
                raise ValueError("x-tayori-bind: json requires an explicitly named object or array field")
            if "properties" in node:
                if "object" not in types or not isinstance(node["properties"],dict):
                    raise ValueError("Properties require an object type")
                for child in node["properties"].values():
                    visit(child, depth+1, named=True, projectable=projectable)
            if "additionalProperties" in node and not isinstance(node["additionalProperties"],bool):
                raise ValueError("additionalProperties must be true or false")
            if "items" in node:
                if "array" not in types:
                    raise ValueError("Items require an array type")
                visit(node["items"], depth+1, projectable=False)
        visit(schema,0)
        Draft202012Validator.check_schema(schema)
    except exceptions.SchemaError as exc:
        # Don't return full schema or user data in errors.
        raise ValueError("Invalid JSON Schema: " + str(exc.validator or "constraint")) from exc
    except (TypeError, OverflowError, RecursionError, UnicodeError) as exc:
        raise ValueError("Invalid JSON Schema") from exc
    return raw

def parse(text):
    if not text.strip():
        return None
    if len(text.encode()) > MAX_BYTES:
        raise ValueError("Schema exceeds 16 KiB")
    try:
        value=json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Enter valid JSON Schema, or leave blank for flexible JSON") from exc
    if value is None:
        raise ValueError("Leave the schema blank to disable validation")
    return value

def fields(schema):
    """Explicit scalar paths and opt-in structured JSON fields for projections."""
    result={}
    def walk(node, parts):
        typ=node["type"]
        types={typ} if isinstance(typ,str) else set(typ)
        if parts and (types <= SCALARS or node.get(JSON_BIND)=="json"):
            path=".".join(parts)
            if len(path)<=200:
                result[path]=["json"] if node.get(JSON_BIND)=="json" else sorted(types)
        if "object" in types and len(parts)<8:
            for key, child in sorted(node.get("properties",{}).items()):
                if PATH_PART.fullmatch(key):
                    walk(child,parts+[key])
    if schema is not None:
        walk(schema,[])
    return result

def current(c,rid,version=None):
    row=c.execute("SELECT version,schema_json,created FROM channel_schema_versions WHERE resource_id=? AND (? IS NULL OR version=?) ORDER BY version DESC LIMIT 1",(rid,version,version)).fetchone()
    if not row:
        if version not in (None,0):
            raise ValueError("Schema revision not available")
        return {"schema_version":0,"schema":None,"bindable_fields":{},"created":None}
    schema=json.loads(row["schema_json"]) if row["schema_json"] is not None else None
    return {"schema_version":row["version"],"schema":schema,"bindable_fields":fields(schema),"created":row["created"]}

def revision_list(c,rid):
    return [dict(x) for x in c.execute("SELECT version,created,schema_json IS NOT NULL AS enforced FROM channel_schema_versions WHERE resource_id=? ORDER BY version DESC",(rid,))]

def validator(schema):
    return Draft202012Validator(schema) if schema is not None else None

def validate(v,value):
    if v is None:
        return
    err=next(v.iter_errors(value),None)
    if err is not None:
        path=".".join(str(p)[:60] for p in err.absolute_path)[:180] or "(root)"
        raise ValueError(f"Data does not match channel schema at {path} ({err.validator})")

def validate_mapping(contract, mapping):
    if contract["schema"] is not None:
        missing=set(mapping.values())-set(contract["bindable_fields"])
        if missing:
            raise ValueError("Binding path is not a declared scalar or opt-in JSON schema field: "+sorted(missing)[0][:200])

def change(c,r,schema,expected_version):
    raw=serialize(schema)
    old=current(c,r["id"])
    if old["schema_version"]!=expected_version:
        raise ValueError("Schema revision conflict; reload the current schema")
    if serialize(old["schema"])==raw:
        return old,False
    new={"schema":schema,"bindable_fields":fields(schema)}
    # Existing approvals may not silently broaden from scalar to all nested JSON.
    # Removing the marker requires revoking the original binding first, too.
    for binding in c.execute("SELECT fields FROM artifact_bindings WHERE channel_id=? AND status!='revoked'",(r["id"],)):
        for path in json.loads(binding["fields"]).values():
            was_json=old["bindable_fields"].get(path)==["json"]
            is_json=new["bindable_fields"].get(path)==["json"]
            if was_json!=is_json:
                raise ValueError("Schema change would alter structured JSON consent; revoke the bound field first")
    v=validator(schema)
    if v is not None:
        if r["mode"]=="snapshot":
            rows=c.execute("SELECT value FROM shared_versions WHERE resource_id=? AND version=?",(r["id"],r["version"]))
        else:
            rows=c.execute("SELECT value FROM shared_records WHERE resource_id=?",(r["id"],))
        for row in rows:
            validate(v,json.loads(row["value"]))
        for binding in c.execute("SELECT fields FROM artifact_bindings WHERE channel_id=? AND status!='revoked'",(r["id"],)):
            mapping=json.loads(binding["fields"])
            validate_mapping(new,mapping)
            if old["schema"] is not None:
                for path in mapping.values():
                    if old["bindable_fields"].get(path)!=new["bindable_fields"].get(path):
                        raise ValueError("Schema change would alter the type of a bound field: "+path)
    revision=expected_version+1
    c.execute("INSERT INTO channel_schema_versions(resource_id,version,schema_json) VALUES(?,?,?)",(r["id"],revision,raw))
    c.execute("DELETE FROM channel_schema_versions WHERE resource_id=? AND version<=?",(r["id"],revision-HISTORY))
    return current(c,r["id"]),True
