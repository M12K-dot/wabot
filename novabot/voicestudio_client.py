# -*- coding: utf-8 -*-
"""Client VoiceStudio (API locale OpenAI-compatible) pour NOVA.

Backend par defaut : http://127.0.0.1:3900 (VoiceStudio API, device CPU).
- TTS   : POST /v1/audio/speech        -> audio binaire (mp3/wav/opus)
- ASR   : POST /v1/audio/transcriptions (multipart) -> {"text": ...}
- Voix  : GET  /v1/audio/voices

Service LOCAL de confiance (127.0.0.1) : pas de garde SSRF ici.
Le TTS est LENT au premier appel sur CPU (chargement du modele > 2 min),
donc les appelants doivent l'utiliser de maniere asynchrone + fallback SAPI.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
import urllib.request
import uuid
from typing import Optional

_DEFAULT_BASE = "http://127.0.0.1:3900"
_CONNECT_PROBE_TIMEOUT = 2
_TTS_TIMEOUT = 300           # cold-start CPU : tres large
_ASR_TIMEOUT = 300
_MULTIPART_BOUNDARY = "----NovaBoundary7MA4YWxkTrZu0gW"


def vs_base(settings: Optional[dict] = None) -> str:
    """URL du backend VoiceStudio : env > settings > defaut."""
    env = os.environ.get("VOICESTUDIO_URL")
    if env:
        return env.rstrip("/")
    if settings:
        u = settings.get("voicestudio_url")
        if u:
            return str(u).rstrip("/")
    return _DEFAULT_BASE


def is_up(settings: Optional[dict] = None, timeout: int = _CONNECT_PROBE_TIMEOUT) -> bool:
    """True si /health repond ok."""
    try:
        req = urllib.request.Request(vs_base(settings) + "/health")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read(4096).decode("utf-8", "replace"))
            return str(d.get("status", "")).lower() == "ok"
    except Exception:
        return False


def _scratch_path(ext: str) -> str:
    return os.path.join(tempfile.gettempdir(), "nova_tts_%s.%s" % (uuid.uuid4().hex, ext))


def tts(text: str, out_path: Optional[str] = None, voice: str = "alloy",
        language: str = "fr", fmt: str = "mp3", speed: float = 1.0,
        settings: Optional[dict] = None, timeout: int = _TTS_TIMEOUT) -> str:
    """Genere un audio via VoiceStudio. Retourne le chemin du fichier.

    Leve une exception en cas d'echec (l'appelant decide du fallback).
    """
    text = (text or "").strip()
    if not text:
        raise ValueError("texte vide")
    out_path = out_path or _scratch_path(fmt)
    payload = json.dumps({
        "input": text,
        "voice": voice,
        "response_format": fmt,
        "speed": speed,
        "language": language,
    }).encode("utf-8")
    req = urllib.request.Request(
        vs_base(settings) + "/v1/audio/speech",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
    if not data:
        raise RuntimeError("reponse TTS vide")
    with open(out_path, "wb") as f:
        f.write(data)
    return out_path


def sapi_tts(text: str, out_path: Optional[str] = None) -> str:
    """Fallback Windows SAPI (System.Speech) -> fichier .wav. Retourne le chemin."""
    text = (text or "").strip()
    if not text:
        raise ValueError("texte vide")
    out_path = out_path or _scratch_path("wav")
    # PowerShell : synthese vers fichier wav, voix fr si dispo.
    ps = (
        "Add-Type -AssemblyName System.Speech;"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        "try { $s.SelectVoiceByHints('NotSet','NotSet',0,[System.Globalization.CultureInfo]'fr-FR') } catch {};"
        "$s.SetOutputToWaveFile(%s);"
        "$s.Speak(%s);"
        "$s.Dispose();"
    ) % (_ps_quote(out_path), _ps_quote(text))
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
        capture_output=True, timeout=120,
    )
    if proc.returncode != 0 or not os.path.exists(out_path):
        err = proc.stderr.decode("utf-8", "replace")[:200] if proc.stderr else "echec SAPI"
        raise RuntimeError("SAPI: " + err)
    return out_path


def tts_with_fallback(text: str, out_path: Optional[str] = None, voice: str = "alloy",
                      language: str = "fr", fmt: str = "mp3",
                      settings: Optional[dict] = None) -> tuple[str, str]:
    """Tente VoiceStudio puis SAPI. Retourne (chemin, moteur_utilise)."""
    try:
        p = tts(text, out_path=out_path, voice=voice, language=language,
                fmt=fmt, settings=settings)
        return p, "voicestudio"
    except Exception:
        p = sapi_tts(text)
        return p, "sapi"


def transcribe(audio_path: str, language: str = "fr",
               settings: Optional[dict] = None, timeout: int = _ASR_TIMEOUT) -> str:
    """Transcrit un fichier audio via VoiceStudio (whisper). Retourne le texte."""
    if not audio_path or not os.path.exists(audio_path):
        raise FileNotFoundError(audio_path)
    with open(audio_path, "rb") as f:
        audio = f.read()
    fields = {"model": "whisper-1", "language": language, "response_format": "json"}
    body = _multipart(fields, "file", os.path.basename(audio_path), audio)
    req = urllib.request.Request(
        vs_base(settings) + "/v1/audio/transcriptions",
        data=body,
        headers={"Content-Type": "multipart/form-data; boundary=" + _MULTIPART_BOUNDARY},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", "replace")
    try:
        return str(json.loads(raw).get("text", "")).strip()
    except Exception:
        return raw.strip()


def list_voices(settings: Optional[dict] = None, timeout: int = 8) -> list[dict]:
    try:
        req = urllib.request.Request(vs_base(settings) + "/v1/audio/voices")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read(200000).decode("utf-8", "replace"))
            return d.get("voices", []) or []
    except Exception:
        return []


# --------------------------- helpers internes ---------------------------
def _ps_quote(s: str) -> str:
    """Litteral PowerShell single-quote (echappe les quotes simples)."""
    return "'" + str(s).replace("'", "''") + "'"


def _multipart(fields: dict, file_field: str, filename: str, file_bytes: bytes) -> bytes:
    b = _MULTIPART_BOUNDARY
    parts = []
    for k, v in fields.items():
        parts.append(("--" + b + "\r\n").encode())
        parts.append(('Content-Disposition: form-data; name="%s"\r\n\r\n' % k).encode())
        parts.append((str(v) + "\r\n").encode())
    parts.append(("--" + b + "\r\n").encode())
    parts.append((
        'Content-Disposition: form-data; name="%s"; filename="%s"\r\n' % (file_field, filename)
    ).encode())
    parts.append(b"Content-Type: application/octet-stream\r\n\r\n")
    parts.append(file_bytes)
    parts.append(("\r\n--" + b + "--\r\n").encode())
    return b"".join(parts)
