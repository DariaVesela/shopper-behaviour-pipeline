"""Session features and the shopper-type rules: the one Python implementation.

Beam classifies sessions with these functions; the dbt gold models mirror them in SQL.
Pure functions with no Beam or GCP imports.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from config.pipeline import PipelineConfig
from schemas.event import EventType

# Event times as the source data writes them, e.g. "2019-10-01 00:00:05 UTC".
EVENT_TIME_FORMAT = "%Y-%m-%d %H:%M:%S UTC"

# How events in the same second are ordered: the usual order of a shopper's steps.
_FUNNEL_POSITION = {
    EventType.VIEW: 0,
    EventType.CART_ADD: 1,
    EventType.CART_REMOVAL: 2,
    EventType.PURCHASE: 3,
}


class ShopperType(StrEnum):
    """The six shopper types, in the order their rules are checked."""

    DECISIVE_BUYER = "decisive_buyer"
    RESEARCHER = "researcher"
    HESITATOR = "hesitator"
    DEAL_HUNTER = "deal_hunter"
    BROWSER = "browser"
    BOUNCE = "bounce"


@dataclass(frozen=True, slots=True)
class SessionFeatures:
    """What the shopper-type rules look at in one session."""

    views: int
    cart_adds: int
    cart_removals: int
    purchases: int
    # Views before the first Cart add or first Purchase, whichever came first; None when the
    # session has neither.
    views_before_buying: int | None
    # Of the Views whose product has a price and a category reference price, the share priced
    # below it; None when no View has both.
    share_below_reference_price: float | None

    @property
    def has_cart_activity(self) -> bool:
        """Whether the session added anything to, or removed anything from, the cart."""
        return bool(self.cart_adds or self.cart_removals)


def features_from_events(
    events: Iterable[Mapping[str, Any]], reference_prices: Mapping[int, float]
) -> SessionFeatures:
    """Describe one session's events (Event dicts, in any order) for `classify`.

    An event delivered more than once (same event ID) counts once. Events are put in event-time
    order; events in the same second go in funnel order (View, Cart add, Cart removal,
    Purchase), then by event ID, so every caller and the dbt models order them the same way.
    Raises ValueError for a session with no events or an event time not in EVENT_TIME_FORMAT.
    """
    unique = list({event["event_id"]: event for event in events}.values())
    if not unique:
        raise ValueError("a session has no events")
    in_order = sorted(unique, key=_session_order)
    event_types = [EventType(event["event_type"]) for event in in_order]
    return SessionFeatures(
        views=event_types.count(EventType.VIEW),
        cart_adds=event_types.count(EventType.CART_ADD),
        cart_removals=event_types.count(EventType.CART_REMOVAL),
        purchases=event_types.count(EventType.PURCHASE),
        views_before_buying=_views_before_buying(event_types),
        share_below_reference_price=_share_below_reference_price(in_order, reference_prices),
    )


def _session_order(event: Mapping[str, Any]) -> tuple[datetime, int, str]:
    return (
        datetime.strptime(event["event_time"], EVENT_TIME_FORMAT),
        _FUNNEL_POSITION[EventType(event["event_type"])],
        event["event_id"],
    )


def _views_before_buying(event_types: list[EventType]) -> int | None:
    buying_steps = (EventType.CART_ADD, EventType.PURCHASE)
    for position, event_type in enumerate(event_types):
        if event_type in buying_steps:
            return event_types[:position].count(EventType.VIEW)
    return None


def _share_below_reference_price(
    events: list[Mapping[str, Any]], reference_prices: Mapping[int, float]
) -> float | None:
    # A price of 0 or less means the source has no real price, so it is left out like a missing one.
    below = [
        event["price"] < reference_prices[event["category_id"]]
        for event in events
        if event["event_type"] == EventType.VIEW
        and (event.get("price") or 0) > 0
        and event.get("category_id") in reference_prices
    ]
    if not below:
        return None
    return sum(below) / len(below)


def classify(features: SessionFeatures, config: PipelineConfig) -> ShopperType:
    """Return the shopper type of the first rule the session matches."""
    if features.purchases and not features.cart_removals:
        if features.views_before_buying <= config.decisive_buyer_max_views:
            return ShopperType.DECISIVE_BUYER
        return ShopperType.RESEARCHER
    if features.cart_removals or (features.cart_adds and not features.purchases):
        return ShopperType.HESITATOR
    if (
        features.share_below_reference_price is not None
        and features.share_below_reference_price > config.deal_hunter_share_below_reference_price
    ):
        return ShopperType.DEAL_HUNTER
    if features.views >= config.browser_min_views and not features.has_cart_activity:
        return ShopperType.BROWSER
    return ShopperType.BOUNCE
