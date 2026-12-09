# Librarian

Symbol-level leases for parallel coding agents, part of Orchestra. Agents claim functions, classes and methods in one of four modes (read, body, signature, add), and edits that conflict with another agent's lease are refused.

Install with `uv tool install .` (add `--with mcp` for the MCP server), then wire it into a repository:

- Claude Code: run `librarian hook` as the PreToolUse hook for Write, Edit and MultiEdit.
- Git: run `librarian gate --agent <name>` as the pre-commit hook.
- Agents: run `librarian mcp` per agent with `LIBRARIAN_AGENT` set.

`librarian index` builds a SCIP index (scip-python, scip-typescript or rust-analyzer) for exact references. Without one, references are matched by name.

Run `librarian --help` for the other commands.
