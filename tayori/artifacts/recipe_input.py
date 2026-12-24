"""Bounded recipe-only structured projections; generic objects remain unbindable."""
import json
import re
from pathlib import Path
from jsonschema import Draft202012Validator

RECIPE_TYPE = "recipe-visualizer"
RECIPE_KEYWORD = "x-tayori-widget"
MAX_RECIPE_BYTES = 64 * 1024
MAX_ENTRIES = 100
MAX_EDGES = 1000

# Verbatim authoring schema shipped by @kumo-hq/recipe-visualizer@0.1.32
# (Kumo-HQ/recipe-visualizer, MIT). All references are local $defs.
_SCHEMA = Draft202012Validator(json.loads(Path(__file__).with_name("recipe.schema.json").read_text(encoding="utf-8")))

ID = re.compile(r"[A-Za-z0-9_-]{1,100}\Z")

def recipe_value(value):
    """Admit only bounded, recognizably recipe-shaped JSON.

    The pinned authoring schema also excludes non-recipe fields. The frontend engine performs canonical validation (including graph
    semantics and complete ingredient coverage) before rendering. This gate
    bounds all projected data and never allows an arbitrary object projection.
    """
    if not isinstance(value, dict):
        return None
    try:
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if len(raw.encode()) > MAX_RECIPE_BYTES:
            return None
    except (TypeError, ValueError, OverflowError, RecursionError, UnicodeError):
        return None
    ingredients, actions = value.get("ingredients"), value.get("actions")
    if not isinstance(value.get("title"), str) or not isinstance(value.get("final"), str):
        return None
    if not isinstance(ingredients, list) or not isinstance(actions, list) or not (1 <= len(ingredients) <= MAX_ENTRIES and 1 <= len(actions) <= MAX_ENTRIES):
        return None
    edges = 0
    for row in ingredients + actions:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not ID.fullmatch(row["id"]) or not isinstance(row.get("label"), str):
            return None
    for action in actions:
        for key in ("uses", "after", "techniques"):
            ids = action.get(key, [] if key == "techniques" else None)
            if not isinstance(ids, list) or any(not isinstance(i, str) or not ID.fullmatch(i) for i in ids):
                return None
            edges += len(ids)
    return value if edges <= MAX_EDGES and _SCHEMA.is_valid(value) else None
