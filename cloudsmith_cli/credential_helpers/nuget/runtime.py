# Copyright 2026 Cloudsmith Ltd
"""
NuGet credential provider runtime.

Transport-light protocol logic for NuGet credential providers.  This module is
intentionally free of Click/sys imports so it can be unit-tested without
invoking the CLI machinery.

NuGet (``dotnet``, MSBuild and Visual Studio) runs the plugin with
``-Plugin`` and speaks the cross-platform authentication plugin protocol: a
bidirectional conversation of newline-delimited JSON messages on stdin/stdout
that opens with a symmetric handshake, where each side sends a ``Handshake``
request and answers the other's.

See:
    https://learn.microsoft.com/en-us/nuget/reference/extensibility/nuget-cross-platform-plugins
"""

import collections
import json
import logging
import queue
import re
import threading
import time
import uuid
from urllib.parse import urlsplit

from ..backends import BackendKind
from ..common import (
    REFUSAL_MESSAGE,
    extract_hostname,
    is_cloudsmith_domain,
    is_standard_cloudsmith_domain,
)

logger = logging.getLogger(__name__)

#: Plugin protocol version spoken; authentication needs at least 2.0.0.
PROTOCOL_VERSION = "2.0.0"
MINIMUM_PROTOCOL_VERSION = "2.0.0"

#: The request timeout in seconds until NuGet sends ``Initialize``.
DEFAULT_REQUEST_TIMEOUT = 5.0

#: A .NET TimeSpan in the constant format, ``[d.]hh:mm:ss[.fffffff]``.
_TIMESPAN = re.compile(r"(?:(\d+)\.)?(\d+):(\d+):(\d+(?:\.\d+)?)")

_END_OF_INPUT = object()

# NuGet's SecurePluginCredentialProvider maps Error to ProviderNotApplicable.
# NotFound means UserCanceled and causes a warning on non-interactive restores.
_NOT_APPLICABLE = {"ResponseCode": "Error", "Message": "Not a Cloudsmith NuGet feed."}
_NO_CREDENTIAL = {"ResponseCode": "Error", "Message": REFUSAL_MESSAGE}

USAGE_MESSAGE = (
    "This is the Cloudsmith NuGet credential provider. NuGet runs it with "
    "-Plugin once it is installed with `cloudsmith credential-helper install nuget`."
)


def is_plugin_mode(args) -> bool:
    """Return True when NuGet asked for the plugin protocol (``-Plugin``)."""
    return any(arg.lstrip("-/").lower() == "plugin" for arg in args)


def _feed_host(uri) -> str | None:
    """Return the host of an ``https`` feed URI, or None for any other URI."""
    if not isinstance(uri, str) or "\\" in uri:
        return None
    try:
        parts = urlsplit(uri)
        # urlsplit validates the port only when it is accessed.
        _ = parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or any(c.isspace() for c in parts.netloc):
        return None
    return parts.hostname or None


def is_supported_source(
    uri,
    credential=None,
    api_host=None,
    workspace=None,
    domains=frozenset(),
    discover=True,
) -> bool:
    """Return True when *uri* is a Cloudsmith NuGet feed.

    Standard ``*.cloudsmith.io``/``*.cloudsmith.com`` hosts always match.
    Other hosts match when the Workspace lists them as NuGet domains (looked
    up via the Cloudsmith API and cached, with the SDK as the caller configured
    it).  Only ``https`` feeds match, so the API key is never sent in clear
    text.  The host comes from the URI's authority, so a query or fragment
    cannot name a Cloudsmith host.  A backslash is refused because .NET reads
    it as a path separator.  The hosts in *domains* always match.  When
    *discover* is False, no other custom domain matches and the API is not
    called.
    """
    hostname = _feed_host(uri)
    if hostname is None:
        return False
    if hostname in domains:
        return True
    if not discover:
        return is_standard_cloudsmith_domain(hostname)

    return is_cloudsmith_domain(
        hostname,
        credential=credential,
        api_host=api_host,
        backend_kind=BackendKind.NUGET,
        org=workspace,
        configure_api=False,
    )


def _parse_version(value) -> tuple[int, ...] | None:
    """Parse a ``major.minor.patch`` SemVer string, ignoring any suffix."""
    if not isinstance(value, str):
        return None
    core = value.split("-", 1)[0].split("+", 1)[0]
    try:
        return tuple(int(part) for part in core.split("."))
    except ValueError:
        return None


def parse_timespan(value) -> float | None:
    """Return the seconds in a .NET TimeSpan string such as ``00:00:05``, or None."""
    match = _TIMESPAN.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        return None
    days, hours, minutes, seconds = match.groups()
    return ((int(days or 0) * 24 + int(hours)) * 60 + int(minutes)) * 60 + float(
        seconds
    )


def negotiate_version(payload) -> str | None:
    """Return the protocol version for a Handshake request, or None if incompatible."""
    if not isinstance(payload, dict):
        return None
    theirs = _parse_version(payload.get("ProtocolVersion"))
    their_minimum = _parse_version(payload.get("MinimumProtocolVersion"))
    if theirs is None or their_minimum is None:
        return None
    ours = tuple(int(part) for part in PROTOCOL_VERSION.split("."))
    if not their_minimum <= ours <= theirs:
        return None
    return PROTOCOL_VERSION


def _is_cancel(message, request_id) -> bool:
    """Return True when *message* cancels the request *request_id*."""
    return (
        isinstance(message, dict)
        and message.get("Type") == "Cancel"
        and message.get("RequestId") == request_id
    )


def _ends_session(message) -> bool:
    """Return True for input that ends the session: Close, end of input or an error."""
    if message is _END_OF_INPUT or isinstance(message, Exception):
        return True
    return (
        isinstance(message, dict)
        and message.get("Type") == "Request"
        and message.get("Method") == "Close"
        and bool(message.get("RequestId"))
    )


class _Answer:
    """A worker's answer to one request. It stays a Fault if the request fails."""

    def __init__(self):
        self.message_type = "Fault"
        self.payload = {"Message": "The plugin could not answer the request."}


class PluginSession:
    """One NuGet plugin conversation over newline-delimited JSON streams."""

    def __init__(
        self,
        stdin,
        stdout,
        credential=None,
        api_host=None,
        workspace=None,
        refresh_credential=None,
        domains=(),
        discover=True,
    ):
        self.stdin = stdin
        self.stdout = stdout
        self.credential = credential
        self.api_host = api_host
        self.workspace = workspace
        self.refresh_credential = refresh_credential
        self.domains = frozenset(extract_hostname(domain) for domain in domains)
        self.discover = discover
        self.refused = False
        self.request_timeout = DEFAULT_REQUEST_TIMEOUT
        self._handshake_id = str(uuid.uuid4())
        self._inbox = queue.Queue()
        self._backlog = collections.deque()
        # One request runs at a time, also after a Cancel.
        self._request_lock = threading.Lock()

    def _send(self, request_id, message_type, method, payload=None) -> None:
        """Write one message and flush it; NuGet reads line by line."""
        message = {"RequestId": request_id, "Type": message_type, "Method": method}
        if payload is not None:
            message["Payload"] = payload
        self.stdout.write(json.dumps(message) + "\n")
        self.stdout.flush()

    @staticmethod
    def _handle_handshake(payload) -> dict:
        version = negotiate_version(payload)
        if version is None:
            return {"ResponseCode": "Error"}
        return {"ResponseCode": "Success", "ProtocolVersion": version}

    @staticmethod
    def _handle_operation_claims(payload) -> dict:
        # An authentication plugin is queried with no package source; a query
        # for a specific source asks about package download, which this
        # plugin does not offer.
        payload = payload if isinstance(payload, dict) else {}
        if payload.get("PackageSourceRepository") or payload.get("ServiceIndex"):
            return {"Claims": []}
        return {"Claims": ["Authentication"]}

    def _handle_initialize(self, payload) -> dict:
        payload = payload if isinstance(payload, dict) else {}
        request_timeout = parse_timespan(payload.get("RequestTimeout"))
        if request_timeout:
            self.request_timeout = request_timeout
        return {"ResponseCode": "Success"}

    def _handle_get_credentials(self, payload) -> dict:
        payload = payload if isinstance(payload, dict) else {}
        uri = payload.get("Uri")
        # A URI that is not https never matches. Without discovery or a
        # Workspace, the host check needs no credential. So the feed of another
        # provider does not wait for a credential.
        if _feed_host(uri) is None or (
            not (self.discover and self.workspace)
            and not is_supported_source(uri, domains=self.domains, discover=False)
        ):
            return _NOT_APPLICABLE
        if self.refresh_credential and (
            payload.get("IsRetry") or self.credential is None
        ):
            # The first request resolves a credential that the caller did not give.
            # NuGet retries after the feed rejected the last credential, which
            # can have expired since the plugin started.
            self.credential = self.refresh_credential(
                # A plugin must not prompt unless NuGet allows it.
                non_interactive=payload.get("IsNonInteractive") is not False
            )
        # A failed custom-domain lookup matches no host, so NuGet tries
        # its other credential sources.
        if not is_supported_source(
            uri,
            credential=self.credential,
            api_host=self.api_host,
            workspace=self.workspace,
            domains=self.domains,
            discover=self.discover,
        ):
            return _NOT_APPLICABLE

        if not self.credential or not self.credential.api_key:
            return _NO_CREDENTIAL

        return {
            "ResponseCode": "Success",
            "Username": "token",
            "Password": self.credential.api_key,
            "AuthenticationTypes": ["Basic"],
        }

    def handle_request(self, method, payload) -> dict | None:
        """Return the response payload for a request, or None for a fault."""
        if method == "Handshake":
            return self._handle_handshake(payload)
        if method == "GetOperationClaims":
            return self._handle_operation_claims(payload)
        if method == "GetAuthenticationCredentials":
            return self._handle_get_credentials(payload)
        if method == "Initialize":
            return self._handle_initialize(payload)
        if method in (
            "SetLogLevel",
            "SetCredentials",
            "MonitorNuGetProcessExit",
        ):
            # Nothing to configure: credentials come from the CLI's own
            # provider chain.
            return {"ResponseCode": "Success"}
        return None

    def _work(self, answer, method, payload) -> None:
        """Answer one request in a daemon thread, which cannot delay the exit."""
        try:
            with self._request_lock:
                answer.payload = self.handle_request(method, payload)
                answer.message_type = "Response"
        except Exception as exc:
            # At the worker boundary, report the Fault in-band. A traceback
            # from threading.excepthook could put credentials in the build log.
            logger.debug("NuGet request failed: %s", type(exc).__name__)
        finally:
            self._inbox.put(answer)

    def _answer_with_progress(self, request_id, method, payload) -> None:
        """Answer a request from a worker thread, with Progress before each deadline.

        A Cancel for the request ends the wait. Other messages wait in the backlog.
        Close, end of input or a stdin error ends the session at once.
        """
        if any(_is_cancel(item, request_id) for item in self._backlog):
            self._send(request_id, "Cancel", method)
            return
        answer = _Answer()
        threading.Thread(
            target=self._work, args=(answer, method, payload), daemon=True
        ).start()
        interval = self.request_timeout / 2
        progress_due = time.monotonic() + interval
        while True:
            try:
                item = self._inbox.get(
                    timeout=max(0.0, progress_due - time.monotonic())
                )
            except queue.Empty:
                self._send(request_id, "Progress", method, {})
                progress_due = time.monotonic() + interval
                continue
            if item is answer:
                # A cancelled request must not affect the session's exit code.
                if answer.payload is _NO_CREDENTIAL:
                    self.refused = True
                self._send(request_id, answer.message_type, method, answer.payload)
                return
            if _is_cancel(item, request_id):
                self._send(request_id, "Cancel", method)
                return
            if _ends_session(item):
                # NuGet has gone, so the session ends before the backlog.
                self._backlog.appendleft(item)
                return
            self._backlog.append(item)

    def _read_messages(self) -> None:
        """Queue each stdin message, then the end of input, for the main thread."""
        try:
            for line in self.stdin:
                line = line.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                    self._inbox.put(message)
                    if _ends_session(message):
                        return
                except ValueError as exc:
                    logger.debug("Ignoring malformed NuGet message: %s", exc)
        except (OSError, ValueError) as exc:
            self._inbox.put(exc)
        self._inbox.put(_END_OF_INPUT)

    def _next_message(self):
        """Return the next message, or raise the error that ended stdin."""
        message = self._backlog.popleft() if self._backlog else self._inbox.get()
        if isinstance(message, Exception):
            raise message
        return message

    def _dispatch(self, message) -> bool:
        """Handle one decoded message; return False when the session ends."""
        if not isinstance(message, dict):
            return True

        request_id = message.get("RequestId")
        message_type = message.get("Type")
        method = message.get("Method")

        if message_type == "Response":
            if request_id == self._handshake_id:
                payload = message.get("Payload")
                code = (
                    payload.get("ResponseCode") if isinstance(payload, dict) else None
                )
                if code != "Success":
                    logger.debug("NuGet rejected the plugin handshake: %r", code)
                    return False
            return True

        if message_type != "Request" or not request_id:
            # Progress, Cancel and Fault messages need no answer.
            return True

        if method == "Close":
            return False

        if method == "GetAuthenticationCredentials":
            # A domain lookup or a credential renewal can take longer than
            # NuGet's request timeout.
            self._answer_with_progress(request_id, method, message.get("Payload"))
        elif (response := self.handle_request(method, message.get("Payload"))) is None:
            self._send(
                request_id,
                "Fault",
                method,
                {"Message": f"Unsupported request method {method!r}"},
            )
        else:
            self._send(request_id, "Response", method, response)
        return True

    def run(self) -> tuple[int, str | None]:
        """
        Run the conversation until NuGet sends Close or closes stdin.

        Returns:
            A (exit_code, stderr_text) tuple.  Outcomes are reported in-band;
            the exit code only flags a session that refused a Cloudsmith feed
            for lack of credentials, or that broke at the transport level.
        """
        try:
            # The handshake is symmetric: NuGet waits for ours as well as for
            # our answer to its own.
            self._send(
                self._handshake_id,
                "Request",
                "Handshake",
                {
                    "ProtocolVersion": PROTOCOL_VERSION,
                    "MinimumProtocolVersion": MINIMUM_PROTOCOL_VERSION,
                },
            )

            threading.Thread(target=self._read_messages, daemon=True).start()
            while (message := self._next_message()) is not _END_OF_INPUT:
                if not self._dispatch(message):
                    break
        except (OSError, ValueError) as exc:
            # Protocol boundary: a broken pipe, a closed stream or undecodable
            # input ends the session cleanly rather than with a traceback.
            # NuGet has gone away, so a credential message would mislead.
            logger.debug("nuget plugin session failed: %s", exc, exc_info=True)
            return (1, None)

        if self.refused:
            return (1, REFUSAL_MESSAGE)
        return (0, None)


def execute(
    args,
    stdin,
    stdout,
    credential=None,
    api_host=None,
    workspace=None,
    refresh_credential=None,
    domains=(),
    discover=True,
) -> tuple[int, str | None]:
    """
    Run the NuGet credential provider for the given NuGet arguments.

    Args:
        args: The arguments NuGet passed (``["-Plugin"]``)
        stdin: A text stream to read plugin messages from
        stdout: A text stream to write plugin messages to
        credential: Pre-resolved CredentialResult from the provider chain
        api_host: Cloudsmith API host URL
        workspace: Workspace slug whose custom domains to match against
        refresh_credential: Callable that resolves the credential at the
            first request when *credential* is None, and again when NuGet
            retries a request. It takes the request's ``IsNonInteractive``
            value as ``non_interactive``.
        domains: Feed hosts that always match
        discover: When False, do not look up the Workspace's NuGet domains

    Returns:
        A (exit_code, stderr_text) tuple.
    """
    if not is_plugin_mode(args):
        return (1, USAGE_MESSAGE)

    return PluginSession(
        stdin,
        stdout,
        credential=credential,
        api_host=api_host,
        workspace=workspace,
        refresh_credential=refresh_credential,
        domains=domains,
        discover=discover,
    ).run()
