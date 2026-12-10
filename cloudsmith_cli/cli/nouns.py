"""CLI - Nouns and verbs for `cloudsmith <noun> <verb>` commands.

A noun is the group for one kind of resource, and its commands are verbs
from the closed set in `VERBS` (Design Principle 14). A noun can also nest
another noun, for data that only describes its parent (`package tag`):

    widget = nouns.noun("widget", aliases=["wdg"], help="Manage widgets.")

    @widget.verb("list")
    @click.argument("owner_repo")
    @click.pass_context
    def list_widgets(ctx, opts, owner_repo):
        ...

`verb` adds the config, output and API options that most commands declare
by hand today.

When a command moves, its old path stays where it's registered today, as a
deprecated alias of the command that replaces it:

    # in the module of today's `cloudsmith list widgets`
    nouns.deprecated_alias(
        list_, "widgets", list_widgets, use="widget list", since="1.33.0"
    )

See docs/command-tree for the target tree.
"""

import click

from . import command, decorators, deprecation
from .commands.main import main
from .feature_gate import gate
from .usage_capture import TrackedCommand

#: Deprecated command paths are removed in this release (``MAJOR.MINOR``).
REMOVAL_GATE = ".".join(deprecation.REMOVAL_VERSION.split(".")[:2])

#: The verbs that a noun can have. Provisional until the CLI Writing
#: Guidelines publish the canonical set (`cloudsmith help verbs`).
VERBS = frozenset(
    {
        "add",
        "copy",
        "create",
        "delete",
        "describe",
        "download",
        "install",
        "list",
        "login",
        "logout",
        "move",
        "quarantine",
        "regenerate",
        "remove",
        "replace",
        "resynchronize",
        "rotate",
        "status",
        "uninstall",
        "unquarantine",
        "update",
        "upload",
        "verify",
        "view",
        "wait",
    }
)


class NounGroup(command.AliasGroup):  # pylint: disable=too-many-ancestors
    """The group of verbs, and nested nouns, for one kind of resource."""

    def verb(
        self, name, *, aliases=(), api=True, paginated=False, options=(), **kwargs
    ):
        """Register the decorated function as the verb `name` of this noun.

        Adds the shared config and output options and, unless `api` is False,
        the API auth options and the API client set-up. With `paginated`, it
        also adds `--page`, `--page-size` and `--page-all`, and the function
        takes `page`, `page_size` and `page_all`. `options` are more shared
        option decorators (`decorators.common_package_action_options`), applied
        in order between the output options and the API ones, where commands
        stack them today.
        """
        if name not in VERBS:
            raise ValueError(
                f"`{name}` isn't a verb a noun can have. "
                f"Use one of: {', '.join(sorted(VERBS))}."
            )

        def decorator(f):
            if api:
                f = decorators.initialise_api(f)
                f = decorators.common_api_auth_options(f)
            for option in reversed(options):
                f = option(f)
            if paginated:
                f = decorators.common_cli_list_options(f)
            f = decorators.common_cli_output_options(f)
            f = decorators.common_cli_config_options(f)
            return self.command(name=name, aliases=list(aliases), **kwargs)(f)

        return decorator

    def noun(self, name, *, help, aliases=()):  # pylint: disable=redefined-builtin
        """Add the nested noun `name`, such as `tag` under `package`."""
        return _add_noun(self, name, help=help, aliases=aliases)


def _add_noun(parent, name, *, help, aliases):  # pylint: disable=redefined-builtin
    def noun_():
        pass

    return parent.group(name=name, cls=NounGroup, aliases=list(aliases), help=help)(
        noun_
    )


def noun(name, *, help, aliases=()):  # pylint: disable=redefined-builtin
    """Add the top-level noun `name` to the CLI and return its group.

    Add `name` and `aliases` to `registry.LAZY_COMMANDS` and `LAZY_ALIASES`
    too, so the CLI can find the noun without importing its module.
    """
    return _add_noun(main, name, help=help, aliases=aliases)


class DeprecatedCommand(TrackedCommand):
    """A deprecated command path that runs the command which replaces it.

    It shares the replacement's parameters and callback, so both paths take
    the same options and do the same thing. It's hidden from help and shell
    completion, warns when it runs, and is gated off from `REMOVAL_GATE`.
    `use` is the replacement's path, such as "widget list", and `since` the
    release that deprecated this path. `preset` maps parameter names of the
    replacement to the values that this path always gives them, for an old
    command that's the new one with an option set (`--all`).
    """

    def __init__(self, name, replacement, *, use, since, preset=None):
        self.preset = dict(preset or {})
        unknown = set(self.preset) - {p.name for p in replacement.params}
        if unknown:
            raise ValueError(f"`{use}` has no parameters {sorted(unknown)}")
        super().__init__(
            name,
            context_settings=replacement.context_settings,
            callback=replacement.callback,
            params=[p for p in replacement.params if p.name not in self.preset],
            help=replacement.help,
            epilog=replacement.epilog,
            short_help=replacement.short_help,
            options_metavar=replacement.options_metavar,
            add_help_option=replacement.add_help_option,
            no_args_is_help=replacement.no_args_is_help,
            hidden=True,
        )
        self.replacement = replacement
        self.use = use
        self.since = since

    def invoke(self, ctx):
        # Options are parsed by now, so JSON output silences the warning.
        deprecation.warn_message(
            f"`cloudsmith {command_path(ctx)}`",
            f"`cloudsmith {self.replacement_path()}`",
            ctx=ctx,
        )
        ctx.params.update(self.preset)
        return super().invoke(ctx)

    def replacement_path(self):
        """Return the replacement's path with the preset options, as typed."""
        args = [self.use]
        for param in self.replacement.params:
            value = self.preset.get(param.name)
            # A preset argument, or None, takes something away: nothing to show.
            if not isinstance(param, click.Option) or value is None:
                continue
            if not param.is_flag:
                args.extend([param.opts[0], str(value)])
            elif value:
                args.append(param.opts[0])
        return " ".join(args)


def command_path(ctx):
    """Return the command names from the root to `ctx`, with aliases resolved."""
    names = []
    while ctx is not None and ctx.parent is not None:
        names.append(ctx.command.name)
        ctx = ctx.parent
    return " ".join(reversed(names))


def deprecated_alias(group, name, replacement, *, use, since, preset=None):
    """Keep `name` in `group` as a deprecated path that runs `replacement`.

    Call it where the old command was registered, in place of the command
    that moved. The alias goes away in the `REMOVAL_GATE` release. See
    `DeprecatedCommand` for `preset`.
    """
    alias = gate(until=REMOVAL_GATE)(
        DeprecatedCommand(name, replacement, use=use, since=since, preset=preset)
    )
    group.add_command(alias)
    return alias
