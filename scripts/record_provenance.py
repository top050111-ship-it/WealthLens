#!/usr/bin/env python3
"""Record or verify exact Git blobs for a public source snapshot; no network or tracking."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

MARKER = "WL-ORIGIN-TOP050111-20261222-7F3B9C"
UPSTREAM = "https://github.com/top050111-ship-it/WealthLens"


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def snapshot(repo, ref):
    commit = git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()
    tree = git(repo, "rev-parse", commit + "^{tree}").decode().strip()
    files = []
    for entry in git(repo, "ls-tree", "-rz", "--full-tree", commit).split(b"\0"):
        if not entry:
            continue
        metadata, path = entry.split(b"\t", 1)
        mode, kind, blob = metadata.decode("ascii").split()
        if kind != "blob":
            continue
        content = git(repo, "cat-file", "blob", blob)
        files.append({"path": path.decode("utf-8"), "mode": mode, "git_blob": blob,
                      "sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)})
    return {"commit": commit, "tree": tree,
            "git_commit_date": git(repo, "show", "-s", "--format=%cI", commit).decode().strip(),
            "file_count": len(files), "files": files}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".", help="Local Git repository")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("record")
    create.add_argument("ref")
    create.add_argument("output", type=Path)
    verify = sub.add_parser("verify")
    verify.add_argument("manifest", type=Path)
    compare = sub.add_parser("compare")
    compare.add_argument("manifest", type=Path)
    compare.add_argument("ref", help="Candidate commit in the local Git repository selected by --repo")
    args = parser.parse_args()
    if args.command == "record":
        record = {"format": 1, "project": "WealthLens", "upstream": UPSTREAM, "origin": MARKER,
                  "recorded_at_utc": datetime.now(timezone.utc).isoformat(), **snapshot(args.repo, args.ref)}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        # Never overwrite an earlier evidence file.
        with args.output.open("x", encoding="utf-8") as handle:
            json.dump(record, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        print(f"Recorded {record['file_count']} blobs at {record['commit']}")
        return
    record = json.loads(args.manifest.read_text(encoding="utf-8"))
    if args.command == "verify":
        current = snapshot(args.repo, record["commit"])
        fields = ("commit", "tree", "git_commit_date", "file_count", "files")
        if any(current[key] != record[key] for key in fields):
            raise SystemExit("Mismatch: manifest does not match the specified Git commit")
        print(f"Match: {current['file_count']} file hashes, commit {current['commit']}")
    else:
        other = snapshot(args.repo, args.ref)
        by_hash = {}
        for file in other["files"]:
            by_hash.setdefault(file["sha256"], []).append(file["path"])
        matches = [{"original": file["path"], "matched": by_hash[file["sha256"]],
                    "sha256": file["sha256"]} for file in record["files"]
                   if file["sha256"] in by_hash]
        print(json.dumps({"original_commit": record["commit"], "candidate_commit": other["commit"],
                          "exact_blob_matches": matches,
                          "note": "Exact matches are comparison leads, not proof of unauthorized use; common dependencies, licensed content and independent overlap are possible."},
                         ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
