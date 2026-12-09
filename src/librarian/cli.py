"""Command line: ``librarian <command>``."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .diff import diff_source
from .leases import LeaseStore, Mode
from .repo import db_path, find_root, head_commit, read_head, relpath
from .symbols import extract


def _agent(args: argparse.Namespace) -> str:
    agent = getattr(args, "agent", None) or os.environ.get("LIBRARIAN_AGENT")
    if not agent:
        sys.exit("error: pass --agent or set LIBRARIAN_AGENT")
    return agent


def _store(root: Path) -> LeaseStore:
    return LeaseStore(db_path(root))


def cmd_symbols(args, root: Path) -> int:
    rel = relpath(root, args.path) or args.path
    for s in extract(rel, (root / rel).read_bytes()).values():
        print(
            f"{s.kind:<9} {s.start_line:>5}-{s.end_line:<5} {s.id}  hdr={s.header_hash} body={s.body_hash}"
        )
    return 0


def cmd_diff(args, root: Path) -> int:
    rel = relpath(root, args.path) or args.path
    current = (root / rel).read_bytes() if (root / rel).exists() else None
    for change in diff_source(rel, read_head(root, rel, args.rev), current):
        print(change)
    return 0


def cmd_claim(args, root: Path) -> int:
    store = _store(root)
    result = store.claim(
        _agent(args),
        [(s, Mode(args.mode)) for s in args.symbols],
        args.intent,
        head_commit(root),
    )
    for lease in result.granted:
        print(
            f"granted  {lease.mode.value:<9} {lease.symbol_id}  (lease {lease.id})"
        )
    for conflict in result.conflicts:
        print(f"conflict {conflict}")
    if result.error:
        print(f"error    {result.error}")
    return 0 if result.ok else 1


def cmd_release(args, root: Path) -> int:
    n = _store(root).release(_agent(args), symbol_ids=args.symbols or None)
    print(f"released {n}")
    return 0


def cmd_renew(args, root: Path) -> int:
    print(f"renewed {_store(root).renew(_agent(args))}")
    return 0


def cmd_status(args, root: Path) -> int:
    store = _store(root)
    leases = store.leases_for(args.agent) if args.agent else store.active()
    if not leases:
        print("no active leases")
    for l in leases:
        print(f"{l.agent:<16} {l.mode.value:<9} {l.symbol_id}  {l.intent}")
    return 0


def cmd_notices(args, root: Path) -> int:
    for n in _store(root).notices(_agent(args), mark_seen=not args.peek):
        print(n.message)
    return 0


def cmd_expire(args, root: Path) -> int:
    print(f"expired {_store(root).expire()}")
    return 0


def cmd_index(args, root: Path) -> int:
    from .graph import build_index
    from .scip import read_meta

    from .graphdb import GraphStore

    path = build_index(root, args.command_line)
    meta = read_meta(path)
    with GraphStore(root) as store:
        store.sync()
        st = store.stats()
    print(
        f"indexed {len(meta['files'])} files at {(meta['commit'] or 'no commit')[:12]}: "
        f"{st['symbols']} symbols, {st['scip_edges']} edges -> {path}"
    )
    return 0


def _graph(root: Path):
    from .graphdb import GraphStore

    store = GraphStore(root)
    store.sync()
    st = store.stats()
    mode = (
        "names only (run `librarian index` for exact edges)"
        if not st["scip_edges"]
        else (
            f"SCIP, {st['exact_symbols']}/{st['symbols']} symbols exact (rest by name)"
        )
    )
    print(f"# graph: {st['files']} files, {mode}")
    return store


def cmd_graph(args, root: Path) -> int:
    store = _graph(root)
    kinds = args.kinds.split(",") if args.kinds else None
    for sid in args.symbols:
        edges = (
            store.edges_from(sid, kinds)
            if args.deps
            else store.edges_to(sid, kinds)
        )
        for e in edges:
            other, arrow = (e.dst, "->") if args.deps else (e.src, "<-")
            exact = "" if e.source == "scip" else "  ~name"
            print(f"{sid} {arrow} {other}  [{e.kind}]{exact}")
    return 0


def cmd_impact(args, root: Path) -> int:
    store = _graph(root)
    reach = store.impact(args.symbols, args.depth)
    tests = store.affected_tests(args.symbols, args.depth)
    if not args.tests:
        for sid, hops in sorted(reach.items(), key=lambda x: (x[1], x[0])):
            print(f"{hops}  {sid}")
        print(f"# {len(reach)} affected, {len(tests)} tests")
    for t in tests:
        print(t if args.tests else f"test  {t}")
    return 0


def cmd_hook(args, root: Path) -> int:
    from .hook import run

    return run()


def cmd_gate(args, root: Path) -> int:
    from .gate import run

    return run(root, _agent(args), notify=not args.no_notify)


def cmd_mcp(args, root: Path) -> int:
    from .mcp_server import build_server

    build_server(root).run()
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="librarian",
        description="Symbol-level leases for parallel coding agents.",
    )
    p.add_argument(
        "--repo", default=".", help="path inside the repository (default: cwd)"
    )
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("symbols", help="list symbols in a file")
    s.add_argument("path")
    s.set_defaults(fn=cmd_symbols)

    s = sub.add_parser(
        "diff", help="symbol-level diff of a file against a revision"
    )
    s.add_argument("path")
    s.add_argument("--rev", default="HEAD")
    s.set_defaults(fn=cmd_diff)

    s = sub.add_parser("claim", help="claim symbols (all or nothing)")
    s.add_argument("symbols", nargs="+")
    s.add_argument("--mode", choices=[m.value for m in Mode], default="body")
    s.add_argument("--intent", default="")
    s.add_argument("--agent")
    s.set_defaults(fn=cmd_claim)

    s = sub.add_parser("release", help="release some or all of your leases")
    s.add_argument("symbols", nargs="*")
    s.add_argument("--agent")
    s.set_defaults(fn=cmd_release)

    s = sub.add_parser("renew", help="extend all your leases")
    s.add_argument("--agent")
    s.set_defaults(fn=cmd_renew)

    s = sub.add_parser("status", help="show active leases")
    s.add_argument("--agent")
    s.set_defaults(fn=cmd_status)

    s = sub.add_parser("notices", help="show change notices for an agent")
    s.add_argument("--agent")
    s.add_argument("--peek", action="store_true", help="do not mark as seen")
    s.set_defaults(fn=cmd_notices)

    s = sub.add_parser("expire", help="drop expired leases")
    s.set_defaults(fn=cmd_expire)

    s = sub.add_parser(
        "index", help="build the SCIP index (default: scip-python)"
    )
    s.add_argument(
        "--command",
        dest="command_line",
        action="append",
        help="indexer command (repeatable; may use {project} and {output}); default: auto-detect",
    )
    s.set_defaults(fn=cmd_index)

    s = sub.add_parser(
        "graph",
        help="who uses a symbol, and how (or, with --deps, what it uses)",
    )
    s.add_argument("symbols", nargs="+")
    s.add_argument("--deps", action="store_true")
    s.add_argument(
        "--kinds",
        help="comma-separated: call,type,member,import,implements,ref",
    )
    s.set_defaults(fn=cmd_graph)

    s = sub.add_parser(
        "impact",
        help="everything transitively affected by changing symbols, and its tests",
    )
    s.add_argument("symbols", nargs="+")
    s.add_argument("--depth", type=int, help="max hops (default: unlimited)")
    s.add_argument(
        "--tests", action="store_true", help="print only the affected tests"
    )
    s.set_defaults(fn=cmd_impact)

    s = sub.add_parser(
        "hook", help="Claude Code PreToolUse hook (reads JSON on stdin)"
    )
    s.set_defaults(fn=cmd_hook)

    s = sub.add_parser("gate", help="pre-commit check of staged changes")
    s.add_argument("--agent")
    s.add_argument("--no-notify", action="store_true")
    s.set_defaults(fn=cmd_gate)

    s = sub.add_parser("mcp", help="run the MCP server over stdio")
    s.set_defaults(fn=cmd_mcp)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = find_root(args.repo)
    return args.fn(args, root)


if __name__ == "__main__":
    sys.exit(main())
