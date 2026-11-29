"""Fair-use limits (S4.2.2) and the user's own usage view (S4.2.3)."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from src.config import Settings, TierLimits
from src.models.chat import ChatMessage, ChatRequest, ChatRole
from src.models.usage import MICROS_PER_USD, WindowUsage
from src.services.usage.fair_use import FairUseService, UsageLimitReached

USER = uuid.uuid4()
NOW = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)


def settings(**over: object) -> Settings:
    base = dict(
        anthropic_api_key="x", database_url="postgresql+asyncpg://localhost/x",
        tier_limits={
            "free": TierLimits(messages_per_day=3, images_per_day=2, videos_per_day=1, cost_budget_usd_per_day=0.50),
            "pro": TierLimits(images_per_day=5, cost_budget_usd_per_day=2.00),
        },
    )
    return Settings(_env_file=None, **(base | over))  # type: ignore[arg-type]


class Reader:
    def __init__(self, usage: WindowUsage) -> None:
        self.usage, self.asked = usage, []

    async def window_usage(self, user_id, since):  # noqa: ANN001, ANN201
        self.asked.append((user_id, since))
        return self.usage


def usage(messages=0, images=0, videos=0, cost=0.0, oldest_ago_h: float | None = 1) -> WindowUsage:  # noqa: ANN001
    return WindowUsage(
        messages=messages, images=images, videos=videos, cost_micros=round(cost * MICROS_PER_USD),
        oldest_at=None if oldest_ago_h is None else NOW - timedelta(hours=oldest_ago_h),
    )


def service(window: WindowUsage, **over: object) -> tuple[FairUseService, Reader]:
    reader = Reader(window)
    return FairUseService(reader, settings(**over), now=lambda: NOW), reader  # type: ignore[arg-type]


# --- limits ---------------------------------------------------------------------------------------------------


async def test_a_user_under_every_limit_may_generate_anything() -> None:
    svc, _ = service(usage(messages=2, images=1, videos=0, cost=0.10))
    for kind in ("chat", "image", "video"):
        await svc.check(USER, "free", kind)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("window", "kind", "resource"),
    [
        (usage(messages=3), "chat", "messages"),
        (usage(images=2), "image", "images"),
        (usage(videos=1), "video", "videos"),
        (usage(cost=0.50), "chat", "budget"),
        (usage(cost=0.80), "video", "budget"),
    ],
)
async def test_each_allowance_stops_its_own_kind_and_the_budget_stops_everything(window, kind, resource) -> None:  # noqa: ANN001
    svc, _ = service(window)

    with pytest.raises(UsageLimitReached) as caught:
        await svc.check(USER, "free", kind)

    assert caught.value.resource == resource


async def test_using_up_images_does_not_stop_chat_and_the_other_way_round() -> None:
    svc, _ = service(usage(messages=3, images=2))
    await svc.check(USER, "free", "video")
    with pytest.raises(UsageLimitReached):
        await svc.check(USER, "free", "chat")
    with pytest.raises(UsageLimitReached):
        await svc.check(USER, "free", "image")


async def test_a_tier_with_no_cap_on_a_resource_is_unlimited_there() -> None:
    svc, _ = service(usage(messages=100_000, images=3))

    await svc.check(USER, "pro", "chat")
    await svc.check(USER, "pro", "image")


async def test_an_unknown_tier_gets_the_free_limits_never_unlimited() -> None:
    svc, _ = service(usage(messages=3))

    with pytest.raises(UsageLimitReached):
        await svc.check(USER, "mystery-tier", "chat")


async def test_switching_fair_use_off_checks_nothing_and_reads_nothing() -> None:
    svc, reader = service(usage(messages=10_000, cost=99), fair_use_enabled=False)

    await svc.check(USER, "free", "chat")

    assert reader.asked == []


async def test_the_budget_is_checked_before_the_generation_so_one_reply_can_overshoot() -> None:
    svc, _ = service(usage(cost=0.49))
    await svc.check(USER, "free", "chat")  # allowed: still under, even if this reply pushes it over


async def test_the_window_is_the_configured_rolling_period() -> None:
    svc, reader = service(usage(), fair_use_window_hours=6)

    await svc.check(USER, "free", "chat")

    assert reader.asked == [(USER, NOW - timedelta(hours=6))]


async def test_retry_after_is_when_the_oldest_counted_usage_ages_out_of_the_window() -> None:
    svc, _ = service(usage(messages=3, oldest_ago_h=20))

    with pytest.raises(UsageLimitReached) as caught:
        await svc.check(USER, "free", "chat")

    assert caught.value.retry_after_seconds == 4 * 3600
    svc2, _ = service(usage(messages=3, oldest_ago_h=None))
    with pytest.raises(UsageLimitReached) as caught2:
        await svc2.check(USER, "free", "chat")
    assert caught2.value.retry_after_seconds >= 1, "never zero or negative"


# --- the user's own view ------------------------------------------------------------------------------------------


async def test_the_snapshot_shows_counts_and_a_budget_percentage_but_never_dollars() -> None:
    svc, _ = service(usage(messages=12, images=1, videos=0, cost=0.25, oldest_ago_h=2))

    snap = await svc.snapshot(USER, "free")

    assert (snap.tier, snap.window_hours) == ("free", 24)
    assert (snap.messages.used, snap.messages.limit) == (12, 3)
    assert (snap.images.used, snap.images.limit, snap.videos.limit) == (1, 2, 1)
    assert snap.budget_used_percent == 50 and snap.resets_in_seconds == 22 * 3600
    assert "cost" not in snap.model_dump_json().lower().replace("budget_used_percent", "")


async def test_the_snapshot_of_an_unlimited_resource_has_no_limit_and_nothing_used_has_no_reset() -> None:
    svc, _ = service(usage(oldest_ago_h=None))

    snap = await svc.snapshot(USER, "pro")

    assert snap.messages.limit is None and snap.resets_in_seconds is None and snap.budget_used_percent == 0


async def test_a_tier_without_a_budget_shows_no_percentage() -> None:
    svc, _ = service(usage(cost=5), tier_limits={"free": TierLimits(messages_per_day=5)})

    assert (await svc.snapshot(USER, "free")).budget_used_percent is None


# --- what a request will generate ----------------------------------------------------------------------------------


def test_generation_kind_follows_the_same_rules_the_chat_engine_branches_on() -> None:
    from tests.unit.test_chat_service import _tier_service

    chat, _ = _tier_service(is_uncensored=False)

    def kind(*texts: str) -> str:
        roles = [ChatRole.USER, ChatRole.ASSISTANT]
        messages = [ChatMessage(role=roles[i % 2], content=t) for i, t in enumerate(texts)]
        return chat.generation_kind(ChatRequest(messages=messages))

    assert kind("tell me a story") == "chat"
    assert kind("send me a picture of a red fox") == "image"
    assert kind("make a video of a red fox running") == "video"
    assert kind("send me a picture of a fox", "[Generated image]", "another one") == "image"
