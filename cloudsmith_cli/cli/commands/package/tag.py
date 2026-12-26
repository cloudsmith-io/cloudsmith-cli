# Copyright 2026 Cloudsmith Ltd
"""CLI/Commands - `cloudsmith package tag`."""

from operator import itemgetter

import click

from ....core.api.packages import (
    get_package_tags as api_get_package_tags,
)
from ....core.api.packages import (
    tag_package as api_tag_package,
)
from ... import decorators, utils
from ...exceptions import handle_api_exceptions
from ...utils import maybe_spinner
from .noun import owner_repo_package_argument, package

tag = package.noun("tag", help="Manage the tags for a package in a repository.")

IMMUTABLE_HELP = (
    "If true, the tags created will be immutable (cannot be changed). In "
    "practice, this means the tags cannot be (easily) deleted. A repository "
    "admin can explicitly remove immutable tags."
)


def _parse_tags(tags):
    """Parse tags from CSV into a list."""
    return [x.strip() for x in (tags or "").split(",")]


def _print_tags(opts, all_tags, all_immutable_tags):
    """Print the tags for a package."""
    all_combined_tags = {"tags": all_tags, "tags_immutable": all_immutable_tags}

    if utils.maybe_print_as_json(opts, all_combined_tags):
        return

    # The API normally groups names by type. A flat list has no type
    # information, so it cannot identify an immutable (type, name) pair.
    typed = isinstance(all_tags, dict)
    if typed:
        groups = sorted(all_tags.items(), key=itemgetter(0))
    elif isinstance(all_tags, list):
        groups = [("Unknown", [str(tag_) for tag_ in all_tags])]
    else:
        groups = []

    headers = ["Tag", "Type", "Immutable"]

    rows = []
    for tag_type, tags in groups:
        for tag_ in sorted(tags):
            if typed and isinstance(all_immutable_tags, dict):
                immutable_tags = all_immutable_tags.get(tag_type) or []
                immutable = "Yes" if tag_ in immutable_tags else "No"
            else:
                immutable = "Unknown"
            rows.append(
                [
                    click.style(tag_, fg="cyan"),
                    click.style(tag_type, fg="yellow"),
                    click.style(immutable, fg="magenta"),
                ]
            )

    if rows:
        click.echo()
        utils.pretty_print_table(headers, rows)

    click.echo()

    num_results = len(rows)
    list_suffix = "tag%s" % ("s" if num_results != 1 else "")
    utils.pretty_print_list_info(num_results=num_results, suffix=list_suffix)


@tag.verb("list")
@owner_repo_package_argument
@click.pass_context
def list_tags(ctx, opts, owner_repo_package):
    """
    List tags for a package in a repository.

    This requires appropriate (read) permissions for the package.

    - OWNER/REPO/PACKAGE: Specify the OWNER namespace (i.e. user or org), the
    REPO name where the package is stored, and the PACKAGE identifier of the
    package itself. All separated by a slash.

      Example: 'your-org/awesome-repo/better-pkg'.

    Full CLI example:

      $ cloudsmith package tag list your-org/awesome-repo/better-pkg
    """
    owner, repo, package_ = owner_repo_package

    use_stderr = utils.should_use_stderr(opts)

    click.echo(
        f"Listing tags for the '{click.style(package_, bold=True)}' package ... ",
        nl=False,
        err=use_stderr,
    )

    context_msg = "Failed to list tags for the package!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        package_tags, package_tags_immutable = api_get_package_tags(
            owner=owner, repo=repo, identifier=package_
        )

    click.secho("OK", fg="green", err=use_stderr)

    _print_tags(opts, package_tags, package_tags_immutable)


@tag.verb("add")
@owner_repo_package_argument
@click.argument("tags", metavar="TAGS")
@click.option("--immutable", default=False, is_flag=True, help=IMMUTABLE_HELP)
@click.pass_context
def add_tags(ctx, opts, owner_repo_package, tags, immutable):
    """
    Add tags to a package in a repository.

    This requires appropriate (write) permissions for the package.

    - OWNER/REPO/PACKAGE: Specify the OWNER namespace (i.e. user or org), the
    REPO name where the package is stored, and the PACKAGE identifier of the
    package itself. All separated by a slash.

      Example: 'your-org/awesome-repo/better-pkg'.

    - TAGS: A comma-separated value list of the tags you want to add.

      Example: foo,bar

    Full CLI example:

      $ cloudsmith package tag add your-org/awesome-repo/better-pkg foo,bar
    """
    owner, repo, package_ = owner_repo_package
    tags = _parse_tags(tags)

    use_stderr = utils.should_use_stderr(opts)

    click.echo(
        "Adding '{tags}' tag{s} to the '{package}' package ... ".format(
            package=click.style(package_, bold=True),
            tags=click.style(", ".join(tags or [])),
            s="s" if len(tags) != 1 else "",
        ),
        nl=False,
        err=use_stderr,
    )

    context_msg = "Failed to add tags to package!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        package_tags, package_tags_immutable = api_tag_package(
            owner=owner,
            repo=repo,
            identifier=package_,
            data={"action": "add", "tags": tags, "is_immutable": immutable},
        )

    click.secho("OK", fg="green", err=use_stderr)

    _print_tags(opts, package_tags, package_tags_immutable)


@tag.verb("remove")
@owner_repo_package_argument
@click.argument("tags", metavar="[TAGS]", required=False)
@click.option(
    "--all",
    "remove_all",
    default=False,
    is_flag=True,
    help="Remove every tag that isn't immutable, instead of the TAGS given.",
)
@decorators.confirmation_option
@click.pass_context
def remove_tags(ctx, opts, owner_repo_package, tags, remove_all, yes):
    """
    Remove tags from a package in a repository.

    This requires appropriate (write) permissions for the package.

    - OWNER/REPO/PACKAGE: Specify the OWNER namespace (i.e. user or org), the
    REPO name where the package is stored, and the PACKAGE identifier of the
    package itself. All separated by a slash.

      Example: 'your-org/awesome-repo/better-pkg'.

    It asks you to confirm, unless you pass -y/--yes.

    - TAGS: A comma-separated value list of the tags you want to remove. Leave
    it out with --all, which removes every tag that isn't immutable.

      Example: foo,bar

    Full CLI examples:

      $ cloudsmith package tag remove your-org/awesome-repo/better-pkg foo,bar

      $ cloudsmith package tag remove your-org/awesome-repo/better-pkg --all
    """
    # `is None`, not falsiness: an empty TAGS ("") is given, and is sent as on
    # `tags remove`, where TAGS was required.
    if remove_all and tags is not None:
        raise click.UsageError("Give TAGS or --all, not both.", ctx=ctx)
    if not remove_all and tags is None:
        raise click.UsageError(
            "Give the TAGS to remove, or --all to remove every tag that isn't "
            "immutable.",
            ctx=ctx,
        )

    owner, repo, package_ = owner_repo_package
    use_stderr = utils.should_use_stderr(opts)

    if remove_all:
        what = "every tag that isn't immutable"
        message = (
            f"Clearing tags on the '{click.style(package_, bold=True)}' package ... "
        )
        context_msg = "Failed to clear tags on package!"
        data = {"action": "clear"}
    else:
        tags = _parse_tags(tags)
        what = f"the '{', '.join(tags)}' tag{'s' if len(tags) != 1 else ''}"
        message = "Removing '{tags}' tag{s} from the '{package}' package ... ".format(
            package=click.style(package_, bold=True),
            tags=click.style(", ".join(tags or [])),
            s="s" if len(tags) != 1 else "",
        )
        context_msg = "Failed to remove tags from package!"
        data = {"action": "remove", "tags": tags}

    prompt = (
        f"remove {what} from the {click.style(package_, bold=True)} package in "
        f"{click.style(owner, bold=True)}/{click.style(repo, bold=True)}"
    )
    if not utils.confirm_operation(prompt, assume_yes=yes, err=use_stderr):
        return

    click.echo(message, nl=False, err=use_stderr)

    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        package_tags, package_tags_immutable = api_tag_package(
            owner=owner, repo=repo, identifier=package_, data=data
        )

    click.secho("OK", fg="green", err=use_stderr)

    _print_tags(opts, package_tags, package_tags_immutable)


@tag.verb("update")
@owner_repo_package_argument
@click.argument("tags", metavar="TAGS")
@click.option("--immutable", default=False, is_flag=True, help=IMMUTABLE_HELP)
@decorators.confirmation_option
@click.pass_context
def update_tags(ctx, opts, owner_repo_package, tags, immutable, yes):
    """
    Replace all existing (non-immutable) tags on a package in a repository.

    It asks you to confirm, unless you pass -y/--yes.

    This requires appropriate (write) permissions for the package.

    - OWNER/REPO/PACKAGE: Specify the OWNER namespace (i.e. user or org), the
    REPO name where the package is stored, and the PACKAGE identifier of the
    package itself. All separated by a slash.

      Example: 'your-org/awesome-repo/better-pkg'.

    - TAGS: A comma-separated value list of the tags you want to replace existing with.

      Example: foo,bar

    Full CLI example:

      $ cloudsmith package tag update your-org/awesome-repo/better-pkg foo,bar
    """
    owner, repo, package_ = owner_repo_package
    tags = _parse_tags(tags)

    use_stderr = utils.should_use_stderr(opts)

    prompt = (
        f"replace the tags of the {click.style(package_, bold=True)} package in "
        f"{click.style(owner, bold=True)}/{click.style(repo, bold=True)} with "
        f"'{', '.join(tags)}'"
    )
    if not utils.confirm_operation(prompt, assume_yes=yes, err=use_stderr):
        return

    click.echo(
        "Replacing existing with '{tags}' tag{s} on the '{package}' package ... ".format(
            package=click.style(package_, bold=True),
            tags=click.style(", ".join(tags or [])),
            s="s" if len(tags) != 1 else "",
        ),
        nl=False,
        err=use_stderr,
    )

    context_msg = "Failed to replace tags on package!"
    with (
        handle_api_exceptions(ctx, opts=opts, context_msg=context_msg),
        maybe_spinner(opts),
    ):
        package_tags, package_tags_immutable = api_tag_package(
            owner=owner,
            repo=repo,
            identifier=package_,
            data={"action": "replace", "tags": tags, "is_immutable": immutable},
        )

    click.secho("OK", fg="green", err=use_stderr)

    _print_tags(opts, package_tags, package_tags_immutable)
