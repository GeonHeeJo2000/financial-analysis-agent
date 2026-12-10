"""요약 결과 스키마.

자유 텍스트만 저장하면 나중에 시계열로 정량화하기 어렵기 때문에,
어조(tone)·핵심 수치·리스크 토픽을 구조화된 필드로 함께 받는다.
"""
import json
import re

from pydantic import BaseModel, Field, ValidationError


class KeyFigure(BaseModel):
    name: str                       # 예: "기준금리"
    value: float | str              # 예: 2.5
    unit: str = ""                  # 예: "%"


class ReportSummary(BaseModel):
    summary: str = Field(description="보고서 핵심 내용 3~5문장 요약")
    key_points: list[str] = Field(description="핵심 포인트 3~5개")
    key_figures: list[KeyFigure] = Field(default_factory=list, description="본문에 나온 주요 수치")
    tone: float = Field(ge=-1, le=1, description="-1(완화·낙관) ~ +1(긴축·경계)")
    risk_topics: list[str] = Field(default_factory=list, description="언급된 리스크 주제")

    def factual_text(self) -> str:
        """원문과 대조할 수 있는 사실 서술 부분(요약·핵심 포인트·수치)만 이어붙인다."""
        figures = [f"{f.name} {f.value}{f.unit}" for f in self.key_figures]
        return "\n".join([self.summary, *self.key_points, *figures])


# 프롬프트에 넣을 JSON 예시 (스키마를 말로 설명하는 것보다 모델이 잘 따른다)
JSON_EXAMPLE = json.dumps({
    "summary": "한국은행은 ... 3~5문장",
    "key_points": ["...", "..."],
    "key_figures": [{"name": "기준금리", "value": 2.5, "unit": "%"}],
    "tone": 0.2,
    "risk_topics": ["가계부채", "환율"],
}, ensure_ascii=False, indent=2)


def parse_summary(text: str) -> ReportSummary | None:
    """모델 응답에서 JSON 블록을 찾아 검증한다. 실패하면 None."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)  # 추론 모델의 사고 과정 제거
    match = re.search(r"\{.*\}", text, flags=re.S)
    if not match:
        return None
    try:
        return ReportSummary.model_validate_json(match.group())
    except ValidationError:
        return None
