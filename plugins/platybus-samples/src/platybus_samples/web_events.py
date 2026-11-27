"""Web events: a synthetic clickstream (users, their sessions and the events of each
session) with devices, countries and UTM attribution."""

from __future__ import annotations

from datetime import date, timedelta

from pydantic import BaseModel, ConfigDict, Field, model_validator

from platybus.datasets import DatasetContext, DatasetSpec, DatasetTable
from platybus_samples._sql import create_tables, pick, rnd, weighted

#: Last day of the generated period (the period ends here, ``days`` long).
END = date(2026, 9, 30)
#: Upper bound of users x days (candidate user-days); keeps the largest load at a few
#: million sessions.
MAX_USER_DAYS = 3_000_000
#: At most this many events per session.
MAX_EVENTS = 12

COUNTRIES = [
    ("US", 30), ("DE", 10), ("GB", 9), ("FR", 8), ("IN", 8), ("BR", 7), ("CA", 5),
    ("NL", 4), ("ES", 4), ("PL", 4), ("JP", 4), ("AU", 3), ("SE", 2), ("MX", 2),
]  # fmt: skip
DEVICES = [("desktop", 45), ("mobile", 45), ("tablet", 10)]
BROWSERS = [("Chrome", 62), ("Safari", 20), ("Edge", 8), ("Firefox", 7), ("Other", 3)]
# (source, medium) pairs; campaigns only for paid traffic
UTM = [
    ("(direct)", "(none)", 28), ("google", "organic", 25), ("google", "cpc", 12),
    ("newsletter", "email", 9), ("facebook", "social", 8), ("linkedin", "social", 4),
    ("partner", "referral", 6), ("facebook", "cpc", 5), ("bing", "organic", 3),
]  # fmt: skip
CAMPAIGNS = ["spring_sale", "summer_sale", "back_to_school", "brand", "retargeting"]
PAGES = ["/", "/catalog", "/product", "/product", "/product", "/search", "/blog", "/pricing"]
EVENT_TYPES = [("page_view", 55), ("click", 25), ("scroll", 12), ("add_to_cart", 8)]


class WebEventsOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days: int = Field(30, ge=1, le=365, description="Length of the period in days.")
    users: int = Field(1000, ge=10, le=200_000, description="Number of users.")

    @model_validator(mode="after")
    def _bounded(self) -> WebEventsOptions:
        if self.days * self.users > MAX_USER_DAYS:
            raise ValueError(
                f"days x users must be at most {MAX_USER_DAYS:,} (got {self.days * self.users:,})"
            )
        return self


def tables(days: int, users: int) -> list[tuple[str, str]]:
    start = END - timedelta(days=days - 1)
    utm_index = weighted([(str(i), w) for i, (_, _, w) in enumerate(UTM)], "r5")
    sources = ", ".join(f"'{s}'" for s, _, _ in UTM)
    mediums = ", ".join(f"'{m}'" for _, m, _ in UTM)
    users_sql = f"""
WITH u AS (
    SELECT range AS user_id, {rnd("range", 1)} AS r1, {rnd("range", 2)} AS r2,
           {rnd("range", 3)} AS r3, {rnd("range", 4)} AS r4
    FROM range(1, {users + 1})
)
SELECT user_id::INTEGER AS user_id,
       DATE '{start.isoformat()}' - (floor(r1 * 400))::INTEGER AS signup_date,
       {weighted(COUNTRIES, "r2")} AS country,
       {weighted(DEVICES, "r3")} AS primary_device,
       r4 < 0.12 AS is_customer
FROM u
ORDER BY user_id
"""
    # Each user-day is a candidate session; a user's activity level decides how often it
    # becomes one (heavy users most days, most users rarely).
    sessions_cte = f"""
WITH c AS (
    SELECT range AS c, range % {users} + 1 AS user_id, range // {users} AS day,
           {rnd("range", 11)} AS r1, {rnd("range", 12)} AS r2, {rnd("range", 13)} AS r3,
           {rnd("range", 14)} AS r4, {rnd("range", 15)} AS r5, {rnd("range", 16)} AS r6,
           {rnd("range", 17)} AS r7
    FROM range({users * days})
), activity AS (
    SELECT range + 1 AS user_id, 0.02 + 0.6 * pow({rnd("range + 1", 18)}, 3) AS p
    FROM range({users})
), s AS (
    SELECT row_number() OVER (ORDER BY c.c) AS session_id, c.*
    FROM c JOIN activity a USING (user_id)
    WHERE c.r1 < a.p
)"""
    sessions_sql = f"""{sessions_cte}
SELECT session_id::BIGINT AS session_id,
       user_id::INTEGER AS user_id,
       TIMESTAMP '{start.isoformat()} 00:00:00' + to_days(day::INTEGER)
           + to_seconds((floor(r2 * 86400))::BIGINT) AS started_at,
       {weighted(DEVICES, "r3")} AS device,
       {weighted(BROWSERS, "r4")} AS browser,
       {weighted(COUNTRIES, "r6")} AS country,
       ([{sources}])[1 + ({utm_index})::INTEGER] AS utm_source,
       ([{mediums}])[1 + ({utm_index})::INTEGER] AS utm_medium,
       CASE WHEN ([{mediums}])[1 + ({utm_index})::INTEGER] = 'cpc'
            THEN {pick(CAMPAIGNS, "r7")} END AS utm_campaign,
       {pick(PAGES, "r7")} AS landing_page
FROM s
ORDER BY session_id
"""
    events_sql = f"""{sessions_cte}, n AS (
    SELECT session_id, user_id, day, r2,
           1 + floor({rnd("session_id", 21)} * {rnd("session_id", 22)} * {MAX_EVENTS})::INTEGER
               AS events,
           {rnd("session_id", 23)} < 0.05 AS converts
    FROM s
), e AS (
    SELECT n.*, k.range AS k,
           {rnd("session_id * 16 + k.range", 24)} AS q1,
           {rnd("session_id * 16 + k.range", 25)} AS q2,
           {rnd("session_id * 16 + k.range", 26)} AS q3
    FROM n JOIN range({MAX_EVENTS}) AS k ON k.range < n.events
)
SELECT row_number() OVER (ORDER BY session_id, k)::BIGINT AS event_id,
       session_id::BIGINT AS session_id,
       user_id::INTEGER AS user_id,
       TIMESTAMP '{start.isoformat()} 00:00:00' + to_days(day::INTEGER)
           + to_seconds((floor(r2 * 86400) + k * 40 + floor(q1 * 30))::BIGINT) AS event_time,
       CASE WHEN k = 0 THEN 'page_view'
            WHEN converts AND events >= 3 AND k = events - 1 THEN 'purchase'
            ELSE {weighted(EVENT_TYPES, "q2")} END AS event_type,
       CASE WHEN converts AND events >= 3 AND k = events - 1 THEN '/checkout'
            ELSE {pick(PAGES, "q3")} END AS page,
       CASE WHEN converts AND events >= 3 AND k = events - 1
            THEN round(10 + q1 * 240, 2)::DECIMAL(10, 2)
            ELSE 0::DECIMAL(10, 2) END AS revenue
FROM e
ORDER BY event_id
"""
    return [("users", users_sql), ("sessions", sessions_sql), ("events", events_sql)]


def load(ctx: DatasetContext) -> dict[str, int]:
    days = int(ctx.options.get("days", 30))
    users = int(ctx.options.get("users", 1000))
    return create_tables(ctx, tables(days, users))


DATASET = DatasetSpec(
    key="web_events",
    title="Web events",
    description="A synthetic clickstream: users, their sessions (device, browser, country, "
    "UTM source / medium / campaign, landing page) and the events of each session "
    "(page views, clicks, add to cart, purchases with revenue).",
    load=load,
    tables=(
        DatasetTable("users", "Users with signup date, country and primary device."),
        DatasetTable("sessions", "Sessions with device, browser, country and UTM attribution."),
        DatasetTable("events", "Events of each session; purchases carry revenue."),
    ),
    default_schema="web",
    options_model=WebEventsOptions,
    size="~24k rows by default (30 days, 1000 users)",
)
