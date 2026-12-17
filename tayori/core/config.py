"""Process-level defaults; keep dynamic environment reads at their existing call sites."""
import os

MAX_ATTACHMENT_BYTES = int(os.getenv("MAX_ATTACHMENT_BYTES","10485760"))
MAX_WORKSPACE_ATTACHMENT_BYTES = int(os.getenv("MAX_WORKSPACE_ATTACHMENT_BYTES","104857600"))
ATTACHMENT_DOWNLOAD_TTL = 300
ATTACHMENT_UPLOAD_TTL = 300
INLINE_IMAGE_TYPES = frozenset(("image/png", "image/jpeg", "image/gif", "image/webp"))
