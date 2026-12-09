# Librarian

Symbol-level leases for parallel coding agents. Part of **Orchestra**: the
Composer writes the score (the plan), the Conductor oversees the performance,
and the Librarian hands each agent its part and keeps every part on the same
edition, so agents working in parallel don't play over each other.

## The idea

Locking files is too coarse; splitting work by line ranges breaks the moment
two features need the same line. Librarian locks **symbols** (functions,
classes, methods) and distinguishes *how* you touch them:

| Held ↓ / Requested → | read | body | signature | add |
|---|---|---|---|---|
| **read** (I depend on it) | ✓ | ✓ | ✗ | ✓ |
| **body** (internals only) | ✓ | ✗ | ✗ | ✓ |
| **signature** (contract) | ✗ | ✗ | ✗ | ✓ |
| **add** (new sibling in a scope) | ✓ | ✓ | ✓ | ✓ |

Tree-sitter parses each version of a file; every declaration gets an id like
`billing.py::Invoice.amount` and two hashes, one of its header (name,
parameters, decorators, bases) and one of its body. A changed header hash is a
signature change; a changed body hash is a body change.

## How it fits together

```
 agent ──MCP──▶ claim / renew / release / notices ──┐
   │                                               ▼
   └─ Edit/Write ─▶ PreToolUse hook ─▶ symbol diff ─▶ lease store (SQLite, in .git common dir)
                                                   ▲
 git commit ─────▶ pre-commit gate ─▶ symbol diff ─┘──▶ change notices to dependents
```

- `symbols.py` – tree-sitter extraction, header/body hashing
- `diff.py` – symbol-level diff: added / removed / signature / body
- `leases.py` – lease store, compatibility matrix, TTL, all-or-nothing claims
- `check.py` – one decision function shared by hook and gate (auto-claims free symbols, blocks on conflict with a message naming the holder and intent)
- `hook.py` – Claude Code PreToolUse hook for Write / Edit / MultiEdit
- `gate.py` – pre-commit check of staged changes
- `graph.py` – graph builders (name heuristic), indexer runner, `load_graph`
- `graphdb.py` – the persistent, incremental, typed graph in SQLite; `impact`, `affected_tests`
- `edges.py` – edge kinds
- `scip.py` – dependency-free SCIP index reader; typed edges via index-time snapshots
- `notify.py` – change notices when a contract other agents depend on moves
- `mcp_server.py` – tools for agents: `claim`, `renew`, `release`, `who_owns`, `my_leases`, `notices`, `symbols`, `dependents`, `dependencies`, `suggest_reads`, `impact`, `preview`
- `languages.py` – language registry: Python, TypeScript / TSX / JavaScript, Rust

The lease DB lives in the git **common** dir, so every worktree of the repo
(one per agent) shares it. Override with `$LIBRARIAN_DB`.

## Install

```bash
pip install -e ".[mcp,dev]"
pytest
```

## Wire it into Claude Code

Each agent gets an identity, set by the Conductor when it starts the agent:

```bash
export LIBRARIAN_AGENT=agent-3
```

`.claude/settings.json` in the repository:

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Write|Edit|MultiEdit",
        "hooks": [{ "type": "command", "command": "librarian hook" }]
      }
    ]
  }
}
```

MCP server (one per agent, stdio):

```bash
claude mcp add librarian -- librarian mcp
```

Pre-commit gate (`.git/hooks/pre-commit`):

```bash
#!/bin/sh
exec librarian gate
```

## Languages

| | Python | TypeScript / JS | Rust |
|---|---|---|---|
| Functions / methods | `def` | `function`, methods, `const f = () =>`, class-field arrows | `fn`, trait method signatures |
| Containers | `class` | `class`, `abstract class`, `namespace` | `impl`, `trait`, `mod` |
| Contract (any edit = signature change) | – | `interface`, `type`, `enum` | `struct`, `enum`, `union`, `type` |
| Part of the header | decorators | decorators (class and method) | `#[attributes]`, `pub` |
| SCIP indexer | scip-python | scip-typescript | rust-analyzer |

Ids follow the source: `src/billing.ts::Invoice.amount`, and for Rust impl
blocks `lib.rs::impl Invoice` (methods `lib.rs::Invoice.new`) and
`lib.rs::impl Display for Invoice` (methods `lib.rs::Invoice as Display.fmt`).
`.js/.jsx/.mjs/.cjs` are parsed with the TSX grammar. Adding a language is one
`LanguageSpec` in `languages.py`.

## Reference graph

A directed, typed graph of which symbol uses which, stored in `leases.db` next
to the leases, so any Orchestra component (Composer, Rehearsal) can query it
with plain SQL, and join it against who holds what.

**Nodes** are Librarian symbol ids (`path::Qual.name`), the same ids leases use.
**Edges** say how `src` uses `dst`:

| kind | meaning | example |
|---|---|---|
| `call` | calls it (or passes it as a value) | `total(items)` |
| `type` | names it as a type | `inv: Invoice`, `new Invoice()`, `Invoice { .. }`, `extends` |
| `member` | touches something it owns | `self.items` (a field of `Invoice`) |
| `import` | imports it | `use crate::billing::total` |
| `implements` | implements / overrides it | `impl Priced for Item { fn price… }` |
| `ref` | any other reference | module-level code |

### Tables

```
graph_symbols (id, path, name, qualname, kind, parent, start_line, end_line,
               header_hash, body_hash, exact)
graph_edges   (src, dst, kind, path)        -- from SCIP
graph_names   (src, name, path)             -- simple names each symbol calls
graph_indexed (id, header_hash, body_hash)  -- symbol hashes as of indexing
graph_files   (path, hash, mtime_ns, size)
graph_meta    (key, value)                  -- schema version, index stamp
```

For example, which agents hold leases on code that calls `total`:

```sql
SELECT l.agent, e.src FROM graph_edges e
JOIN graph_symbols s ON s.id = e.src AND s.exact = 1
JOIN leases l ON l.symbol_id = e.src
WHERE e.dst = 'billing.py::total' AND e.kind = 'call';
```

### Exact where possible, per symbol

`librarian index` runs a [SCIP](https://github.com/sourcegraph/scip) indexer per
language (scip-python, scip-typescript, rust-analyzer; whichever are
installed) and merges them. SCIP resolves references exactly: aliased imports
(`total as t`), typed receivers (`inv.amount()`), generics (`p.twice()` with
`P: Priced`), and same-named functions in different modules stay apart.

Exactness is tracked **per symbol**, not per file. Alongside the index,
Librarian snapshots every symbol's extent and hashes. Edges join symbols, not
lines, so a function whose text is unchanged since indexing keeps its exact
edges even if the rest of its file was edited and every line moved. Only
symbols edited or added since then fall back to name matching (`exact = 0`),
until the next index. Edits never rebuild anything.

### Incremental and fast

Every query syncs first: files are stat'ed, re-hashed only if size or mtime
moved, re-parsed only if the hash changed. Untracked (not ignored) files are
included, so agents' new files count. On a synthetic 2,000-file, 22,000-symbol
repository: first sync 2.2 s, no-op sync 29 ms, a one-file edit 30 ms, a
dependents query 0.2 ms.

### Transitive impact and test selection

```bash
librarian graph billing.rs::total            # who uses it, and how
librarian graph --deps report.rs::summary    # what it uses
librarian impact billing.rs::total           # everything affected, with hops
librarian impact --tests billing.rs::total   # just the tests to run
```

`impact` follows edges backwards through every kind except `import`.
`affected_tests` keeps the reached functions that look like tests (test
files, `test_*`, Rust `mod tests`). On the Rust demo crate, changing `total`
reaches an integration test two hops away through `summary`.

Re-index on every merge to main (in CI or from the merge queue). Override the
indexers with repeated `--command "..."` or `$LIBRARIAN_INDEXER` (`;;`-separated).

## CLI

```bash
librarian symbols billing.py              # ids, line ranges, hashes
librarian diff billing.py                 # what changed vs HEAD, per symbol
librarian claim billing.py::total --mode body --intent "use fsum" --agent a
librarian status                          # all active leases
librarian notices --agent b
librarian release --agent a               # everything a holds
librarian index && librarian graph billing.py::total
librarian impact --tests billing.py::total
```

## Agent protocol (put this in the agent's instructions)

1. Before editing, call `symbols` on the files you plan to touch and `claim`
   what you need, with an intent. Prefer `body` over `signature`; claim
   `add` on a scope to add new functions. Call `suggest_reads` on what you
   will edit and claim those too, so nobody changes them under you.
2. If a claim conflicts, do the rest of your task first, then retry; do not
   work around the lease.
3. Call `renew` every few minutes; leases expire after 15 minutes.
4. Before finishing, call `notices` and adapt to contract changes.
5. `release` when done.

Edits to free symbols are auto-claimed by the hook, so step 1 is about
reserving early, not a hard requirement.

## Roadmap

Done:

- **v1:** Python; symbol leases; hook, gate and MCP server; name-based graph.
- **v2:** SCIP-backed reference graph; `dependents` and `suggest_reads`.
- **v2.1:** TypeScript / JavaScript and Rust; multi-language indexing;
  implementations as dependents.
- **v3.0 (current):** persistent typed graph in SQLite, per-symbol exactness,
  incremental sync, transitive `impact` and `affected_tests`.

Next:

- A lease and graph service, so agents on separate machines or containers
  share one store (only `leases.py` and `graphdb.py` change).
- Split imports out of `<toplevel>`, so two agents adding imports to one file
  don't conflict.
- Go support; optional auto-claim of read leases in the hook.
- Feed the graph to the Composer (conflict-aware task split) and Rehearsal
  (run only `affected_tests` for the overlap of two agents' changes).

## Known limits

- Coupling the code graph can't see (config, DB schemas, reflection) needs
  file- or directory-level leases (unknown languages already fall back to
  whole-file `path::*`).
- Module-level code outside declarations is one pseudo-symbol,
  `path::<toplevel>`, so two agents editing imports in one file conflict.
  Splitting imports out as their own symbol is an easy next step.
- Leases are advisory for anything that bypasses both the hook and the gate.
