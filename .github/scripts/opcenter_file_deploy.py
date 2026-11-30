#!/usr/bin/env python3
"""Incrementally deploy changed Opcenter files; preserve old Azure versions in S3."""
import datetime as dt
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile

PREFIX = b"opcenter-files/"

def git(*args, binary=False):
    p = subprocess.run(["git", *args], check=True, stdout=subprocess.PIPE)
    return p.stdout if binary else p.stdout.decode("utf-8", "surrogateescape").strip()

def changed(before, after):
    if not before or before == "0" * 40:
        raw = git("ls-tree", "-rz", "--name-only", after, "--", "opcenter-files/", binary=True)
        return sorted((os.fsdecode(x) for x in raw.split(b"\0") if x.startswith(PREFIX)), key=os.fsencode)
    data = git("diff", "--name-status", "-z", "--find-renames", before, after, "--", "opcenter-files/", binary=True)
    fields, paths, i = data.split(b"\0"), [], 0
    while i < len(fields) and fields[i]:
        status = fields[i].decode("ascii")
        if status.startswith(("R", "C")):
            old, new = fields[i+1:i+3]
            i += 3
            if new.startswith(PREFIX):
                paths.append(os.fsdecode(new))
        else:
            path = fields[i+1]
            i += 2
            if status[:1] in ("A", "M", "T") and path.startswith(PREFIX):
                paths.append(os.fsdecode(path))
    return sorted(set(paths), key=os.fsencode)

def metadata(path, before, after):
    args = ["log", "-1", "--format=%H%x00%an%x00%ae%x00%aI", after, "--", path]
    if before and before != "0" * 40:
        args.insert(1, before + ".." + after)
    fields = git(*args).split("\0")
    if len(fields) < 4 or not fields[0]:
        fields = [after, "unknown", "unknown", dt.datetime.now(dt.timezone.utc).isoformat()]
    sha, author, email, timestamp = fields[:4]
    username = "unknown"
    try:
        import urllib.request
        request = urllib.request.Request("https://api.github.com/repos/" + os.environ["GITHUB_REPOSITORY"] + "/commits/" + sha,
            headers={"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"], "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(request, timeout=15) as response:
            username = ((json.load(response).get("author") or {}).get("login") or "unknown")
    except Exception:
        pass
    return {"sha": sha, "author": author, "email": email, "timestamp": timestamp, "username": username}

def call(args):
    return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

def az(*args):
    return call(["az", *args, "--only-show-errors"])

def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()

def deploy(path, before, after):
    relative = path[len("opcenter-files/"):]
    pure = pathlib.PurePosixPath(relative)
    result = {"path": relative, "existed": False, "backup": "SKIPPED", "deployment": "FAILED"}
    if not relative or pure.is_absolute() or ".." in pure.parts:
        result["detail"] = "Unsafe path"
        return result
    source = pathlib.Path(path)
    if not source.is_file():
        result["deployment"] = "IGNORED"
        result["detail"] = "Deleted or non-file path"
        return result
    try:
        result.update(metadata(path, before, after))
        base = ["--account-name", os.environ["AZURE_STORAGE_ACCOUNT"], "--account-key", os.environ["AZURE_STORAGE_ACCOUNT_KEY"], "--share-name", os.environ["AZURE_FILE_SHARE"]]
        exists = call(["az", "storage", "file", "exists", *base, "--path", relative, "--query", "exists", "-o", "tsv"])
        if exists.returncode:
            raise RuntimeError("Azure existence check failed: " + exists.stderr.decode("utf-8", "replace"))
        result["existed"] = exists.stdout.strip().lower() == b"true"
        parent = pure.parent
        current = ""
        for part in (() if str(parent) == "." else parent.parts):
            current = (current + "/" if current else "") + part
            made = az("storage", "directory", "create", *base, "--name", current)
            if made.returncode:
                raise RuntimeError("Azure parent directory creation failed: " + made.stderr.decode("utf-8", "replace"))
        with tempfile.TemporaryDirectory() as td:
            if result["existed"]:
                old = pathlib.Path(td) / "old"
                got = az("storage", "file", "download", *base, "--path", relative, "--dest", str(old))
                if got.returncode:
                    raise RuntimeError("Azure download failed: " + got.stderr.decode("utf-8", "replace"))
                timestamp = dt.datetime.fromisoformat(result["timestamp"].replace("Z", "+00:00")).astimezone(dt.timezone.utc)
                username = result["username"] if result["username"] != "unknown" else "unknown"
                key = "/".join(["opcenter-backups", "%04d" % timestamp.year, "%02d" % timestamp.month, username, result["sha"], *pure.parts])
                put = call(["aws", "s3api", "put-object", "--bucket", os.environ["AWS_BACKUP_BUCKET"], "--key", key, "--body", str(old), "--if-none-match", "*", "--region", os.environ["AWS_REGION"]])
                if put.returncode:
                    raise RuntimeError("S3 backup failed: " + put.stderr.decode("utf-8", "replace"))
                head = call(["aws", "s3api", "head-object", "--bucket", os.environ["AWS_BACKUP_BUCKET"], "--key", key, "--region", os.environ["AWS_REGION"]])
                if head.returncode or json.loads(head.stdout).get("ContentLength") != old.stat().st_size:
                    raise RuntimeError("S3 backup verification failed")
                result["backup"] = "SUCCESS"
            source_hash = digest(source)
            uploaded = az("storage", "file", "upload", *base, "--source", str(source), "--path", relative, "--no-progress")
            if uploaded.returncode:
                raise RuntimeError("Azure upload failed: " + uploaded.stderr.decode("utf-8", "replace"))
            check = pathlib.Path(td) / "verify"
            downloaded = az("storage", "file", "download", *base, "--path", relative, "--dest", str(check))
            if downloaded.returncode or digest(check) != source_hash:
                raise RuntimeError("Azure upload verification failed")
        result["deployment"] = "SUCCESS"
    except Exception as exc:
        result["detail"] = str(exc)[:1000]
    return result

def main():
    before, after = os.environ.get("BEFORE_SHA", ""), os.environ["AFTER_SHA"]
    results = [deploy(p, before, after) for p in changed(before, after)]
    lines = ["# Opcenter file deployment report", "", "| File | Developer | Author | Commit | Azure existed | S3 backup | Deployment |", "|---|---|---|---|---:|---|---|"]
    for item in results:
        lines.append("| `{}` | {} | {} <{}> | `{}` | {} | {} | {} |".format(item["path"], item.get("username", "unknown"), item.get("author", "unknown"), item.get("email", "unknown"), item.get("sha", ""), item["existed"], item["backup"], item["deployment"]))
        if item.get("detail"):
            lines.append("\nFailure for `{}`: {}\n".format(item["path"], item["detail"]))
    lines += ["", "Deleted files are ignored; renamed destinations are deployed while old Azure paths remain untouched. Unchanged files are not processed."]
    pathlib.Path(os.environ["GITHUB_STEP_SUMMARY"]).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(results, ensure_ascii=True))
    return 1 if any(x["deployment"] == "FAILED" for x in results) else 0

if __name__ == "__main__":
    sys.exit(main())
