"""Pre-design without an MCP client:  python -m solidworks_mcp.predesign spec.json --folder out

Prints the check and writes iso/front/side/top.png, model.step/.stl/.glb and params.json. A .step file from
another program works too. Exit code 0 when every check passes.
"""
import argparse
import sys

from . import service
from .spec import SpecError


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m solidworks_mcp.predesign", description="Check a shape before it is modelled in CAD.")
    parser.add_argument("source", help="shape spec (.json) or a STEP file")
    parser.add_argument("--folder", help="write pictures and model files here")
    parser.add_argument("--material", help="material of a STEP file, e.g. AL6061")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")                 # Korean Windows consoles default to cp949
    try:
        if args.source.lower().endswith(".json"):
            with open(args.source, encoding="utf-8") as stream:
                result = service.check(spec=stream.read(), folder=args.folder)
        else:
            result = service.check(step=args.source, folder=args.folder, material=args.material)
    except (SpecError, RuntimeError, OSError) as exc:
        print(f"[ERROR] {exc}")
        return 2
    print(service.describe(result))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
