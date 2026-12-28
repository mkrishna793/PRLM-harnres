"""Strict, stdlib-only Antigravity media-preview gate helper (-I -S -B safe)."""
from pathlib import Path
import re

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_STEP = re.compile(r"^[0-9]+$")
_MEDIA = re.compile(r"^media_[0-9]+\.png$")
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_RESOLUTIONS = ("low", "medium", "high")


def allow_media_preview(event, args, *, brain_root=None):
    """Allow read_file only for this conversation's offloaded PNG media previews."""
    if not isinstance(event, dict) or event.get("hookEventName") != "PreToolUse":
        return False
    conv = event.get("conversationId")
    root_conv = event.get("rootConversationId")
    if root_conv and root_conv != conv:
        return False
    if not isinstance(conv, str) or not _UUID.fullmatch(conv):
        return False
    if not isinstance(args, dict) or "Path" not in args or args.keys() - {"Path", "ImageOptions"}:
        return False
    if "ImageOptions" in args:
        opts = args["ImageOptions"]
        if not isinstance(opts, dict) or opts.keys() - {"MediaResolution"}:
            return False
        if "MediaResolution" in opts and opts["MediaResolution"] not in _RESOLUTIONS:
            return False
    raw_path = args["Path"]
    if not isinstance(raw_path, str) or not raw_path or "\x00" in raw_path:
        return False
    p = Path(raw_path)
    if not p.is_absolute() or ".." in p.parts:
        return False
    brain = Path(brain_root) if brain_root is not None else (Path.home() / ".gemini" / "antigravity" / "brain")
    try:
        base = brain / conv / ".system_generated" / "steps"
        base_resolved = base.resolve()
        try:
            rel = p.relative_to(base_resolved)
        except ValueError:
            rel = p.relative_to(base)
    except (OSError, ValueError):
        return False
    if len(rel.parts) != 2 or not _STEP.fullmatch(rel.parts[0]) or not _MEDIA.fullmatch(rel.parts[1]):
        return False
    step_dir = base_resolved / rel.parts[0]
    target = step_dir / rel.parts[1]
    if (base / rel.parts[0]).is_symlink() or step_dir.is_symlink() or p.is_symlink() or target.is_symlink():
        return False
    try:
        if not target.is_file() or target.resolve() != target:
            return False
        with target.open("rb") as f:
            return f.read(8) == _PNG_MAGIC
    except OSError:
        return False
