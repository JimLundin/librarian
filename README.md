# Librarian

Symbol-level holds for parallel coding agents, part of Orchestra. An agent claims the writes it will make to functions, classes and methods, each to a body, a signature or the members of a scope, and librarian fills in what those writes read. An edit that clashes with another agent's hold is refused, and an agent whose reads change gets a notice.

Install with `uv tool install .` (add `--with mcp` for the MCP server). Librarian has four entry points, one for each program that calls it:

- `librarian mcp` runs the MCP server that agents use to claim, renew and release holds and to read the symbol graph. Start one per agent with `LIBRARIAN_AGENT` set.
- `librarian hook` is Claude Code's PreToolUse hook for Write, Edit and MultiEdit. It refuses an edit that clashes with another agent's hold. It names the agent by `LIBRARIAN_AGENT`, else by Claude Code's session id, and refuses an edit that has neither. Give the hook the same `LIBRARIAN_AGENT` as the agent's MCP server, or the hook's holds and the server's are two agents that clash.
- `librarian gate --agent <name>` is git's pre-commit hook. It checks the staged changes against the holds, notifies agents whose holds read what changed, and rebuilds a stale index in the background.
- `librarian map --base <rev>` is for CI. It builds the index if there is none, then writes an HTML map of the symbol graph to stdout that marks the symbols changed since `<rev>`, their dependents and the affected tests. With `--summary` it writes them as Markdown for the job summary.

The first graph query starts building a SCIP index in the background for exact references; until it lands, references are matched by name. Librarian fetches scip-python and scip-typescript through npx and rust-analyzer through rustup; without them, names are all there is. Expired holds are dropped whenever holds are read or claimed.

The pytest recorder notes which symbols each test file ran. It keeps the recording in the local graph and writes it as a JSON git note in the refs/notes/librarian-recordings ref, attached to the test file's blob, so the same test content finds the same recording in any clone. `Keys` reads a test's recording from the local graph when its content is current, and otherwise from the note on the test's current blob. A test with neither keys from its static uses. For a fresh checkout to key tests as the recorder did, push the refs/notes/librarian-recordings ref alongside your other notes, and fetch it into a side ref and `git notes --ref=librarian-recordings merge` it rather than force-fetching over local notes.

## Architecture

The core decides; the shell does the I/O, in the layers of domain-driven design. Interfaces (the CLI, the write hook, the index rebuild and the MCP server) call the application, which holds each use case once and does no I/O. The application works over infrastructure: one store per source (the checkout, the graph, the holds, the index), each the only module that touches its source, over the mechanism they share. Every layer imports only the layers below it and the core, as the import-linter contracts in `pyproject.toml` enforce. Other programs key checks through `librarian.shell.interfaces.library` and import the selection vocabulary from the core modules that define it (`librarian.core.selection`, `holds`, `keys`, `settings`, `symbols`, `tree`, `edges`), so each name type-checks in annotations. A check run in parts keys each part under a `Scope` that names the part.

The graph takes types from annotations and never infers them. The standards require an annotation on every parameter, return and class attribute, so librarian builds nothing for code without one.
