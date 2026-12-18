from __future__ import annotations

from ...core.vocab import SourceRefusalCode


class SourceError(Exception):
    """Typed source/revision error mapped to a structured route response."""

    status_code = 400
    error_code = "source_error"
    message = "source error"

    def __init__(self, message: str | None = None) -> None:
        self.message = message or type(self).message
        super().__init__(self.message)


class MaterialNotFound(SourceError):
    status_code = 404
    error_code = "material_not_found"
    message = "material not found"


class SourceNotFound(SourceError):
    status_code = 404
    error_code = "source_not_found"
    message = "source not found"


class SourceFeatureDisabled(SourceError):
    status_code = 503
    error_code = "feature_disabled"
    message = "source format is disabled"


class ProjectionBusy(SourceError):
    status_code = 503
    error_code = "projection_busy"
    message = "source projection is busy; retry"


class InvalidSourceRange(SourceError):
    status_code = 422
    error_code = "invalid_source_range"
    message = "invalid source range"


class InvalidCursor(SourceError):
    status_code = 422
    error_code = "invalid_cursor"
    message = "invalid cursor"


class InvalidLimit(SourceError):
    status_code = 422
    error_code = "invalid_limit"
    message = "invalid limit"


class SourceRevisionStale(SourceError):
    status_code = 409
    error_code = "source_revision_stale"
    message = "source revision is stale"


class SourceRefused(SourceError):
    status_code = 409
    error_code = "source_refused"
    message = "source projection was refused"

    def __init__(self, refusal_code: str | None = None) -> None:
        self.refusal_code = refusal_code
        super().__init__(type(self).message)


class SourceSelectionTooLarge(SourceError):
    status_code = 413
    error_code = "evidence_too_large"
    message = "selection exceeds 65536 UTF-8 bytes"


class SourceSelectionInvalidText(SourceError):
    status_code = 422
    error_code = "validation_error"
    message = "source selection text is invalid"


class SourceRefusal(SourceError):
    """Deterministic projector refusal carrying the closed refusal code."""

    status_code = 422
    message = "source projection refused"

    def __init__(self, refusal_code: SourceRefusalCode | str, message: str | None = None) -> None:
        try:
            self.refusal_code = SourceRefusalCode(refusal_code).value
        except ValueError:
            self.refusal_code = SourceRefusalCode.PROJECTION_FAILED.value
        self.error_code = self.refusal_code
        super().__init__(message or type(self).message)


class SourceProjectionCancelled(Exception):
    """Cancellation signal from an interrupted projection; never persisted."""

    message = "source projection cancelled"

    def __init__(self) -> None:
        super().__init__(type(self).message)
