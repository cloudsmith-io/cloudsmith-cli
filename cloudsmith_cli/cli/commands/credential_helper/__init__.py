# Copyright 2026 Cloudsmith Ltd
"""
Credential helper commands for Cloudsmith.

This module provides credential helper commands for package managers
that follow their respective credential helper protocols.
"""

import click

from ...usage_capture import TrackedGroup
from ..main import main
from .cargo import cargo as cargo_cmd
from .docker import docker as docker_cmd
from .generic import generic as generic_cmd
from .manage import install_cmd, list_cmd, uninstall_cmd
from .nuget import nuget as nuget_cmd
from .pnpm import pnpm as pnpm_cmd
from .terraform import terraform as terraform_cmd


@click.group(cls=TrackedGroup)
def credential_helper():
    """
    Credential helpers for package managers.

    These commands provide credentials for package managers. Use ``install``
    to set up a helper and configure the package manager automatically, and
    ``list`` to see every helper and whether it is installed.

    \b
    Helpers: cargo, docker, gradle, maven, nuget, pnpm, sbt, terraform, yarn.

    Docker, pnpm, cargo, NuGet and Terraform call the runtime command of the same
    name, which you can also run directly for debugging. Maven, Gradle, sbt
    and Yarn load a Cloudsmith extension or plugin that gets credentials from
    ``generic``, so they have no runtime command of their own.

    Examples:

    \b
        # Install Docker credential helper
        $ cloudsmith credential-helper install docker
    \b
        # Install pnpm credential helper
        $ cloudsmith credential-helper install pnpm
    \b
        # Install cargo credential helper
        $ cloudsmith credential-helper install cargo
    \b
        # Install NuGet credential provider
        $ cloudsmith credential-helper install nuget
    \b
        # Install the Maven extension (also: gradle, sbt)
        $ cloudsmith credential-helper install maven
    \b
        # Install the Yarn plugin
        $ cloudsmith credential-helper install yarn
    \b
        # List the helpers and their installation status
        $ cloudsmith credential-helper list
    \b
        # Test Docker credential helper directly
        $ echo "docker.cloudsmith.io" | cloudsmith credential-helper docker
    \b
        # Test pnpm credential helper directly
        $ cloudsmith credential-helper pnpm npm.cloudsmith.io
    """


credential_helper.add_command(pnpm_cmd, name="pnpm")
credential_helper.add_command(docker_cmd, name="docker")
credential_helper.add_command(generic_cmd, name="generic")
credential_helper.add_command(install_cmd, name="install")
credential_helper.add_command(uninstall_cmd, name="uninstall")
credential_helper.add_command(list_cmd, name="list")
credential_helper.add_command(cargo_cmd, name="cargo")
credential_helper.add_command(terraform_cmd, name="terraform")
credential_helper.add_command(nuget_cmd, name="nuget")

main.add_command(credential_helper, name="credential-helper")
