from abc import ABC, abstractmethod
from dataclasses import dataclass

from sqlalchemy.orm import Session


@dataclass(frozen=True)
class OcrPageResult:
    markdown: str
    raw_text: str


class OcrEngine(ABC):
    @abstractmethod
    def ocr_image(
        self,
        data: bytes,
        mime: str,
        *,
        context: str = "",
        instruction: str | None = None,
        session: Session | None = None,
        preprocess: str = "auto",
        course_id: str | None = None,
        owner_user_id: str | None = None,
    ) -> OcrPageResult:
        raise NotImplementedError
