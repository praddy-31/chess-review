import json, os, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
os.environ.setdefault("CHESS_REVIEW_DATA", tempfile.mkdtemp())
import repertoire
t = repertoire.theory_tree()
out = os.path.join(HERE, "..", "engine", "data", "theory.json")
with open(out, "w", encoding="utf-8") as f:
    json.dump(t, f, separators=(",", ":"))
print(out, os.path.getsize(out))
