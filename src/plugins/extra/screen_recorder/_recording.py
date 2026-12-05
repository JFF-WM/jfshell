"""Pure helpers of the screen recorder plugin.

Nothing here touches the compositor, the GPU or the disk. The wire encoding
helpers, the layouts of the messages sent to ``jff-desktop-encode`` and the
choices (codec, buffer format, file names) live here so they can be tested on
their own. ``_session`` does the I/O.
"""

import os
import shutil
import struct
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

HELPER_NAME = "jff-desktop-encode"
HELPER_MAGIC = 0x4A464631
MSG_SETUP, MSG_FRAME, MSG_STOP = 1, 2, 3
# A setup with a crop rectangle after it. A helper too old for it refuses the kind.
MSG_SETUP_REGION = 4
CROP_FORMAT = "<4I"
SETUP_FORMAT = "<9IQ4I4I32s128s1024s256s"
FRAME_FORMAT = "<IIQ"

FOURCC_ARGB8888, FOURCC_XRGB8888 = 0x34325241, 0x34325258
DRM_MODIFIER_LINEAR = 0
GPU_CODECS = {"libx264": "h264_vaapi", "libx265": "hevc_vaapi"}
H264_MAX_SIDE = 4096


class RecorderError(Exception):
    """The recording can't start or can't go on."""


@dataclass(frozen=True)
class RecordingSettings:
    """Everything one recording needs.

    Attributes:
        encoder: Path of the ``jff-desktop-encode`` executable.
        out_file: File to write; later files get ``-2``, ``-3``, ... in the name.
        fps: Frame rate of the file.
        crf: VAAPI quantizer, lower is better.
        cursor: Paint the pointer into the picture.
        linear: Only linear buffers, for a GPU that won't import tiled ones.
        codec: VAAPI encoder name, None to choose from the picture size.
        output: Name of the one monitor to record, None for every monitor.
        audio: PulseAudio / PipeWire source to record with the picture, None for none.
        window: Id (as ``jff msg windows`` reports it) of the one window to record,
            None for a monitor. A window wins over ``output``.
    """

    encoder: str
    out_file: str
    fps: int = 30
    crf: int = 23
    cursor: bool = False
    linear: bool = False
    codec: Optional[str] = None
    output: Optional[str] = None
    audio: Optional[str] = None
    window: Optional[str] = None


def build_settings(
    encoder: str,
    out_file: str,
    fps: object,
    crf: object,
    cursor: object,
    linear: object,
    codec: object,
    output: object = None,
    audio: object = None,
    window: object = None,
) -> RecordingSettings:
    """Turn raw configuration values into validated recording settings.

    Args:
        encoder: Path of the ``jff-desktop-encode`` executable.
        out_file: File to write.
        fps: Frame rate, anything ``int()`` takes.
        crf: Quantizer, anything ``int()`` takes.
        cursor: Truthy to paint the pointer.
        linear: Truthy to ask for linear buffers only.
        codec: Encoder name; an empty value means automatic.
        output: Name of the one monitor to record; empty means every monitor.
        audio: Name of the audio source to record; empty means no audio.
        window: Id of the one window to record; empty means no window.

    Returns:
        The settings.

    Raises:
        RecorderError: A value is not usable.
    """
    try:
        frame_rate = int(fps)  # type: ignore[call-overload]
        quantizer = int(crf)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        raise RecorderError("fps and crf must be whole numbers") from None
    if frame_rate < 1:
        raise RecorderError("fps must be at least 1")
    if quantizer < 0:
        raise RecorderError("crf can't be negative")
    name = str(codec).strip() if codec else ""
    return RecordingSettings(
        encoder=encoder,
        out_file=out_file,
        fps=frame_rate,
        crf=quantizer,
        cursor=bool(cursor),
        linear=bool(linear),
        codec=name or None,
        output=str(output).strip() or None if output else None,
        audio=str(audio).strip() or None if audio else None,
        window=str(window).strip() or None if window not in (None, "") else None,
    )


def output_names(outputs: Optional[List[Dict[str, Any]]]) -> List[str]:
    """Names of the monitors in a list as the compositor IPC gives it.

    Args:
        outputs: Entries with a ``name`` key; None counts as empty.

    Returns:
        The names, sorted, without empty or repeated ones.
    """
    names = {o.get("name") for o in outputs or [] if o.get("name")}
    return sorted(str(name) for name in names)


def find_encoder(
    which: Optional[Callable[[str], Optional[str]]] = None,
) -> Optional[str]:
    """Locate the GPU encoder helper.

    Args:
        which: Lookup function, ``shutil.which`` when omitted.

    Returns:
        The path of ``jff-desktop-encode`` in PATH, or None when it is not there.
    """
    lookup = which if which is not None else shutil.which
    return lookup(HELPER_NAME)


def data_home() -> str:
    """The user's jfshell data folder: ``$XDG_DATA_HOME/jfshell`` or ``~/.local/share/jfshell``."""
    base = os.environ.get("XDG_DATA_HOME") or "~/.local/share"
    return os.path.join(os.path.expanduser(base), "jfshell")


def local_encoder_path(prefix: Optional[str] = None) -> str:
    """Where the helper built by the plugin is installed.

    Args:
        prefix: Install prefix, the jfshell data folder when omitted.

    Returns:
        ``prefix/bin/jff-desktop-encode``.
    """
    base = prefix if prefix is not None else data_home()
    return os.path.join(base, "bin", HELPER_NAME)


def find_helper(
    which: Optional[Callable[[str], Optional[str]]] = None,
    prefix: Optional[str] = None,
) -> Optional[str]:
    """Locate the GPU encoder helper in PATH, then where the plugin builds it.

    Args:
        which: Lookup function, ``shutil.which`` when omitted.
        prefix: Install prefix of the built helper, the jfshell data folder when omitted.

    Returns:
        The path of the helper, or None when it is in neither place.
    """
    found = find_encoder(which)
    if found:
        return found
    built = local_encoder_path(prefix)
    return built if os.access(built, os.X_OK) else None


def output_path(directory: str, now: datetime) -> str:
    """Name of the file for a recording that starts at ``now``.

    Args:
        directory: Folder of the recordings.
        now: Start time of the recording.

    Returns:
        ``directory/jfshell-recording-YYYYMMDD_HHMMSS.mp4``.
    """
    return os.path.join(directory, f"jfshell-recording-{now:%Y%m%d_%H%M%S}.mp4")


def segment_path(out_file: str, number: int) -> str:
    """Name of the file of one segment.

    When a monitor is added, removed or changed the picture changes size and a
    new file is started.

    Args:
        out_file: File of the first segment.
        number: 1-based segment number.

    Returns:
        ``out_file`` for the first segment, else ``name-N.ext``.
    """
    if number == 1:
        return out_file
    base, ext = os.path.splitext(out_file)
    return f"{base}-{number}{ext}"


def gpu_codec(codec: Optional[str], size: Tuple[int, int]) -> Optional[str]:
    """The VAAPI encoder to use for a picture.

    Args:
        codec: Encoder asked for, None to choose.
        size: Width and height of the picture.

    Returns:
        The VAAPI encoder name, or None when ``codec`` has no VAAPI encoder.
    """
    if codec is None:
        return "hevc_vaapi" if max(size) > H264_MAX_SIDE else "h264_vaapi"
    if codec.endswith("_vaapi"):
        return codec
    return GPU_CODECS.get(codec)


def choose_format(
    dma_formats: Dict[int, List[int]], linear: bool
) -> Tuple[int, List[int]]:
    """Pick the dmabuf format and modifiers to allocate with.

    Args:
        dma_formats: Modifiers jff offers, by DRM fourcc.
        linear: Keep only the linear modifier.

    Returns:
        The fourcc (Xrgb8888 first, else Argb8888) and its usable modifiers.

    Raises:
        RecorderError: No usable format is offered.
    """
    fmt = next(
        (f for f in (FOURCC_XRGB8888, FOURCC_ARGB8888) if f in dma_formats), None
    )
    if fmt is None:
        raise RecorderError("no Argb8888 / Xrgb8888 dmabuf format offered")
    modifiers = dma_formats[fmt]
    if linear:
        modifiers = [m for m in modifiers if m == DRM_MODIFIER_LINEAR]
        if not modifiers:
            raise RecorderError("jff does not offer a linear modifier")
    return fmt, modifiers


def pack_setup(
    size: Tuple[int, int],
    fourcc: int,
    buffer_count: int,
    modifier: int,
    layout: List[Tuple[int, int]],
    fps: int,
    crf: int,
    codec: str,
    node: str,
    out_file: str,
    audio: str = "",
    crop: Optional[Tuple[int, int, int, int]] = None,
) -> bytes:
    """Build the setup message for ``jff-desktop-encode``.

    Args:
        size: Width and height of the picture.
        fourcc: DRM format of the buffers.
        buffer_count: Number of dmabufs that follow as file descriptors.
        modifier: DRM modifier of the buffers.
        layout: (offset, stride) of each plane, at most four.
        fps: Frame rate of the file.
        crf: Quantizer.
        codec: VAAPI encoder name.
        node: Render node the buffers live on.
        out_file: File the helper writes.
        audio: Audio source the helper records into the file, empty for none.
        crop: (x, y, width, height) of the only part to encode, None for all.

    Returns:
        The message.

    Raises:
        RecorderError: A text does not fit its field or there are too many planes.
    """
    if len(layout) > 4:
        raise RecorderError("a buffer with more than four planes can't be sent")
    texts = []
    for name, text, field in (
        ("codec", codec, 32),
        ("render node", node, 128),
        ("output path", out_file, 1024),
        ("audio source", audio, 256),
    ):
        raw = text.encode()
        if len(raw) >= field:
            raise RecorderError(f"the {name} is too long to send to the encoder")
        texts.append(raw)
    padded = list(layout) + [(0, 0)] * (4 - len(layout))
    message = struct.pack(
        SETUP_FORMAT,
        MSG_SETUP if crop is None else MSG_SETUP_REGION,
        HELPER_MAGIC,
        size[0],
        size[1],
        fourcc,
        buffer_count,
        len(layout),
        fps,
        crf,
        modifier,
        *[offset for offset, _ in padded],
        *[stride for _, stride in padded],
        *texts,
    )
    return message if crop is None else message + struct.pack(CROP_FORMAT, *crop)


def pack_frame(kind: int, index: int, micros: int) -> bytes:
    """Build a frame or stop message for the helper.

    Args:
        kind: ``MSG_FRAME`` or ``MSG_STOP``.
        index: Buffer to encode (0 for a stop).
        micros: Time since the start of the file, in microseconds.

    Returns:
        The message.
    """
    return struct.pack(FRAME_FORMAT, kind, index, micros)


def u32(*values: int) -> bytes:
    """Little endian unsigned 32 bit words, as the Wayland wire wants them."""
    return b"".join(struct.pack("<I", v & 0xFFFFFFFF) for v in values)


def i32(*values: int) -> bytes:
    """Little endian signed 32 bit words."""
    return b"".join(struct.pack("<i", v) for v in values)


def pad(data: bytes) -> bytes:
    """Pad to a multiple of four bytes."""
    return data + b"\0" * (-len(data) % 4)


def string(text: str) -> bytes:
    """A Wayland string argument: length, text, NUL, padding."""
    raw = text.encode() + b"\0"
    return struct.pack("<I", len(raw)) + pad(raw)


def read_string(body: bytes, at: int) -> Tuple[str, int]:
    """Read a Wayland string argument.

    Args:
        body: Message body.
        at: Offset of the string's length word.

    Returns:
        The text and the offset after the string.
    """
    (length,) = struct.unpack_from("<I", body, at)
    text = body[at + 4 : at + 4 + length - 1].decode(errors="replace")
    return text, at + 4 + ((length + 3) & ~3)
