"""On-device face enrollment and recognition (YuNet + SFace).

Nothing leaves the Pi. Unknown faces are never stored. Raw enrollment photos
are deleted after embeddings are written.
"""

from .models import MODEL_SPECS, ensure_models
from .service import FaceService
from .store import FaceStore

__all__ = ["FaceService", "FaceStore", "MODEL_SPECS", "ensure_models"]
