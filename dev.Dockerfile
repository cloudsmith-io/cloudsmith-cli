FROM astral/uv:0.13.17-alpine3.23@sha256:8ce05ed4893952d67618c18ed633cee51c85418d5f2738d35f1cf4c7c5fc57ba AS build

WORKDIR /root/cloudsmith-cli

RUN apk add --no-cache binutils

ARG PYTHON_VERSION=3.14.10

# Install dependencies before copying the source, so the layer is reused until
# pyproject.toml or uv.lock change.
COPY pyproject.toml pyproject.toml
COPY uv.lock uv.lock
RUN uv sync --locked --no-dev --no-editable --group binary --extra all --python "${PYTHON_VERSION}" --no-install-project

COPY bin bin
COPY cloudsmith_cli cloudsmith_cli
COPY packaging packaging

ARG CLOUDSMITH_CLI_VERSION

# The build context has no .git, so setuptools-scm cannot read the tag.
RUN SETUPTOOLS_SCM_PRETEND_VERSION="${CLOUDSMITH_CLI_VERSION}" \
    uv sync --locked --no-dev --no-editable --group binary --extra all --python "${PYTHON_VERSION}"
RUN uv run --no-sync pyinstaller --clean --noconfirm packaging/pyinstaller/cloudsmith.spec

FROM alpine:3.25@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e

COPY --from=build /root/cloudsmith-cli/dist/cloudsmith /opt/cloudsmith

ARG CLOUDSMITH_CLI_VERSION
ARG VCS_REF

LABEL maintainer="support@cloudsmith.io" \
    org.opencontainers.image.title="Cloudsmith CLI" \
    org.opencontainers.image.description="Official Cloudsmith CLI" \
    org.opencontainers.image.vendor="Cloudsmith" \
    org.opencontainers.image.url="https://cloudsmith.com" \
    org.opencontainers.image.source="https://github.com/cloudsmith-io/cloudsmith-cli" \
    org.opencontainers.image.documentation="https://docs.cloudsmith.com/developer-tools/cli" \
    org.opencontainers.image.licenses="Apache-2.0" \
    org.opencontainers.image.version="${CLOUDSMITH_CLI_VERSION}" \
    org.opencontainers.image.revision="${VCS_REF}"

ENV PATH="/opt/cloudsmith:${PATH}"

RUN adduser -D -u 1000 cloudsmith
USER cloudsmith

ENTRYPOINT ["cloudsmith"]
