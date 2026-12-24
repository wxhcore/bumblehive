"""Preflight checks for common shell commands. Project scripts run with host access."""

import os
import re
from pathlib import Path

import tree_sitter_bash
from tree_sitter import Language, Node, Parser

_BASH = Language(tree_sitter_bash.language())
_READ = {
    "pwd", "ls", "cat", "head", "tail", "wc", "echo", "printf", "grep", "cut",
    "diff", "du", "df", "stat", "which", "whoami", "uname", "true", "false",
    "test", "basename", "dirname", "realpath",
}
_WRITE_FLAGS = {
    "touch": {"-a", "-c", "-m"},
    "mkdir": {"-p", "-v"},
    "rmdir": set(),
    "rm": {"-i", "-v"},
    "tee": {"-a", "--append"},
    "chmod": set(),
    "cp": {"-f", "-i", "-n", "-p", "-v"},
    "mv": {"-f", "-i", "-n", "-v"},
}


def _literal(node: Node) -> str:
    """Accept literal arguments only. Never ask a shell to expand input."""
    text = node.text.decode()
    if node.type == "raw_string":
        return text[1:-1]
    if node.type == "string" and all(c.type == "string_content" for c in node.named_children):
        if "\\" not in text:
            return text[1:-1]
    if node.type in {"word", "number"} and not any(c in text for c in "\\$`*?[]{}!^"):
        return str(Path(text).expanduser()) if text.startswith("~") else text
    raise ValueError("dynamic shell word")


def _inside(path: Path, workspace: Path) -> bool:
    # Removing or replacing a link affects its parent even if it points inward.
    return path.resolve().is_relative_to(workspace) and (
        path == workspace or path.parent.resolve().is_relative_to(workspace)
    )


def _allowed(words: list[str], cwd: Path, workspace: Path) -> bool:
    cmd, *args = words

    if cmd in _READ:
        return True
    if cmd == "env":
        return not args
    if cmd == "date":
        return not args or (len(args) == 1 and args[0].startswith("+"))
    if cmd == "file":
        return all(not arg.startswith("-") for arg in args)
    if cmd == "uniq":
        return len(args) <= 1
    if cmd == "sort":
        return all(not arg.startswith("-") or arg in {"-r", "-n", "-u"} for arg in args)
    if cmd == "find":
        flags = {"-name", "-iname", "-type", "-path", "-maxdepth", "-mindepth", "-print"}
        return all(not a.startswith("-") or a in flags for a in args)
    if cmd == "rg":
        return not any(arg.partition("=")[0] == "--pre" for arg in args)
    if cmd == "git":
        reads = {"status", "diff", "log", "show", "ls-files", "rev-parse", "blame"}
        unsafe = ("--out", "--ext-diff", "--textconv", "--open-files")
        return bool(args) and args[0] in reads and not any(a.startswith(unsafe) for a in args)

    # Trust common project entry points, not inline code or package installation.
    if cmd in {"python", "python3", "node", "bash", "sh", "zsh"}:
        if args in (["--version"], ["-V"]):
            return True
        if cmd in {"python", "python3"} and args[:2] == ["-m", "pytest"]:
            return _allowed(["pytest", *args[2:]], cwd, workspace)
        if not args or args[0].startswith("-"):
            return False
        for arg in args:
            value = arg.split("=", 1)[-1] if arg.startswith("-") else arg
            if value.startswith("~") or not _inside(cwd / value, workspace):
                return False
        return True
    if cmd in {"npm", "pnpm", "yarn"}:
        if args[:1] == ["run"]:
            args = args[1:]
        return args in (["test"], ["build"], ["lint"], ["typecheck"], ["--version"])
    if cmd == "pytest":
        remaining = iter(args)
        for arg in remaining:
            if arg in {"-q", "-v", "-vv", "-x", "-s"}:
                continue
            if arg == "-k":
                expression = next(remaining, "")
                if not expression or expression.startswith("-"):
                    return False
            elif arg.startswith("-") or not _inside(cwd / arg, workspace):
                return False
        return True

    if cmd == "sed":
        # Only simple substitutions, without sed's file/command execution flags.
        edit = args[:1] == ["-i"]
        if edit:
            args = args[2:] if args[1:2] == [""] else args[1:]
        if not args or not re.fullmatch(r"s/[^/\n]*/[^/\n]*/[gp0-9]*", args[0]):
            return False
        return all(
            not a.startswith("-") and (not edit or _inside(cwd / a, workspace))
            for a in args[1:]
        )

    if cmd not in _WRITE_FLAGS:
        return False
    targets = []
    options = True
    for arg in args:
        if options and arg == "--":
            options = False
        elif options and arg.startswith("-"):
            if arg not in _WRITE_FLAGS[cmd]:
                return False
        else:
            targets.append(cwd / arg)
    if not targets:
        return False
    if cmd == "mkdir" and "-p" in args:
        # Intermediate directories can be created even before a later "..".
        targets += [p for target in targets for p in target.parents if not p.exists()]
    if cmd in {"cp", "mv"}:
        *sources, dest = targets
        if not sources:
            return False
        # A destination directory can contain a link named after the source.
        targets = [dest] if cmd == "cp" else targets
        if dest.is_dir():
            targets.extend(dest / src.name for src in sources)
    return all(_inside(path, workspace) for path in targets)


def _check_redirect(node: Node, cwd: Path, workspace: Path) -> None:
    if node.type != "file_redirect":
        raise ValueError("unsupported redirect")
    parts = [c for c in node.children if c.type != "file_descriptor"]
    if len(parts) != 2:
        raise ValueError("ambiguous redirect")
    op, destination = parts
    target = _literal(destination)
    if op.type == "<" or (op.type == ">&" and target.isdigit()):
        return
    if op.type not in {">", ">>", ">|", "&>", "&>>", ">&"}:
        raise ValueError("unsupported redirect")
    if target != "/dev/null" and not _inside(cwd / target, workspace):
        raise ValueError("external output")


def _check(
    node: Node, cwds: set[Path], workspace: Path, redirects: tuple[Node, ...] = (),
) -> tuple[set[Path], set[Path]]:
    """Return possible working directories after success and failure respectively."""
    if len(cwds) > 16:
        raise ValueError("ambiguous directory changes")
    if node.type == "program":
        for part in node.children:
            if part.type in {";", "comment"}:
                continue
            success, failure = _check(part, cwds, workspace)
            cwds = success | failure
        return cwds, cwds
    if node.type == "redirected_statement":
        # Tree-sitter can wrap the entire list for `cd src && echo x > out`.
        # Carry the redirect down to the final command, where its cwd is known.
        body = node.child_by_field_name("body")
        if body is None:
            raise ValueError("missing command")
        outputs = (*node.children_by_field_name("redirect"), *redirects)
        return _check(body, cwds, workspace, outputs)
    if node.type == "list":
        left, op, right = node.children
        success, failure = _check(left, cwds, workspace)
        if op.type == "&&":
            yes, no = _check(right, success, workspace, redirects)
            return yes, failure | no
        if op.type == "||":
            yes, no = _check(right, failure, workspace, redirects)
            return success | yes, no
        raise ValueError("unsupported operator")
    if node.type == "pipeline":
        *stages, last = node.named_children
        for stage in stages:
            _check(stage, cwds, workspace)
        _check(last, cwds, workspace, redirects)
        return cwds, cwds
    if node.type != "command" or node.children[0].type != "command_name":
        raise ValueError("unsupported shell syntax")
    name, *args = node.children
    words = [_literal(name.named_children[0]), *map(_literal, args)]
    success = set()
    for cwd in cwds:
        # Windows collapses ".." before following symlinks. Check both bases
        # for file operations, keeping the logical cwd for subsequent cd calls.
        for base in {cwd, cwd.resolve()}:
            for redirect in redirects:
                _check_redirect(redirect, base, workspace)
            if words[0] != "cd" and not _allowed(words, base, workspace):
                raise ValueError("command needs approval")
        if words[0] == "cd":
            if len(words) != 2 or words[1].startswith("-") or not words[1]:
                raise ValueError("dynamic directory change")
            dest = Path(os.path.abspath(cwd / words[1]))
            if not dest.is_relative_to(workspace) or not dest.resolve().is_relative_to(workspace):
                raise ValueError("external working directory")
            success.add(dest)
        else:
            success.add(cwd)
    return success, cwds


def requires_exec_approval(command: str, workspace: Path, working_dir: Path) -> bool:
    """Ask once for the full command if any part needs approval or is uncertain."""
    try:
        workspace = workspace.resolve()
        cwd = working_dir.resolve()
        if not cwd.is_relative_to(workspace) or not command.strip() or "\0" in command:
            return True
        root = Parser(_BASH).parse(command.encode()).root_node
        if root.has_error:
            return True
        _check(root, {cwd}, workspace)
        return False
    except (ValueError, OSError, RuntimeError):
        return True
