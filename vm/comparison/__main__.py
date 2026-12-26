import argparse
import json
from pathlib import Path

from . import FIELDS, compare


def main():
    parser = argparse.ArgumentParser(description="Compare two pairs of isolated OCTO VM captures.")
    parser.add_argument("field", choices=FIELDS)
    parser.add_argument("--windows", nargs=2, required=True, type=Path)
    parser.add_argument("--coldplate", nargs=2, required=True, type=Path)
    parser.add_argument("--expect", type=Path, help="previously reviewed JSON result")
    args = parser.parse_args()
    try:
        result = compare(args.field, args.windows, args.coldplate)
        expected = json.loads(args.expect.read_text())["regression"] if args.expect else None
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))
    current = result["regression"]
    return int(bool(current["issues"]) or
               (current != expected if args.expect else bool(current["differences"])))


if __name__ == "__main__":
    raise SystemExit(main())
