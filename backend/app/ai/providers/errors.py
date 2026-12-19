import re
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

import httpx

from ...core.vocab import ProviderErrorCode
from .presets import guess_preset_for_key

CONNECTION_FAILURE_PATTERN = re.compile(
    r"ECONNREFUSED|connection refused|connect call failed|failed to establish"
    r"|ENOTFOUND|ECONNRESET|network",
    re.IGNORECASE,
)
REGION_PATTERN = re.compile(
    r"region|country|geo|not available in|unavailable in your|unsupported_country",
    re.IGNORECASE,
)
CREDIT_PATTERN = re.compile(
    r"insufficient_quota|insufficient (?:credit|quota|balance)|billing",
    re.IGNORECASE,
)

_URL_PATTERN = re.compile(r"https?://[^\s'\"<>]+")
_BEARER_PATTERN = re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]+")
_KEY_HEADER_PATTERN = re.compile(
    r"(?i)\b(x-goog-api-key|x-api-key|api[_-]?key|authorization)\s*[:=]\s*([^\s,;'\"]+)"
)
_QUERY_CREDENTIAL_PATTERN = re.compile(
    r"(?i)([?&](?:key|api[_-]?key|apikey|access[_-]?token|auth[_-]?token|token|"
    r"secret|client[_-]?secret|password)=)[^&\s#]+"
)
_KNOWN_KEY_PATTERN = re.compile(
    r"\b(?:AIza[0-9A-Za-z_-]{16,}|sk-[A-Za-z0-9_-]{8,}|gsk_[A-Za-z0-9_-]{8,}|"
    r"hf_[A-Za-z0-9_-]{8,}|xai-[A-Za-z0-9_-]{8,}|pk-[A-Za-z0-9_-]{8,})\b"
)


def _scrub_url(match: re.Match[str]) -> str:
    raw = match.group(0)
    trailing = ""
    while raw and raw[-1] in ").,;]":
        trailing = raw[-1] + trailing
        raw = raw[:-1]
    try:
        parts = urlsplit(raw)
        host = parts.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        try:
            port = parts.port
        except ValueError:
            port = None
        netloc = f"{host}:{port}" if port is not None else host
        cleaned = urlunsplit((parts.scheme, netloc, parts.path, "", ""))
    except ValueError:
        cleaned = "[redacted-url]"
    return cleaned + trailing


def sanitize_provider_error(error: object, *, api_key: str | None = None) -> str:
    """Bounded provider error text with credentials/URL query stripped.

    Raw transport exceptions can echo request URLs (including query-string API
    keys), userinfo or headers. Never persist or return that text directly:
    strip URL credentials/query/fragment and common credential shapes, remove
    the exact live key when known, and cap the result.
    """
    text = str(error)
    if not text:
        text = (
            error.__class__.__name__ if isinstance(error, BaseException) else type(error).__name__
        )
    text = _URL_PATTERN.sub(_scrub_url, text)
    if api_key:
        text = text.replace(api_key, "[redacted]")
    text = _QUERY_CREDENTIAL_PATTERN.sub(r"\1[redacted]", text)
    text = _BEARER_PATTERN.sub(r"\1[redacted]", text)
    text = _KEY_HEADER_PATTERN.sub(r"\1=[redacted]", text)
    text = _KNOWN_KEY_PATTERN.sub("[redacted]", text)
    return text.strip()[:300]


@dataclass(frozen=True)
class ClassifiedProviderError:
    code: ProviderErrorCode
    suspected_vendor: str | None = None


def extract_error_status(message: str) -> int | None:
    match = re.search(r"status (\d{3})", message)
    return int(match.group(1)) if match else None


def classify_provider_error(
    error: Exception,
    *,
    local_provider: bool,
    api_key: str | None = None,
    attempted_preset: str | None = None,
) -> ClassifiedProviderError:
    message = str(error)
    if isinstance(error, httpx.TimeoutException):
        return ClassifiedProviderError(code=ProviderErrorCode.TIMEOUT)
    if (
        isinstance(error, httpx.TransportError) or CONNECTION_FAILURE_PATTERN.search(message)
    ) and local_provider:
        return ClassifiedProviderError(code=ProviderErrorCode.LOCAL_NOT_RUNNING)

    status: int | None = None
    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
    else:
        status = extract_error_status(message)

    if status == 401:
        classified = ClassifiedProviderError(code=ProviderErrorCode.INVALID_KEY)
        if attempted_preset:
            guess = guess_preset_for_key(api_key)
            if guess and guess != attempted_preset:
                classified = ClassifiedProviderError(
                    code=ProviderErrorCode.INVALID_KEY, suspected_vendor=guess
                )
        return classified
    if status == 402 or CREDIT_PATTERN.search(message):
        return ClassifiedProviderError(code=ProviderErrorCode.INSUFFICIENT_CREDIT)
    if status == 429:
        return ClassifiedProviderError(code=ProviderErrorCode.NEW_USER_QUOTA)
    if status == 403 and REGION_PATTERN.search(message):
        return ClassifiedProviderError(code=ProviderErrorCode.REGION_UNAVAILABLE)
    return ClassifiedProviderError(code=ProviderErrorCode.UNKNOWN)
