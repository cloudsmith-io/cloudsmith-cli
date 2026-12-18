import json
from unittest import mock

import click
import pytest

from ...commands.tags import tags_

API = "cloudsmith_cli.cli.commands.tags.api_get_package_tags"
TAG_API = "cloudsmith_cli.cli.commands.tags.api_tag_package"


@pytest.mark.parametrize(
    "tags,immutable,expected_rows",
    [
        ({"info": ["foo", "bar"], "version": ["1.0"]}, {"info": ["foo"]}, 3),
        (None, None, 0),
        ([], [], 0),
        (["foo", "bar"], ["foo"], 2),
        ({"info": ["foo"]}, None, 1),
        ({"info": ["foo"]}, [], 1),
    ],
)
def test_tags_list_handles_tag_shapes(runner, tags, immutable, expected_rows):
    with mock.patch(API, return_value=(tags, immutable)):
        result = runner.invoke(
            tags_, args=["list", "org/repo/pkg"], catch_exceptions=False
        )

    assert result.exit_code == 0, result.output
    suffix = "tag" if expected_rows == 1 else "tags"
    assert f"Results: {expected_rows} {suffix}" in result.output


def test_tags_add_handles_list_response(runner):
    with mock.patch(TAG_API, return_value=(["foo"], [])):
        result = runner.invoke(
            tags_, args=["add", "org/repo/pkg", "foo"], catch_exceptions=False
        )

    assert result.exit_code == 0, result.output
    assert "foo" in result.output
    assert "info" not in result.output
    assert result.output.count("Unknown") == 2
    assert "Results: 1 tag" in result.output


@pytest.mark.parametrize(
    "tags,immutable,expected",
    [
        (["foo"], {"info": ["foo"]}, [("foo", "Unknown", "Unknown")]),
        ({"info": ["foo"]}, ["foo"], [("foo", "info", "Unknown")]),
        ({"info": ["foo"]}, None, [("foo", "info", "Unknown")]),
        (
            {"info": ["foo"], "version": ["foo"]},
            {"info": ["foo"]},
            [("foo", "info", "Yes"), ("foo", "version", "No")],
        ),
    ],
)
def test_tags_only_match_immutable_names_within_a_known_type(
    runner, tags, immutable, expected
):
    with (
        mock.patch(API, return_value=(tags, immutable)),
        mock.patch(
            "cloudsmith_cli.cli.commands.tags.utils.pretty_print_table"
        ) as table,
    ):
        result = runner.invoke(
            tags_, args=["list", "org/repo/pkg"], catch_exceptions=False
        )

    assert result.exit_code == 0, result.output
    assert [
        tuple(map(click.unstyle, row)) for row in table.call_args.args[1]
    ] == expected


def test_tags_list_json_output_is_unchanged(runner):
    with mock.patch(API, return_value=([], None)):
        result = runner.invoke(
            tags_,
            args=["list", "org/repo/pkg", "-F", "json"],
            catch_exceptions=False,
        )

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["data"] == {"tags": [], "tags_immutable": None}
