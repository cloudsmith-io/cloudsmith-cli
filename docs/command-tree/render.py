# Copyright 2026 Cloudsmith Ltd
"""Render the command tree, with each command's options.

By default this renders the target tree in tree.yaml. A target command's
options are read from the commands it replaces (or from its own path when it
already exists), so the output shows what each command accepts today. An
option that only some of those commands accept is marked with where it comes
from.

With --current it renders the CLI as it is today instead, each command once
with its declared aliases, and the target each command moves to.

Usage:
    python docs/command-tree/render.py                 # target tree
    python docs/command-tree/render.py package tag     # one subtree
    python docs/command-tree/render.py --current       # today's tree
    python docs/command-tree/render.py --current --collapse-formats
    python docs/command-tree/render.py --no-options    # commands only
    python docs/command-tree/render.py --global-options
"""

import argparse
import pathlib
import sys
from collections import Counter

import click
import yaml

from cloudsmith_cli.cli.commands.main import main as cli
from cloudsmith_cli.cli.nouns import DeprecatedCommand

SPEC = pathlib.Path(__file__).with_name("tree.yaml")
MARKS = {"new": "  [new]", "not-built": "  [not built]"}
FORMAT = "<format>"
# Today's groups whose subcommands are package formats.
FORMAT_GROUPS = {"push", "upstream"}
# An option on at least this share of today's commands is treated as global.
GLOBAL_SHARE = 0.5


def resolve(words):
    cmd, ctx = cli, click.Context(cli, info_name="cloudsmith")
    for word in words:
        if not isinstance(cmd, click.Group):
            return None, None
        sub = cmd.get_command(ctx, word)
        if sub is None:
            return None, None
        cmd, ctx = sub, click.Context(sub, parent=ctx, info_name=word)
    return cmd, ctx


def deprecated(group, ctx):
    """Return the names of the deprecated subcommands of `group`."""
    return {
        name
        for name in group.list_commands(ctx)
        if isinstance(group.get_command(ctx, name), DeprecatedCommand)
    }


def subcommands(group, ctx, include_deprecated=True):
    """Return (name, aliases, command, context) for each subcommand, once."""
    inverse = getattr(group, "inverse", {})
    aliases = getattr(group, "aliases", {})
    skip = set() if include_deprecated else deprecated(group, ctx)
    found = []
    for name in group.list_commands(ctx):
        if name in inverse or name in skip:
            continue
        cmd = group.get_command(ctx, name)
        if cmd is not None:
            sub_ctx = click.Context(cmd, parent=ctx, info_name=name)
            found.append((name, list(aliases.get(name, [])), cmd, sub_ctx))
    return found


def sources(path, node):
    """Return (label, click command) for each of today's commands behind a node."""
    paths = [path] if node.get("status") == "exists" else node.get("replaces", [])
    found = []
    for replaced in paths:
        words = replaced.split()
        if FORMAT not in words:
            cmd, _ = resolve(words)
            if cmd is not None and not isinstance(cmd, click.Group):
                found.append((replaced, cmd))
            continue
        i = words.index(FORMAT)
        group, ctx = resolve(words[:i])
        for fmt, _, _, _ in subcommands(group, ctx):
            cmd, _ = resolve(words[:i] + [fmt] + words[i + 1 :])
            if cmd is not None and not isinstance(cmd, click.Group):
                found.append((fmt, cmd))
    return found


def label(param):
    if isinstance(param, click.Argument):
        return f"<{param.name.upper()}>" + (" ..." if param.nargs == -1 else "")
    text = ", ".join(sorted(param.opts + param.secondary_opts, key=len, reverse=True))
    if param.is_flag:
        return text
    if isinstance(param.type, click.Choice):
        return f"{text} {'|'.join(map(str, param.type.choices))}"
    return f"{text} {param.type.name.upper()}"


def params(cmd):
    return [p for p in cmd.params if not getattr(p, "hidden", False)]


def global_options():
    leaves = []

    def walk(group, ctx):
        for _, _, cmd, sub_ctx in subcommands(group, ctx, include_deprecated=False):
            if isinstance(cmd, click.Group):
                walk(cmd, sub_ctx)
            else:
                leaves.append(cmd)

    walk(cli, click.Context(cli, info_name="cloudsmith"))
    counts = Counter(
        label(p) for c in leaves for p in params(c) if isinstance(p, click.Option)
    )
    return {opt for opt, n in counts.items() if n >= GLOBAL_SHARE * len(leaves)}


def option_lines(found, hidden):
    seen = {}
    for src, cmd in found:
        for param in params(cmd):
            text = label(param)
            if text not in hidden and src not in seen.get(text, []):
                seen.setdefault(text, []).append(src)
    lines = []
    for text, where in seen.items():
        if len(where) < len(found):
            shown = (
                ", ".join(where) if len(where) <= 4 else f"{len(where)} of {len(found)}"
            )
            text += f"  [{shown}]"
        lines.append(text)
    return sorted(lines, key=lambda t: (not t.startswith("<"), t.lstrip("-")))


def targets(spec):
    """Map each of today's command paths to its target path in tree.yaml."""
    found = {}

    def walk(nodes, prefix):
        for name, node in (nodes or {}).items():
            path = f"{prefix} {name}".strip()
            for replaced in node.get("replaces", []):
                found.setdefault(replaced, []).append(path)
            if node.get("status") == "exists":
                found.setdefault(path, []).append("unchanged")
            walk(node.get("commands"), path)

    walk(spec["commands"], "")
    return found


class Renderer:
    def __init__(self, show_options, hidden):
        self.show_options = show_options
        self.hidden = hidden
        self.totals = Counter()

    def branch(self, prefix, last):
        return prefix + ("└── " if last else "├── "), prefix + (
            "    " if last else "│   "
        )

    def options(self, opts, prefix, more_after):
        self.totals["options"] += len(opts)
        if not self.show_options:
            return
        for i, opt in enumerate(opts):
            end = i == len(opts) - 1 and not more_after
            print(self.branch(prefix, end)[0] + "· " + opt)

    # ------------------------------------------------------------ target tree

    def node(self, path, name, node, prefix, last):
        text = name
        if node.get("aliases"):
            text += f" ({', '.join(node['aliases'])})"
        if node.get("kind") == "alias":
            text += f" -> {node['target']}"
        if node.get("replaces"):
            text += f"  <- {', '.join(node['replaces'])}"
        text += MARKS.get(node.get("status"), "")
        head, child_prefix = self.branch(prefix, last)
        print(head + text)
        self.children(path, node, child_prefix)

    def children(self, path, node, prefix):
        kids = list((node.get("commands") or {}).items())
        if node.get("kind") == "noun":
            self.totals["nouns"] += 1
        elif node.get("kind") == "alias":
            self.totals["aliases"] += 1
        elif not kids:
            self.totals["commands"] += 1
            self.totals[node.get("status", "exists")] += 1
        if not kids and node.get("kind") != "alias":
            self.options(
                option_lines(sources(path, node), self.hidden), prefix, bool(kids)
            )
        for i, (name, child) in enumerate(kids):
            self.node(f"{path} {name}".strip(), name, child, prefix, i == len(kids) - 1)

    def target_totals(self):
        t = self.totals
        print(
            f"{t['nouns']} nouns, {t['commands']} commands, {t['aliases']} aliases, "
            f"{t['options']} options and arguments"
        )
        print(
            f"commands: {t['exists']} exist, {t['moves']} move, "
            f"{t['new']} new, {t['not-built']} not built"
        )

    # ----------------------------------------------------------- current tree

    def current(self, group, ctx, path, prefix, moves, collapse):
        kids = subcommands(group, ctx)
        if collapse and path and path[-1] in FORMAT_GROUPS:
            self.collapsed(kids, path, prefix, moves)
            return
        old = deprecated(group, ctx)
        for i, (name, aliases, cmd, sub_ctx) in enumerate(kids):
            last = i == len(kids) - 1
            if name in old:
                # Runs the command it forwards to, whose options are shown there.
                self.totals["deprecated"] += 1
                text = f"{name}  [deprecated]  -> {cmd.replacement_path()}"
                print(self.branch(prefix, last)[0] + text)
                continue
            self.current_node(
                name,
                aliases,
                cmd,
                sub_ctx,
                path + [name],
                prefix,
                last,
                moves,
                collapse,
            )

    def current_node(
        self, name, aliases, cmd, ctx, path, prefix, last, moves, collapse
    ):
        self.totals["aliases"] += len(aliases)
        text = name + (f" ({', '.join(aliases)})" if aliases else "")
        is_group = isinstance(cmd, click.Group)
        if not is_group:
            text += self.target(path, moves)
        head, child_prefix = self.branch(prefix, last)
        print(head + text)
        if is_group:
            self.totals["groups"] += 1
            self.current(cmd, ctx, path, child_prefix, moves, collapse)
        else:
            self.totals["commands"] += 1
            self.options(option_lines([(name, cmd)], self.hidden), child_prefix, False)

    def collapsed(self, kids, path, prefix, moves):
        """Render a group of format subcommands as one `<format>` branch."""
        fmts = [name for name, _, _, _ in kids]
        leaves = [
            (name, cmd) for name, _, cmd, _ in kids if not isinstance(cmd, click.Group)
        ]
        text = f"{FORMAT}  ({len(fmts)}: {', '.join(fmts)})"
        if leaves:
            text += self.target(path + [FORMAT], moves)
        head, prefix = self.branch(prefix, True)
        print(head + text)
        if leaves:
            self.totals["commands"] += len(leaves)
            self.options(option_lines(leaves, self.hidden), prefix, False)
            return
        verbs = {}
        for fmt, _, group, ctx in kids:
            self.totals["groups"] += 1
            for verb, _, cmd, _ in subcommands(group, ctx):
                verbs.setdefault(verb, []).append((fmt, cmd))
        for i, (verb, found) in enumerate(verbs.items()):
            last = i == len(verbs) - 1
            self.totals["commands"] += len(found)
            head, child_prefix = self.branch(prefix, last)
            print(head + verb + self.target(path + [FORMAT, verb], moves))
            self.options(option_lines(found, self.hidden), child_prefix, False)

    def target(self, path, moves):
        words = list(path)
        for i, word in enumerate(words):
            if i and words[i - 1] in FORMAT_GROUPS:
                words[i] = FORMAT
        found = moves.get(" ".join(path)) or moves.get(" ".join(words))
        if found is None:
            self.totals["unmapped"] += 1
            return "  -> ?"
        if found == ["unchanged"]:
            return "  (unchanged)"
        return "  -> " + ", ".join(t for t in found if t != "unchanged")

    def current_totals(self):
        t = self.totals
        print(
            f"{t['groups']} groups, {t['commands']} commands, {t['aliases']} aliases, "
            f"{t['options']} options and arguments"
        )
        print(f"deprecated paths that run another command: {t['deprecated']}")
        print(f"commands with no target in tree.yaml (-> ?): {t['unmapped']}")
        print(
            "Unambiguous prefixes of a command name also resolve (`list repo` runs "
            "`list repos`) and aren't shown."
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "path", nargs="*", help="show only this subtree, e.g. `package tag`"
    )
    parser.add_argument(
        "--current", action="store_true", help="render today's CLI, not the target"
    )
    parser.add_argument(
        "--collapse-formats",
        action="store_true",
        help="with --current, fold the per-format push and upstream commands",
    )
    parser.add_argument("--no-options", action="store_true", help="hide options")
    parser.add_argument(
        "--global-options",
        action="store_true",
        help="show options shared by most commands on every command",
    )
    args = parser.parse_args()

    spec = yaml.safe_load(SPEC.read_text())
    hidden = set() if args.global_options else global_options()
    renderer = Renderer(not args.no_options, hidden)
    title = " ".join(["cloudsmith", *args.path])

    if args.current:
        cmd, ctx = resolve(args.path)
        if cmd is None:
            sys.exit(f"no command `{title}`")
        print(title)
        moves = targets(spec)
        if isinstance(cmd, click.Group):
            renderer.current(cmd, ctx, args.path, "", moves, args.collapse_formats)
        else:
            renderer.current_node(
                args.path[-1], [], cmd, ctx, args.path, "", True, moves, False
            )
        print()
        renderer.current_totals()
    else:
        root: dict = {"kind": "command", "commands": spec["commands"]}
        for word in args.path:
            child = (root.get("commands") or {}).get(word)
            if child is None:
                sys.exit(f"no command `{title}` in {SPEC.name}")
            root = child
        print(title + MARKS.get(root.get("status"), ""))
        renderer.children(" ".join(args.path), root, "")
        print()
        renderer.target_totals()

    if hidden:
        names = sorted(h.split(",")[0].split()[0] for h in hidden)
        print(f"{len(names)} global options hidden (--global-options to show):")
        print("  " + " ".join(names))


if __name__ == "__main__":
    main()
