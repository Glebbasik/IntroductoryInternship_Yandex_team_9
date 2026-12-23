"""Отбор пар по нормализованным полям карточек для последующей классификации."""

from .candidates import CandidatePair, PreparedCard, build_pairs

__all__ = ["CandidatePair", "PreparedCard", "build_pairs"]
