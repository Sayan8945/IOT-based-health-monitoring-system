"""Abstract base classes for backend domain and MongoDB document models."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict


class BaseDocumentModel(ABC):
    """Contract enforced on all MongoDB document dataclasses."""

    @abstractmethod
    def to_dict(self) -> Dict[str, Any]:
        """Serialize this model into a MongoDB-ready dictionary."""
