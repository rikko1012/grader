"""How many cases passed and how many were left out, from Xcode's own result file. Prints nothing if there is none, so the log is counted instead."""
import json
import sys


def results(node, found):
    if isinstance(node, list):
        for one in node:
            results(one, found)
    elif isinstance(node, dict):
        if node.get("nodeType") == "Test Case":
            # A case that ran twice counts as passed only if it never failed.
            before = found.get(node.get("name"))
            now = node.get("result")
            found[node.get("name")] = "Failed" if "Failed" in (before, now) else now
        else:
            results(node.get("testNodes") or node.get("children") or [], found)
    return found


if __name__ == "__main__":
    try:
        with open(sys.argv[1], encoding="utf-8") as file:
            found = list(results(json.load(file), {}).values())
    except (OSError, ValueError, IndexError):
        found = []
    if found:
        print(found.count("Passed"), found.count("Skipped"))
