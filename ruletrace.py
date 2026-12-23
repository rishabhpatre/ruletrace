"""RuleTrace — a local-first business logic catalog and question answering tool."""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

VERSION = "0.2.0"
SKIP = {".git", ".venv", "venv", "__pycache__", "node_modules", "dist", "build", "ruletrace-output", ".pytest_cache"}
MAX_FILE = 500_000


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def git_info(root):
    try:
        def run(*args):
            return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.DEVNULL, text=True).strip()
        revision = run("rev-parse", "HEAD")
        dirty = bool(run("status", "--porcelain", "--untracked-files=normal"))
        return revision, dirty
    except (OSError, subprocess.CalledProcessError):
        return "unversioned", True


def business_rule(rule_id, title):
    """Optional backward-compatible marker. Not required for automatic discovery."""
    def mark(fn):
        return fn
    return mark


def marker(node):
    for d in getattr(node, "decorator_list", []):
        if isinstance(d, ast.Call) and isinstance(d.func, ast.Name) and d.func.id == "business_rule":
            if len(d.args) < 2 or not all(isinstance(x, ast.Constant) and isinstance(x.value, str) for x in d.args[:2]):
                raise ValueError("business_rule needs a literal ID and title")
            return tuple(x.value for x in d.args[:2])
    return None


def words(s):
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", s)
    return [{"expire": "expir", "expires": "expir", "expired": "expir", "expiry": "expir", "expiration": "expir", "classify": "classif", "classification": "classif", "classified": "classif"}.get(w, w) for w in re.findall(r"[a-z0-9]+", s.lower())
            if w not in {"a", "an", "the", "is", "are", "how", "what", "when", "does", "do", "to", "for", "of", "in", "and", "it", "if", "def", "return", "self", "be", "can", "we", "with", "from", "as", "at", "on"}]


def chunks_for(path, source):
    tree = ast.parse(source, filename=path)
    lines = source.splitlines()
    module = path.removesuffix(".py").replace("/", ".")
    if module.endswith(".__init__"):
        module = module.removesuffix(".__init__")
    imports = {}
    for n in tree.body:
        if isinstance(n, ast.ImportFrom):
            base = n.module or ""
            if n.level:
                parent = module.split(".") if path.endswith("/__init__.py") else module.split(".")[:-1]
                base = ".".join(parent[:max(0, len(parent) - n.level + 1)] + ([base] if base else []))
            for alias in n.names:
                imports[alias.asname or alias.name] = ".".join(filter(None, (base, alias.name)))
        elif isinstance(n, ast.Import):
            for alias in n.names:
                imports[alias.asname or alias.name.split(".")[0]] = alias.name if alias.asname else alias.name.split(".")[0]

    def make(n, qual, kind, title=None, explicit=None):
        begin = min([n.lineno] + [d.lineno for d in getattr(n, "decorator_list", [])])
        code = "\n".join(lines[begin - 1:n.end_lineno])
        conditions = [{"line": x.lineno, "condition": ast.unparse(x.test)} for x in ast.walk(n) if isinstance(x, (ast.If, ast.IfExp, ast.While, ast.Assert))]
        returns = [{"line": x.lineno, "value": ast.unparse(x.value) if x.value else "None"} for x in ast.walk(n) if isinstance(x, ast.Return)]
        refs = sorted({x.id for x in ast.walk(n) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Load)} |
                      {ast.unparse(x) for x in ast.walk(n) if isinstance(x, ast.Attribute) and isinstance(x.ctx, ast.Load)})
        conditions.sort(key=lambda c: c["line"])
        returns.sort(key=lambda c: c["line"])
        return {"id": explicit or f"{path}::{qual}", "title": title or qual.replace("_", " "),
                "symbol": f"{module}.{qual}", "name": qual, "module": module, "kind": kind,
                "path": path, "line": begin, "end_line": n.end_lineno,
                "description": ast.get_docstring(n) or "" if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else "",
                "conditions": conditions, "returns": returns, "refs": refs, "imports": imports,
                "source": code, "fingerprint": digest(code), "dependencies": []}

    chunks = []

    def walk(body, prefix=""):
        for n in body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                mark = marker(n)
                qual = prefix + n.name
                chunks.append(make(n, qual, "function", mark[1] if mark else None, mark[0] if mark else None))
            elif isinstance(n, ast.ClassDef):
                walk(n.body, prefix + n.name + ".")
            elif isinstance(n, (ast.Assign, ast.AnnAssign)):
                targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                for t in targets:
                    if isinstance(t, ast.Name) and (t.id.isupper() or not prefix):
                        chunks.append(make(n, prefix + t.id, "configuration"))
    walk(tree.body)
    if not chunks and source.strip():
        # Module-only scripts are still discoverable.
        nonempty = [i for i, ln in enumerate(lines, 1) if ln.strip()]
        if nonempty:
            chunks.append({"id": path + "::module", "title": path, "name": "module", "symbol": module, "module": module,
                           "kind": "module", "path": path, "line": 1, "end_line": len(lines), "description": "",
                           "conditions": [], "returns": [], "refs": [], "imports": imports, "source": source,
                           "fingerprint": digest(source), "dependencies": []})
    return chunks


def discover(root, patterns):
    root = root.resolve()
    rules, warnings, files = [], [], []
    paths = sorted({p for pattern in patterns for p in root.glob(pattern) if p.is_file()})
    for p in paths:
        if not p.resolve().is_relative_to(root) or p.is_symlink():
            continue
        rel = p.relative_to(root)
        if p.suffix != ".py" or any(part in SKIP or part.startswith(".") for part in rel.parts):
            continue
        if p.stat().st_size > MAX_FILE:
            warnings.append(f"Skipped oversized file {rel.as_posix()}")
            continue
        try:
            source = p.read_text(encoding="utf-8")
            rules.extend(chunks_for(rel.as_posix(), source))
            files.append({"path": rel.as_posix(), "sha256": digest(source)})
        except (SyntaxError, UnicodeError) as exc:
            warnings.append(f"Skipped {rel.as_posix()}: {type(exc).__name__}")
    ids = [r["id"] for r in rules]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate discovered rule IDs; use unique optional marker IDs and symbol names.")
    symbols = {}
    for r in rules:
        symbols.setdefault(r["symbol"], []).append(r["id"])
    by_id = {r["id"]: r for r in rules}

    for r in rules:
        deps = set()
        for ref in r["refs"]:
            first, _, remainder = ref.partition(".")
            candidates = [r["module"] + "." + ref]
            if first in r["imports"]:
                candidates.insert(0, r["imports"][first] + ("." + remainder if remainder else ""))
            if first in ("self", "cls") and remainder and "." in r["name"]:
                candidates.insert(0, r["module"] + "." + r["name"].rsplit(".", 1)[0] + "." + remainder)
            for name in candidates:
                matches = symbols.get(name, [])
                if len(matches) == 1:
                    deps.add(matches[0])
                    break
        r["dependencies"] = sorted(deps - {r["id"]})
    # Track indirect effects without recursion cycles.
    for r in rules:
        seen, queue = set(), list(r["dependencies"])
        while queue:
            dep = queue.pop()
            if dep in seen or dep == r["id"]:
                continue
            seen.add(dep)
            queue.extend(by_id[dep]["dependencies"])
        r["impact_fingerprint"] = digest(r["fingerprint"] + "".join(
            key + by_id[key]["fingerprint"] for key in sorted(seen)))
    return sorted(rules, key=lambda r: r["id"]), files, warnings


def scan(root, patterns):
    root = Path(root).resolve()
    rules, files, warnings = discover(root, patterns)
    revision, dirty = git_info(root)
    return {"schema": 2, "revision": revision, "working_tree_dirty": dirty,
            "snapshot_id": digest(json.dumps(files, sort_keys=True)),
            "status": "partial_static_analysis" if warnings else "draft_static_analysis",
            "files": files, "warnings": warnings, "rules": rules}


def changes(old, new):
    a, b = ({r["id"]: r for r in s["rules"]} for s in (old, new))
    result = []
    for key in sorted(a.keys() | b.keys()):
        before, after = a.get(key), b.get(key)
        if before is None:
            kind = "added"
        elif after is None:
            kind = "removed"
        elif before["fingerprint"] != after["fingerprint"]:
            kind = "updated"
        elif before.get("impact_fingerprint") != after.get("impact_fingerprint"):
            kind = "dependency_changed"
        else:
            continue
        result.append({"id": key, "change": kind, "before": before, "after": after})
    return result


def retrieve(snapshot, question, limit=6, vector_scores=None):
    """Weighted lexical ranking, optionally fused with semantic cosine ranking."""
    q = set(words(question))
    rules = snapshot["rules"]
    counts = Counter(t for r in rules for t in set(words(r["source"] + " " + r["title"])))
    lexical = []
    for r in rules:
        terms = set(words(r["source"] + " " + r["description"]))
        title = set(words(r["title"] + " " + r["id"] + " " + r.get("symbol", "")))
        score = sum(math.log(1 + len(rules) / (1 + counts[t])) *
                    (3 * (t in title) + (t in terms)) for t in q)
        if score > 0:
            lexical.append((score, r["id"]))
    lexical.sort(key=lambda x: (-x[0], x[1]))
    fused = Counter()
    for i, (_, key) in enumerate(lexical):
        fused[key] += 1 / (20 + i)
    if vector_scores:
        for i, (key, score) in enumerate(sorted(vector_scores.items(), key=lambda x: (-x[1], x[0]))[:limit * 2]):
            if score > 0.25:  # heuristic, not a calibrated relevance threshold
                fused[key] += 1 / (20 + i)
    by_id = {r["id"]: r for r in rules}
    ranked = sorted(fused, key=lambda key: (-fused[key], key))
    selected = []
    # Reserve room for linked configuration and helpers, then fill with other hits.
    for key in ranked[:max(1, min(3, limit // 2))]:
        if key not in selected:
            selected.append(key)
    cursor = 0
    while cursor < len(selected) and len(selected) < limit:
        for dep in by_id[selected[cursor]].get("dependencies", []):
            if dep in by_id and dep not in selected and len(selected) < limit:
                selected.append(dep)
        cursor += 1
    for key in ranked:
        if len(selected) == limit:
            break
        if key not in selected:
            selected.append(key)
    return [by_id[key] for key in selected]


def location(r):
    return f"{r['path']}:{r['line']}-{r['end_line']}"


def describe(r):
    """No-model, mechanically extracted description (not inferred business intent)."""
    parts = [f"{r['kind'].capitalize()}: {r['name']}"]
    parts += [f"If/test: {c['condition']}" for c in r["conditions"]]
    parts += [f"Returns: {ret['value']}" for ret in r["returns"]]
    if r["kind"] == "configuration":
        parts.append(r["source"])
    return "\n".join(parts)


def report(snapshot, summaries=None):
    summaries = summaries or {}
    lines = ["# Business logic catalog", "",
             "Draft from static source analysis; deployment, runtime flags and external systems are not verified.", "",
             f"Git revision: `{snapshot['revision']}` | Uncommitted/unversioned: {snapshot.get('working_tree_dirty', True)}",
             f"Snapshot: `{snapshot.get('snapshot_id', 'legacy')}`", ""]
    lines += [f"- Coverage warning: {w}" for w in snapshot.get("warnings", [])]
    for r in snapshot["rules"]:
        lines += ["", f"## {r['title']}", "", f"Evidence: `{location(r)}`", "",
                  summaries.get(r["id"], "No AI summary generated; extracted source facts follow."), "",
                  "Explicit conditions:"]
        lines += [f"- L{c['line']}: `{c['condition']}`" for c in r["conditions"]]
        lines += ["", "Explicit returns:"]
        lines += [f"- L{x['line']}: `{x['value']}`" for x in r.get("returns", [])]
        if r["kind"] == "configuration":
            lines += ["", "    " + r["source"].replace("\n", "\n    ")]
        if r.get("dependencies"):
            lines += ["", "Possible static dependencies: " + ", ".join(f"`{d}`" for d in r["dependencies"])]
    return "\n".join(lines) + "\n"


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def atomic_write(path, text):
    path = Path(path)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(text, encoding="utf-8")
    temp.replace(path)


def refresh(root, patterns, out, model=None, client=None):
    """Rebuild source snapshot, record changes, optionally maintain generated summaries."""
    snapshot = scan(root, patterns)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    if snapshot["warnings"]:
        # Never silently turn a skipped file into a removed business rule.
        raise ValueError("Incomplete scan: " + "; ".join(snapshot["warnings"]))
    target, cache_path = out / "rules.json", out / "docs-cache.json"
    before = load(target) if target.exists() else None
    delta = changes(before, snapshot) if before else []
    summaries, cache = {}, {}
    old_cache = load(cache_path) if cache_path.exists() else {}
    by_id = {r["id"]: r for r in snapshot["rules"]}
    if model:
        from local_model import draft_summary, Ollama
        client = client or Ollama()
    for rule in snapshot["rules"]:
        related = {rule["id"]}
        queue = list(rule["dependencies"])
        while queue:
            dep = queue.pop()
            if dep in related:
                continue
            related.add(dep)
            queue.extend(by_id[dep]["dependencies"])
        locations = [(rid, by_id[rid]["path"], by_id[rid]["line"], by_id[rid]["end_line"]) for rid in sorted(related)]
        prior = old_cache.get(rule["id"], {})
        chosen_model = model or prior.get("model")
        if not chosen_model:
            continue
        key = digest(chosen_model + "|prompt-v1|" + rule["impact_fingerprint"] + "|" + json.dumps(locations))
        if prior.get("key") == key:
            summary = prior["summary"]
        elif model:
            summary = draft_summary(client, model, snapshot, rule)
        else:
            continue
        cache[rule["id"]] = {"key": key, "model": chosen_model, "summary": summary}
        summaries[rule["id"]] = summary
    if cache_path.exists() or model:
        atomic_write(cache_path, json.dumps(cache, indent=2) + "\n")
    if delta:
        history_path = out / "history.json"
        history = load(history_path) if history_path.exists() else []
        history.append({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        "from": before.get("snapshot_id"), "to": snapshot["snapshot_id"],
                        "revision": snapshot["revision"], "changes": [
                            {"id": c["id"], "change": c["change"],
                             "before": location(c["before"]) if c["before"] else None,
                             "after": location(c["after"]) if c["after"] else None} for c in delta]})
        atomic_write(history_path, json.dumps(history, indent=2) + "\n")
    atomic_write(out / "RULES.md", report(snapshot, summaries))
    atomic_write(target, json.dumps(snapshot, indent=2) + "\n")
    return snapshot, delta


def ask(snapshot, question, model=None, embed_model=None, client=None, cache_path=None):
    from local_model import Ollama, grounded_answer, semantic_scores
    if model or embed_model:
        client = client or Ollama()
    scores = semantic_scores(client, embed_model, snapshot, question, cache_path) if embed_model else None
    evidence = retrieve(snapshot, question, vector_scores=scores)
    if not evidence:
        return {"answer": "No relevant source evidence found. I cannot answer reliably.", "sources": [], "mode": "no_match"}
    if model:
        return grounded_answer(client, model, snapshot, question, evidence)
    return {"mode": "evidence_only", "answer": "Matching source evidence (no AI model enabled):\n\n" +
            "\n\n".join(f"[S{i}] {describe(r)}" for i, r in enumerate(evidence, 1)),
            "sources": [{"label": f"S{i}", **r} for i, r in enumerate(evidence, 1)]}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="command", required=True)

    def project_args(parser):
        parser.add_argument("--root", default=".")
        parser.add_argument("--include", action="append", help="Repeat to allow Python glob patterns; default **/*.py")
        parser.add_argument("--out", default="ruletrace-output")
        parser.add_argument("--model", help="Local Ollama chat model")

    project_args(sub.add_parser("scan", help="Discover rules and refresh documentation and history"))
    project_args(sub.add_parser("refresh", help="Same as scan; useful in CI"))
    s = sub.add_parser("serve", help="Run the local dashboard")
    project_args(s)
    s.add_argument("--embed-model", help="Local Ollama embedding model")
    s.add_argument("--port", type=int, default=8765)
    q = sub.add_parser("ask")
    q.add_argument("snapshot")
    q.add_argument("question")
    q.add_argument("--model")
    q.add_argument("--embed-model")
    d = sub.add_parser("diff")
    d.add_argument("before")
    d.add_argument("after")
    a = p.parse_args(argv)
    try:
        if a.command in ("scan", "refresh"):
            snap, delta = refresh(a.root, a.include or ["**/*.py"], a.out, a.model)
            print(f"Cataloged {len(snap['rules'])} symbols in {len(snap['files'])} files. {len(delta)} changes. Draft docs: {a.out}/RULES.md")
        elif a.command == "diff":
            print(json.dumps(changes(load(a.before), load(a.after)), indent=2))
        elif a.command == "ask":
            snapshot = load(a.snapshot)
            answer = ask(snapshot, a.question, a.model, a.embed_model, cache_path=Path(a.snapshot).with_name("embeddings.json"))
            print(f"Snapshot {snapshot.get('snapshot_id', 'legacy')[:12]} · {snapshot['revision']} · static evidence")
            print(answer["answer"])
            for src in answer["sources"]:
                print(f"[{src['label']}] {location(src)}")
        elif a.command == "serve":
            from dashboard import serve
            serve(Path(a.root), a.include or ["**/*.py"], Path(a.out), a.model, a.embed_model, a.port)
    except (ValueError, OSError, SyntaxError, KeyError, RuntimeError) as exc:
        print(f"RuleTrace: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
