"""Точка подключения локальной модели для проверки кандидатов."""

from src.matcher.candidates import CandidatePair, PreparedCard


class ModelRequest(CandidatePair):
    left: PreparedCard
    right: PreparedCard


def classify_pair(request: ModelRequest) -> str | None:
    """Заглушка до подключения модели. None означает отсутствие классификации."""
    return None
