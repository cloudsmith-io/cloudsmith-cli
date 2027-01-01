# Copyright 2026 Cloudsmith Ltd
"""CLI - Wait for a package to synchronise, and resynchronise it.

`push`, `package copy`, `package move` and `package resynchronize` share
these, so they live apart from the commands: a command that needs them
doesn't load `push`.
"""

import json
import time
from datetime import UTC, datetime

import click

from ..core.api.packages import get_package_status
from ..core.api.packages import resync_package as api_resync_package
from . import utils
from .exceptions import handle_api_exceptions
from .utils import maybe_spinner


def wait_for_package_sync(
    ctx, opts, owner, repo, slug, wait_interval, skip_errors, attempts=3
):
    """Wait for a package to synchronise (or fail)."""
    # pylint: disable=too-many-locals
    use_stderr = utils.should_use_stderr(opts)

    attempts -= 1
    click.echo(err=use_stderr)
    label = f"Synchronising {click.style(slug, fg='green')}:"

    status_str = "Waiting"
    stage_str = None

    def display_status(current):
        """Display current sync status."""
        # pylint: disable=unused-argument
        if not stage_str or "Unknown" in stage_str:
            return status_str
        return click.style(
            f"{status_str} / {stage_str}",
            fg="cyan",
        )

    start = datetime.now(tz=UTC)
    context_msg = "Failed to synchronise file!"
    with handle_api_exceptions(
        ctx, opts=opts, context_msg=context_msg, reraise_on_error=skip_errors
    ):
        left = 100
        last_progress = 0
        total_wait_interval = max(1.0, wait_interval)
        first = True

        if use_stderr:
            # When using stderr for logs, avoid an interactive progress bar and just poll for status.
            while True:
                res = get_package_status(owner, repo, slug)
                ok, failed, _, status_str, stage_str, reason = res
                if ok or failed:
                    break

                # Sleep if we are going to loop again
                if not first:
                    time.sleep(total_wait_interval)
                    total_wait_interval = min(
                        300.0, total_wait_interval + wait_interval
                    )
                first = False

        else:
            with click.progressbar(
                length=left,
                label=label,
                fill_char=click.style("#", fg="green"),
                empty_char=click.style("-", fg="red"),
                item_show_func=display_status,
            ) as pb:
                while True:
                    res = get_package_status(owner, repo, slug)
                    ok, failed, progress, status_str, stage_str, reason = res
                    # The API can leave out the progress of a package. Keep the
                    # last one, so that the bar does not move back.
                    progress = max(1, last_progress, progress or 0)
                    delta = progress - last_progress
                    pb.update(delta)
                    if delta > 0:
                        last_progress = progress
                        left -= delta
                    if ok or failed:
                        break
                    if first:
                        first = False
                    else:
                        # Sleep, but only after the first status call
                        time.sleep(total_wait_interval)
                        total_wait_interval = min(
                            300.0, total_wait_interval + wait_interval
                        )

                if left > 0:
                    pb.update(left)

    end = datetime.now(tz=UTC)
    seconds = (end - start).total_seconds()

    click.echo(err=use_stderr)

    if ok:
        click.secho(
            f"Package synchronised successfully in {click.style(str(seconds), bold=True)} second(s)!",
            fg="green",
            err=use_stderr,
        )
        return

    click.secho(
        "Package failed to synchronise in {seconds} during stage: {stage}".format(
            seconds=click.style(str(seconds), bold=True),
            stage=click.style(stage_str or "Unknown", fg="yellow"),
        ),
        fg="red",
        err=use_stderr,
    )

    if reason:
        click.secho(
            f"Reason given: {click.style(reason, fg='yellow')}",
            fg="red",
            err=use_stderr,
        )

        # pylint: disable=fixme
        # FIXME: The API should communicate "no retry" fails
        if "package should be deleted" in reason and attempts > 1:
            click.secho(
                "This is not recoverable, so stopping further attempts!",
                fg="red",
                err=use_stderr,
            )
            click.echo(err=use_stderr)
            attempts = 0

    if attempts + 1 > 0:
        # Show attempts upto and including zero attempts left
        click.secho(
            "Attempts left: {left} ({action})".format(
                left=click.style(str(attempts), bold=True),
                action="trying again" if attempts > 0 else "giving up",
            ),
            err=use_stderr,
        )
        click.echo(err=use_stderr)

    if attempts > 0:
        resync_package(
            ctx=ctx,
            opts=opts,
            owner=owner,
            repo=repo,
            slug=slug,
            skip_errors=skip_errors,
        )

        wait_for_package_sync(
            ctx=ctx,
            opts=opts,
            owner=owner,
            repo=repo,
            slug=slug,
            wait_interval=wait_interval,
            skip_errors=skip_errors,
            attempts=attempts,
        )
    else:
        if use_stderr:
            # In JSON output mode the human-readable text above went to
            # stderr, so stdout still needs a machine-readable envelope.
            # Mirror the shape produced by ``handle_api_exceptions`` so a
            # sync failure is parseable the same way as an API failure.
            error_data = {
                "detail": reason or "Package failed to synchronise.",
                "help": {
                    "context": context_msg,
                    "hint": None,
                },
                "meta": {
                    "status": status_str,
                    "stage": stage_str or "Unknown",
                    "seconds": seconds,
                },
            }

            metadata_context = getattr(opts, "push_metadata_info", None)
            if metadata_context is not None:
                error_data["metadata_attachment"] = metadata_context

            click.echo(
                json.dumps(
                    error_data, indent=4 if opts.output == "pretty_json" else None
                )
            )

        ctx.exit(1)


def resync_package(ctx, opts, owner, repo, slug, skip_errors):
    """Resynchronise a package."""
    use_stderr = utils.should_use_stderr(opts)
    click.echo(
        f"Resynchonising the {click.style(slug, bold=True)} package ... ",
        nl=False,
        err=use_stderr,
    )

    context_msg = "Failed to resynchronise package!"
    with (
        handle_api_exceptions(
            ctx, opts=opts, context_msg=context_msg, reraise_on_error=skip_errors
        ),
        maybe_spinner(opts),
    ):
        api_resync_package(owner=owner, repo=repo, identifier=slug)

    click.secho("OK", fg="green", err=use_stderr)
