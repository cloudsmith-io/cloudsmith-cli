"""CLI/Commands - `metrics entitlements`, deprecated for `entitlement-token metric list`."""

from ... import nouns
from ..entitlement_token import list_metrics
from .command import metrics

USE = "entitlement-token metric list"

usage = nouns.deprecated_alias(
    metrics, "entitlements", list_metrics, use=USE, since="1.33.0"
)
nouns.deprecated_alias(metrics, "ents", list_metrics, use=USE, since="1.33.0")
nouns.deprecated_alias(metrics, "tokens", list_metrics, use=USE, since="1.33.0")
