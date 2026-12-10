"""Tests for declaring nouns and verbs."""

import click
import pytest
from click.testing import CliRunner

from cloudsmith_cli.cli import nouns


@pytest.fixture()
def widget():
    @click.group(cls=nouns.NounGroup)
    def widget_():
        pass

    return widget_


def option_names(cmd):
    return {opt for param in cmd.params for opt in param.opts}


def test_verb_outside_the_verb_set_is_rejected(widget):
    with pytest.raises(ValueError, match="`get` isn't a verb"):
        widget.verb("get")


def test_verb_adds_the_shared_and_api_options(widget):
    @widget.verb("list")
    @click.pass_context
    def list_widgets(ctx, opts):  # pylint: disable=unused-argument
        pass

    assert {"--config-file", "--output-format", "--api-key"} <= option_names(
        list_widgets
    )


def test_verb_without_the_api_leaves_out_the_api_options(widget):
    @widget.verb("view", api=False)
    @click.pass_context
    def view_widget(ctx, opts):  # pylint: disable=unused-argument
        pass

    names = option_names(view_widget)
    assert "--output-format" in names and "--api-key" not in names


def test_paginated_verb_adds_the_page_options(widget):
    seen = {}

    @widget.verb("list", api=False, paginated=True)
    @click.pass_context
    def list_widgets(ctx, opts, page, page_size, page_all):  # pylint: disable=unused-argument
        seen.update(page=page, page_size=page_size, page_all=page_all)

    result = CliRunner().invoke(widget, ["list", "--page", "2", "-l", "5"])

    assert result.exit_code == 0, result.output
    assert {"--page", "--page-size", "--page-all"} <= option_names(list_widgets)
    assert seen == {"page": 2, "page_size": 5, "page_all": False}


def test_verb_applies_extra_options_between_output_and_api(widget):
    order = []

    def marker(label):
        def option(f):
            def wrapper(*args, **kwargs):
                order.append(label)
                return f(*args, **kwargs)

            wrapper.__click_params__ = getattr(f, "__click_params__", [])
            return wrapper

        return option

    @widget.verb("list", api=False, options=[marker("first"), marker("second")])
    @click.pass_context
    def list_widgets(ctx, opts):  # pylint: disable=unused-argument
        order.append("command")

    result = CliRunner().invoke(widget, ["list", "-F", "json"])

    assert result.exit_code == 0, result.output
    assert order == ["first", "second", "command"]
    assert "--output-format" in option_names(list_widgets)


def test_verb_is_not_paginated_by_default(widget):
    @widget.verb("view", api=False)
    @click.pass_context
    def view_widget(ctx, opts):  # pylint: disable=unused-argument
        pass

    assert "--page" not in option_names(view_widget)


def test_verb_runs_with_its_options_and_aliases(widget):
    seen = {}

    @widget.verb("list", aliases=["ls"], api=False)
    @click.argument("name")
    @click.pass_context
    def list_widgets(ctx, opts, name):  # pylint: disable=unused-argument
        seen["name"] = name
        seen["output"] = opts.output

    result = CliRunner().invoke(widget, ["ls", "acme", "-F", "json"])

    assert result.exit_code == 0, result.output
    assert seen == {"name": "acme", "output": "json"}


def test_nested_noun_has_its_own_verbs(widget):
    part = widget.noun("part", aliases=["p"], help="Manage parts.")

    @part.verb("add", api=False)
    @click.pass_context
    def add_part(ctx, opts):  # pylint: disable=unused-argument
        click.echo("added")

    result = CliRunner().invoke(widget, ["p", "add"])

    assert isinstance(part, nouns.NounGroup)
    assert result.exit_code == 0, result.output
    assert result.stdout == "added\n"


def test_verbs_are_lowercase_words():
    assert all(verb.isalpha() and verb.islower() for verb in nouns.VERBS)
