import hashlib
import inspect
import json
import re
import time
from collections.abc import Iterator, Mapping, Sequence
from decimal import Decimal
from typing import Any, TypedDict, cast
from urllib.parse import urlparse
from uuid import uuid4

import httpx
import structlog
from langchain_core.messages import AIMessage, AIMessageChunk
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..core import secrets
from ..core.vocab import PriceSource, UsageSource
from ..domain.models import AiModel, AiPriceOverride, Provider
from .chat_models import (
    build_chat_model,
    chat_native_schemas,
    reasoning_from_message,
    stream_message_chunks,
    structured_output_supported,
    text_from_content,
    to_langchain_messages,
    usage_from_message,
)
from .language import (
    LanguageSelection,
    PreparedMessages,
    apply_language,
    effective_selection,
)
from .model_pricing import resolve_price
from .model_pricing_data import MODEL_PRICING_COMPILED, MODEL_PRICING_ROWS
from .resolution import resolve_task_models
from .scope import (
    InvalidProviderScope,
    validate_provider_scope,
)
from .speech import (
    SpeechResult,
    SpeechUnsupported,
    speak_with,
)
from .structured import dump_structured
from .tokenizers.accounting import accounting_for, default_accounting
from .tokenizers.accounting import token_count as _token_count
from .transcribe import (
    TranscriptionResult,
    TranscriptionSegment,
    TranscriptionUnsupported,
    transcribe_with,
)
from .types import (
    ImagePart as ImagePart,
)
from .types import (
    Message as Message,
)
from .types import (
    ResolvedModel as ResolvedModel,
)
from .types import (
    StreamChunk as StreamChunk,
)
from .types import (
    TextPart as TextPart,
)
from .types import Usage, UsageHolder

logger = structlog.get_logger(__name__)


class ProviderCredentialUnavailable(RuntimeError):
    """A provider that requires a credential has no usable credential."""


def accepts_keyword(callable_obj: Any, name: str) -> bool:
    try:
        parameters = inspect.signature(callable_obj).parameters
    except (TypeError, ValueError):
        return False
    parameter = parameters.get(name)
    if parameter is not None and parameter.kind in (
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
        inspect.Parameter.KEYWORD_ONLY,
    ):
        return True
    return any(item.kind is inspect.Parameter.VAR_KEYWORD for item in parameters.values())


class OwnerKwargs(TypedDict, total=False):
    owner_user_id: str


def owner_kwargs(callable_obj: Any, owner_user_id: str | None) -> OwnerKwargs:
    """Pass ``owner_user_id`` only to implementations that accept it.

    Production ``LLMGateway`` entry points accept it; lightweight test doubles
    with pre-plan signatures keep working without a TypeError.
    """
    if owner_user_id is None:
        return {}
    if not accepts_keyword(callable_obj, "owner_user_id"):
        return {}
    return {"owner_user_id": owner_user_id}


class TaskUnassigned(RuntimeError):
    def __init__(self, task: str) -> None:
        # Family-uniform wording (matches career's gateway) — surfaced
        # verbatim in the chat failure card with code `ai_not_configured`.
        super().__init__(
            "AI is not configured yet. An admin can add a provider and assign "
            "models in Settings → AI Configuration."
        )
        self.task = task


class ProviderError(RuntimeError):
    def __init__(self, resolved: ResolvedModel, reason: str) -> None:
        auth_hint = (
            " — check the API key in Settings → Providers"
            if "401" in reason or "403" in reason
            else ""
        )
        super().__init__(
            f"provider request for model '{resolved.label}' failed: {reason}{auth_hint}"
        )
        self.model_label = resolved.label


def _is_local_url(base_url: str) -> bool:
    try:
        host = (urlparse(base_url).hostname or "").lower()
        return host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local")
    except ValueError:
        return False


_STATUS_RE = re.compile(r"\b([45]\d\d)\b")


def _error_status(error: BaseException) -> int | None:
    status = getattr(error, "status_code", None)
    if isinstance(status, int):
        return status
    match = _STATUS_RE.search(str(error))
    return int(match.group(1)) if match else None


def _provider_failure(resolved: ResolvedModel, error: Exception) -> ProviderError:
    from .providers.errors import sanitize_provider_error

    status = getattr(error, "status_code", None)
    if isinstance(status, int):
        body = str(error).replace("\n", " ")[:200]
        reason = f"HTTP {status} {body}".strip()
    else:
        root: BaseException = error
        while root.__cause__ is not None:
            root = root.__cause__
        if root is not error:
            reason = f"{type(root).__name__}: {root}"
        elif (found := _error_status(error)) is not None:
            reason = f"HTTP {found} {str(error)[:200]}".strip()
        else:
            reason = f"{type(error).__name__}: {error}"
    return ProviderError(
        resolved,
        sanitize_provider_error(reason, api_key=resolved.api_key),
    )


def is_transient_error(error: BaseException) -> bool:
    status = _error_status(error)
    if status is not None:
        return status >= 500 or status == 429
    cause: BaseException | None = error
    while cause is not None:
        if isinstance(cause, httpx.HTTPError):
            return True
        cause = cause.__cause__
    return False


class BudgetExceeded(RuntimeError):
    def __init__(self, task: str, spent: float, cap: float) -> None:
        super().__init__(
            f"monthly budget for task '{task}' exceeded: ${spent:.2f} spent of "
            f"${cap:.2f} cap — raise the cap in Settings → Tasks"
        )
        self.task = task
        self.spent = spent
        self.cap = cap


_CACHED_TASK_NAMES = frozenset({"chat"})
CACHE_READ_RATE = 0.1


def _resolve_model(
    session: Session,
    model_id: str,
    *,
    owner_user_id: str | None = None,
    system_only: bool = False,
) -> tuple[AiModel, Provider]:
    model = session.get(AiModel, model_id)
    if model is None:
        raise TaskUnassigned("model-missing")
    provider = session.get(Provider, model.provider_id)
    if provider is None or not provider.enabled:
        raise TaskUnassigned(model.external_id)
    scope = validate_provider_scope(session, provider)
    if scope == "system":
        pass
    else:
        if system_only or owner_user_id is None or str(provider.user_id) != str(owner_user_id):
            raise InvalidProviderScope("model provider is outside the active owner scope")
    return model, provider


def _prepared_messages(
    messages: list[Message], task: str, language: LanguageSelection
) -> PreparedMessages:
    prepared = PreparedMessages(apply_language(messages, task=task, language=language))
    prepared.selection = effective_selection(task, language)
    return prepared


class LLMGateway:
    def __init__(
        self,
        session_factory: sessionmaker[Session] | None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 180.0,
        retry_attempts: int = 2,
        retry_wait: float = 0.5,
    ) -> None:
        self._session_factory = session_factory
        self._transport = transport
        self._timeout = timeout
        self._retry_attempts = max(1, retry_attempts)
        self._retry_wait = retry_wait

    @property
    def transport(self) -> httpx.BaseTransport | None:
        return self._transport

    def _check_budget(self, task: str) -> None:
        if self._session_factory is None:
            return
        from datetime import UTC, datetime

        from sqlalchemy import func, select

        from ..domain.models import AiInteraction, TaskAssignment

        month_start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        with self._session_factory() as session:
            assignment = session.get(TaskAssignment, task)
            params = cast(dict[str, Any], (assignment.params or {}) if assignment else {})
            cap_micros = params.get("monthly_cap_micros")
            if cap_micros is None and params.get("monthly_cap_usd") is not None:
                cap_micros = int(Decimal(str(params["monthly_cap_usd"])) * 1_000_000)
            if cap_micros is None:
                return
            spent_micros = (
                session.execute(
                    select(func.coalesce(func.sum(AiInteraction.cost_micros), 0)).where(
                        AiInteraction.context_type == "gateway",
                        AiInteraction.task == task,
                        AiInteraction.created_at >= month_start,
                    )
                ).scalar_one()
                or 0
            )
            if int(spent_micros) >= int(cap_micros):
                raise BudgetExceeded(
                    task, int(spent_micros) / 1_000_000, int(cap_micros) / 1_000_000
                )

    def _ledger(
        self,
        task: str,
        resolved: ResolvedModel | None,
        prompt: str,
        output: str,
        latency_ms: int,
        usage: Usage | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        if self._session_factory is None:
            return
        from ..domain.models import AiInteraction

        if usage is not None:
            tokens_in = usage.tokens_in
            tokens_out = usage.tokens_out
            cached_in = usage.cache_read
        else:
            accounting = (
                accounting_for(resolved.provider_type, resolved.external_id)
                if resolved is not None
                else default_accounting()
            )
            tokens_in = _token_count(prompt, accounting)
            tokens_out = _token_count(output, accounting)
            cached_in = 0
        usage_source = (
            UsageSource.PROVIDER.value if usage is not None else UsageSource.ESTIMATED.value
        )
        estimate_method = None if usage is not None else "heuristic_family_v1"
        cost_micros: int | None = None
        price_source = PriceSource.UNKNOWN.value
        price_version: str | None = None
        try:
            with self._session_factory() as session:
                if resolved is not None:
                    overrides = [
                        {
                            "providerRef": row.provider_ref,
                            "provider": row.provider_key,
                            "model": row.model,
                            "match": row.match,
                            "inputMicrosPerMillion": int(row.input_micros_per_million),
                            "outputMicrosPerMillion": int(row.output_micros_per_million),
                            "metering": row.metering,
                            "id": row.id,
                            "updatedAt": row.updated_at.isoformat() if row.updated_at else None,
                        }
                        for row in session.scalars(select(AiPriceOverride))
                    ]
                    resolution = resolve_price(
                        rows=MODEL_PRICING_ROWS,
                        compiled=MODEL_PRICING_COMPILED,
                        model=resolved.external_id,
                        provider_key=resolved.provider_key,
                        provider_row_id=resolved.provider_id,
                        is_local=resolved.is_local,
                        user_rows=overrides,
                        input_tokens=tokens_in,
                        output_tokens=tokens_out,
                    )
                    if resolution is not None:
                        cost_micros = resolution.cost_micros
                        price_source = resolution.source
                        price_version = resolution.price_version
                row = AiInteraction(
                    context_type="gateway",
                    task=task,
                    model=resolved.label if resolved else None,
                    model_external_id=resolved.external_id if resolved else None,
                    provider_key=resolved.provider_key if resolved else None,
                    input_tokens=tokens_in,
                    output_tokens=tokens_out,
                    cached_input_tokens=cached_in or None,
                    cost_micros=cost_micros,
                    usage_source=usage_source,
                    estimate_method=estimate_method,
                    price_source=price_source,
                    price_version=price_version,
                    latency_ms=latency_ms,
                )
                if metadata:
                    row.metadata_json = dict(metadata)
                session.add(row)
                session.commit()
        except Exception as error:
            from .providers.errors import sanitize_provider_error

            logger.warning(
                "ai_interaction_ledger_failed",
                task=task,
                error=sanitize_provider_error(error),
            )

    def _resolve_chain(
        self,
        task: str,
        model: ResolvedModel | None,
        course_id: str | None = None,
        *,
        owner_user_id: str | None = None,
    ) -> list[ResolvedModel]:
        if model is not None:
            return [model]
        if self._session_factory is None:
            raise TaskUnassigned(task)
        with self._session_factory() as session:
            try:
                resolved = resolve_task_models(
                    session,
                    task,
                    owner_user_id=owner_user_id,
                    course_id=course_id,
                )
            except ValueError as error:
                raise TaskUnassigned(task) from error
            candidates = (
                (resolved.primary.model_id, resolved.primary.source),
                (resolved.fallback.model_id, resolved.fallback.source),
            )
            chain: list[ResolvedModel] = []
            for model_id, source in candidates:
                if model_id is None:
                    continue
                system_layer = source in (
                    "system_task",
                    "system_default",
                    "system_decision_kind",
                    "system_decision_default",
                )
                try:
                    db_model, provider = _resolve_model(
                        session,
                        model_id,
                        owner_user_id=resolved.owner_user_id,
                        system_only=resolved.system_only or system_layer,
                    )
                except TaskUnassigned:
                    continue
                is_local = (
                    bool(provider.is_local)
                    if provider.is_local is not None
                    else _is_local_url(provider.base_url)
                )
                validate_provider_scope(session, provider)
                api_key = secrets.get_secret(str(provider.keyring_ref))
                if api_key is None and not is_local:
                    raise ProviderCredentialUnavailable("provider credential is unavailable")
                chain.append(
                    ResolvedModel(
                        provider_id=provider.id,
                        provider_type=provider.type,
                        base_url=provider.base_url,
                        external_id=db_model.external_id,
                        label=db_model.label,
                        caps=list(db_model.caps or []),
                        api_key=api_key,
                        provider_key=provider.preset_key,
                        is_local=is_local,
                        reasoning_effort=db_model.reasoning_effort,
                        temperature=db_model.temperature,
                        max_tokens=db_model.max_tokens,
                        chat_transport=db_model.chat_transport,
                    )
                )
            if chain:
                return chain
        raise TaskUnassigned(task)

    def resolve(
        self,
        task: str,
        course_id: str | None = None,
        *,
        owner_user_id: str | None = None,
    ) -> ResolvedModel:
        return self._resolve_chain(
            task,
            None,
            course_id,
            **owner_kwargs(self._resolve_chain, owner_user_id),
        )[0]

    def resolve_chain(
        self,
        task: str,
        course_id: str | None = None,
        *,
        owner_user_id: str | None = None,
    ) -> list[ResolvedModel]:
        try:
            return self._resolve_chain(
                task,
                None,
                course_id,
                **owner_kwargs(self._resolve_chain, owner_user_id),
            )
        except TaskUnassigned:
            resolved = self.resolve(
                task,
                course_id,
                **owner_kwargs(self.resolve, owner_user_id),
            )
            if resolved is None:
                raise TaskUnassigned(task) from None
            return [resolved]

    def record_usage(
        self,
        task: str,
        resolved: ResolvedModel,
        prompt: str,
        latency_ms: int,
        *,
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        self._ledger(task, resolved, prompt, "", latency_ms, None, metadata=metadata)

    def _sleep_backoff(self, attempt: int) -> None:
        time.sleep(min(self._retry_wait * (2**attempt), 5.0))

    def _invoke_model(
        self, resolved: ResolvedModel, messages: list[Message]
    ) -> tuple[str, Usage | None]:
        chat_model = build_chat_model(resolved, self._transport, self._timeout)
        langchain_messages = to_langchain_messages(messages)
        response: AIMessage | None = None
        for attempt in range(self._retry_attempts):
            try:
                response = chat_model.invoke(langchain_messages)
                break
            except Exception as error:
                if attempt + 1 >= self._retry_attempts or not is_transient_error(error):
                    raise _provider_failure(resolved, error) from error
                self._sleep_backoff(attempt)
        if response is None:
            raise _provider_failure(resolved, RuntimeError("no response"))
        return text_from_content(response.content).strip(), usage_from_message(response)

    def _prepare_language(
        self, task: str, messages: list[Message]
    ) -> tuple[LanguageSelection, list[Message]]:
        if isinstance(messages, PreparedMessages):
            return messages.selection, messages
        selection = effective_selection(task, None)
        return selection, apply_language(messages, task=task, language=selection)

    def generate(
        self,
        task: str,
        messages: list[Message],
        model: ResolvedModel | None = None,
        course_id: str | None = None,
        *,
        owner_user_id: str | None = None,
    ) -> str:
        selection, effective_messages = self._prepare_language(task, messages)
        self._check_budget(task)
        chain = self._resolve_chain(
            task,
            model,
            course_id,
            **owner_kwargs(self._resolve_chain, owner_user_id),
        )
        started = time.monotonic()
        last_error: ProviderError | None = None
        for resolved in chain:
            try:
                output, usage = self._invoke_model(resolved, effective_messages)
            except ProviderError as error:
                last_error = error
                continue
            self._ledger(
                task,
                resolved,
                _flatten(effective_messages),
                output,
                int((time.monotonic() - started) * 1000),
                usage=usage,
                metadata={
                    "language": selection.audit_value,
                    "language_source": selection.source,
                },
            )
            return output
        assert last_error is not None
        raise last_error

    def generate_structured(
        self,
        task: str,
        messages: list[Message],
        schema: type[Any],
        course_id: str | None = None,
        *,
        owner_user_id: str | None = None,
    ) -> dict[str, Any] | None:
        selection, effective_messages = self._prepare_language(task, messages)
        self._check_budget(task)
        started = time.monotonic()
        last_error: ProviderError | None = None
        try:
            chain = self._resolve_chain(
                task,
                None,
                course_id,
                **owner_kwargs(self._resolve_chain, owner_user_id),
            )
        except TaskUnassigned:
            return None
        for resolved in chain:
            if "tools" not in resolved.caps:
                continue
            try:
                chat_model = build_chat_model(resolved, self._transport, self._timeout)
                if not structured_output_supported(chat_model):
                    continue
                structured = chat_model.with_structured_output(schema, include_raw=True)
                langchain_messages = to_langchain_messages(effective_messages)
                result: Any = None
                for attempt in range(self._retry_attempts):
                    try:
                        result = structured.invoke(langchain_messages)
                        break
                    except Exception as error:
                        if attempt + 1 >= self._retry_attempts or not is_transient_error(error):
                            raise _provider_failure(resolved, error) from error
                        self._sleep_backoff(attempt)
                if not isinstance(result, dict) or result.get("parsed") is None:
                    return None
                raw = result.get("raw")
                usage = usage_from_message(raw) if isinstance(raw, AIMessage) else None
                data = dump_structured(result["parsed"])
                self._ledger(
                    task,
                    resolved,
                    _flatten(effective_messages),
                    json.dumps(data, ensure_ascii=False)[:2000],
                    int((time.monotonic() - started) * 1000),
                    usage=usage,
                    metadata={
                        "language": selection.audit_value,
                        "language_source": selection.source,
                    },
                )
                return data
            except ProviderError as error:
                if _is_schema_unsupported(error):
                    return None
                last_error = error
                continue
        if last_error is not None:
            raise last_error
        return None

    def generate_with_language(
        self,
        task: str,
        messages: list[Message],
        *,
        language: LanguageSelection,
        model: ResolvedModel | None = None,
        course_id: str | None = None,
        owner_user_id: str | None = None,
    ) -> str:
        prepared = _prepared_messages(messages, task, language)
        return self.generate(
            task,
            prepared,
            model,
            course_id,
            **owner_kwargs(self.generate, owner_user_id),
        )

    def generate_structured_with_language(
        self,
        task: str,
        messages: list[Message],
        schema: type[Any],
        *,
        language: LanguageSelection,
        course_id: str | None = None,
        owner_user_id: str | None = None,
    ) -> dict[str, Any] | None:
        prepared = _prepared_messages(messages, task, language)
        return self.generate_structured(
            task,
            prepared,
            schema,
            course_id,
            **owner_kwargs(self.generate_structured, owner_user_id),
        )

    def stream_with_language(
        self,
        task: str,
        messages: list[Message],
        *,
        language: LanguageSelection,
        model: ResolvedModel | None = None,
        course_id: str | None = None,
        owner_user_id: str | None = None,
    ) -> Iterator[str]:
        prepared = _prepared_messages(messages, task, language)
        return self.stream(
            task,
            prepared,
            model,
            course_id,
            **owner_kwargs(self.stream, owner_user_id),
        )

    def stream_events_with_language(
        self,
        task: str,
        messages: list[Message],
        *,
        language: LanguageSelection,
        model: ResolvedModel | None = None,
        course_id: str | None = None,
        bound_tool_keys: frozenset[str] | None = None,
        owner_user_id: str | None = None,
    ) -> Iterator[StreamChunk]:
        prepared = _prepared_messages(messages, task, language)
        return self.stream_events(
            task,
            prepared,
            model,
            course_id,
            bound_tool_keys=bound_tool_keys,
            **owner_kwargs(self.stream_events, owner_user_id),
        )

    def stream_events_with_language_and_chain(
        self,
        task: str,
        messages: list[Message],
        *,
        language: LanguageSelection,
        resolved_chain: Sequence[ResolvedModel],
        model: ResolvedModel | None = None,
        course_id: str | None = None,
        bound_tool_keys: frozenset[str] | None = None,
        owner_user_id: str | None = None,
    ) -> Iterator[StreamChunk]:
        prepared = _prepared_messages(messages, task, language)
        return self._stream_events(
            task,
            prepared,
            model,
            course_id,
            bound_tool_keys=bound_tool_keys,
            resolved_chain=resolved_chain,
            **owner_kwargs(self._stream_events, owner_user_id),
        )

    def stream_events_with_chain(
        self,
        task: str,
        messages: list[Message],
        *,
        resolved_chain: Sequence[ResolvedModel],
        model: ResolvedModel | None = None,
        course_id: str | None = None,
        bound_tool_keys: frozenset[str] | None = None,
        owner_user_id: str | None = None,
    ) -> Iterator[StreamChunk]:
        return self._stream_events(
            task,
            messages,
            model,
            course_id,
            bound_tool_keys=bound_tool_keys,
            resolved_chain=resolved_chain,
            **owner_kwargs(self._stream_events, owner_user_id),
        )

    def transcribe(
        self,
        data: bytes,
        mime: str,
        *,
        language: str | None = None,
        instruction: str | None = None,
        task: str = "transcribe",
        model: ResolvedModel | None = None,
        course_id: str | None = None,
        owner_user_id: str | None = None,
    ) -> TranscriptionResult:
        self._check_budget(task)
        chain = self._resolve_chain(
            task,
            model,
            course_id,
            **owner_kwargs(self._resolve_chain, owner_user_id),
        )
        started = time.monotonic()
        last_error: ProviderError | None = None
        for resolved in chain:
            try:
                text, segments, usage = self._invoke_transcription(
                    resolved, data, mime, language, instruction
                )
            except ProviderError as error:
                last_error = error
                continue
            self._ledger(
                task,
                resolved,
                f"[audio {len(data)} bytes {mime or 'unknown'}]",
                text,
                int((time.monotonic() - started) * 1000),
                usage=usage,
            )
            return TranscriptionResult(text=text, model=resolved.label, segments=segments)
        assert last_error is not None
        raise last_error

    def _invoke_transcription(
        self,
        resolved: ResolvedModel,
        data: bytes,
        mime: str,
        language: str | None,
        instruction: str | None,
    ) -> tuple[str, list[TranscriptionSegment], Usage | None]:
        for attempt in range(self._retry_attempts):
            try:
                with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
                    return transcribe_with(client, resolved, data, mime, language, instruction)
            except TranscriptionUnsupported as error:
                from .providers.errors import sanitize_provider_error

                raise ProviderError(
                    resolved, sanitize_provider_error(error, api_key=resolved.api_key)
                ) from error
            except Exception as error:
                if attempt + 1 >= self._retry_attempts or not is_transient_error(error):
                    raise _provider_failure(resolved, error) from error
                self._sleep_backoff(attempt)
        raise _provider_failure(resolved, RuntimeError("no response"))

    def speak(
        self,
        text: str,
        *,
        voice: str | None = None,
        task: str = "tts",
        model: ResolvedModel | None = None,
        course_id: str | None = None,
        owner_user_id: str | None = None,
    ) -> SpeechResult:
        self._check_budget(task)
        chain = self._resolve_chain(
            task,
            model,
            course_id,
            **owner_kwargs(self._resolve_chain, owner_user_id),
        )
        started = time.monotonic()
        last_error: ProviderError | None = None
        for resolved in chain:
            try:
                audio, mime, usage = self._invoke_speech(resolved, text, voice)
            except ProviderError as error:
                last_error = error
                continue
            self._ledger(
                task,
                resolved,
                f"[tts {len(text)} chars]",
                "",
                int((time.monotonic() - started) * 1000),
                usage=usage,
            )
            return SpeechResult(audio=audio, mime=mime, model=resolved.label)
        assert last_error is not None
        raise last_error

    def _invoke_speech(
        self,
        resolved: ResolvedModel,
        text: str,
        voice: str | None,
    ) -> tuple[bytes, str, Usage | None]:
        for attempt in range(self._retry_attempts):
            try:
                with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
                    return speak_with(client, resolved, text, voice)
            except SpeechUnsupported as error:
                from .providers.errors import sanitize_provider_error

                raise ProviderError(
                    resolved, sanitize_provider_error(error, api_key=resolved.api_key)
                ) from error
            except Exception as error:
                if attempt + 1 >= self._retry_attempts or not is_transient_error(error):
                    raise _provider_failure(resolved, error) from error
                self._sleep_backoff(attempt)
        raise _provider_failure(resolved, RuntimeError("no response"))

    def stream(
        self,
        task: str,
        messages: list[Message],
        model: ResolvedModel | None = None,
        course_id: str | None = None,
        *,
        owner_user_id: str | None = None,
    ) -> Iterator[str]:
        for chunk in self.stream_events(
            task,
            messages,
            model,
            course_id,
            **owner_kwargs(self.stream_events, owner_user_id),
        ):
            if chunk.kind == "text":
                yield chunk.text

    def _stream_model(
        self,
        resolved: ResolvedModel,
        messages: list[Message],
        holder: UsageHolder,
        cache_prefix: bool = False,
        bound_tool_keys: frozenset[str] | None = None,
    ) -> Iterator[StreamChunk]:
        chat_model = build_chat_model(resolved, self._transport, self._timeout)
        if "tools" in resolved.caps and (bound_tool_keys is None or bound_tool_keys):
            streamable = chat_model.bind_tools(chat_native_schemas(bound_tool_keys))
        else:
            streamable = chat_model
        langchain_messages = to_langchain_messages(
            messages,
            cache_prefix=cache_prefix and resolved.provider_type == "anthropic",
        )
        try:
            chunks: Iterator[AIMessage] | None = None
            first: AIMessage | None = None
            for attempt in range(self._retry_attempts):
                try:
                    chunks = stream_message_chunks(streamable, langchain_messages)
                    first = next(chunks, None)
                    break
                except Exception as error:
                    if attempt + 1 >= self._retry_attempts or not is_transient_error(error):
                        raise _provider_failure(resolved, error) from error
                    self._sleep_backoff(attempt)
            if chunks is not None:
                merged: AIMessage | None = None
                if first is not None:
                    merged = first
                    yield from _chunk_events(first, holder)
                for chunk in chunks:
                    if (
                        merged is not None
                        and isinstance(merged, AIMessageChunk)
                        and isinstance(chunk, AIMessageChunk)
                    ):
                        merged = merged + chunk
                    yield from _chunk_events(chunk, holder)
                if merged is not None:
                    yield from _tool_call_events(merged)
        except ProviderError:
            raise
        except Exception as error:
            raise _provider_failure(resolved, error) from error

    def stream_events(
        self,
        task: str,
        messages: list[Message],
        model: ResolvedModel | None = None,
        course_id: str | None = None,
        *,
        bound_tool_keys: frozenset[str] | None = None,
        owner_user_id: str | None = None,
    ) -> Iterator[StreamChunk]:
        return self._stream_events(
            task,
            messages,
            model,
            course_id,
            bound_tool_keys=bound_tool_keys,
            **owner_kwargs(self._stream_events, owner_user_id),
        )

    def _stream_events(
        self,
        task: str,
        messages: list[Message],
        model: ResolvedModel | None = None,
        course_id: str | None = None,
        *,
        bound_tool_keys: frozenset[str] | None = None,
        resolved_chain: Sequence[ResolvedModel] | None = None,
        owner_user_id: str | None = None,
    ) -> Iterator[StreamChunk]:
        selection, effective_messages = self._prepare_language(task, messages)
        self._check_budget(task)
        chain = (
            list(resolved_chain)
            if resolved_chain is not None
            else self._resolve_chain(
                task,
                model,
                course_id,
                **owner_kwargs(self._resolve_chain, owner_user_id),
            )
        )
        if not chain:
            raise TaskUnassigned(task)
        started = time.monotonic()
        buffer: list[str] = []
        last_error: ProviderError | None = None
        completed: ResolvedModel | None = None
        active: ResolvedModel | None = None
        usage: Usage | None = None
        try:
            for resolved in chain:
                holder = UsageHolder()
                active = resolved
                emitted = False
                try:
                    for chunk in self._stream_model(
                        resolved,
                        effective_messages,
                        holder,
                        cache_prefix=task in _CACHED_TASK_NAMES,
                        bound_tool_keys=bound_tool_keys,
                    ):
                        if chunk.kind == "text":
                            buffer.append(chunk.text)
                        emitted = True
                        yield chunk
                except ProviderError as error:
                    if emitted:
                        raise
                    last_error = error
                    continue
                completed = resolved
                usage = holder.usage
                return
        finally:
            self._ledger(
                task,
                completed if completed is not None else active,
                _flatten(effective_messages),
                "".join(buffer),
                int((time.monotonic() - started) * 1000),
                usage=usage,
                metadata={
                    "language": selection.audit_value,
                    "language_source": selection.source,
                },
            )
        if last_error is not None:
            raise last_error


def provider_chain_digest(chain: Sequence[ResolvedModel]) -> str:
    payload: list[dict[str, Any]] = []
    for resolved in chain:
        payload.append(
            {
                "provider_id": resolved.provider_id,
                "provider_type": resolved.provider_type,
                "provider_key": resolved.provider_key,
                "base_url_sha256": hashlib.sha256(
                    (resolved.base_url or "").encode("utf-8")
                ).hexdigest(),
                "external_id": resolved.external_id,
                "label": resolved.label,
                "caps": list(resolved.caps or []),
                "is_local": bool(resolved.is_local),
                "reasoning_effort": resolved.reasoning_effort,
                "temperature": resolved.temperature,
                "max_tokens": resolved.max_tokens,
                "chat_transport": resolved.chat_transport,
            }
        )
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _is_schema_unsupported(error: ProviderError) -> bool:
    message = str(error).lower()
    status = _error_status(error)
    if status is not None and status not in (400, 404, 415, 422):
        return False
    return any(
        token in message
        for token in (
            "response_format",
            "json_schema",
            "schema",
            "structured output",
            "function calling",
            "not supported",
            "unsupported",
            "invalid parameter",
        )
    )


def is_tool_unsupported_error(error: ProviderError) -> bool:
    return _is_schema_unsupported(error)


def _chunk_events(chunk: AIMessage, holder: UsageHolder) -> Iterator[StreamChunk]:
    usage = usage_from_message(chunk)
    if usage is not None:
        holder.usage = usage
    reasoning = reasoning_from_message(chunk)
    if reasoning:
        yield StreamChunk("reasoning", reasoning)
    text = text_from_content(chunk.content)
    if text:
        yield StreamChunk("text", text)


def _tool_call_events(message: AIMessage) -> Iterator[StreamChunk]:
    calls = list(message.tool_calls or [])
    # streamed tool_call_chunks do not always merge into usable parsed
    # `tool_calls` (providers that omit `index` produce split entries with
    # empty args) — fall back to the raw fragments and reassemble them so
    # tool calls are never silently dropped
    usable = bool(calls) and all(
        isinstance(call.get("name"), str)
        and call.get("name")
        and isinstance(call.get("args"), dict)
        and call.get("args")
        for call in calls
    )
    if not usable:
        chunks = getattr(message, "tool_call_chunks", None) or []
        grouped: dict[int, dict[str, Any]] = {}
        order: list[int] = []
        for chunk in chunks:
            index = chunk.get("index")
            name = chunk.get("name")
            if index is None:
                # fragments without an index continue the previous call;
                # a named fragment (or the first one) starts a new group
                index = len(order) if name or not order else order[-1]
            if index not in grouped:
                grouped[index] = {"id": None, "name": "", "args": ""}
                order.append(index)
            entry = grouped[index]
            if name:
                entry["name"] = name
            call_id = chunk.get("id")
            if call_id:
                entry["id"] = call_id
            entry["args"] += chunk.get("args") or ""
        for index in order:
            entry = grouped[index]
            if not entry["name"]:
                continue
            try:
                arguments = json.loads(entry["args"] or "{}")
            except ValueError:
                arguments = {"_raw": entry["args"]}
            if not isinstance(arguments, dict):
                arguments = {"value": arguments}
            yield StreamChunk(
                "tool_call",
                json.dumps(
                    {"id": entry["id"], "name": entry["name"], "arguments": arguments},
                    ensure_ascii=False,
                ),
            )
        return
    for call in calls:
        name = call.get("name")
        arguments = call.get("args")
        call_id = call.get("id")
        if not isinstance(name, str) or not isinstance(arguments, dict):
            continue
        yield StreamChunk(
            "tool_call",
            json.dumps(
                {"id": call_id, "name": name, "arguments": arguments},
                ensure_ascii=False,
            ),
        )


def _flatten(messages: list[Message]) -> str:
    parts: list[str] = []
    for message in messages:
        if isinstance(message.content, str):
            parts.append(message.content)
        else:
            for part in message.content:
                parts.append(getattr(part, "text", ""))
    return "\n".join(parts)


def new_id() -> str:
    return uuid4().hex
