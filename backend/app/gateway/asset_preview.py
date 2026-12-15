"""Run bounded local preview conversion and cache the result beside the originals."""

import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from deerflow.utils.file_lock import exclusive_file_lock

logger = logging.getLogger(__name__)
OFFICE = {".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".odp", ".rtf"}
VIDEO = {
    ".mp4": "mov",
    ".webm": "matroska,webm",
    ".ogv": "ogg",
    ".mov": "mov",
    ".mkv": "matroska,webm",
    ".avi": "avi",
    ".wmv": "asf",
    ".m4v": "mov,m4v",
    ".mpeg": "mpeg,mpegvideo,mpegts",
    ".mpg": "mpeg,mpegvideo,mpegts",
}
AUDIO = {
    ".mp3": "mp3",
    ".wav": "wav",
    ".ogg": "ogg",
    ".opus": "ogg",
    ".m4a": "mov",
    ".flac": "flac",
    ".aac": "aac",
    ".aiff": "aiff",
    ".wma": "asf",
    ".amr": "amr,amrnb,amrwb",
    ".ac3": "ac3",
}
IMAGE = {
    ".png": "png_pipe,apng",
    ".jpg": "jpeg_pipe",
    ".jpeg": "jpeg_pipe",
    ".gif": "gif",
    ".webp": "webp_pipe",
    ".avif": "mov",
    ".bmp": "bmp_pipe",
    ".ico": "ico",
    ".tiff": "tiff_pipe",
    ".tif": "tiff_pipe",
    ".heic": "mov",
}
PREVIEW_TYPES = (
    ("office", OFFICE, "pdf", "application/pdf"),
    ("image", IMAGE, "jpg", "image/jpeg"),
    ("video", VIDEO, "mp4", "video/mp4"),
    ("audio", AUDIO, "mp3", "audio/mpeg"),
)


def derivative(root: Path, row: dict):
    ext = Path(row["name"]).suffix.lower()
    for kind, formats, output, media_type in PREVIEW_TYPES:
        if ext in formats:
            return root / "previews" / f"{row['id']}-{kind}-v2.{output}", media_type, kind, ext
    return None


def converter(kind):
    if kind == "office":
        executable = os.getenv("HAPPAIN_SOFFICE") or shutil.which("soffice")
        if executable is None and os.name == "nt":
            standard = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "LibreOffice" / "program" / "soffice.com"
            if standard.is_file():
                executable = str(standard)
        return executable
    return os.getenv("HAPPAIN_FFMPEG") or shutil.which("ffmpeg")


def convert(original: Path, target: Path, kind: str, ext: str, executable: str):
    target.parent.mkdir(parents=True, exist_ok=True)
    with exclusive_file_lock(target.parent / (target.name + ".lock")):
        if target.exists():
            return
        failure = target.with_suffix(target.suffix + ".failed")
        try:
            with tempfile.TemporaryDirectory(dir=target.parent) as work:
                directory = Path(work)
                generated = directory / ("source" + target.suffix)
                if kind == "office":
                    source = directory / ("source" + ext)
                    shutil.copyfile(original, source)
                    command = [executable, f"-env:UserInstallation={(directory / 'profile').as_uri()}", "--headless", "--nologo", "--nodefault", "--norestore", "--convert-to", "pdf", "--outdir", str(directory), str(source)]
                    # Headless runs without a user profile and with macro execution disabled.
                    profile = directory / "profile" / "user"
                    profile.mkdir(parents=True)
                    (profile / "registrymodifications.xcu").write_text(
                        '<?xml version="1.0"?><oor:items xmlns:oor="http://openoffice.org/2001/registry">'
                        '<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>'
                        '<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>0</value></prop></item>'
                        "</oor:items>",
                        encoding="utf-8",
                    )
                else:
                    formats = {"image": IMAGE, "video": VIDEO, "audio": AUDIO}[kind][ext]
                    command = [executable, "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-format_whitelist", formats, "-threads", "2"]
                    if "mov" in formats.split(","):
                        command += ["-enable_drefs", "0"]
                    command += ["-i", str(original)]
                    options = {
                        "image": ["-frames:v", "1", "-vf", "scale=2048:2048:force_original_aspect_ratio=decrease"],
                        "video": ["-map", "0:v:0", "-map", "0:a:0?", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-threads", "2", "-c:a", "aac", "-movflags", "+faststart"],
                        "audio": ["-map", "0:a:0", "-c:a", "libmp3lame"],
                    }
                    command += [*options[kind], "-fs", str(2 * 1024**3), str(generated)]
                subprocess.run(command, cwd=directory, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=900 if kind == "video" else 180, check=True)
                if not generated.is_file() or not generated.stat().st_size:
                    raise ValueError("Preview output is missing")
                os.replace(generated, target)
                failure.unlink(missing_ok=True)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            logger.warning("Asset preview conversion failed (%s)", type(exc).__name__)
            failure.touch()
