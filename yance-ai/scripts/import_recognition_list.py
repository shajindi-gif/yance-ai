"""Review or import a single manifest against an already collected official snapshot."""
import argparse
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path

from pydantic import ValidationError

from app.core.db import SessionLocal
from app.services.policy_collection.service import load_runtime_catalog, raw_store
from app.services.recognition.ingest import ReviewedList, ingest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--apply", action="store_true", help="Commit the verified revision; default is dry-run.")
    args = parser.parse_args()
    try:
        review = ReviewedList.model_validate_json(args.manifest.read_bytes())
        catalog = load_runtime_catalog()
        store = raw_store()
        # MuPDF may emit parser notices. Keep stdout usable as a single JSON object.
        with SessionLocal() as db, redirect_stdout(sys.stderr):
            result = ingest(db, catalog, store, review, dry_run=not args.apply)
            if args.apply:
                db.commit()
    except ValidationError as exc:
        parser.exit(2, f"Manifest validation failed ({exc.error_count()} field errors).\n")
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(2, f"Recognition import requires review: {exc}\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
