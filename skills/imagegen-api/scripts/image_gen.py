"""Generate or edit images with the OpenAI Images API."""
from __future__ import annotations

import argparse
import base64
import binascii
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPException, HTTPSConnection
from io import BytesIO
import json
import os
from pathlib import Path
import re
from shutil import copy2
from tempfile import NamedTemporaryFile, mkdtemp
from threading import Event
from time import time
from uuid import uuid4


STILL_FORMATS = {"png": "PNG", "jpeg": "JPEG", "webp": "WEBP"}
FORMATS = {**STILL_FORMATS, "gif": "GIF"}
SUFFIX_FORMATS = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp", ".gif": "gif"}
GIF_DEFAULT_FRAMES = 9
GIF_DEFAULT_DURATION_MS = 200
CREDIT_EXHAUSTED = "credit_balance_exhausted"
CREDIT_RETRY_SECONDS = 3600
CREDENTIAL_TARGET = "CodexImageGenAPI/OpenAI"
QUALITIES = ("low", "medium", "high", "xhigh", "max", "auto")
BACKGROUNDS = ("auto", "opaque", "transparent")
COMPLEXITIES = ("low", "medium", "high")
BATCH_FIELDS = {"prompt", "out", "size", "quality", "background", "output_format",
                "output_compression", "complexity", "n", "variant", "frame_count", "frame_duration_ms",
                "downscale_max_dim", "downscale_suffix", "api_only"}


class ImageGenError(Exception):
    pass


class OpenAIRequestError(ImageGenError):
    def __init__(self, status, request_id, fields):
        self.status = status
        self.request_id = request_id
        self.code = fields.get("code")
        details = "".join(f", {field}={value}" for field, value in fields.items())
        super().__init__(f"OpenAI HTTP {status} (request {request_id or 'unavailable'}{details}).")

    @property
    def credit_exhausted(self):
        return self.status == 429 and self.code == CREDIT_EXHAUSTED


class ImageOutputError(ImageGenError):
    def __init__(self, error, result):
        self.result = result
        paths = result["outputs"] + result.get("outputs_downscaled", [])
        super().__init__(f"{error} (OpenAI request {result['request_id'] or 'unavailable'}; "
                         f"saved paths: {', '.join(paths) or 'none'}).")


@dataclass
class Job:
    endpoint: str
    payload: dict
    outputs: list[Path]
    images: list[Path]
    guide: tuple[str, Path] | None = None
    downscale_max_dim: int | None = None
    downscaled: list[Path] = field(default_factory=list)
    native_compatible: bool = False

    def describe(self):
        result = {"endpoint": self.endpoint, **self.payload,
                  "outputs": [str(path) for path in self.outputs]}
        if self.images:
            result["images"] = [str(path) for path in self.images]
        if self.guide:
            field, path = self.guide
            result[field] = str(path)
        if self.downscaled:
            result["outputs_downscaled"] = [str(path) for path in self.downscaled]
            result["downscale_max_dim"] = self.downscale_max_dim
        return result


def emit(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def require_choice(value, allowed, name):
    if not isinstance(value, str) or value not in allowed:
        raise ImageGenError(f"{name} must be one of {', '.join(allowed)}.")


def require_range(value, low, high, name):
    if type(value) is not int or not low <= value <= high:
        raise ImageGenError(f"{name} must be an integer between {low} and {high}.")


def image_size(value, *, gif=False):
    if value == "auto":
        return None
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,3}x[1-9][0-9]{0,3}", value):
        raise ImageGenError("size must be auto or WIDTHxHEIGHT, such as 1024x1024.")
    width, height = map(int, value.split("x"))
    if gif:
        if width % 16 or height % 16:
            raise ImageGenError("GIF frame dimensions must be multiples of 16.")
        return width, height
    if (width % 16 or height % 16 or max(width, height) > 3840
            or max(width, height) > 3 * min(width, height)
            or not 655_360 <= width * height <= 8_294_400):
        raise ImageGenError("size needs 16-pixel steps, edges up to 3840, a ratio up to 3:1, "
                            "and an area of 655360 to 8294400 pixels.")
    return width, height


def prepare_job(options, output, images=None, guide=None):
    prompt = options["prompt"]
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 32_000:
        raise ImageGenError("prompt must contain 1 to 32000 characters.")
    try:
        prompt.encode("utf-8")
    except UnicodeEncodeError:
        raise ImageGenError("Prompt contains invalid Unicode.") from None
    images = images or []
    quality = options["quality"]
    explicit_variant = options["variant"]
    variant = "sunburst" if explicit_variant is None else explicit_variant
    background = options["background"]
    size = options["size"]
    count = options["n"]
    require_choice(quality, QUALITIES, "quality")
    require_choice(variant, ("flare", "sunburst"), "variant")
    require_choice(background, BACKGROUNDS, "background")
    require_range(count, 1, 10, "n")
    output_format = options["output_format"]
    if output_format is None:
        output_format = SUFFIX_FORMATS.get(output.suffix.lower(), "png")
    require_choice(output_format, FORMATS, "output format")
    if output.suffix:
        if SUFFIX_FORMATS.get(output.suffix.lower()) != output_format:
            raise ImageGenError(f"Output suffix must match {output_format}: {output}")
    else:
        output = output.with_suffix(f".{output_format}")
    gif = output_format == "gif"
    image_size(size, gif=gif)
    if background == "transparent" and output_format not in ("png", "webp"):
        raise ImageGenError("Transparent output requires PNG or WebP.")

    payload = {"model": f"gpt-image-2.6-{variant}", "prompt": prompt, "quality": quality, "size": size,
               "background": background, "output_format": output_format, "n": count}
    frame_count = options["frame_count"]
    frame_duration = options["frame_duration_ms"]
    if gif:
        if guide and guide[0] == "mask":
            raise ImageGenError("GIF output does not support masks. Use a still reference image.")
        frame_count = GIF_DEFAULT_FRAMES if frame_count is None else frame_count
        frame_duration = GIF_DEFAULT_DURATION_MS if frame_duration is None else frame_duration
        require_range(frame_count, 2, 16, "frame count")
        require_range(frame_duration, 20, 2000, "frame duration (ms)")
        payload.update(frame_count=frame_count, frame_duration_ms=frame_duration)
    elif frame_count is not None or frame_duration is not None:
        raise ImageGenError("Frame count and frame duration require GIF output.")
    if options["output_compression"] is not None:
        require_range(options["output_compression"], 0, 100, "output compression")
        if output_format not in ("jpeg", "webp"):
            raise ImageGenError("Output compression requires JPEG or WebP.")
        payload["output_compression"] = options["output_compression"]
    if options["complexity"] is not None:
        require_choice(options["complexity"], COMPLEXITIES, "complexity")
        payload["complexity"] = options["complexity"]
    if len(images) > 16:
        raise ImageGenError("Use up to 16 input images.")
    outputs = [output]
    if count > 1:
        outputs = [output.with_stem(f"{output.stem}-{index}") for index in range(1, count + 1)]
    max_dim = options.get("downscale_max_dim")
    downscaled = []
    if max_dim is not None:
        if type(max_dim) is not int or max_dim < 1:
            raise ImageGenError("Downscale maximum dimension must be a positive integer.")
        if gif:
            raise ImageGenError("Downscaled copies require PNG, JPEG or WebP output.")
        suffix = options.get("downscale_suffix", "-web")
        if not isinstance(suffix, str) or not suffix.strip() or any(char in suffix for char in '/\\:\0'):
            raise ImageGenError("Downscale suffix must be a nonempty filename suffix.")
        if not suffix.startswith(("-", "_")):
            suffix = "-" + suffix
        downscaled = [path.with_stem(path.stem + suffix) for path in outputs]

    endpoint = "/v1/images/edits" if images else "/v1/images/generations"
    api_only = options.get("api_only", False)
    if type(api_only) is not bool:
        raise ImageGenError("api_only must be true or false.")
    native_compatible = (not api_only and explicit_variant is None and output_format == "png"
                         and size == "auto" and guide is None and "complexity" not in payload
                         and quality in ("auto", "low", "medium"))
    return Job(endpoint, payload, outputs, images, guide, downscale_max_dim=max_dim,
               downscaled=downscaled, native_compatible=native_compatible)


def pillow_image():
    try:
        from PIL import Image
    except ImportError:
        raise ImageGenError("Install Pillow with python -m pip install Pillow.") from None
    return Image


def inspect_image(data, label, *, check_alpha=False, oriented=False):
    Image = pillow_image()
    try:
        with Image.open(BytesIO(data), formats=list(STILL_FORMATS.values())) as img:
            width, height = img.size
            if oriented and img.getexif().get(274) in (5, 6, 7, 8):
                width, height = height, width
            format_name = img.format
            if getattr(img, "is_animated", False):
                raise ImageGenError(f"{label} must contain one frame.")
            if check_alpha:
                alpha = img.convert("RGBA").getchannel("A").getextrema()
            else:
                img.load()
                alpha = None
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ImageGenError(f"Cannot read {label} as PNG, JPEG or WebP: {exc}") from None
    return format_name, (width, height), alpha


def read_input(path, *, field="image", first_size=None):
    limit = 4_000_000 if field == "mask" else 50_000_000
    if not path.is_file() or path.stat().st_size >= limit:
        raise ImageGenError(f"{field} must be a file under {limit // 1_000_000} MB: {path}")
    with path.open("rb") as source:
        data = source.read(limit)
    if len(data) >= limit:
        raise ImageGenError(f"{field} must be under {limit // 1_000_000} MB: {path}")
    image_format, size, alpha = inspect_image(
        data, path, check_alpha=field != "image", oriented=True)
    if field != "image" and (image_format != "PNG" or size != first_size or alpha[0] != 0):
        raise ImageGenError(f"{field} must be a PNG matching the first image dimensions "
                            f"with fully transparent pixels: {path}")
    if field == "markup" and size[0] * size[1] > 16_777_216:
        raise ImageGenError("The first image and markup must each fit within 16777216 pixels.")
    return data, image_format.lower(), size


def edit_parts(job):
    parts = []
    first_size = None
    field = "image" if len(job.images) == 1 else "image[]"
    for index, path in enumerate(job.images, 1):
        data, suffix, size = read_input(path)
        if index == 1:
            first_size = size
        parts.append((field, f"image-{index}.{suffix}", suffix, data))
    if job.guide:
        guide, path = job.guide
        data, suffix, _ = read_input(path, field=guide, first_size=first_size)
        parts.append((guide, f"{guide}.{suffix}", suffix, data))
    return parts


def request_body(job, parts):
    if not parts:
        return "application/json", json.dumps(job.payload, ensure_ascii=False).encode("utf-8")
    boundary = f"imagegen-{uuid4().hex}"
    body = BytesIO()
    for field, value in job.payload.items():
        body.write(f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"\r\n\r\n'
                   .encode("ascii"))
        body.write(str(value).encode("utf-8"))
        body.write(b"\r\n")
    for field, filename, suffix, data in parts:
        body.write(f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; '
                   f'filename="{filename}"\r\nContent-Type: image/{suffix}\r\n\r\n'.encode("ascii"))
        body.write(data)
        body.write(b"\r\n")
    body.write(f"--{boundary}--\r\n".encode("ascii"))
    return f"multipart/form-data; boundary={boundary}", body.getvalue()


if os.name == "nt":
    import ctypes
    from ctypes import wintypes
    import winreg

    CRED_TYPE_GENERIC = 1
    CRED_PERSIST_LOCAL_MACHINE = 2

    class WindowsCredential(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.c_void_p), ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR),
        ]


def read_windows_key():
    api = ctypes.WinDLL("advapi32.dll", use_last_error=True)
    credential_pointer = ctypes.POINTER(WindowsCredential)
    entry = credential_pointer()
    api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                              ctypes.POINTER(credential_pointer)]
    api.CredReadW.restype = wintypes.BOOL
    api.CredFree.argtypes = [ctypes.c_void_p]
    api.CredFree.restype = None
    if not api.CredReadW(CREDENTIAL_TARGET, CRED_TYPE_GENERIC, 0, ctypes.byref(entry)):
        error = ctypes.get_last_error()
        if error in (1168, 1312):  # Missing credential or no interactive logon session.
            return None
        raise ImageGenError(f"Cannot read the Windows credential (error {error}).")
    try:
        item = entry.contents
        data = ctypes.string_at(item.CredentialBlob, item.CredentialBlobSize)
        value = data.decode("utf-16-le")
        if not value or not value.isascii() or not value.isprintable():
            raise ValueError
        return value
    except ValueError:
        raise ImageGenError("Cannot decode the saved key. Run configure-openai to replace it.") from None
    finally:
        api.CredFree(entry)


def write_windows_key(value):
    api = ctypes.WinDLL("advapi32.dll", use_last_error=True)
    api.CredWriteW.argtypes = [ctypes.POINTER(WindowsCredential), wintypes.DWORD]
    api.CredWriteW.restype = wintypes.BOOL
    data = value.encode("utf-16-le")
    blob = ctypes.create_string_buffer(data)
    entry = WindowsCredential(Type=CRED_TYPE_GENERIC, TargetName=CREDENTIAL_TARGET, UserName="OpenAI project",
                              Persist=CRED_PERSIST_LOCAL_MACHINE, CredentialBlob=ctypes.addressof(blob),
                              CredentialBlobSize=len(data))
    if not api.CredWriteW(ctypes.byref(entry), 0):
        raise ImageGenError(f"Cannot save the Windows credential (error {ctypes.get_last_error()}).")


def configure_openai():
    if os.name != "nt":
        raise ImageGenError("Set IMAGEGEN_OPENAI_API_KEY in the environment that runs the skill.")
    try:
        import tkinter as tk
        from tkinter.simpledialog import askstring
    except ImportError:
        raise ImageGenError("Install Python with Tcl/Tk or set IMAGEGEN_OPENAI_API_KEY.") from None
    try:
        root = tk.Tk()
        try:
            root.withdraw()
            root.attributes("-topmost", True)
            value = askstring("ImageGen API", "Enter your OpenAI project API key to save it in "
                              "Windows Credential Manager.", show="*", parent=root)
        finally:
            root.destroy()
    except tk.TclError:
        raise ImageGenError("Use a local Windows desktop or set IMAGEGEN_OPENAI_API_KEY.") from None
    if value is None:
        return {"status": "cancelled"}
    value = value.strip()
    if not re.fullmatch(r"sk-(?!admin-)[A-Za-z0-9_-]{20,1021}", value):
        raise ImageGenError("Enter an OpenAI project API key.")
    write_windows_key(value)
    source = "windows_credential_manager"
    if os.environ.get("IMAGEGEN_OPENAI_API_KEY", "").strip():
        source = "IMAGEGEN_OPENAI_API_KEY"
    return {"status": "saved", "target": CREDENTIAL_TARGET, "active_source": source}


def find_api_key():
    value = os.environ.get("IMAGEGEN_OPENAI_API_KEY", "").strip()
    if value:
        return value, "IMAGEGEN_OPENAI_API_KEY"
    if os.name == "nt":
        value = read_windows_key()
        if value:
            return value, "windows_credential_manager"
    value = os.environ.get("OPENAI_API_KEY", "").strip()
    if value:
        return value, "OPENAI_API_KEY"
    if os.name == "nt":
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as env:
                value = winreg.QueryValueEx(env, "OPENAI_API_KEY")[0].strip()
                if value:
                    return value, "windows_user_environment"
        except FileNotFoundError:
            pass
    return None, None


def api_key():
    key, _ = find_api_key()
    if key is None:
        raise ImageGenError("Run configure-openai on Windows or set IMAGEGEN_OPENAI_API_KEY.")
    return key


def api_error(response, request_id):
    fields = {}
    try:
        error = json.loads(response.read(65_536))["error"]
        for field in ("code", "type", "param"):
            value = error.get(field)
            if isinstance(value, str) and re.fullmatch(r"[\w.\[\]-]{1,80}", value):
                fields[field] = value
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    return OpenAIRequestError(response.status, request_id, fields)


def send(job, key, parts):
    content_type, data = request_body(job, parts)
    request_id = None
    try:
        with closing(HTTPSConnection("api.openai.com", timeout=300)) as connection:
            connection.request("POST", job.endpoint, data,
                               {"Authorization": f"Bearer {key}", "Content-Type": content_type})
            response = connection.getresponse()
            request_id = response.getheader("x-request-id")
            if response.status != 200:
                raise api_error(response, request_id)
            raw = response.read()
    except (OSError, HTTPException) as exc:
        raise ImageGenError(f"OpenAI connection failed ({type(exc).__name__}, request "
                            f"{request_id or 'unavailable'}). Check whether it completed before retrying.") from None
    try:
        return json.loads(raw), request_id
    except ValueError:
        raise ImageGenError(f"OpenAI returned invalid JSON (request {request_id or 'unavailable'}).") from None


def inspect_gif(data, label, expected_size):
    Image = pillow_image()
    try:
        with Image.open(BytesIO(data), formats=["GIF"]) as img:
            frame_count = img.n_frames
            if frame_count < 2:
                raise ImageGenError(f"{label} must contain an animated GIF with at least two frames.")
            if expected_size is not None and img.size != expected_size:
                raise ImageGenError(f"{label} has unexpected GIF frame dimensions: {img.size}.")
            width, height = img.size
            loop = img.info.get("loop")
            durations = []
            for index in range(frame_count):
                img.seek(index)
                img.load()
                durations.append(img.info.get("duration"))
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError) as exc:
        raise ImageGenError(f"Cannot read {label} as an animated GIF: {exc}") from None
    return {"width": width, "height": height, "frame_count": frame_count,
            "frame_durations_ms": durations, "loop": loop}


def response_images(job, response):
    try:
        items = response["data"]
        if len(items) != len(job.outputs):
            raise ImageGenError(f"Expected {len(job.outputs)} images, received {len(items)}.")
        outputs = [base64.b64decode(item["b64_json"], validate=True) for item in items]
    except (KeyError, TypeError, ValueError, binascii.Error):
        raise ImageGenError("OpenAI response is missing valid image data.") from None
    gif = job.payload["output_format"] == "gif"
    expected_size = image_size(job.payload["size"], gif=gif)
    if gif:
        animations = [inspect_gif(data, f"output image {index}", expected_size)
                      for index, data in enumerate(outputs, 1)]
        return outputs, animations

    transparent = job.payload["background"] == "transparent"
    expected_format = FORMATS[job.payload["output_format"]]
    for index, data in enumerate(outputs, 1):
        label = f"output image {index}"
        image_format, size, alpha = inspect_image(data, label, check_alpha=transparent)
        if image_format != expected_format or expected_size is not None and size != expected_size:
            raise ImageGenError(f"{label} has unexpected format or dimensions: {image_format} {size}.")
        if transparent and (alpha[0] != 0 or alpha[1] == 0):
            raise ImageGenError(f"{label} lacks a visible subject and a fully transparent background pixel.")
    return outputs, []


def check_paths(jobs, force, *, protected=()):
    seen = set()
    inputs = {path.resolve() for path in protected}
    is_reserved = getattr(os.path, "isreserved", None)
    for job in jobs:
        for path in job.outputs + job.downscaled:
            try:
                str(path).encode("utf-8")
            except UnicodeEncodeError:
                raise ImageGenError("Output path contains invalid Unicode.") from None
            if is_reserved and is_reserved(path):
                raise ImageGenError(f"Invalid Windows output path: {path}")
            parent = path.parent
            while not parent.exists() and parent != parent.parent:
                parent = parent.parent
            if not parent.is_dir():
                raise ImageGenError(f"Output directory is unavailable: {parent}")
            identity = path.resolve()
            if identity in inputs:
                raise ImageGenError(f"Output would replace an input file: {path}")
            if identity in seen:
                raise ImageGenError(f"Duplicate output path: {path}")
            seen.add(identity)
            if path.is_symlink() or path.exists() and (not force or not path.is_file()):
                raise ImageGenError(f"Output already exists: {path}. Choose a new path or use --force "
                                    "for an existing regular file.")


def downscale(data, max_dim):
    Image = pillow_image()
    with Image.open(BytesIO(data)) as source:
        if max(source.size) <= max_dim:
            return data
        has_alpha = "A" in source.getbands() or "transparency" in source.info
        resized = source.convert("RGBA" if has_alpha else "RGB")
        resized.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        with BytesIO() as result:
            resized.save(result, format=source.format)
            return result.getvalue()


def save(path, data, force):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as file:
        stage = Path(file.name)
        try:
            file.write(data)
            file.close()
            written = stage.stat()
            if force:
                stage.replace(path)
            elif os.name == "nt":
                stage.rename(path)
            else:
                os.link(stage, path)
            return written
        finally:
            file.close()
            stage.unlink(missing_ok=True)


def save_outputs(job, images, force, result):
    # A multi-file replacement can fail after earlier files were published.
    paths = job.outputs + job.downscaled
    existing = [path for path in paths if path.is_file()] if force and len(paths) > 1 else []
    backup_dir = Path(mkdtemp(prefix=".imagegen-backup-", dir=paths[0].parent)) if existing else None
    backups = {}
    published = {}
    keep = set()
    try:
        for index, path in enumerate(existing):
            backup = backup_dir / str(index)
            backups[path] = backup
            copy2(path, backup)

        for path, data in zip(job.outputs, images, strict=True):
            published[path] = save(path, data, force)
            result["outputs"].append(str(path))
        if job.downscaled:
            result["outputs_downscaled"] = []
            for path, data in zip(job.downscaled, images, strict=True):
                published[path] = save(path, downscale(data, job.downscale_max_dim), force)
                result["outputs_downscaled"].append(str(path))
    except (ImageGenError, OSError, ValueError) as error:
        for path in reversed(published):
            if path not in backups:
                continue
            backup = backups[path]
            outputs = "outputs" if path in job.outputs else "outputs_downscaled"
            try:
                written = published[path]
                current = path.stat()
                if (not os.path.samestat(current, written) or current.st_size != written.st_size
                        or current.st_mtime_ns != written.st_mtime_ns):
                    result[outputs].remove(str(path))
                    keep.add(backup)
                    continue
                backup.replace(path)
            except FileNotFoundError:
                result[outputs].remove(str(path))
                keep.add(backup)
            except OSError:
                keep.add(backup)
            else:
                result[outputs].remove(str(path))
        if keep:
            result["retained_backups"] = {str(path): str(backup) for path, backup in backups.items()
                                          if backup in keep}
            raise ImageGenError(f"{error} Original files retained at "
                                f"{', '.join(str(backup) for backup in sorted(keep))}.") from None
        raise
    finally:
        for backup in backups.values():
            if backup not in keep:
                try:
                    backup.unlink(missing_ok=True)
                except OSError:
                    result.setdefault("backup_directory", str(backup_dir))
        if backup_dir and not keep and "backup_directory" not in result:
            try:
                backup_dir.rmdir()
            except OSError:
                result["backup_directory"] = str(backup_dir)


def run_job(job, key, parts, force):
    check_paths([job], force)
    response, request_id = send(job, key, parts)
    result = {"model": job.payload["model"], "quality": job.payload["quality"], "outputs": [],
              "request_id": request_id, "usage": response.get("usage") if isinstance(response, dict) else None}
    try:
        images, animations = response_images(job, response)
        save_outputs(job, images, force, result)
    except (ImageGenError, OSError, ValueError) as exc:
        raise ImageOutputError(exc, result) from None
    if animations:
        result["animations"] = [{"path": path, **animation}
                                for path, animation in zip(result["outputs"], animations, strict=True)]
    return result


class CreditState:
    def __init__(self, key):
        codex_dir = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        fingerprint = sha256(key.encode("utf-8")).hexdigest()
        self.path = codex_dir / "imagegen-api" / f"credit-{fingerprint}.json"
        self.until = self.read_deadline()

    def read_deadline(self):
        try:
            until = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 0
        now = time()
        return until if type(until) in (int, float) and now < until <= now + CREDIT_RETRY_SECONDS else 0

    def mark_exhausted(self):
        self.until = time() + CREDIT_RETRY_SECONDS
        try:
            save(self.path, json.dumps(self.until).encode("ascii"), force=True)
        except OSError:
            # Still stop further requests in the current process.
            pass

    def route(self, job, force, request_id=None):
        result = {"ok": False, "status": "credit_exhausted", "code": CREDIT_EXHAUSTED,
                  "request_id": request_id, "outputs": [],
                  "planned_outputs": [str(path) for path in job.outputs + job.downscaled],
                  "retry_after": datetime.fromtimestamp(self.until, timezone.utc).isoformat()}
        if job.native_compatible:
            result["status"] = "codex_fallback"
            result["native"] = {
                "prompt": job.payload["prompt"], "images": [str(path) for path in job.images],
                "background": job.payload["background"], "outputs": [str(path) for path in job.outputs],
                "outputs_downscaled": [str(path) for path in job.downscaled],
                "downscale_max_dim": job.downscale_max_dim, "force": force,
            }
        return result


def run_with_credits(job, key, parts, force, credit):
    if credit.until > time():
        return credit.route(job, force)
    try:
        return {"ok": True, **run_job(job, key, parts, force)}
    except OpenAIRequestError as exc:
        if not exc.credit_exhausted:
            raise
        credit.mark_exhausted()
        return credit.route(job, force, exc.request_id)


def publish_native(args):
    if len(args.image) != len(args.out):
        raise ImageGenError("Provide one --image for each --out.")
    if any(path.suffix.lower() != ".png" for path in args.out + args.downscaled_out):
        raise ImageGenError("Native output paths must end in .png.")
    if args.downscaled_out or args.downscale_max_dim is not None:
        if len(args.downscaled_out) != len(args.out) or not args.downscale_max_dim or args.downscale_max_dim < 1:
            raise ImageGenError("Provide one --downscaled-out per image and a positive --downscale-max-dim.")
    job = Job("", {}, args.out, [], downscale_max_dim=args.downscale_max_dim, downscaled=args.downscaled_out)
    check_paths([job], args.force, protected=args.image)
    images = []
    for path in args.image:
        data = path.read_bytes()
        image_format, _, alpha = inspect_image(data, path, check_alpha=args.background != "auto")
        if image_format != "PNG":
            raise ImageGenError(f"Native output must be PNG: {path}")
        if args.background == "transparent" and (alpha[0] != 0 or alpha[1] == 0):
            raise ImageGenError(f"Native output lacks transparency or a visible subject: {path}")
        if args.background == "opaque" and alpha[0] != 255:
            raise ImageGenError(f"Native output must be opaque: {path}")
        images.append(data)
    result = {"backend": "codex", "outputs": []}
    try:
        save_outputs(job, images, args.force, result)
    except (OSError, ImageGenError, ValueError) as exc:
        emit({"ok": False, **result, "error": str(exc)})
        return 1
    emit({"ok": True, **result})
    return 0


def batch_jobs(args):
    defaults = vars(args)
    jobs = []
    for line_number, line in enumerate(args.input.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            spec = json.loads(line)
            if not isinstance(spec, dict) or set(spec) - BATCH_FIELDS or "prompt" not in spec:
                raise ImageGenError("Expected a JSON object with prompt and supported job fields.")
            name = spec.get("out", f"image-{line_number:03d}")
            if (not isinstance(name, str) or not name.strip() or name in (".", "..")
                    or any(character in name for character in '/\\:') or Path(name).name != name):
                raise ImageGenError("out must be a filename inside --out-dir.")
            jobs.append(prepare_job({**defaults, **spec}, args.out_dir / name))
        except (ImageGenError, ValueError) as exc:
            raise ImageGenError(f"{args.input}:{line_number}: {exc}") from None
    if not jobs:
        raise ImageGenError("No jobs in the batch input.")
    return jobs


def add_options(parser):
    parser.add_argument("--variant", choices=("flare", "sunburst"))
    parser.add_argument("--api-only", action="store_true")
    parser.add_argument("--quality", choices=QUALITIES, default="medium")
    parser.add_argument("--size", default="auto")
    parser.add_argument("--background", choices=BACKGROUNDS, default="auto")
    parser.add_argument("--output-format", choices=FORMATS)
    parser.add_argument("--output-compression", type=int)
    parser.add_argument("--downscale-max-dim", type=int)
    parser.add_argument("--downscale-suffix", default="-web")
    parser.add_argument("--frame-count", type=int)
    parser.add_argument("--frame-duration-ms", type=int)
    parser.add_argument("--complexity", choices=COMPLEXITIES)
    parser.add_argument("--n", type=int, default=1)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("configure-openai", help="Set or replace the API key in a masked Windows dialog.")
    commands.add_parser("key-status", help="Show the configured key source.")
    for command in ("generate", "edit"):
        mode = commands.add_parser(command)
        add_options(mode)
        prompt = mode.add_mutually_exclusive_group(required=True)
        prompt.add_argument("--prompt")
        prompt.add_argument("--prompt-file", type=Path)
        destination = mode.add_mutually_exclusive_group()
        destination.add_argument("--out", type=Path)
        destination.add_argument("--out-dir", type=Path)
        if command == "edit":
            mode.add_argument("--image", type=Path, action="append", required=True)
            guide = mode.add_mutually_exclusive_group()
            guide.add_argument("--mask", type=Path)
            guide.add_argument("--markup", type=Path)
    batch = commands.add_parser("generate-batch")
    add_options(batch)
    batch.add_argument("--input", required=True, type=Path)
    batch.add_argument("--out-dir", required=True, type=Path)
    batch.add_argument("--concurrency", type=int, default=2)
    batch.add_argument("--fail-fast", action="store_true")

    native = commands.add_parser("publish-native", help="Save PNG files already generated by Codex.")
    native.add_argument("--image", type=Path, action="append", required=True)
    native.add_argument("--out", type=Path, action="append", required=True)
    native.add_argument("--background", choices=BACKGROUNDS, default="auto")
    native.add_argument("--downscale-max-dim", type=int)
    native.add_argument("--downscaled-out", type=Path, action="append", default=[])
    native.add_argument("--force", action="store_true")
    return parser.parse_args()


def main():
    args = arguments()
    if args.command == "configure-openai":
        emit(configure_openai())
        return 0
    if args.command == "key-status":
        _, source = find_api_key()
        emit({"status": "configured", "source": source} if source else {"status": "missing"})
        return 0
    if args.command == "publish-native":
        return publish_native(args)
    if args.command == "generate-batch":
        require_range(args.concurrency, 1, 10, "concurrency")
        jobs = batch_jobs(args)
        check_paths(jobs, args.force, protected=[args.input])
        if args.dry_run:
            emit([job.describe() for job in jobs])
            return 0

        pillow_image()
        key = api_key()
        credit = CreditState(key)
        stop = Event()

        def run_batch_job(job):
            planned = [str(path) for path in job.outputs + job.downscaled]
            if stop.is_set():
                return {"ok": False, "skipped": True, "outputs": [], "planned_outputs": planned}
            try:
                return run_with_credits(job, key, [], args.force, credit)
            except (ImageGenError, OSError) as exc:
                if args.fail_fast:
                    stop.set()
                result = exc.result if isinstance(exc, ImageOutputError) else {
                    "model": job.payload["model"], "outputs": [],
                }
                return {"ok": False, **result, "planned_outputs": planned, "error": str(exc)}

        with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
            results = list(pool.map(run_batch_job, jobs))
        emit(results)
        return result_code(results)

    protected = []
    if args.prompt_file:
        protected.append(args.prompt_file)
        args.prompt = args.prompt_file.read_text(encoding="utf-8-sig")
    output = args.out or (args.out_dir or Path("output/imagegen")) / "output"
    guide = None
    if args.command == "edit":
        if args.mask:
            guide = ("mask", args.mask)
        if args.markup:
            guide = ("markup", args.markup)
    job = prepare_job(vars(args), output, getattr(args, "image", []), guide)
    protected.extend(job.images)
    if guide:
        protected.append(guide[1])
    if (args.force and args.out and len(job.outputs) == 1 and job.images
            and job.outputs[0].resolve() == job.images[0].resolve()):
        # An explicit in-place edit may replace the first image only.
        protected.remove(job.images[0])
    check_paths([job], args.force, protected=protected)
    parts = edit_parts(job)
    if args.dry_run:
        emit(job.describe())
        return 0
    pillow_image()
    key = api_key()
    result = run_with_credits(job, key, parts, args.force, CreditState(key))
    emit(result)
    return result_code([result])


def result_code(results):
    incomplete = [result for result in results if not result["ok"]]
    if not incomplete:
        return 0
    return 3 if all(result.get("code") == CREDIT_EXHAUSTED for result in incomplete) else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ImageGenError, OSError, UnicodeError) as error:
        raise SystemExit(f"ImageGen API: {error}") from None
