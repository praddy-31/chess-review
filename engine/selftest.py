import importlib
import os
import sys

AREAS = ["analysis", "motifs", "store", "sync", "puzzles", "notes", "backups", "coach", "openings",
         "insights", "phases", "system", "palette", "training", "api", "play", "routes"]


def main(names):
    if names == ["--list"]:
        print("\n".join(AREAS))
        return 0
    unknown = [n for n in names if n not in AREAS]
    if unknown:
        print(f"unknown area: {', '.join(unknown)} (python3 selftest.py --list)")
        return 2
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tests"))
    import harness
    if not harness.SF:
        print("Stockfish not found (brew install stockfish)")
        return 2
    for name in names or AREAS:
        data = os.path.join(harness.TMP, "area-" + name)
        os.makedirs(data, exist_ok=True)
        harness.use_data(data)
        importlib.import_module("test_" + name).test()
    if not names:
        importlib.import_module("test_routes").every_route_called()
    print()
    if harness.failures:
        print(f"{len(harness.failures)} FAILED:")
        for f in harness.failures:
            print("  -", f)
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
