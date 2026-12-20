"""Nigerian fintech wallet domain rules for NovaPay.

Pure business logic with zero HTTP or AWS SDK dependencies so every regulatory and
financial invariant can be unit-tested deterministically and reused across Flask,
AWS Lambda, and background workers.

Domain invariants modeled:
- Integer NGN kobo arithmetic (1 NGN = 100 kobo) to eliminate binary float drift.
- CBN tiered KYC limits (Tier 1 / Tier 2 / Tier 3) with BVN/NIN expectations.
- CBN Post-No-Debit (PND) and account freeze enforcement.
- NIBSS Instant Payment (NIP) tiered transfer fees and Finance Act EMTL awareness.
- USSD (*894#) channel transaction caps and telecom session SLA constraints.
- NDPA 2023 data minimization via strict allowlist response projection.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

KOBO_PER_NAIRA = 100
SUPPORTED_CURRENCY = "NGN"
VALID_WALLET_STATUSES = frozenset({"active", "pnd", "frozen"})
SUPPORTED_CHANNELS = frozenset({"internal", "nibss_nip", "ussd"})

# Strict identifier policy prevents path traversal, log injection, and unbounded keys.
WALLET_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{2,31}$")

# CBN / telecom USSD (*894#) operational constraints.
USSD_SINGLE_TX_CAP_KOBO = 10_000_000  # NGN 100,000 per USSD transaction
USSD_SESSION_TIMEOUT_SECONDS = 180  # Typical Nigerian telco USSD gateway timeout
USSD_TARGET_API_LATENCY_MS = 2_000  # Keep backend responses fast before session drop

# Electronic Money Transfer Levy (Finance Act): NGN 50 on transfers >= NGN 10,000.
EMTL_THRESHOLD_KOBO = 1_000_000
EMTL_LEVY_KOBO = 5_000


class DomainValidationError(ValueError):
    """Structured domain rule violation mapped cleanly to API error responses."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class KycTierPolicy:
    """CBN tiered KYC transaction and balance ceilings (all amounts in integer kobo)."""

    tier: int
    label: str
    kyc_requirement: str
    single_transfer_limit_kobo: int
    daily_transfer_limit_kobo: int
    max_balance_kobo: int | None

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "tier": self.tier,
            "label": self.label,
            "single_transfer_limit_kobo": self.single_transfer_limit_kobo,
            "daily_transfer_limit_kobo": self.daily_transfer_limit_kobo,
            "max_balance_kobo": self.max_balance_kobo,
        }


KYC_TIER_POLICIES: dict[int, KycTierPolicy] = {
    1: KycTierPolicy(
        tier=1,
        label="Tier 1 (Basic)",
        kyc_requirement="Phone + BVN or NIN linkage (CBN Dec 2023 mandate)",
        single_transfer_limit_kobo=5_000_000,  # NGN 50,000
        daily_transfer_limit_kobo=30_000_000,  # NGN 300,000
        max_balance_kobo=30_000_000,  # NGN 300,000
    ),
    2: KycTierPolicy(
        tier=2,
        label="Tier 2 (Standard)",
        kyc_requirement="Verified BVN + NIN + government-issued ID",
        single_transfer_limit_kobo=20_000_000,  # NGN 200,000
        daily_transfer_limit_kobo=50_000_000,  # NGN 500,000
        max_balance_kobo=50_000_000,  # NGN 500,000
    ),
    3: KycTierPolicy(
        tier=3,
        label="Tier 3 (Full KYC)",
        kyc_requirement="Verified BVN + NIN + government ID + physical address verification",
        single_transfer_limit_kobo=500_000_000,  # NGN 5,000,000
        daily_transfer_limit_kobo=500_000_000,  # NGN 5,000,000
        max_balance_kobo=None,  # Unlimited balance ceiling
    ),
}


def validate_wallet_id(wallet_id: Any) -> str:
    """Validate wallet identifier syntax to block malformed or injection-prone inputs."""
    if not isinstance(wallet_id, str) or not WALLET_ID_PATTERN.match(wallet_id):
        raise DomainValidationError(
            "invalid_wallet_id",
            "Wallet ID must be 3-32 lowercase alphanumeric characters, hyphens, or underscores.",
        )
    return wallet_id


def validate_kobo_amount(amount_kobo: Any, *, allow_zero: bool = False) -> int:
    """Enforce strict integer kobo representation (rejects bool, float, str, and negatives)."""
    if isinstance(amount_kobo, bool) or not isinstance(amount_kobo, int):
        raise DomainValidationError(
            "invalid_amount_kobo",
            "Monetary amounts must be integer kobo values (floats and booleans are rejected).",
        )
    if allow_zero and amount_kobo < 0:
        raise DomainValidationError(
            "invalid_amount_kobo",
            "Amount in kobo cannot be negative.",
        )
    if not allow_zero and amount_kobo <= 0:
        raise DomainValidationError(
            "invalid_amount_kobo",
            "Transaction amount in kobo must be greater than zero.",
        )
    return amount_kobo


def format_ngn(amount_kobo: int) -> str:
    """Format integer kobo as an NGN display string using exact integer arithmetic."""
    if isinstance(amount_kobo, bool) or not isinstance(amount_kobo, int):
        raise DomainValidationError(
            "invalid_amount_kobo",
            "Monetary amounts must be integer kobo values.",
        )
    sign = "-" if amount_kobo < 0 else ""
    naira, kobo = divmod(abs(amount_kobo), KOBO_PER_NAIRA)
    return f"{sign}NGN {naira:,}.{kobo:02d}"


def get_kyc_policy(kyc_tier: Any) -> KycTierPolicy:
    """Look up the CBN KYC tier policy for a wallet."""
    if isinstance(kyc_tier, bool) or not isinstance(kyc_tier, int) or kyc_tier not in KYC_TIER_POLICIES:
        raise DomainValidationError(
            "invalid_kyc_tier",
            "KYC tier must be an integer in {1, 2, 3}.",
        )
    return KYC_TIER_POLICIES[kyc_tier]


def calculate_nibss_nip_fee_kobo(amount_kobo: int, *, include_emtl: bool = False) -> int:
    """Calculate CBN tiered NIBSS Instant Payment (NIP) electronic transfer fee in kobo.

    CBN Guide to Charges by Banks (electronic funds transfer tiers):
    - <= NGN 5,000          -> NGN 10 (1,000 kobo)
    - NGN 5,000.01 - 50,000 -> NGN 25 (2,500 kobo)
    - > NGN 50,000          -> NGN 50 (5,000 kobo)
    Optional Finance Act EMTL adds NGN 50 (5,000 kobo) on transfers >= NGN 10,000.
    """
    validated = validate_kobo_amount(amount_kobo, allow_zero=False)
    if validated <= 500_000:
        fee_kobo = 1_000
    elif validated <= 5_000_000:
        fee_kobo = 2_500
    else:
        fee_kobo = 5_000

    if include_emtl and validated >= EMTL_THRESHOLD_KOBO:
        fee_kobo += EMTL_LEVY_KOBO
    return fee_kobo


def evaluate_debit_eligibility(
    wallet: dict[str, Any],
    amount_kobo: int,
    *,
    channel: str = "internal",
    daily_spent_kobo: int = 0,
    include_emtl: bool = False,
) -> dict[str, Any]:
    """Evaluate whether a debit/transfer is permitted under Nigerian fintech controls."""
    validated_amount = validate_kobo_amount(amount_kobo, allow_zero=False)
    validated_daily = validate_kobo_amount(daily_spent_kobo, allow_zero=True)

    if channel not in SUPPORTED_CHANNELS:
        raise DomainValidationError(
            "unsupported_channel",
            f"Channel must be one of: {', '.join(sorted(SUPPORTED_CHANNELS))}.",
        )

    currency = wallet.get("currency")
    if currency != SUPPORTED_CURRENCY:
        raise DomainValidationError(
            "unsupported_currency",
            f"Only {SUPPORTED_CURRENCY} wallets are supported.",
        )

    status = wallet.get("status", "active")
    if status == "pnd":
        raise DomainValidationError(
            "wallet_post_no_debit",
            "Wallet is under CBN Post-No-Debit (PND) restriction pending KYC clearance.",
        )
    if status == "frozen":
        raise DomainValidationError(
            "wallet_frozen",
            "Wallet is frozen and cannot process debits.",
        )
    if status != "active":
        raise DomainValidationError(
            "invalid_wallet_status",
            f"Unsupported wallet status: {status}.",
        )

    policy = get_kyc_policy(wallet.get("kyc_tier"))

    if validated_amount > policy.single_transfer_limit_kobo:
        raise DomainValidationError(
            "kyc_single_limit_exceeded",
            (
                f"Amount {format_ngn(validated_amount)} exceeds {policy.label} "
                f"single-transfer limit of {format_ngn(policy.single_transfer_limit_kobo)}."
            ),
        )

    if channel == "ussd" and validated_amount > USSD_SINGLE_TX_CAP_KOBO:
        raise DomainValidationError(
            "ussd_channel_limit_exceeded",
            (
                f"USSD (*894#) transfers are capped at {format_ngn(USSD_SINGLE_TX_CAP_KOBO)} "
                "per transaction."
            ),
        )

    if validated_daily + validated_amount > policy.daily_transfer_limit_kobo:
        raise DomainValidationError(
            "kyc_daily_limit_exceeded",
            (
                f"Cumulative daily spend exceeds {policy.label} "
                f"daily limit of {format_ngn(policy.daily_transfer_limit_kobo)}."
            ),
        )

    fee_kobo = (
        calculate_nibss_nip_fee_kobo(validated_amount, include_emtl=include_emtl)
        if channel == "nibss_nip"
        else 0
    )
    total_debit_kobo = validated_amount + fee_kobo
    balance_kobo = validate_kobo_amount(wallet.get("balance_kobo"), allow_zero=True)

    if balance_kobo < total_debit_kobo:
        raise DomainValidationError(
            "insufficient_funds",
            (
                f"Insufficient balance: required {format_ngn(total_debit_kobo)} "
                f"(including {format_ngn(fee_kobo)} fee), available {format_ngn(balance_kobo)}."
            ),
        )

    return {
        "eligible": True,
        "currency": SUPPORTED_CURRENCY,
        "channel": channel,
        "kyc_tier": policy.tier,
        "amount_kobo": validated_amount,
        "fee_kobo": fee_kobo,
        "total_debit_kobo": total_debit_kobo,
        "remaining_balance_kobo": balance_kobo - total_debit_kobo,
    }


def sanitize_wallet_view(record: dict[str, Any]) -> dict[str, Any]:
    """Project only safe, public wallet fields (NDPA 2023 data minimization).

    Explicitly excludes internal or PII attributes (e.g., BVN, NIN, phone number,
    email) so they can never leak into HTTP responses or structured logs.
    """
    wallet_id = validate_wallet_id(record.get("id"))
    balance_kobo = validate_kobo_amount(record.get("balance_kobo"), allow_zero=True)
    policy = get_kyc_policy(record.get("kyc_tier"))
    status = record.get("status", "active")
    if status not in VALID_WALLET_STATUSES:
        raise DomainValidationError("invalid_wallet_status", f"Unsupported wallet status: {status}.")

    return {
        "id": wallet_id,
        "currency": record.get("currency", SUPPORTED_CURRENCY),
        "balance_kobo": balance_kobo,
        "balance_display": format_ngn(balance_kobo),
        "kyc_tier": policy.tier,
        "status": status,
        "limits": policy.to_public_dict(),
    }
