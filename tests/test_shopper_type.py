"""Tests for session features and the shopper-type rules."""

from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from classification.shopper_type import ShopperType, classify, features_from_events
from config.pipeline import PipelineConfig
from schemas.event import EventType

CONFIG = PipelineConfig(
    session_gap_minutes=30,
    allowed_lateness_minutes=60,
    idle_cart_minutes=15,
    early_result_event_count=5,
    decisive_buyer_max_views=5,
    browser_min_views=3,
    deal_hunter_share_below_reference_price=0.5,
)
CATEGORY = 1
REFERENCE_PRICES = {CATEGORY: 10.0}
SESSION_START = datetime(2019, 10, 1, 12, 0, 0)


def session(*event_types: str, price: float = 10.0) -> list[dict[str, Any]]:
    """Events of one session, one second apart, all in CATEGORY at `price`."""
    return [
        {
            "event_id": f"e{n}",
            "ingest_path": "stream",
            "event_time": (SESSION_START + timedelta(seconds=n)).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "event_type": event_type,
            "product_id": 100 + n,
            "category_id": CATEGORY,
            "category_code": None,
            "brand": None,
            "price": price,
            "user_id": 7,
            "user_session": None,
        }
        for n, event_type in enumerate(event_types)
    ]


def shopper_type_of(events: list[dict[str, Any]], config: PipelineConfig = CONFIG) -> ShopperType:
    return classify(features_from_events(events, REFERENCE_PRICES), config)


def test_a_purchase_after_a_few_views_is_a_decisive_buyer() -> None:
    events = session("view", "view", "cart", "purchase")

    assert shopper_type_of(events) == ShopperType.DECISIVE_BUYER


def test_a_purchase_after_many_views_is_a_researcher() -> None:
    events = session(*["view"] * 9, "cart", "purchase")

    assert shopper_type_of(events) == ShopperType.RESEARCHER


def test_exactly_5_views_before_buying_is_still_a_decisive_buyer() -> None:
    events = session(*["view"] * 5, "cart", "view", "view", "purchase")

    assert shopper_type_of(events) == ShopperType.DECISIVE_BUYER


def test_exactly_6_views_before_buying_is_a_researcher() -> None:
    events = session(*["view"] * 6, "cart", "purchase")

    assert shopper_type_of(events) == ShopperType.RESEARCHER


def test_with_no_cart_add_views_before_buying_counts_up_to_the_purchase() -> None:
    assert shopper_type_of(session(*["view"] * 5, "purchase")) == ShopperType.DECISIVE_BUYER
    assert shopper_type_of(session(*["view"] * 6, "purchase")) == ShopperType.RESEARCHER


def test_a_cart_removal_followed_by_a_purchase_is_a_hesitator() -> None:
    events = session("view", "cart", "remove_from_cart", "cart", "purchase")

    assert shopper_type_of(events) == ShopperType.HESITATOR


def test_a_cart_add_with_no_purchase_is_a_hesitator() -> None:
    events = session("view", "view", "view", "cart")

    assert shopper_type_of(events) == ShopperType.HESITATOR


def test_events_are_put_in_event_time_order_before_counting_views_before_buying() -> None:
    events = session(*["view"] * 6, "cart", "purchase")
    # The Cart add arrives first, as a late or out-of-order stream could deliver it.
    shuffled = [events[6], *events[:6], events[7]]

    assert features_from_events(shuffled, REFERENCE_PRICES).views_before_buying == 6


def test_views_mostly_below_the_category_reference_price_are_a_deal_hunter() -> None:
    events = session("view", "view", "view", price=7.5)

    assert shopper_type_of(events) == ShopperType.DEAL_HUNTER


def test_the_share_below_reference_price_counts_each_view_with_a_known_reference_price() -> None:
    cheap, full_price, uncategorised, unpriced = session("view", "view", "view", "view")
    cheap["price"] = 5.0
    full_price["price"] = 10.0
    uncategorised["category_id"] = None
    unpriced["price"] = None
    # A Cart add is not a view, so its price does not count.
    cart_add = session("cart", price=1.0)[0]
    cart_add["event_id"] = "cart-add"

    features = features_from_events(
        [cheap, full_price, uncategorised, unpriced, cart_add], REFERENCE_PRICES
    )

    assert features.share_below_reference_price == 0.5


def test_the_share_below_reference_price_is_empty_when_no_view_has_a_reference_price() -> None:
    features = features_from_events(session("view", "view"), reference_prices={})

    assert features.share_below_reference_price is None


def test_exactly_the_threshold_share_below_reference_price_is_not_a_deal_hunter() -> None:
    events = session("view", "view", "view", "view")
    events[0]["price"] = events[1]["price"] = 5.0

    assert shopper_type_of(events) != ShopperType.DEAL_HUNTER


def test_3_views_and_nothing_else_is_a_browser() -> None:
    assert shopper_type_of(session("view", "view", "view")) == ShopperType.BROWSER


def test_2_views_and_nothing_else_is_a_bounce() -> None:
    assert shopper_type_of(session("view", "view")) == ShopperType.BOUNCE


def test_events_in_the_same_second_are_ordered_the_same_whatever_order_they_arrive_in() -> None:
    view, cart_add = session("view", "cart")
    cart_add["event_time"] = view["event_time"]

    in_arrival_order = features_from_events([view, cart_add], REFERENCE_PRICES)
    reversed_order = features_from_events([cart_add, view], REFERENCE_PRICES)

    assert in_arrival_order == reversed_order


def test_a_view_that_leaves_out_its_optional_price_and_category_is_counted_without_them() -> None:
    priced, bare = session("view", "view", price=5.0)
    del bare["price"], bare["category_id"]

    features = features_from_events([priced, bare], REFERENCE_PRICES)

    assert features.views == 2
    assert features.share_below_reference_price == 1.0


def test_in_the_same_second_a_view_comes_before_a_cart_add_before_a_purchase() -> None:
    events = session(*["view"] * 5, "view", "cart", "purchase")
    for event in events[5:]:
        event["event_time"] = events[5]["event_time"]
    # Event IDs that would put the Purchase and Cart add before the View if they decided.
    for event, event_id in zip(events[5:], ["z", "b", "a"], strict=True):
        event["event_id"] = event_id

    assert features_from_events(events, REFERENCE_PRICES).views_before_buying == 6


def test_an_event_delivered_twice_is_counted_once() -> None:
    events = session("view", "view", "view", "purchase")
    delivered = [*events, *events[:3]]

    features = features_from_events(delivered, REFERENCE_PRICES)

    assert (features.views, features.views_before_buying) == (3, 3)


def test_a_view_priced_0_or_below_is_left_out_of_the_share_below_reference_price() -> None:
    # In the source data a price of 0 or less means the price is missing, not a bargain.
    free, negative, full_price = session("view", "view", "view")
    free["price"] = 0.0
    negative["price"] = -1.0

    features = features_from_events([free, negative, full_price], REFERENCE_PRICES)

    assert features.share_below_reference_price == 0.0


def test_an_event_time_not_in_the_source_format_is_rejected() -> None:
    events = session("view", "view")
    events[1]["event_time"] = "2019-10-01T12:00:05Z"

    with pytest.raises(ValueError, match="2019-10-01T12:00:05Z"):
        features_from_events(events, REFERENCE_PRICES)


def test_a_session_with_no_events_is_rejected() -> None:
    with pytest.raises(ValueError, match="no events"):
        features_from_events([], REFERENCE_PRICES)


@st.composite
def sessions(draw: st.DrawFn) -> list[dict[str, Any]]:
    """Any non-empty session in any arrival order, with prices above, at, below or missing a
    reference price."""
    event_types = st.sampled_from([event_type.value for event_type in EventType])
    events = session(*draw(st.lists(event_types, min_size=1, max_size=20)))
    for event in events:
        event["price"] = draw(st.sampled_from([None, 5.0, 10.0, 15.0]))
        event["category_id"] = draw(st.sampled_from([None, CATEGORY, CATEGORY + 1]))
    return draw(st.permutations(events))


configs = st.builds(
    replace,
    st.just(CONFIG),
    decisive_buyer_max_views=st.integers(min_value=0, max_value=10),
    browser_min_views=st.integers(min_value=1, max_value=10),
    deal_hunter_share_below_reference_price=st.floats(min_value=0, max_value=1),
)


@given(events=sessions(), config=configs)
def test_shopper_type_guarantees_hold_for_any_session(
    events: list[dict[str, Any]], config: PipelineConfig
) -> None:
    """classify returns one shopper type for every session; these check it is a sensible one."""
    shopper_type = shopper_type_of(events, config)
    event_types = [event["event_type"] for event in events]

    if EventType.PURCHASE in event_types:
        assert shopper_type in {
            ShopperType.DECISIVE_BUYER,
            ShopperType.RESEARCHER,
            ShopperType.HESITATOR,
        }
    if shopper_type == ShopperType.BOUNCE:
        assert set(event_types) == {EventType.VIEW}
        assert 1 <= len(event_types) < config.browser_min_views


def test_views_before_buying_stop_at_a_purchase_that_comes_before_any_cart_add() -> None:
    events = session("view", "purchase", *["view"] * 6, "cart")

    assert shopper_type_of(events) == ShopperType.DECISIVE_BUYER
