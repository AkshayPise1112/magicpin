"""Extract a fact sheet from the 4 contexts. Composer may only use these + derived dates."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional


def nested(data: Any, *keys: str, default: Any = None) -> Any:
    cur = data
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    return cur if cur is not None else default


def as_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def as_int(value: Any) -> Optional[int]:
    f = as_float(value)
    if f is None:
        return None
    return int(round(f))


def pct(value: Any, digits: int = 1) -> Optional[str]:
    f = as_float(value)
    if f is None:
        return None
    if abs(f) <= 1.5 and abs(f) != 0:
        f = f * 100
    rendered = f"{f:.{digits}f}".rstrip("0").rstrip(".")
    return f"{rendered}%"


def money(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str) and value.strip().startswith("₹"):
        return value.strip()
    f = as_float(value)
    if f is None:
        text = str(value).strip()
        return text or None
    if f == int(f):
        return f"₹{int(f):,}".replace(",", ",")
    return f"₹{f:,.0f}"


def parse_date(value: Any) -> Optional[datetime]:
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    for fmt in (None, "%Y-%m-%d"):
        try:
            if fmt is None:
                dt = datetime.fromisoformat(text[:32])
            else:
                dt = datetime.strptime(text[:10], fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except ValueError:
            continue
    return None


def months_between(start: Any, end: datetime) -> Optional[int]:
    dt = parse_date(start)
    if dt is None:
        return None
    days = (end - dt).days
    if days < 0:
        days = abs(days)
    return max(0, round(days / 30.44))


def days_between(start: Any, end: datetime) -> Optional[int]:
    dt = parse_date(start)
    if dt is None:
        return None
    return abs((end - dt).days)


@dataclass
class FactSheet:
    category_slug: str = ""
    tone: str = ""
    taboos: list[str] = field(default_factory=list)
    vocab_allowed: list[str] = field(default_factory=list)
    peer_ctr: Optional[float] = None
    peer_rating: Optional[float] = None
    peer_reviews: Optional[int] = None
    peer_scope: str = ""
    digest: list[dict[str, Any]] = field(default_factory=list)
    catalog: list[dict[str, Any]] = field(default_factory=list)
    seasonal: list[dict[str, Any]] = field(default_factory=list)
    trends: list[dict[str, Any]] = field(default_factory=list)
    content_library: list[dict[str, Any]] = field(default_factory=list)

    merchant_id: str = ""
    biz_name: str = ""
    owner: str = ""
    city: str = ""
    locality: str = ""
    verified: Optional[bool] = None
    languages: list[str] = field(default_factory=list)
    plan: str = ""
    sub_status: str = ""
    days_remaining: Optional[int] = None
    days_since_expiry: Optional[int] = None
    perf_window: Optional[int] = None
    views: Optional[int] = None
    calls: Optional[int] = None
    directions: Optional[int] = None
    ctr: Optional[float] = None
    leads: Optional[int] = None
    views_pct: Optional[float] = None
    calls_pct: Optional[float] = None
    active_offers: list[str] = field(default_factory=list)
    expired_offers: list[str] = field(default_factory=list)
    signals: list[str] = field(default_factory=list)
    aggregates: dict[str, Any] = field(default_factory=dict)
    review_themes: list[dict[str, Any]] = field(default_factory=list)
    history: list[dict[str, Any]] = field(default_factory=list)

    trigger_id: str = ""
    trigger_kind: str = ""
    trigger_scope: str = "merchant"
    trigger_source: str = ""
    urgency: int = 1
    suppression_key: str = ""
    expires_at: str = ""
    payload: dict[str, Any] = field(default_factory=dict)

    customer_id: Optional[str] = None
    customer_name: str = ""
    language_pref: str = ""
    age_band: str = ""
    cust_state: str = ""
    first_visit: str = ""
    last_visit: str = ""
    visits_total: Optional[int] = None
    services: list[str] = field(default_factory=list)
    ltv: Optional[float] = None
    preferred_slots: str = ""
    consent_scope: list[str] = field(default_factory=list)
    opted_in: bool = False
    extra_prefs: dict[str, Any] = field(default_factory=dict)
    extra_rel: dict[str, Any] = field(default_factory=dict)

    now: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def wants_hinglish(self) -> bool:
        pref = (self.language_pref or "").lower()
        if any(k in pref for k in ("hi-en", "hi en", "hinglish", "mix")):
            return True
        if pref in ("hi", "hindi"):
            return True
        if "hi" in self.languages and "en" in self.languages:
            return True
        return False

    def is_hindi_primary(self) -> bool:
        pref = (self.language_pref or "").lower()
        return pref in ("hi", "hindi") and "mix" not in pref and "en" not in pref

    def greet_merchant(self) -> str:
        owner = (self.owner or "").strip()
        if self.category_slug == "dentists" and owner:
            if owner.lower().startswith("dr"):
                return owner.split()[0] + (" " + owner.split()[1] if len(owner.split()) > 1 else "")
            return f"Dr. {owner.split()[0]}"
        if owner:
            return owner.split()[0]
        return self.biz_name.split("'")[0].split()[0] if self.biz_name else "there"

    def greet_customer(self) -> str:
        name = (self.customer_name or "").strip()
        if not name or name.startswith("("):
            return ""
        if "parent:" in name.lower():
            # "Aanya (parent: Sneha)" → address the parent for outreach
            inner = name[name.lower().find("parent:") + 7:].rstrip(")")
            child = name.split("(")[0].strip()
            parent = inner.strip()
            return parent or child
        return name.split()[0] if name.startswith("Mr.") or name.startswith("Mrs.") else name.split()[0]

    def customer_display_name(self) -> str:
        name = (self.customer_name or "").strip()
        if name.startswith("Mr.") or name.startswith("Mrs.") or name.startswith("Ms."):
            return name
        return self.greet_customer()

    def digest_item(self, item_id: Optional[str] = None) -> Optional[dict[str, Any]]:
        if item_id:
            for item in self.digest:
                if item.get("id") == item_id:
                    return item
        payload_id = (
            self.payload.get("top_item_id")
            or self.payload.get("digest_item_id")
            or self.payload.get("alert_id")
        )
        if payload_id:
            for item in self.digest:
                if item.get("id") == payload_id:
                    return item
        return self.digest[0] if self.digest else None

    def first_active_offer(self) -> Optional[str]:
        return self.active_offers[0] if self.active_offers else None

    def relevant_offer(self, *keywords: str) -> Optional[str]:
        """Active offer whose title matches this context. None beats a wrong offer."""
        keys = [k.lower() for k in keywords if k]
        for title in self.active_offers:
            low = str(title).lower()
            if any(k in low for k in keys):
                return title
        return None

    def catalog_titles(self, *keywords: str) -> list[str]:
        """Category offer_catalog titles matching keywords (canonical service+price)."""
        keys = [k.lower() for k in keywords if k]
        out = []
        for item in self.catalog:
            title = item.get("title") if isinstance(item, dict) else None
            if not title:
                continue
            low = str(title).lower()
            if not keys or any(k in low for k in keys):
                out.append(str(title))
        return out

    def seasonal_digest(self) -> Optional[dict[str, Any]]:
        for item in self.digest:
            if item.get("kind") == "seasonal":
                return item
        return None

    def agg(self, *keys: str, default: Any = None) -> Any:
        for k in keys:
            if k in self.aggregates and self.aggregates[k] is not None:
                return self.aggregates[k]
        return default

    def signal_has(self, fragment: str) -> bool:
        frag = fragment.lower()
        return any(frag in str(s).lower() for s in self.signals)


def build_facts(
    category: Optional[dict],
    merchant: Optional[dict],
    trigger: Optional[dict],
    customer: Optional[dict] = None,
    now: Optional[datetime] = None,
) -> FactSheet:
    category = category or {}
    merchant = merchant or {}
    trigger = trigger or {}
    customer = customer or None
    identity = merchant.get("identity") or {}
    sub = merchant.get("subscription") or {}
    perf = merchant.get("performance") or {}
    delta = perf.get("delta_7d") or {}
    voice = category.get("voice") or {}
    peer = category.get("peer_stats") or {}
    offers = merchant.get("offers") or []

    sheet = FactSheet(
        category_slug=category.get("slug") or merchant.get("category_slug") or "",
        tone=(voice.get("tone") or ""),
        taboos=list(voice.get("vocab_taboo") or voice.get("taboos") or []),
        vocab_allowed=list(voice.get("vocab_allowed") or []),
        peer_ctr=as_float(peer.get("avg_ctr")),
        peer_rating=as_float(peer.get("avg_rating")),
        peer_reviews=as_int(peer.get("avg_review_count") or peer.get("avg_reviews")),
        peer_scope=peer.get("scope") or "",
        digest=list(category.get("digest") or []),
        catalog=list(category.get("offer_catalog") or []),
        seasonal=list(category.get("seasonal_beats") or []),
        trends=list(category.get("trend_signals") or []),
        content_library=list(category.get("patient_content_library") or []),
        merchant_id=merchant.get("merchant_id") or trigger.get("merchant_id") or "",
        biz_name=identity.get("name") or "",
        owner=identity.get("owner_first_name") or "",
        city=identity.get("city") or "",
        locality=identity.get("locality") or "",
        verified=identity.get("verified") if "verified" in identity else None,
        languages=list(identity.get("languages") or []),
        plan=sub.get("plan") or "",
        sub_status=sub.get("status") or "",
        days_remaining=as_int(sub.get("days_remaining")),
        days_since_expiry=as_int(sub.get("days_since_expiry")),
        perf_window=as_int(perf.get("window_days")),
        views=as_int(perf.get("views")),
        calls=as_int(perf.get("calls")),
        directions=as_int(perf.get("directions")),
        ctr=as_float(perf.get("ctr")),
        leads=as_int(perf.get("leads")),
        views_pct=as_float(delta.get("views_pct")),
        calls_pct=as_float(delta.get("calls_pct")),
        active_offers=[
            o.get("title") for o in offers
            if isinstance(o, dict) and o.get("title") and o.get("status") == "active"
        ],
        expired_offers=[
            o.get("title") for o in offers
            if isinstance(o, dict) and o.get("title") and o.get("status") in ("expired", "paused")
        ],
        signals=list(merchant.get("signals") or []),
        aggregates=dict(merchant.get("customer_aggregate") or {}),
        review_themes=list(merchant.get("review_themes") or []),
        history=list(merchant.get("conversation_history") or []),
        trigger_id=trigger.get("id") or "",
        trigger_kind=trigger.get("kind") or "",
        trigger_scope=trigger.get("scope") or "merchant",
        trigger_source=trigger.get("source") or "",
        urgency=as_int(trigger.get("urgency")) or 1,
        suppression_key=trigger.get("suppression_key") or "",
        expires_at=trigger.get("expires_at") or "",
        payload=dict(trigger.get("payload") or {}),
        now=now or datetime.now(timezone.utc),
    )

    if customer:
        ident = customer.get("identity") or {}
        rel = customer.get("relationship") or {}
        prefs = customer.get("preferences") or {}
        consent = customer.get("consent") or {}
        sheet.customer_id = customer.get("customer_id")
        sheet.customer_name = ident.get("name") or ""
        sheet.language_pref = ident.get("language_pref") or ""
        sheet.age_band = ident.get("age_band") or ""
        sheet.cust_state = customer.get("state") or ""
        sheet.first_visit = rel.get("first_visit") or ""
        sheet.last_visit = rel.get("last_visit") or ""
        sheet.visits_total = as_int(rel.get("visits_total"))
        sheet.services = [s for s in (rel.get("services_received") or []) if s and s != "..."]
        sheet.ltv = as_float(rel.get("lifetime_value"))
        sheet.preferred_slots = prefs.get("preferred_slots") or ""
        sheet.consent_scope = list(consent.get("scope") or [])
        sheet.opted_in = bool(consent.get("opted_in_at")) and bool(sheet.consent_scope)
        sheet.extra_prefs = dict(prefs)
        sheet.extra_rel = dict(rel)
        if ident.get("senior_citizen"):
            sheet.extra_prefs["senior_citizen"] = True

    return sheet
