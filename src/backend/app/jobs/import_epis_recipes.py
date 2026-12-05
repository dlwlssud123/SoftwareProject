"""Validate a complete EPIS snapshot, then import Korean recipes as a separate provider.

Default is file-only dry run. Existing COOKRCP01 recipes and saved revisions are untouched.
"""

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

from agetech_data import paths
from agetech_data.collect.epis_recipes import numeric_id
from agetech_data.recipes.allergens import RULES_FILE
from agetech_data.recipes.epis import (
    ADAPTER_VERSION,
    effective_recipe,
    validate_snapshot,
)
from agetech_data.recipes.validate import check_recipe
from agetech_data.textutil import clean_text, sha256_json
from sqlalchemy.exc import SQLAlchemyError

from app.core.recipe_sources import EPIS_RECIPE_PROVIDER
from app.jobs.import_public_data import (
    PARSER_VERSION,
    RECIPE_VALIDATION_VERSION,
    ImportPlan,
    apply_import,
    snapshot_time,
    verify_import,
)


def prepare_import(path: Path = paths.EPIS_RECIPES_RAW) -> ImportPlan:
    content = path.read_bytes()
    items, meta = validate_snapshot(json.loads(content.decode("utf-8-sig")))
    snapshot_time(meta)
    validation = {
        "version": RECIPE_VALIDATION_VERSION,
        "adapter": ADAPTER_VERSION,
        "allergens_sha256": sha256_json(
            json.loads(RULES_FILE.read_text(encoding="utf-8"))
        ),
    }
    inputs = {
        "epis_recipes": {
            "file_sha256": hashlib.sha256(content).hexdigest(),
            "meta": meta,
        },
        "recipe_validation": validation,
    }
    recipes = []
    for item in items:
        if clean_text(item["basic"].get("NATION_NM")) != "한식":
            continue
        row = effective_recipe(item)
        checked = check_recipe(row)
        recipes.append(
            {
                "provider": EPIS_RECIPE_PROVIDER,
                "source_id": numeric_id(item["source_id"]),
                "raw": item,
                "effective": row,
                "check": checked.to_dict(),
                "corrections": [],
                "fingerprint": sha256_json(
                    {
                        "provider": EPIS_RECIPE_PROVIDER,
                        "raw": sha256_json(item),
                        "effective": sha256_json(row),
                        "validation": validation,
                        "parser": PARSER_VERSION,
                    }
                ),
            }
        )
    if not recipes:
        raise ValueError("EPIS snapshot has no Korean recipe candidates")
    counts = {
        "recipes": len(recipes),
        "collected_recipes": len(items),
        "skipped_non_korean": len(items) - len(recipes),
        "recipe_quality": dict(Counter(entry["check"]["status"] for entry in recipes)),
        "foods": 0,
        "corrections": 0,
        "steps": sum(len(e["check"]["steps"]) for e in recipes),
        "ingredients": sum(len(e["check"]["ingredients"]) for e in recipes),
    }
    return ImportPlan(
        inputs,
        sha256_json({"inputs": inputs, "parser": PARSER_VERSION}),
        recipes,
        [],
        counts,
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=paths.EPIS_RECIPES_RAW)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--apply", action="store_true")
    modes.add_argument("--verify", action="store_true")
    args = parser.parse_args(argv)
    try:
        plan = prepare_import(args.input)
        if args.apply or args.verify:
            from app.core.database import SessionLocal

            if args.apply:
                with SessionLocal.begin() as db:
                    result = apply_import(db, plan)
            else:
                with SessionLocal() as db:
                    result = verify_import(db, plan)
        else:
            result = {"dry_run": True, "fingerprint": plan.fingerprint, **plan.counts}
    except (OSError, ValueError, KeyError, TypeError, SQLAlchemyError) as error:
        print(
            f"EPIS import failed ({type(error).__name__}). Check complete three-table snapshot, adapter and database; no partial import committed.",
            file=sys.stderr,
        )
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
