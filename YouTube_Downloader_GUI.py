#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
YouTube Downloader (GUI) - interface gráfica para o yt-dlp (YouTube e outros sites).

  * fila de downloads com pausar, retomar, cancelar, porcentagem e passo atual;
  * formatos e codecs de vídeo/áudio separados, com modelos (templates);
  * cortes de trechos, capítulos, SponsorBlock manual, legendas e thumbnail;
  * cookies/login, comandos personalizados (.cfg) e modelo de nome de arquivo;
  * um log por download na pasta "logs";
  * histórico para baixar de novo, links com o prefixo pe- (configuração individual),
    áudio dublado por IA, editor de corte com prévia e normalização com ffmpeg.

Coloque yt-dlp.exe (obrigatório) e, de preferência, ffmpeg.exe, ffprobe.exe e
deno.exe na mesma pasta deste programa.

Ícones (opcionais): assets/icon.ico (ícone do programa) e arquivos .png (de preferência
128x128) na pasta "assets", ao lado do programa. Eles são redimensionados com o Pillow
(filtro LANCZOS, sem serrilhado):  pip install pillow
Idiomas: arquivos .lang na pasta "lang".

Para gerar o .exe (no Windows):
    pip install pyinstaller
    pyinstaller --onefile --windowed --name YouTube_Downloader --add-data "assets;assets" --add-data "lang;lang" YouTube_Downloader_GUI.py
"""

import base64
import configparser
import hashlib
import json
import os
import queue
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import threading
import traceback
import uuid
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter import font as tkfont

try:  # só existe no Windows: toca o áudio do mini player
    import winsound
except ImportError:
    winsound = None

APP_TITLE = "YouTube Downloader - yt-dlp"
IS_WIN = os.name == "nt"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def app_dir() -> Path:
    """Pasta do .exe (quando empacotado) ou deste arquivo .py."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


# ----------------------------------------------------------------------
# Idiomas (arquivos .lang na pasta lang)
# ----------------------------------------------------------------------
# O texto em português é a chave. Cada linha do .lang: texto original = tradução
STRINGS = {}


def lang_dirs(base: Path) -> list:
    dirs = [base / "lang"]
    if getattr(sys, "_MEIPASS", None):
        dirs.append(Path(sys._MEIPASS) / "lang")
    return dirs


def read_lang(path: Path) -> dict:
    """Lê um .lang (UTF-8). Linhas com # são comentários; \\n vira quebra de linha."""
    try:
        raw = Path(path).read_bytes()
        text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return {}
    out = {}
    for line in text.splitlines():
        key, sep, value = line.strip().partition(" = ")
        if sep and not key.startswith("#"):
            out[key.replace("\\n", "\n")] = value.strip().replace("\\n", "\n")
    return out


def available_languages(base: Path) -> dict:
    """{código: (nome, arquivo)}. A pasta ao lado do programa tem prioridade."""
    found = {}
    for folder in lang_dirs(base):
        for path in sorted(folder.glob("*.lang")):
            if path.stem not in found:
                found[path.stem] = (read_lang(path).get("@name", path.stem), path)
    return found


def set_language(base: Path, code: str):
    STRINGS.clear()
    entry = available_languages(base).get(code)
    if entry:
        STRINGS.update(read_lang(entry[1]))


def tr(text: str, **values) -> str:
    """Traduz; sem tradução (ou com tradução quebrada) mostra o português."""
    out = STRINGS.get(text) or text
    if not values:
        return out
    try:
        return out.format(**values)
    except (KeyError, IndexError, ValueError):
        return text.format(**values)


# ----------------------------------------------------------------------
# Opções de formato
# ----------------------------------------------------------------------
# Cada tabela é {rótulo: valor}
MODES = {"Vídeo (com áudio)": "video", "Somente áudio": "audio",
         "Apenas legendas": "subs", "Apenas thumbnail": "thumb",
         "Apenas legendas + thumbnail": "subs_thumb"}
CONTAINERS = {"MP4": "mp4", "MKV": "mkv", "WEBM": "webm"}
VCODECS = {"Automático (melhor)": "", "H.264 (compatível)": "h264", "H.265 / HEVC": "h265",
           "VP9": "vp9", "AV1": "av1"}
RESOLUTIONS = {"Melhor disponível": "best", "Até 2160p (4K)": "2160", "Até 1440p": "1440",
               "Até 1080p": "1080", "Até 720p": "720", "Até 480p": "480",
               "Até 360p": "360", "Pior disponível": "worst"}
FPS = {"Qualquer": "", "Até 60 fps": "60", "Até 30 fps": "30"}
VAUDIO = {"Automático (melhor)": "", "AAC (compatível)": "aac", "Opus": "opus"}
AFORMATS = {"MP3": "mp3", "M4A": "m4a", "AAC": "aac", "Opus": "opus", "OGG Vorbis": "vorbis",
            "FLAC (sem perdas)": "flac", "WAV (sem perdas)": "wav",
            "ALAC (sem perdas)": "alac", "Original (sem converter)": "best"}
ABITRATES = {"Máxima (VBR)": "0", "320 kbps": "320K", "256 kbps": "256K",
             "192 kbps": "192K", "128 kbps": "128K"}

# Campos que formam um modelo (template)
TEMPLATE_KEYS = ("mode", "container", "vcodec", "res", "fps", "vaudio", "aformat", "abitrate")


def _tpl(mode, container="MP4", vcodec="Automático (melhor)", res="Melhor disponível",
         fps="Qualquer", vaudio="Automático (melhor)", aformat="MP3", abitrate="Máxima (VBR)"):
    return dict(zip(TEMPLATE_KEYS, (mode, container, vcodec, res, fps, vaudio, aformat, abitrate)))


BUILTIN_TEMPLATES = {
    "Vídeo moderno": _tpl("Vídeo (com áudio)", "MKV"),
    "Áudio moderno": _tpl("Somente áudio", aformat="Opus"),
    "Vídeo com compatibilidade": _tpl("Vídeo (com áudio)", "MP4", "H.264 (compatível)",
                                      "Até 1080p", vaudio="AAC (compatível)"),
    "Áudio com compatibilidade": _tpl("Somente áudio", aformat="MP3", abitrate="192 kbps"),
}

VCODEC_FILTER = {"h264": "[vcodec~='^(avc|h264)']", "h265": "[vcodec~='^(hev|hvc|h265)']",
                 "vp9": "[vcodec~='^vp0?9']", "av1": "[vcodec~='^av0?1']"}
ACODEC_FILTER = {"aac": "[acodec~='^(mp4a|aac)']", "opus": "[acodec^=opus]"}


def dub_filters(o: dict) -> list:
    """Filtros de faixa dublada por IA: primeiro a automática, depois qualquer do idioma."""
    if not o.get("ai_dub"):
        return []
    lang = DUB_LANGS.get(o.get("dub_lang"), "pt")
    return [f"[language^={lang}][format_note*=dubbed]", f"[language^={lang}]"]


def format_args(o: dict) -> list:
    """Argumentos de formato do yt-dlp para vídeo ou áudio."""
    dubs = dub_filters(o)
    if MODES[o["mode"]] == "audio":
        fmt = AFORMATS[o["aformat"]]
        prefer = {"opus": "ba[acodec^=opus]/", "m4a": "ba[ext=m4a]/", "aac": "ba[ext=m4a]/"}.get(fmt, "")
        dubbed = "".join(f"ba{d}/" for d in dubs)
        args = ["-f", dubbed + prefer + "ba/b", "-x", "--audio-format", fmt]
        if fmt not in ("flac", "wav", "alac", "best"):
            args += ["--audio-quality", ABITRATES[o["abitrate"]]]
        return args

    cont = CONTAINERS[o["container"]]
    res, fps = RESOLUTIONS[o["res"]], FPS[o["fps"]]
    v, a, b = ("wv*", "wa", "w") if res == "worst" else ("bv*", "ba", "b")
    limit = f"[height<=?{res}]" if res.isdigit() else ""
    if fps:
        limit += f"[fps<=?{fps}]"
    vc = VCODEC_FILTER.get(VCODECS[o["vcodec"]], "")
    ac = ACODEC_FILTER.get(VAUDIO[o["vaudio"]], "")
    if cont == "webm":  # WEBM só aceita VP8/VP9/AV1 + Opus/Vorbis
        vc, ac = vc or "[ext=webm]", ac or "[ext=webm]"
    choices = [f"{v}{vc}{limit}+{a}{ac}", f"{v}{vc}{limit}+{a}",
               f"{v}{limit}+{a}{ac}", f"{v}{limit}+{a}", f"{b}{limit}", "w" if limit else b]
    if cont == "webm":
        choices = choices[:1] + [f"{b}[ext=webm]{limit}"]
    # a dublagem vem primeiro; se o vídeo não a tiver, cai para a faixa normal
    choices = [f"{v}{vc}{limit}+{a}{d}{ac}" for d in dubs] + choices
    args = ["-f", "/".join(dict.fromkeys(choices)), "--merge-output-format", cont]
    if cont != "webm":
        args += ["--remux-video", cont]
    return args


# ----------------------------------------------------------------------
# SponsorBlock, nome do arquivo, cookies
# ----------------------------------------------------------------------
# (categoria, rótulo, pode_remover)
SB_CATEGORIES = [
    ("sponsor", "Patrocinador", True), ("selfpromo", "Autopromoção", True),
    ("interaction", "Pedido de like/inscrição", True), ("intro", "Introdução", True),
    ("outro", "Encerramento / créditos", True), ("preview", "Prévia / recapitulação", True),
    ("hook", "Gancho / saudação", True), ("filler", "Enrolação / fora do assunto", True),
    ("music_offtopic", "Trecho sem música", True), ("poi_highlight", "Destaque (ponto alto)", False),
    ("chapter", "Capítulos da comunidade", False),
]
CHAPTER_TITLES = ["Manter títulos", "Numerar (Capítulo 1, 2...)", "Deixar em branco"]
CHAPTER_TITLE_MODES = {CHAPTER_TITLES[1]: "number", CHAPTER_TITLES[2]: "blank"}
# idioma da faixa de áudio dublada por IA (nome na própria língua -> código)
DUB_LANGS = {"Português": "pt", "English": "en", "Español": "es", "Français": "fr",
             "Deutsch": "de", "Italiano": "it", "日本語": "ja", "한국어": "ko",
             "हिन्दी": "hi", "Bahasa Indonesia": "id", "Русский": "ru"}
SB_ACTIONS = {"Ignorar": "", "Remover": "remove", "Marcar capítulo": "mark"}
SB_PRESETS = {
    "Nada": (), "Só patrocinador": ("sponsor",),
    "Patrocinador + autopromoção": ("sponsor", "selfpromo"),
    "Patrocínio, introdução e encerramento": ("sponsor", "intro", "outro"),
    "Tudo": tuple(c for c, _, rm in SB_CATEGORIES if rm),
    "Partes sem música": ("music_offtopic",),
}

NAME_PRESETS = [
    "%(title)s [%(id)s].%(ext)s", "%(title)s.%(ext)s", "%(uploader)s - %(title)s.%(ext)s",
    "%(upload_date>%Y-%m-%d)s - %(title)s.%(ext)s", "%(playlist_index&{} - |)s%(title)s.%(ext)s",
    "%(title)s (%(height)sp).%(ext)s", "%(uploader)s/%(title)s.%(ext)s",
]
SAMPLE_INFO = {"title": "Meu vídeo", "id": "abc123", "uploader": "Canal", "ext": "mp4",
               "upload_date": "2026-01-31", "height": "1080", "playlist_index": "01"}

BROWSERS = ["firefox", "chrome", "edge", "brave", "opera", "vivaldi", "chromium", "safari", "whale"]
COOKIE_MODES = ["Não usar", "Do navegador", "Arquivo cookies.txt"]
SUB_FORMATS = ["srt", "vtt", "ass", "original"]
CHAPTER_MODES = ["Não usar capítulos", "Dividir em um arquivo por capítulo",
                 "Baixar só os capítulos selecionados"]
# Opções que executam programas ou carregam código: pedem confirmação
RISKY_ARGS = ("--exec", "--downloader", "--external-downloader", "--netrc-cmd",
              "--config-location", "--plugin-dirs", "--ffmpeg-location", "--alias")


# ----------------------------------------------------------------------
# Rede
# ----------------------------------------------------------------------
# (chave, opção do yt-dlp, rótulo, mínimo, máximo)
NET_NUMBERS = [
    ("retries", "--retries", "Tentativas", 0, 100),
    ("fragment_retries", "--fragment-retries", "Tentativas por fragmento", 0, 100),
    ("fragments", "--concurrent-fragments", "Fragmentos simultâneos", 1, 16),
    ("timeout", "--socket-timeout", "Tempo limite (segundos)", 1, 600),
    ("sleep", "--sleep-interval", "Espera entre downloads (s)", 0, 600),
    ("sleep_subs", "--sleep-subtitles", "Espera entre legendas (s)", 0, 600),
]
SENSITIVE_FLAGS = ("--username", "--password", "--twofactor", "--video-password",
                   "--ap-username", "--ap-password", "--client-certificate-password",
                   "--add-headers", "--add-header", "--proxy")


# textos das caixas que significam "não enviar nada ao yt-dlp"
NET_EMPTY = ("Sem limite", "Padrão")
# perfis prontos: só os campos citados mudam; os demais voltam ao padrão
NET_PROFILES = {
    "Padrão (recomendado)": {},
    "Internet instável": {"retries": "30", "fragment_retries": "30", "timeout": "60"},
    "Não ocupar toda a internet": {"rate": "2M", "fragments": "1"},
    "Baixar mais rápido": {"fragments": "4"},
    "Evitar bloqueio do site": {"rate": "4M", "sleep": "10", "sleep_subs": "5"},
}
# (chave, rótulo na tela, sugestões) - agrupados por assunto
NET_GROUPS = [
    ("Velocidade", [
        ("rate", "Limite por download", ("500K", "1M", "2M", "5M", "10M")),
        ("fragments", "Partes ao mesmo tempo", ("1", "2", "4", "8"))]),
    ("Internet instável", [
        ("retries", "Tentativas", ("3", "10", "30", "50")),
        ("fragment_retries", "Tentativas por parte", ("3", "10", "30", "50")),
        ("timeout", "Desistir após (s)", ("15", "30", "60", "120"))]),
    ("Evitar bloqueio do site", [
        ("sleep", "Pausa entre vídeos (s)", ("3", "5", "10", "30")),
        ("sleep_subs", "Pausa entre legendas (s)", ("2", "5", "10"))]),
]


def net_value(o: dict, key: str) -> str:
    value = o.get(key, "").strip()
    return "" if value in NET_EMPTY else value


def strip_proxy_password(proxy: str) -> str:
    """Remove usuário:senha do proxy (para gravar em disco)."""
    return re.sub(r"^((?:[\w+.-]+://)?)[^/]*@", r"\1", proxy.strip())


def net_args(o: dict) -> list:
    args = []
    if net_value(o, "rate"):
        args += ["--limit-rate", net_value(o, "rate")]
    proxy = o.get("proxy", "").strip()
    if proxy and "@" not in proxy:  # com senha, vai junto com o login (fora do comando)
        args += ["--proxy", proxy]
    for key, flag, *_ in NET_NUMBERS:
        if net_value(o, key):
            args += [flag, net_value(o, key)]
    if o.get("ipv4"):
        args += ["--force-ipv4"]
    return args


def check_network(o: dict):
    """Lança ValueError se algum campo da aba Rede for inválido."""
    rate = net_value(o, "rate")
    if rate and not re.fullmatch(r"(?i)\d+(\.\d+)?[KMG]?", rate):
        raise ValueError(tr("Limite de velocidade inválido. Exemplos: 500K, 2M, 1.5M"))
    for key, _, label, low, high in NET_NUMBERS:
        value = net_value(o, key)
        if value and not (re.fullmatch(r"\d{1,4}", value) and low <= int(value) <= high):
            raise ValueError(tr("{label}: use um número de {low} a {high} (ou deixe vazio).",
                                label=tr(label), low=low, high=high))


def mask_args(args: list) -> list:
    """Esconde senhas antes de mostrar o comando na tela."""
    out, hide = [], False
    for arg in args:
        flag, eq, _ = arg.partition("=")
        if hide:
            out.append("***")
            hide = False
        elif flag.startswith("--") and len(flag) > 3 and any(
                f.startswith(flag) for f in SENSITIVE_FLAGS):
            out.append(f"{flag}=***" if eq else arg)
            hide = not eq
        elif arg in ("-u", "-p", "-2"):
            out.append(arg)
            hide = True
        else:
            out.append(arg)
    return out


def command_text(cmd: list, secret: str) -> str:
    text = (subprocess.list2cmdline if IS_WIN else shlex.join)(mask_args(cmd))
    if secret:
        flags = ", ".join(line.split()[0] for line in secret.splitlines())
        text += "\n\n# " + tr("Enviados à parte, sem aparecer no comando: {flags}", flags=flags)
    return text


# ----------------------------------------------------------------------
# Links, trechos e texto
# ----------------------------------------------------------------------
URL_RE = re.compile(
    r"""(?i)(?P<pe>(?<![\w@./])pe-)?(?P<url>https?://[^\s,;"'<>]+|"""
    r"""(?:(?<=pe-)|(?<![\w@./-]))(?:[a-z0-9-]+\.)+[a-z]{2,}/[^\s,;"'<>]+)""")


def parse_links(text: str) -> list:
    """Links de qualquer site, como [(url, individual)]. 'pe-' antes do link = individual."""
    links = {}
    for m in URL_RE.finditer(text or ""):
        u = m.group("url").rstrip(",;.]")
        while u.endswith(")") and u.count(")") > u.count("("):
            u = u[:-1]
        if not re.match(r"(?i)https?://", u):
            u = "https://" + u
        links[u] = links.get(u, False) or bool(m.group("pe"))
    return list(links.items())


def parse_urls(text: str) -> list:
    """Só os links, sem repetir (o prefixo pe- é ignorado)."""
    return [url for url, _ in parse_links(text)]


def is_playlist_url(url: str, full_when_list: bool = False) -> bool:
    if re.search(r"(?i)/playlist\?.*list=|/(sets|playlists?|albums?|showcase|collections?)/", url):
        return True
    if full_when_list:
        m = re.search(r"(?i)[?&]list=([^&#]+)", url)
        if m and not m.group(1).upper().startswith("RD"):
            return True
    return False


TIME_RE = re.compile(r"^(?:\d+:)?(?:\d{1,2}:)?\d+(?:\.\d+)?$")


def parse_sections(text: str) -> list:
    """Linhas 'início-fim' -> ['*início-fim']. Lança ValueError se inválido."""
    out = []
    for raw in re.split(r"[\n;,]+", text):
        line = raw.strip().replace(" ", "")
        if not line:
            continue
        start, sep, end = line.partition("-")
        start, end = start or "0", end or "inf"
        if not sep or not TIME_RE.match(start) or not (end == "inf" or TIME_RE.match(end)):
            raise ValueError(tr("Trecho inválido: {line}\nUse início-fim, ex.: 1:30-2:45",
                                line=raw.strip()))
        if end != "inf" and seconds(end) <= seconds(start):
            raise ValueError(tr("O fim precisa ser maior que o início: {line}", line=raw.strip()))
        out.append(f"*{start}-{end}")
    return out


def seconds(t: str) -> float:
    total = 0.0
    for part in t.split(":"):
        total = total * 60 + float(part)
    return total


def clock(sec) -> str:
    s = int(sec or 0)
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def split_args(text: str) -> list:
    """Divide argumentos respeitando aspas e preservando barras do Windows."""
    lex = shlex.shlex(text, posix=True)
    lex.whitespace_split = True
    lex.commenters = ""
    lex.escape = ""
    return list(lex)


def risky_args(args: list) -> list:
    # o yt-dlp aceita opções abreviadas, por isso a comparação é por prefixo
    found = []
    for a in args:
        flag = a.split("=")[0]
        if flag.startswith("--") and len(flag) > 3 and any(
                r.startswith(flag) or flag.startswith(r) for r in RISKY_ARGS):
            found.append(a)
    return found


def valid_name_template(text: str) -> bool:
    """Confere se cada %(campo) do modelo fecha o parêntese e termina com um tipo (ex.: s)."""
    pos = 0
    while (start := text.find("%(", pos)) != -1:
        if start and text[start - 1] == "%":  # %% é um % literal
            pos = start + 2
            continue
        depth, i = 0, start + 1
        while i < len(text):
            depth += text[i] == "("
            depth -= text[i] == ")"
            if depth == 0:
                break
            i += 1
        else:
            return False
        if not re.match(r"[-#0 +.,\d]*[A-Za-z]", text[i + 1:]):
            return False
        pos = i + 1
    return True


def clean_filename(name: str) -> str:
    n = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name or "")
    return re.sub(r"\s+", " ", n).strip(" .")[:80].strip(" .")


# ----------------------------------------------------------------------
# Montagem do comando
# ----------------------------------------------------------------------
def build_command(job, tools: dict, base: Path):
    """Retorna (comando, texto_de_configuração_enviado_por_stdin)."""
    o, url = job.opts, job.url
    mode = MODES[o["mode"]]
    media = mode in ("video", "audio")
    is_pl = is_playlist_url(url, o["full_playlist"])

    cmd = [tools["ytdlp"], "--ignore-config", "--encoding", "utf-8", "--windows-filenames",
           "--newline", "--progress", "--progress-delta", "0.5", "--no-quiet", "--no-simulate",
           "--color", "never"]
    cmd += ["--yes-playlist", "--ignore-errors"] if is_pl else ["--no-playlist"]

    # nome do arquivo
    name = o["name_tpl"].strip() or NAME_PRESETS[0]
    if not name.endswith(".%(ext)s"):
        name = re.sub(r"\.?%\(ext\)s", "", name) + ".%(ext)s"
    folder = "%(playlist_title,playlist,playlist_id|Playlist)s/" if is_pl else ""
    sections = o["sections"] if media else []
    chosen = media and o["chapter_mode"] == CHAPTER_MODES[2]
    if sections or chosen:  # evita que um trecho sobrescreva o outro
        extra = " [%(section_start>%H-%M-%S)s a %(section_end>%H-%M-%S)s]"
        name = name.replace(".%(ext)s", extra + ".%(ext)s")
    # o Windows limita o caminho a ~260 caracteres: encurta os títulos (em bytes UTF-8)
    limit = max(40, min(150, 200 - len(o["dest"])))
    if is_pl:
        folder = folder.replace(")s/", f").{min(limit, 60)}B/")
    name = re.sub(r"%\((title|playlist_title|section_title)\)s",
                  lambda m: f"%({m[1]}).{limit}B", name)
    # parciais, fragmentos e arquivos intermediários ficam numa pasta temporária própria;
    # só o resultado final vai para a pasta de destino
    cmd += ["--paths", o["dest"], "--paths", f"temp:{job.tmp_dir()}", "-o", folder + name]

    # o que baixar
    want_subs = mode in ("subs", "subs_thumb") or (media and o["subs"])
    want_thumb = mode in ("thumb", "subs_thumb")
    if media:
        cmd += format_args(o)
        ext = AFORMATS[o["aformat"]] if mode == "audio" else CONTAINERS[o["container"]]
        if ext != "wav":
            # --embed-metadata também embute os capítulos; sem o --no-embed-chapters eles
            # entrariam no arquivo mesmo com a opção desmarcada
            cmd += ["--embed-metadata",
                    "--embed-chapters" if o["embed_chapters"] else "--no-embed-chapters"]
        if o["thumbnail"] and ext in ("mp3", "m4a", "opus", "vorbis", "flac", "alac", "mp4", "mkv"):
            cmd += ["--embed-thumbnail", "--convert-thumbnails", "jpg"]
    else:
        cmd += ["--skip-download"]
    if want_thumb:
        cmd += ["--write-thumbnail", "--convert-thumbnails", "jpg"]

    if want_subs:
        cmd += ["--write-subs", "--sub-langs", o["sub_langs"].strip() or "pt-BR,pt,en"]
        if o["auto_subs"]:
            cmd += ["--write-auto-subs"]
        embed = mode == "video" and o["embed_subs"]
        webm = embed and CONTAINERS[o["container"]] == "webm"
        if o["sub_format"] != "original" and not webm:
            cmd += ["--convert-subs", o["sub_format"]]
        if embed:
            cmd += ["--embed-subs", "--compat-options", "no-keep-subs"]

    # trechos e capítulos
    for s in sections:
        cmd += ["--download-sections", s]
    if chosen:
        for title in o["chapters"]:
            cmd += ["--download-sections", f"^{re.escape(title)}$"]
    if (sections or chosen) and o["precise_cut"]:
        cmd += ["--force-keyframes-at-cuts"]
    if media and o["chapter_mode"] == CHAPTER_MODES[1]:
        cmd += ["--split-chapters", "-o",
                f"chapter:%(title).{min(limit, 60)}B [%(id)s]/"
                f"%(section_number)03d - %(section_title).{min(limit, 80)}B.%(ext)s"]

    # SponsorBlock (remover não combina com cortes: os tempos ficariam errados)
    if media:
        mark = [c for c, a in o["sb"].items() if a == "mark"]
        remove = [c for c, a in o["sb"].items() if a == "remove"]
        if mark:
            cmd += ["--sponsorblock-mark", ",".join(mark)]
        if remove and not sections and o["chapter_mode"] != CHAPTER_MODES[2]:
            cmd += ["--sponsorblock-remove", ",".join(remove)]
        if (mark or remove) and o["sb_api"].strip():
            cmd += ["--sponsorblock-api", o["sb_api"].strip()]

    cmd += cookie_args(o) + net_args(o)
    if o.get("force_overwrite"):  # "baixar novamente": o arquivo antigo é substituído
        cmd += ["--force-overwrites"]

    # informações usadas pela fila
    cmd += ["--print", "before_dl:@@META@@%(.{title,playlist_title,playlist_index,n_entries,"
                       "resolution,vcodec,acodec})j",
            "--print", "after_move:@@FILE@@%(filepath)s",
            "--progress-template", "download:@@PROG@@%(progress._percent_str)s|"
            "%(progress._speed_str)s|%(progress._eta_str)s|%(info.vcodec)s|%(info.acodec)s",
            "--progress-template", "postprocess:@@PP@@%(progress.postprocessor)s"]
    if o.get("ai_dub") and media:  # depois do @@META@@, que reinicia o texto do formato
        cmd += ["--print", "before_dl:@@LANG@@%(requested_formats.-1.language,language|NA)s"]

    if tools["ffmpeg_local"]:
        cmd += ["--ffmpeg-location", str(base)]
    if tools["deno"]:
        cmd += ["--js-runtimes", f"deno:{tools['deno']}"]

    # login vai por stdin para a senha não aparecer na lista de processos nem no log
    secret = []
    for flag, key in (("--username", "user"), ("--password", "password"),
                      ("--twofactor", "twofactor"), ("--video-password", "video_password")):
        if o.get(key):
            secret.append(f"{flag} {shlex.quote(o[key])}")
    if "@" in o.get("proxy", ""):
        secret.append(f"--proxy {shlex.quote(o['proxy'].strip())}")
    if secret:
        cmd += ["--config-locations", "-"]

    cmd += split_args(o["custom"])  # por último: têm prioridade
    cmd += ["--", url]
    return cmd, "\n".join(secret)


def cookie_args(o: dict) -> list:
    if o["cookie_mode"] == COOKIE_MODES[1]:
        browser = o["browser"]
        if o["profile"].strip():
            browser += ":" + o["profile"].strip()
        return ["--cookies-from-browser", browser]
    if o["cookie_mode"] == COOKIE_MODES[2] and o["cookie_file"].strip():
        return ["--cookies", o["cookie_file"].strip()]
    return []


# ----------------------------------------------------------------------
# Ferramentas externas
# ----------------------------------------------------------------------
def find_tool(names, base: Path):
    for n in names:
        if (base / n).is_file():
            return str(base / n)
    return next((w for w in map(shutil.which, names) if w), None)


def detect_tools(base: Path) -> dict:
    local = any((base / n).is_file() for n in ("ffmpeg.exe", "ffmpeg"))
    ffmpeg = find_tool(["ffmpeg.exe", "ffmpeg"], base)
    near = Path(ffmpeg).parent if ffmpeg else base
    return {"ytdlp": find_tool(["yt-dlp.exe", "yt-dlp"], base),
            "ffmpeg_exe": ffmpeg,
            "ffprobe": find_tool(["ffprobe.exe", "ffprobe"], near),
            "ffmpeg_local": local,
            "ffmpeg": local or shutil.which("ffmpeg") is not None,
            "deno": find_tool(["deno.exe", "deno"], base)}


def popen_kwargs() -> dict:
    return {"creationflags": NO_WINDOW} if IS_WIN else {"start_new_session": True}


def kill_tree(proc: subprocess.Popen):
    """Encerra o yt-dlp e os processos filhos (ffmpeg etc.)."""
    try:
        if IS_WIN:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def open_path(path: str):
    try:
        if IS_WIN:
            os.startfile(path)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])
    except Exception as e:
        if IS_WIN and os.path.isfile(path):  # .log sem programa associado
            subprocess.Popen(["notepad.exe", path])
            return
        messagebox.showerror(APP_TITLE, tr("Não foi possível abrir:") + f"\n{path}\n\n{e}")


def fix_text(text: str) -> str:
    """Junta os pares substitutos (emojis) que o Tk do Windows pode devolver separados."""
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def read_text_any(path: Path) -> str:
    """Lê texto em UTF-8 (com ou sem BOM), UTF-16 (PowerShell) ou ANSI (Bloco de Notas antigo)."""
    raw = Path(path).read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def read_json(path: Path, default):
    try:
        return json.loads(read_text_any(path))
    except OSError:
        return default
    except ValueError:  # arquivo estragado: guarda uma cópia antes que seja sobrescrito
        try:
            shutil.copy2(path, f"{path}.corrompido")
        except OSError:
            pass
        return default


def write_json(path: Path, data) -> bool:
    """Grava em um arquivo temporário e troca, para não corromper se o programa fechar."""
    tmp = f"{path}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except (OSError, ValueError):
        return False


def read_cfg(path: Path) -> dict:
    """Lê um .cfg como {seção: {chave: valor}}. Arquivo ausente ou inválido vira {}."""
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.optionxform = str
    try:
        cp.read_string(read_text_any(path))
    except OSError:
        return {}
    except (configparser.Error, ValueError):
        try:
            shutil.copy2(path, f"{path}.corrompido")
        except OSError:
            pass
        return {}
    return {name: dict(cp[name]) for name in cp.sections()}


def write_cfg(path: Path, sections: dict) -> bool:
    cp = configparser.ConfigParser(interpolation=None)
    cp.optionxform = str
    tmp = f"{path}.tmp"
    try:
        for name, values in sections.items():
            cp[name] = {k: " ".join(str(v).splitlines()) for k, v in values.items()}
        with open(tmp, "w", encoding="utf-8") as f:
            cp.write(f)
        os.replace(tmp, path)
        return True
    except (OSError, ValueError, configparser.Error):
        return False


def writable_dir(base: Path) -> Path:
    """Usa a pasta do programa; se for protegida (ex.: Arquivos de Programas), usa o AppData."""
    try:
        with tempfile.TemporaryFile(dir=base):
            return base
    except OSError:
        alt = Path(os.environ.get("APPDATA") or Path.home()) / "YouTube_Downloader"
        alt.mkdir(parents=True, exist_ok=True)
        return alt


# ----------------------------------------------------------------------
# Mídia (ffmpeg / ffprobe)
# ----------------------------------------------------------------------
CODEC_NAMES = {"hevc": "h265", "avc1": "h264", "avc": "h264", "mp4a": "aac"}
CHAPTER_EXTS = (".mp4", ".m4a", ".m4v", ".mov", ".mkv", ".mka", ".webm", ".opus")


def canon_codec(name) -> str:
    name = str(name or "").lower()
    return CODEC_NAMES.get(name, name)


def fmt_time(t: float) -> str:
    t = max(0.0, float(t))
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:06.3f}"


def media_container(path: Path, format_name: str = "") -> str:
    ext = Path(path).suffix.lower().lstrip(".")
    if ext in ("mp4", "m4v", "mov", "m4a"):
        return "mp4"
    if ext in ("mkv", "mka", "webm"):
        return "mkv" if ext != "webm" else "webm"
    return (format_name.split(",")[0] or ext) if format_name else ext


def parse_probe(data: dict, path: Path) -> dict:
    """Resumo da saída JSON do ffprobe."""
    streams = data.get("streams") or []
    video = next((x for x in streams if x.get("codec_type") == "video"
                  and not x.get("disposition", {}).get("attached_pic")), {})
    audio = next((x for x in streams if x.get("codec_type") == "audio"), {})
    fmt = data.get("format") or {}
    try:
        num, den = str(video.get("r_frame_rate", "0/1")).split("/")
        fps = float(num) / float(den) if float(den) else 0.0
    except ValueError:
        fps = 0.0
    try:
        duration = float(fmt.get("duration") or video.get("duration") or 0)
    except ValueError:
        duration = 0.0
    return {"path": str(path), "container": media_container(path, fmt.get("format_name", "")),
            "duration": duration, "has_video": bool(video),
            "vcodec": canon_codec(video.get("codec_name")),
            "acodec": canon_codec(audio.get("codec_name")),
            "width": int(video.get("width") or 0), "height": int(video.get("height") or 0),
            "fps": round(fps, 3), "chapters": len(data.get("chapters") or [])}


def parse_ffmpeg_banner(text: str, path: Path) -> dict:
    """Plano B sem ffprobe: lê o resumo que o próprio ffmpeg imprime."""
    dur = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", text)
    vid = re.search(r"Video: (\w+).*?, (\d{2,5})x(\d{2,5})", text)
    fps = re.search(r"([\d.]+) fps", text)
    aud = re.search(r"Audio: (\w+)", text)
    seconds_total = (int(dur[1]) * 3600 + int(dur[2]) * 60 + float(dur[3])) if dur else 0.0
    return {"path": str(path), "container": media_container(path), "duration": seconds_total,
            "has_video": bool(vid), "vcodec": canon_codec(vid[1]) if vid else "",
            "acodec": canon_codec(aud[1]) if aud else "",
            "width": int(vid[2]) if vid else 0, "height": int(vid[3]) if vid else 0,
            "fps": float(fps[1]) if fps else 0.0, "chapters": text.count("Chapter #")}


def run_tool(cmd: list, timeout: float = 120, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL,
                          creationflags=NO_WINDOW, **kw)


def probe_media(tools: dict, path: Path) -> dict:
    ffprobe, ffmpeg = tools.get("ffprobe"), tools.get("ffmpeg_exe")
    if ffprobe:
        res = run_tool([ffprobe, "-v", "error", "-print_format", "json", "-show_format",
                        "-show_streams", "-show_chapters", str(path)])
        if res.returncode == 0:
            return parse_probe(json.loads(res.stdout.decode("utf-8", "replace")), path)
    if ffmpeg:
        res = run_tool([ffmpeg, "-hide_banner", "-i", str(path)])  # termina com erro: normal
        return parse_ffmpeg_banner(res.stderr.decode("utf-8", "replace"), path)
    raise ValueError(tr("ffmpeg não encontrado. Coloque o ffmpeg.exe ao lado do programa."))


PREVIEW_FORMAT = ("worst[height>=360][vcodec!=none][acodec!=none]/wv*[height>=360]+wa/"
                  "worst[vcodec!=none][acodec!=none]/wv*+wa/worst")


def preview_command(tools: dict, base: Path, raw: dict, folder: Path, key: str, url: str,
                    cookies: bool = True) -> list:
    """Baixa uma cópia leve do vídeo (<key>.ext) só para marcar os pontos de corte."""
    cmd = [tools["ytdlp"], "--ignore-config", "--encoding", "utf-8", "--no-playlist",
           "--windows-filenames", "--newline", "--no-quiet", "--no-simulate",
           "-f", PREVIEW_FORMAT, "--merge-output-format", "mkv",
           "-o", str(folder / (key + ".%(ext)s")),
           "--print", "after_move:@@FILE@@%(filepath)s",
           "--progress-template", "download:@@PROG@@%(progress._percent_str)s",
           *(cookie_args(raw) if cookies else []), *net_args(raw)]
    if tools.get("ffmpeg_local"):
        cmd += ["--ffmpeg-location", str(base)]
    if tools.get("deno"):
        cmd += ["--js-runtimes", f"deno:{tools['deno']}"]
    return cmd + ["--", url]


def cached_preview(folder: Path, url: str):
    """Cópia de prévia já baixada deste link (ou None). Sobras como <key>.f137.mp4 não contam."""
    key = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
    for f in sorted(folder.glob(key + ".*")):
        if f.stem == key and f.suffix not in (".part", ".ytdl"):
            return f
    return None


def download_preview(tools: dict, base: Path, folder: Path, url: str, raw: dict,
                     progress, holder: dict, status=None) -> Path:
    """Baixa uma cópia de baixa qualidade do link, só para a prévia. Lança ValueError.

    Se os cookies do navegador falharem, repete sem eles (vídeos públicos não precisam)."""
    key = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
    attempts = [True, False] if cookie_args(raw) else [False]
    error = ""
    for with_cookies in attempts:
        cmd = preview_command(tools, base, raw, folder, key, url, with_cookies)
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                                **popen_kwargs())
        holder["proc"] = proc
        errors, name = [], ""
        reader = threading.Thread(target=errors.extend, args=(proc.stderr,), daemon=True)
        reader.start()
        for line in proc.stdout:
            if line.startswith("@@PROG@@"):
                try:
                    progress(float(line[8:].strip().rstrip("%")))
                except ValueError:
                    pass
            elif line.startswith("@@FILE@@"):
                name = line[8:].strip()
        proc.wait()
        reader.join(timeout=5)
        for stream in (proc.stdout, proc.stderr):
            stream.close()
        if proc.returncode == 0 and name and Path(name).is_file():
            return Path(name)
        error = "".join(errors).strip()
        if not (with_cookies and COOKIE_ERROR.search(error)):
            break  # só repete sem cookies quando o problema foram os cookies
        if status:
            status(tr("Cookies indisponíveis: tentando sem cookies"))
    raise ValueError(tr("Não foi possível baixar a prévia:") + "\n" + error[-400:])


def fetch_chapters(tools: dict, url: str, raw: dict) -> list:
    """Capítulos do vídeo, como [{'title', 'start_time'}]. Lança ValueError."""
    cmd = [tools["ytdlp"], "--ignore-config", "--encoding", "utf-8", "-J", "--no-playlist",
           *cookie_args(raw), *net_args(raw)]
    if tools.get("deno"):
        cmd += ["--js-runtimes", f"deno:{tools['deno']}"]
    cmd += ["--", url]

    def run(args):
        return run_tool(args, timeout=180, text=True, encoding="utf-8", errors="replace")
    res = run(cmd)
    if res.returncode and COOKIE_ERROR.search(res.stderr) and "--cookies-from-browser" in cmd:
        i = cmd.index("--cookies-from-browser")
        res = run(cmd[:i] + cmd[i + 2:])  # cookies do navegador falharam: tenta sem eles
    if res.returncode:
        raise ValueError(tr("Não foi possível ler o link:") + "\n" + res.stderr.strip()[-400:])
    return json.loads(res.stdout).get("chapters") or []


def rewrite_chapter_titles(meta: str, mode: str, word: str = "Capítulo") -> str:
    """Troca ou remove o título de cada [CHAPTER] de um arquivo ffmetadata.

    mode: 'number' (Capítulo 1, 2...) ou 'blank' (sem título). As marcações de tempo ficam."""
    out, in_chapter, count, titled = [], False, 0, False

    def close_block():
        if in_chapter and mode == "number" and not titled:
            out.append(f"title={word} {count}")

    for line in meta.splitlines():
        if line.startswith("["):
            close_block()
            in_chapter = line.strip().upper() == "[CHAPTER]"
            count += in_chapter
            titled = False
            out.append(line)
        elif in_chapter and line.lower().startswith("title="):
            titled = True
            if mode == "number":
                out.append(f"title={word} {count}")
        else:
            out.append(line)
    close_block()
    return "\n".join(out) + "\n"


def clean_chapter_titles(ffmpeg: str, path: Path, mode: str, word: str = "Capítulo") -> str:
    """Reescreve os títulos dos capítulos do arquivo, sem recodificar. Devolve um aviso."""
    path = Path(path)
    if path.suffix.lower() not in CHAPTER_EXTS:
        return tr("formato sem suporte a capítulos")
    meta = path.with_name(path.stem + ".capitulos.txt")
    tmp = path.with_name(path.stem + ".tmp_cap" + path.suffix)
    try:
        res = run_tool([ffmpeg, "-v", "error", "-y", "-i", str(path), "-f", "ffmetadata", str(meta)])
        text = read_text_any(meta) if res.returncode == 0 and meta.exists() else ""
        if "[CHAPTER]" not in text:
            return tr("o arquivo não tem capítulos")
        meta.write_text(rewrite_chapter_titles(text, mode, word), encoding="utf-8")
        res = run_tool([ffmpeg, "-v", "error", "-y", "-i", str(path), "-i", str(meta),
                        "-map", "0", "-dn", "-map_metadata", "0", "-map_chapters", "1",
                        "-c", "copy", str(tmp)], timeout=3600)
        if res.returncode != 0:
            return res.stderr.decode("utf-8", "replace").strip()[-200:]
        os.replace(tmp, path)
        return ""
    finally:
        for f in (meta, tmp):
            try:
                f.unlink()
            except OSError:
                pass


# ----------------------------------------------------------------------
# Erros conhecidos
# ----------------------------------------------------------------------
COOKIE_ERROR = re.compile(r"(?i)could not (copy|find) .*cookie|failed to decrypt")
# vídeos que o site não entrega (não é falha do programa)
UNAVAILABLE = [
    (r"(?i)private video", "Vídeo privado (precisa de login autorizado)"),
    (r"(?i)account .*terminated", "Indisponível: a conta do canal foi encerrada"),
    (r"(?i)members[- ]only|join this channel", "Vídeo exclusivo para membros"),
    (r"(?i)confirm your age", "Vídeo com restrição de idade (precisa de cookies)"),
    (r"(?i)video unavailable|has been removed|video is not available", "Vídeo indisponível"),
]


def unavailable_reason(error: str):
    return next((msg for rx, msg in UNAVAILABLE if re.search(rx, error)), None)


# ----------------------------------------------------------------------
# Ícones (pasta assets; todos são opcionais)
# ----------------------------------------------------------------------
TAB_ICONS = {"Download": "tab_download", "Formato": "tab_formato",
             "SponsorBlock": "tab_sponsorblock",
             "Legendas e capa": "tab_legendas", "Cookies e Login": "tab_cookies",
             "Rede": "tab_rede", "Comandos": "tab_comandos"}
BUTTON_ICONS = {
    "＋ Adicionar e baixar": "adicionar", "Pausar": "pausar", "Retomar": "retomar",
    "Cancelar": "cancelar", "Limpar finalizados": "limpar", "⤒ Primeiro": "primeiro",
    "▲ Subir": "subir", "▼ Descer": "descer", "⤓ Último": "ultimo",
    "Abrir pasta": "pasta", "Abrir log": "log", "Ver comando": "comando",
    "Pré-visualizar comando": "comando", "Colar": "colar", "Limpar": "limpar",
    "Limpar campo": "limpar", "Procurar...": "procurar", "Escolher...": "procurar",
    "Salvar como modelo...": "salvar", "Salvar comando atual...": "salvar",
    "Excluir modelo": "excluir", "Excluir selecionado": "excluir",
    "Carregar capítulos do 1º link": "capitulos", "Abrir .cfg...": "abrir",
    "Exportar .cfg...": "exportar", "Restaurar padrão": "restaurar",
    "Copiar": "copiar", "Fechar": "fechar", "Histórico": "historico",
    "Abrir editor de corte (com prévia)...": "editor", "Abrir arquivo...": "abrir",
    "Pré-carregar do link": "precarregar", "Verificar compatibilidade": "verificar",
    "Testar vídeo": "testar", "Normalizar com ffmpeg": "normalizar", "Assistir": "assistir",
    "Adicionar à fila": "adicionar", "Exportar trechos (ffmpeg)": "exportar",
    "Aplicar aos cortes deste vídeo": "aplicar",
    "Baixar novamente (mesmas configurações)": "baixar_novamente",
    "Baixar novamente alterando...": "editor", "Remover": "excluir",
    "Limpar histórico": "limpar",
}


def asset_dirs(base: Path) -> list:
    """Pasta assets ao lado do programa; no .exe, também a embutida com --add-data."""
    dirs = [base / "assets"]
    if getattr(sys, "_MEIPASS", None):
        dirs.append(Path(sys._MEIPASS) / "assets")
    return dirs


# ----------------------------------------------------------------------
# Item da fila e execução
# ----------------------------------------------------------------------
WAIT, RUN, PAUSED, DONE, ERROR, CANCELED = (
    "Na fila", "Baixando", "Pausado", "Concluído", "Erro", "Cancelado")

PP_STEPS = {
    "Merger": "Juntando vídeo e áudio", "ExtractAudio": "Convertendo áudio",
    "EmbedThumbnail": "Inserindo capa", "Metadata": "Gravando metadados",
    "EmbedSubtitle": "Inserindo legendas", "ModifyChapters": "Cortando segmentos",
    "SponsorBlock": "Consultando SponsorBlock", "SplitChapters": "Dividindo por capítulos",
    "ThumbnailsConvertor": "Convertendo thumbnail", "SubtitlesConvertor": "Convertendo legendas",
    "VideoRemuxer": "Ajustando contêiner", "MoveFiles": "Finalizando",
}


TEMP_DIR_NAME = ".ytdlp_temp"  # dentro da pasta de destino; só o que for parcial fica aqui
TEMP_ID_RE = re.compile(r"[0-9a-f]{8}")


def remove_tree(path: Path, tries: int = 10) -> bool:
    """Apaga uma pasta. No Windows espera um pouco até os arquivos serem liberados."""
    for _ in range(tries):
        if not path.exists():
            break
        try:
            shutil.rmtree(path)
        except OSError:
            time.sleep(0.5)
    if path.parent.name == TEMP_DIR_NAME:
        try:
            path.parent.rmdir()  # remove a pasta .ytdlp_temp quando ficou vazia
        except OSError:
            pass
    return not path.exists()


class Job:
    def __init__(self, num: int, url: str, opts: dict, label: str):
        self.num, self.url, self.opts, self.label = num, url, opts, label
        self.name = url
        self.fmt = label
        self.pct = 0.0
        self.step = tr("Aguardando")
        self.state = WAIT
        self.proc = None
        self.thread = None
        self.stop = threading.Event()
        self.log_path = None
        self.files = []
        self.playlist = ""
        self.no_cookies = False
        self.restored = False
        self.tmp_id = uuid.uuid4().hex[:8]

    def tmp_dir(self) -> Path:
        """Pasta com os arquivos parciais deste download (apagada ao cancelar ou falhar)."""
        return Path(self.opts["dest"]) / TEMP_DIR_NAME / self.tmp_id

    def alive(self) -> bool:
        return self.thread is not None and self.thread.is_alive()


class Runner(threading.Thread):
    """Executa o yt-dlp de um item e envia o andamento para a interface."""

    def __init__(self, job: Job, tools: dict, base: Path, data_dir: Path, q: queue.Queue):
        super().__init__(daemon=True)
        self.job, self.tools, self.base, self.q = job, tools, base, q
        self.data_dir = data_dir
        self.stop = job.stop = threading.Event()
        self.errors, self.sys_errors = [], []
        self.no_subs = False
        self.out_files = []
        self.item = (1, 1)

    def emit(self, **data):
        self.q.put((self.job, self.stop, data))

    def run(self):
        rc = 1
        log = None
        try:
            job = self.job
            if job.log_path is None:
                logdir = self.data_dir / "logs"
                logdir.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
                job.log_path = logdir / f"download_{stamp}_{job.num:03d}.log"
            log = open(job.log_path, "a", encoding="utf-8-sig", errors="replace",
                       buffering=1)
            log.write(f"{'=' * 42}\nInício: {datetime.now():%d/%m/%Y %H:%M:%S}\n"
                      f"Link: {job.url}\nFormato: {job.label}\nPasta: {job.opts['dest']}\n")
            rc = self._execute(log)
        except Exception as e:
            self.sys_errors.append(f"Erro inesperado: {e}")
        finally:
            if log:
                log.write("\n--- RESUMO ---\nErros do Windows/sistema:\n"
                          + "\n".join(self.sys_errors or ["(nenhum)"])
                          + "\nErros do yt-dlp:\n" + "\n".join(self.errors or ["(nenhum)"])
                          + f"\nFim: {datetime.now():%d/%m/%Y %H:%M:%S} (código {rc})\n")
                log.close()
            problems = self.errors + self.sys_errors
            # se todas as falhas são vídeos indisponíveis, o resto da playlist está certo
            errors = set(self.errors)
            skipped = len(errors) if not self.sys_errors and all(
                map(unavailable_reason, errors)) else 0
            self.emit(done=rc, error=problems[-1] if problems else "", no_subs=self.no_subs,
                      skipped=skipped)

    def _execute(self, log) -> int:
        job = self.job
        rc = self._attempt(log)
        # navegador aberto/criptografado: vídeos públicos não precisam dos cookies
        if (rc and not self.stop.is_set() and job.opts["cookie_mode"] == COOKIE_MODES[1]
                and any(COOKIE_ERROR.search(e) for e in self.errors)):
            log.write("\nAVISO: não foi possível ler os cookies do navegador. "
                      "Tentando novamente SEM cookies.\n")
            job.opts = dict(job.opts, cookie_mode=COOKIE_MODES[0])
            job.no_cookies = True
            self.errors.clear()
            self.emit(step=tr("Cookies indisponíveis: tentando sem cookies"))
            rc = self._attempt(log)
        if rc == 0 and not self.stop.is_set():
            self._tidy_chapters(log)
        return rc

    def _tidy_chapters(self, log):
        """Opção 'títulos dos capítulos': limpa só os títulos, mantém as marcações."""
        o = self.job.opts
        mode = CHAPTER_TITLE_MODES.get(o.get("chapter_titles"))
        if not (mode and o.get("embed_chapters") and MODES[o["mode"]] in ("video", "audio")
                and o["chapter_mode"] == CHAPTER_MODES[0] and not o["sections"]):
            return
        ffmpeg = self.tools.get("ffmpeg_exe")
        for name in dict.fromkeys(self.out_files):
            path = Path(name)
            if not path.is_file() or self.stop.is_set():
                continue
            self.emit(step=tr("Limpando títulos dos capítulos"))
            note = clean_chapter_titles(ffmpeg, path, mode, tr("Capítulo")) if ffmpeg \
                else tr("ffmpeg não encontrado. Coloque o ffmpeg.exe ao lado do programa.")
            log.write(f"[Capítulos] {path.name}: {note or 'ok'}\n")

    def _attempt(self, log) -> int:
        job = self.job
        cmd, secret = build_command(job, self.tools, self.base)
        secret_file = None
        # o yt-dlp.exe lê o stdin na codificação do Windows; com acentos, usa um
        # arquivo temporário UTF-8 (com BOM), apagado assim que o download termina
        if secret and not secret.isascii():
            fd, secret_file = tempfile.mkstemp(suffix=".conf")
            with os.fdopen(fd, "w", encoding="utf-8-sig") as f:
                f.write(secret)
            cmd[cmd.index("--config-locations") + 1] = secret_file
            secret = ""
        try:
            return self._process(cmd, secret, log)
        finally:
            if secret_file:
                try:
                    os.remove(secret_file)
                except OSError:
                    pass

    def _process(self, cmd: list, secret: str, log) -> int:
        job = self.job
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", env=env, **popen_kwargs())
        job.proc = proc
        if self.stop.is_set():  # pausaram enquanto iniciava
            kill_tree(proc)
        try:
            proc.stdin.write(secret)
            proc.stdin.close()
        except OSError:
            pass
        err = threading.Thread(target=self._read_errors, args=(proc.stderr, log), daemon=True)
        err.start()
        try:
            for raw in proc.stdout:
                line = raw.rstrip("\r\n")
                if not line.startswith(("@@PROG@@", "@@PP@@")):
                    log.write(line + "\n")
                try:
                    self._parse(line)
                except (ValueError, TypeError, KeyError, IndexError, AttributeError):
                    pass  # uma linha estranha não derruba o download
            proc.wait()
        finally:
            if proc.poll() is None:  # falha inesperada: não deixa o yt-dlp rodando escondido
                kill_tree(proc)
        err.join(timeout=5)
        return proc.returncode

    def _read_errors(self, stream, log):
        try:
            for raw in stream:
                line = raw.rstrip("\r\n")
                t = re.search(r"\btime=(\d+:\d\d:\d\d)", line)
                if t:  # ffmpeg baixando um trecho: não há porcentagem
                    self.emit(step=tr("Baixando trecho com ffmpeg ({time} processado)", time=t.group(1)))
                    continue
                if not line:
                    continue
                log.write(line + "\n")
                if line.startswith("ERROR:") or line.startswith("yt-dlp: error:"):
                    self.errors.append(line)
                elif "Traceback" in line or line.startswith("OSError"):
                    self.sys_errors.append(line)
                if "no subtitles" in line.lower():
                    self.no_subs = True
        except (OSError, ValueError):
            pass

    def _parse(self, line: str):
        if line.startswith("@@PROG@@"):
            pct, speed, eta, vc, ac = [p.strip() for p in line[8:].split("|")]
            try:
                value = float(pct.rstrip("%"))
            except ValueError:
                value = None
            what = tr("Baixando")
            if vc not in ("none", "NA") and ac == "none":
                what = tr("Baixando vídeo")
            elif vc == "none" and ac not in ("none", "NA"):
                what = tr("Baixando áudio")
            info = "".join([f" · {speed}" if "Unknown" not in speed and speed != "NA" else "",
                            " · " + tr("falta {eta}", eta=eta) if eta not in ("NA", "Unknown") else ""])
            data = {"step": what + info}
            if value is not None:
                n, total = self.item
                data["pct"] = (n - 1 + value / 100) / total * 100
            self.emit(**data)
        elif line.startswith("@@PP@@"):
            step = PP_STEPS.get(line[6:])
            self.emit(step=tr(step) if step else tr("Processando ({name})", name=line[6:]))
        elif line.startswith("@@META@@"):
            m = json.loads(line[8:])
            title = m.get("title") or self.job.url
            if m.get("playlist_title") and m.get("n_entries"):
                self.item = (int(m.get("playlist_index") or 1), int(m["n_entries"]))
                self.item = (min(self.item), self.item[1])
                title = f"[{self.item[0]}/{self.item[1]}] {title}"
            codecs = "+".join(str(c).split(".")[0] for c in (m.get("vcodec"), m.get("acodec"))
                              if c and c not in ("none", "NA"))
            res = m.get("resolution")
            detail = " ".join(x for x in (res if res != "audio only" else "", codecs) if x)
            self.emit(playlist=m.get("playlist_title") or "", name=title, fmt=self.job.label + (f" ({detail})" if detail else ""))
        elif line.startswith("@@FILE@@"):
            self.out_files.append(line[8:])
            self.emit(file=line[8:])
        elif line.startswith("@@LANG@@"):
            if self.job.opts.get("ai_dub"):
                want = DUB_LANGS.get(self.job.opts.get("dub_lang"), "pt")
                got = line[8:].strip()
                if got.lower().startswith(want):
                    note = tr("áudio IA: {lang}", lang=got)
                else:
                    note = tr("áudio IA indisponível (usando {lang})",
                              lang=got if got not in ("", "NA") else tr("áudio original"))
                self.emit(fmt_add=" · " + note)
        elif line.startswith("[download] Destination:"):
            self.emit(step=tr("Baixando"))
        elif "There are no subtitles" in line or "no subtitles for the requested" in line:
            self.no_subs = True
        elif re.match(r"\[(?!download)[\w:+.-]+\] ", line) and "Downloading" in line:
            self.emit(step=tr("Lendo informações do site"))


# ----------------------------------------------------------------------
# Interface
# ----------------------------------------------------------------------
class _Timers:
    """Janelas com after() que é cancelado ao fechar (evita erros 'invalid command name')."""

    def later(self, ms: int, callback):
        ids = self.__dict__.setdefault("_timer_ids", set())

        def run():
            ids.discard(handle)
            callback()
        handle = self.after(ms, run)
        ids.add(handle)
        return handle

    def destroy(self):
        for handle in list(self.__dict__.get("_timer_ids", ())):
            try:
                self.after_cancel(handle)
            except tk.TclError:
                pass
        super().destroy()


class JobDialog(_Timers, tk.Toplevel):
    """Configurações exclusivas de um link (prefixo pe- ou 'baixar novamente alterando')."""
    BOOLS = ("thumbnail", "embed_chapters", "ai_dub", "subs", "auto_subs", "embed_subs",
             "precise_cut")
    TEXTS = TEMPLATE_KEYS + ("template", "dest", "name_tpl", "chapter_titles", "dub_lang",
                             "sub_langs", "sub_format", "chapter_mode", "rate", "custom")

    def __init__(self, app, url: str, opts: dict, title: str, index: int, on_ok,
                 editor: bool = False):
        super().__init__(app.root)
        self.app, self.url, self.opts, self.on_ok = app, url, opts, on_ok
        self.editor_enabled, self.editor = editor, None
        self.preview = {"state": "idle", "pct": 0.0, "path": "", "error": "", "note": ""}
        self.preview_holder = {}
        self.title(title)
        self.transient(app.root)
        offset = 40 + 28 * (index - 1)
        self.geometry(f"{app.px(780)}x{app.px(600)}+{offset}+{offset}")
        v = self.vars = {key: tk.BooleanVar(value=bool(opts.get(key))) for key in self.BOOLS}
        for key in self.TEXTS:
            fallback = app.v[key].get() if key in app.v else ""
            v[key] = tk.StringVar(value=str(opts.get(key, fallback)))
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        head = ttk.Frame(self)
        head.grid(row=0, column=0, sticky="ew", padx=8, pady=6)
        head.columnconfigure(1, weight=1)
        ttk.Label(head, text="Link:").grid(row=0, column=0)
        link = ttk.Entry(head)
        link.insert(0, url)
        link.configure(state="readonly")
        link.grid(row=0, column=1, sticky="ew", padx=6)

        nb = ttk.Notebook(self)
        nb.grid(row=1, column=0, sticky="nsew", padx=8)
        self._tab_format(self._page(nb, "Formato"))
        self._tab_content(self._page(nb, "Conteúdo"))
        self._tab_extra(self._page(nb, "Cortes e extras"))

        bar = ttk.Frame(self)
        bar.grid(row=2, column=0, sticky="e", padx=8, pady=8)
        ttk.Button(bar, text="Cancelar", command=self.destroy).pack(side="right")
        ttk.Button(bar, text="Adicionar à fila", command=self.accept).pack(side="right", padx=6)
        self._sync()
        app._decorate(self)
        self.bind("<Escape>", lambda e: self.destroy())
        if editor:  # links com pe-: já começa a baixar a prévia para o editor de corte
            self.start_preview()
            self._poll_preview()

    @staticmethod
    def _page(nb, title):
        frame = ttk.Frame(nb, padding=8)
        frame.columnconfigure(1, weight=1)
        frame.columnconfigure(3, weight=1)
        nb.add(frame, text=title)
        return frame

    def _tab_format(self, f):
        a, v = self.app, self.vars
        names = list(BUILTIN_TEMPLATES) + list(a.templates) + ["(personalizado)"]
        box = a._combo(f, 0, 0, "Modelo:", "template", names, vars=v)
        box.bind("<<ComboboxSelected>>", lambda e: self._apply_template())
        mode = a._combo(f, 1, 0, "O que baixar:", "mode", MODES, vars=v)
        mode.bind("<<ComboboxSelected>>", lambda e: self._edited())
        ttk.Separator(f).grid(row=2, column=0, columnspan=4, sticky="ew", pady=6)
        self.video_widgets = [
            a._combo(f, 3, 0, "Contêiner:", "container", CONTAINERS, vars=v),
            a._combo(f, 4, 0, "Codec de vídeo:", "vcodec", VCODECS, vars=v),
            a._combo(f, 5, 0, "Resolução:", "res", RESOLUTIONS, vars=v),
            a._combo(f, 6, 0, "Quadros/s:", "fps", FPS, vars=v),
            a._combo(f, 7, 0, "Áudio do vídeo:", "vaudio", VAUDIO, vars=v)]
        self.audio_widgets = [
            a._combo(f, 3, 2, "Formato de áudio:", "aformat", AFORMATS, vars=v),
            a._combo(f, 4, 2, "Qualidade:", "abitrate", ABITRATES, vars=v)]
        for w in self.video_widgets + self.audio_widgets:
            w.bind("<<ComboboxSelected>>", lambda e: self._edited())
        a._check(f, 8, "Baixar com áudio dublado por IA do YouTube (quando disponível)",
                 "ai_dub", vars=v)
        a._combo(f, 9, 0, "Idioma da dublagem:", "dub_lang", DUB_LANGS, vars=v)

    def _tab_content(self, f):
        a, v = self.app, self.vars
        a._entry(f, 0, 0, "Pasta:", "dest", vars=v)
        ttk.Button(f, text="Procurar...", command=self._browse).grid(row=0, column=2, padx=4)
        a._combo(f, 1, 0, "Nome do arquivo:", "name_tpl", NAME_PRESETS, vars=v, state="normal")
        a._check(f, 2, "Incluir thumbnail (capa) dentro do arquivo", "thumbnail", vars=v)
        a._check(f, 3, "Embutir capítulos no arquivo", "embed_chapters", vars=v)
        a._combo(f, 4, 0, "Títulos dos capítulos:", "chapter_titles", CHAPTER_TITLES, vars=v)
        a._check(f, 5, "Incluir legenda", "subs", vars=v)
        a._check(f, 6, "Aceitar legendas automáticas", "auto_subs", vars=v)
        a._check(f, 7, "Embutir a legenda no vídeo (se desmarcado, salva em arquivo separado)",
                 "embed_subs", vars=v)
        a._entry(f, 8, 0, "Idiomas:", "sub_langs", vars=v)
        a._combo(f, 9, 0, "Formato da legenda:", "sub_format", SUB_FORMATS, vars=v)

    def _tab_extra(self, f):
        a, v = self.app, self.vars
        ttk.Label(f, text="Baixar somente estes trechos (um por linha, ex.: 1:30-2:45 ou 10:00-):"
                  ).grid(row=0, column=0, columnspan=4, sticky="w", padx=6)
        self.cuts = tk.Text(f, height=4, width=40)
        self.cuts.insert("1.0", "\n".join(c.lstrip("*") for c in self.opts.get("sections", [])))
        self.cuts.grid(row=1, column=0, columnspan=4, sticky="ew", padx=6, pady=3)
        a._check(f, 2, "Corte preciso (recodifica, mais lento)", "precise_cut", vars=v)
        a._combo(f, 3, 0, "Capítulos:", "chapter_mode", CHAPTER_MODES, vars=v)
        self.btn_chapters = ttk.Button(f, text="Carregar capítulos deste link",
                                       command=self.load_chapters)
        self.btn_chapters.grid(row=3, column=2, columnspan=2, sticky="w", padx=6)
        box = ttk.Frame(f)
        box.grid(row=4, column=0, columnspan=4, sticky="ew", padx=6, pady=3)
        box.columnconfigure(0, weight=1)
        self.lst_chapters = tk.Listbox(box, selectmode="multiple", height=4, exportselection=False)
        scroll = ttk.Scrollbar(box, command=self.lst_chapters.yview)
        self.lst_chapters.configure(yscrollcommand=scroll.set)
        self.lst_chapters.grid(row=0, column=0, sticky="ew")
        scroll.grid(row=0, column=1, sticky="ns")
        self.chapter_titles = list(self.opts.get("chapters") or [])
        for title in self.chapter_titles:  # escolhidos antes (ex.: itens do histórico)
            self.lst_chapters.insert("end", title)
        self.lst_chapters.selection_set(0, "end")
        self.chapter_result = None
        a._entry(f, 5, 0, "Limite por download:", "rate", vars=v)
        a._entry(f, 6, 0, "Argumentos extras do yt-dlp:", "custom", vars=v)
        if self.editor_enabled:
            ttk.Button(f, text="Abrir editor de corte (com prévia)...",
                       command=self.open_editor).grid(row=7, column=0, sticky="w", padx=6, pady=8)
            self.lbl_preview = ttk.Label(f, text="", foreground="#555555")
            self.lbl_preview.grid(row=7, column=1, columnspan=3, sticky="w", padx=6)

    # ---- prévia e editor de corte (só links com pe-) -------------------------
    def start_preview(self, force: bool = False):
        """Baixa (em segundo plano) a cópia de prévia deste link, se ainda não existir."""
        if self.preview["state"] == "loading":
            return
        tools = self.app.tools = detect_tools(self.app.base)
        if not tools["ytdlp"]:
            self.preview.update(state="error", error=tr("yt-dlp não encontrado. Coloque o yt-dlp.exe em:")
                                + "\n" + str(self.app.base))
            return
        folder = self.app.data_dir / "preview_cache"
        folder.mkdir(parents=True, exist_ok=True)
        cached = cached_preview(folder, self.url)
        if cached and force:
            try:
                cached.unlink()
                cached = None
            except OSError:
                pass
        if cached:
            self.preview.update(state="ready", path=str(cached), pct=100.0, error="")
            return
        raw = {k: var.get() for k, var in self.app.v.items()}
        raw["rate"] = self.vars["rate"].get()
        self.preview.update(state="loading", pct=0.0, error="")

        def work():
            try:
                path = download_preview(tools, self.app.base, folder, self.url, raw,
                                        lambda pct: self.preview.update(pct=pct), self.preview_holder,
                                        lambda note: self.preview.update(note=note))
            except Exception as e:  # qualquer falha vira mensagem na janela
                self.preview.update(state="error", error=str(e) or e.__class__.__name__)
            else:
                self.preview.update(state="ready", path=str(path), pct=100.0)
        threading.Thread(target=work, daemon=True).start()

    def _poll_preview(self):
        if not self.winfo_exists():
            return
        st = self.preview
        text = {"loading": st["note"] or tr("Pré-carregando a prévia do link... {pct}%",
                                            pct=int(st["pct"])),
                "ready": tr("Prévia pronta."),
                "error": tr("Prévia indisponível:") + " " + st["error"].splitlines()[0][:80]
                if st["error"] else ""}.get(st["state"], "")
        self.lbl_preview.configure(text=text)
        if st["state"] == "loading":
            self.later(300, self._poll_preview)

    def open_editor(self):
        if self.editor is not None and self.editor.winfo_exists():
            self.editor.lift()
            return
        self.app.tools = detect_tools(self.app.base)
        if not self.app.tools["ffmpeg_exe"]:
            messagebox.showerror(APP_TITLE, tr("ffmpeg não encontrado. Coloque o ffmpeg.exe ao lado do programa."),
                                 parent=self)
            return
        self.editor = ClipEditor(self.app, self)

    def load_chapters(self):
        tools = self.app.tools = detect_tools(self.app.base)
        if not tools["ytdlp"]:
            messagebox.showerror(APP_TITLE, tr("yt-dlp não encontrado. Coloque o yt-dlp.exe em:")
                                 + "\n" + str(self.app.base), parent=self)
            return
        raw = {k: var.get() for k, var in self.app.v.items()}
        raw["rate"] = self.vars["rate"].get()
        self.btn_chapters.configure(state="disabled")
        self.chapter_result = None
        self.title(f"{self.title()}  -  {tr('Carregando capítulos...')}")

        def work():
            try:
                self.chapter_result = ("ok", fetch_chapters(tools, self.url, raw))
            except Exception as e:  # mostra qualquer falha para o usuário
                self.chapter_result = ("error", str(e) or e.__class__.__name__)
        threading.Thread(target=work, daemon=True).start()
        self.later(300, self._poll_chapters)

    def _poll_chapters(self):
        if not self.winfo_exists():
            return
        if self.chapter_result is None:
            self.later(300, self._poll_chapters)
            return
        kind, data = self.chapter_result
        self.title(self.title().split("  -  ")[0])
        self.btn_chapters.configure(state="normal")
        if kind == "error":
            messagebox.showerror(APP_TITLE, data, parent=self)
        elif not data:
            messagebox.showinfo(APP_TITLE, tr("Este vídeo não tem capítulos."), parent=self)
        else:
            self.chapter_titles = [c.get("title") or "" for c in data]
            self.lst_chapters.delete(0, "end")
            for c in data:
                self.lst_chapters.insert("end", f"{clock(c.get('start_time'))}  {c.get('title')}")
            self.vars["chapter_mode"].set(CHAPTER_MODES[2])

    def set_cuts(self, text: str):
        self.cuts.delete("1.0", "end")
        self.cuts.insert("1.0", text)

    def destroy(self):
        if self.editor is not None and self.editor.winfo_exists():
            self.editor.close()
        proc = self.preview_holder.get("proc")
        if proc is not None and proc.poll() is None:
            kill_tree(proc)
        super().destroy()

    def _browse(self):
        folder = filedialog.askdirectory(initialdir=self.vars["dest"].get() or None, parent=self)
        if folder:
            self.vars["dest"].set(os.path.normpath(folder))

    def _apply_template(self):
        tpl = BUILTIN_TEMPLATES.get(self.vars["template"].get()) \
            or self.app.templates.get(self.vars["template"].get())
        if tpl:
            for key in TEMPLATE_KEYS:
                if key in tpl:
                    self.vars[key].set(tpl[key])
        self._sync()

    def _edited(self):
        self.vars["template"].set("(personalizado)")
        self._sync()

    def _sync(self):
        mode = MODES.get(self.vars["mode"].get(), "video")
        for widgets, wanted in ((self.video_widgets, "video"), (self.audio_widgets, "audio")):
            for w in widgets:
                w.configure(state="readonly" if mode == wanted else "disabled")

    def accept(self):
        try:
            new = dict(self.opts)
            new.update({key: var.get() for key, var in self.vars.items()})
            new["sections"] = parse_sections(fix_text(self.cuts.get("1.0", "end")))
            new["chapters"] = [self.chapter_titles[i] for i in self.lst_chapters.curselection()]
            new["dest"] = os.path.abspath(os.path.expanduser(
                new["dest"].strip().strip('"') or str(self.app.base / "Downloads")))
            self.app._validate(new, ask=True)
            os.makedirs(new["dest"], exist_ok=True)
        except (ValueError, OSError) as e:
            if str(e):
                messagebox.showerror(APP_TITLE, str(e), parent=self)
            return
        self.on_ok(self.url, new)
        self.destroy()


class ClipEditor(_Timers, tk.Toplevel):
    """Editor de corte: prévia por quadros, marcação de trechos, teste e normalização."""

    def __init__(self, app, dialog):
        super().__init__(dialog)
        self.app, self.tools, self.dialog = app, app.tools, dialog
        self.title(f"{tr('Editor de corte')} - {dialog.url}")
        self.transient(dialog)
        # a imagem encolhe em telas pequenas, para os botões nunca ficarem cortados
        room_h = app.root.winfo_screenheight() - app.px(330)
        room_w = app.root.winfo_screenwidth() - app.px(420)
        self.view_w = max(app.px(240), min(app.px(560), room_h * 16 // 9, room_w))
        self.geometry("+30+20")
        self.inbox = queue.Queue()
        self.holder = {}  # processo do ffmpeg em andamento (para poder cancelar)
        self.url = dialog.url
        self.path = self.info = self.photo = None
        self.origin, self.busy, self.fetching, self.want = "file", False, False, None
        self.segments, self.mark_in, self.mark_out = [], None, None
        self.silent = False
        self.pos = 0.0
        self.status = tk.StringVar()
        # mini player: o ffmpeg manda quadros em tempo real e a tela os mostra
        self.playing, self.play_gen, self.play_proc = False, 0, None
        self.play_clock, self.play_start, self.play_end = None, 0.0, 0.0
        self.play_dims, self.latest = (2, 2), None
        self._build()
        self._cleanup_cache()
        media = app.media_cache.get(self.url)
        if media and Path(media["path"]).is_file():
            # vídeo deste link já carregado antes: reaproveita, sem baixar de novo
            self.load(Path(media["path"]), media.get("origin", "link"), media.get("info"))
        else:
            self.preload_link()  # abre já carregando a prévia do link
        self.later(100, self._poll)
        self.protocol("WM_DELETE_WINDOW", self.close)
        for key, delta in (("<Left>", -1), ("<Right>", 1), ("<Shift-Left>", -10),
                           ("<Shift-Right>", 10)):
            self.bind(key, lambda e, d=delta: self.step(d))
        self.bind("<p>", lambda e: self.toggle_play())
        self.bind("<i>", lambda e: self.set_mark("in"))
        self.bind("<o>", lambda e: self.set_mark("out"))
        app._decorate(self)

    # ---- tela ----------------------------------------------------------
    def _build(self):
        pad = {"padx": 8, "pady": 3}
        px = self.app.px
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        left = ttk.Frame(self)
        left.grid(row=0, column=0, sticky="nsew")
        right = ttk.Frame(self, width=px(320))
        right.grid(row=0, column=1, sticky="ns", padx=(0, 8))

        # coluna da esquerda: vídeo, barra de tempo e marcação
        top = ttk.Frame(left)
        top.pack(fill="x", **pad)
        ttk.Button(top, text="Pré-carregar do link",
                   command=lambda: self.preload_link(force=True)).pack(side="left", padx=4)
        self.lbl_media = ttk.Label(left, text="", wraplength=self.view_w, justify="left")
        self.lbl_media.pack(anchor="w", **pad)
        holder = tk.Frame(left, width=self.view_w, height=self.view_w * 9 // 16, bg="black")
        holder.pack(**pad)
        holder.pack_propagate(False)
        self.view = tk.Label(holder, bg="black", fg="#bbbbbb", text=tr("Nenhum vídeo carregado"))
        self.view.pack(fill="both", expand=True)
        self.slider = ttk.Scale(left, from_=0, to=1, command=self._on_slide)
        self.slider.pack(fill="x", **pad)
        self.lbl_time = ttk.Label(left, text="0:00:00.000 / 0:00:00.000")
        self.lbl_time.pack()
        self.btn_play = ttk.Button(left, text="Reproduzir", width=14, command=self.toggle_play)
        self.btn_play.pack(**pad)
        steps = ttk.Frame(left)
        steps.pack(**pad)
        for text, delta in (("-10 s", -10), ("-1 s", -1), ("-1 f", "-f"), ("+1 f", "+f"),
                            ("+1 s", 1), ("+10 s", 10)):
            ttk.Button(steps, text=text, width=6,
                       command=lambda d=delta: self.step(d)).pack(side="left", padx=2)
        marks = ttk.Frame(left)
        marks.pack(fill="x", **pad)
        ttk.Button(marks, text="Início aqui", command=lambda: self.set_mark("in")).pack(side="left")
        ttk.Button(marks, text="Fim aqui", command=lambda: self.set_mark("out")).pack(
            side="left", padx=4)
        ttk.Button(marks, text="Adicionar trecho", command=self.add_segment).pack(side="left")
        self.lbl_marks = ttk.Label(left, text="")
        self.lbl_marks.pack(anchor="w", padx=8)

        # coluna da direita: trechos, compatibilidade e ações
        ttk.Label(right, text="Trechos marcados:").pack(anchor="w", **pad)
        self.lst = tk.Listbox(right, height=6, width=34, exportselection=False)
        self.lst.pack(fill="x", **pad)
        seg = ttk.Frame(right)
        seg.pack(fill="x", **pad)
        ttk.Button(seg, text="Remover", command=self.remove_segment).pack(side="left")
        ttk.Button(seg, text="Assistir trecho", command=self.play_segment).pack(side="left", padx=4)
        ttk.Button(right, text="Aplicar aos cortes deste vídeo",
                   command=self.apply_to_dialog).pack(fill="x", **pad)

        # rodapé: andamento (sempre visível)
        foot = ttk.Frame(self)
        foot.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.bar = ttk.Progressbar(foot, maximum=100)
        self.bar.pack(fill="x", **pad)
        ttk.Label(foot, textvariable=self.status, foreground="#555555").pack(anchor="w", **pad)

    # ---- trabalho em segundo plano ------------------------------------------
    def _bg(self, label: str, work) -> bool:
        """Roda work() em outra thread; ele devolve uma função que a tela executa ao final."""
        if self.busy:
            self.status.set(tr("Aguarde: outra operação está em andamento."))
            return False
        self.busy = True
        self.status.set(label)
        self.bar.configure(mode="indeterminate")
        self.bar.start(12)

        def run():
            try:
                self.inbox.put(("done", work()))
            except Exception as e:  # mostra qualquer falha para o usuário
                self.inbox.put(("error", str(e) or e.__class__.__name__))
        threading.Thread(target=run, daemon=True).start()
        return True

    def _end_busy(self):
        self.busy = False
        self.bar.stop()
        self.bar.configure(mode="determinate", value=0)

    def _poll(self):
        if not self.winfo_exists():
            return
        try:
            while True:
                kind, *data = self.inbox.get_nowait()
                if kind == "done":
                    self._end_busy()
                    self.status.set("")
                    if data[0]:
                        data[0]()
                elif kind == "error":
                    self._end_busy()
                    self.status.set("")
                    messagebox.showerror(APP_TITLE, data[0], parent=self)
                elif kind == "progress":
                    if str(self.bar.cget("mode")) != "determinate":
                        self.bar.stop()
                        self.bar.configure(mode="determinate")
                    self.bar.configure(value=data[0])
                elif kind == "frame":
                    self._show_frame(data[0])
                elif kind == "pstart" and data[0] == self.play_gen:
                    self.play_clock = (data[1], self.play_start)
                    self.status.set(tr("Sem áudio neste sistema (só no Windows).")
                                    if winsound is None and self.info["acodec"] else "")
                elif kind == "pframe" and data[0] == self.play_gen:
                    self.latest = data[1]
                elif kind == "pend" and data[0] == self.play_gen:
                    self._finish_play()
                elif kind == "perror" and data[0] == self.play_gen:
                    self._stop_play()
                    self.status.set("")
                    messagebox.showerror(APP_TITLE, data[1], parent=self)
                elif kind == "text":
                    self.status.set(data[0])
        except queue.Empty:
            pass
        self.later(100, self._poll)

    # ---- carregar vídeo --------------------------------------------------------
    def load(self, path: Path, origin: str, info=None):
        def work():
            data = info or probe_media(self.tools, path)
            return lambda: self._loaded(path, origin, data)
        self._bg(tr("Analisando o vídeo..."), work)

    def _loaded(self, path, origin, info):
        self._stop_play()
        changed = str(path) != str(self.path)
        self.path, self.info, self.origin = path, info, origin
        self.app.media_cache[self.url] = {"path": str(path), "origin": origin, "info": info}
        if changed:
            self.segments.clear()
            self.mark_in = self.mark_out = None
            self._refresh_segments()
        self.slider.configure(to=max(info["duration"], 0.1))
        self.set_pos(0.0 if changed else min(self.pos, info["duration"]), fetch=True)
        kind = tr("cópia de baixa qualidade só para a prévia") if origin == "link" else ""
        self.lbl_media.configure(text=" · ".join(x for x in (
            path.name, f"{info['container'].upper()}", f"{info['vcodec'] or '-'}/{info['acodec'] or '-'}",
            f"{info['width']}x{info['height']}" if info["has_video"] else tr("somente áudio"),
            f"{info['fps']:g} fps" if info["fps"] else "", kind) if x))
        if not info["has_video"]:
            self.view.configure(image="", text=tr("(somente áudio: sem imagem)"))

    def preload_link(self, force: bool = False):
        """Pede a prévia à janela do link e acompanha o andamento."""
        self.dialog.start_preview(force)
        self._sync_preview()

    def _sync_preview(self):
        if not self.winfo_exists():
            return
        st = self.dialog.preview
        if st["state"] == "ready":
            if str(self.path) != st["path"]:
                self.load(Path(st["path"]), "link")
            self.status.set("")
        elif st["state"] == "loading":
            self.status.set(tr("Pré-carregando a prévia do link... {pct}%", pct=int(st["pct"])))
            if str(self.bar.cget("mode")) != "determinate":
                self.bar.stop()
                self.bar.configure(mode="determinate")
            self.bar.configure(value=st["pct"])
            self.later(300, self._sync_preview)
        elif st["state"] == "error":
            self.status.set("")
            messagebox.showerror(APP_TITLE, st["error"], parent=self)
            st["state"] = "idle"

    def _cleanup_cache(self):
        folder = self.app.data_dir / "preview_cache"
        if folder.is_dir():
            for f in folder.iterdir():
                try:
                    if time.time() - f.stat().st_mtime > 7 * 86400:
                        f.unlink()
                except OSError:
                    pass

    # ---- prévia ------------------------------------------------------------------
    def frame_len(self) -> float:
        return 1 / self.info["fps"] if self.info and self.info["fps"] else 0.04

    def _on_slide(self, value):
        if not self.silent and self.info:
            self._stop_play()
            self.set_pos(float(value), fetch=True, move_slider=False)

    def set_pos(self, t: float, fetch: bool = True, move_slider: bool = True):
        if not self.info:
            return
        self.pos = max(0.0, min(t, self.info["duration"]))
        if move_slider:
            self.silent = True
            self.slider.set(self.pos)
            self.silent = False
        self.lbl_time.configure(
            text=f"{fmt_time(self.pos)} / {fmt_time(self.info['duration'])}")
        if fetch and self.info["has_video"]:
            self.want = self.pos
            if not self.fetching:
                self._fetch()

    def step(self, delta):
        """Anda em segundos, ou um quadro ('-f' / '+f')."""
        self._stop_play()
        if delta in ("-f", "+f"):
            delta = self.frame_len() * (-1 if delta == "-f" else 1)
        self.set_pos(self.pos + delta)

    def _fetch(self):
        if self.want is None or not self.path:
            return
        t, self.want, self.fetching = self.want, None, True
        cmd = [self.tools["ffmpeg_exe"], "-v", "error", "-ss", f"{t:.3f}", "-i", str(self.path),
               "-map", "0:V:0", "-frames:v", "1", "-vf", "scale=%d:%d:flags=lanczos" % self._fit(),
               "-f", "image2pipe", "-vcodec", "png", "-"]

        def work():
            try:
                res = run_tool(cmd, timeout=60)
                png = res.stdout if res.returncode == 0 else b""
            except (OSError, subprocess.SubprocessError):
                png = b""
            self.inbox.put(("frame", png))
        threading.Thread(target=work, daemon=True).start()

    def _show_frame(self, png: bytes):
        self.fetching = False
        if png and not self.playing:  # durante a reprodução, a imagem vem do player
            try:
                self.photo = tk.PhotoImage(master=self, data=base64.b64encode(png))
                self.view.configure(image=self.photo, text="")
            except tk.TclError:
                pass
        if self.want is not None:
            self._fetch()

    # ---- marcação de trechos ----------------------------------------------------------
    def set_mark(self, which: str):
        if not self.info:
            return
        if which == "in":
            self.mark_in = self.pos
        else:
            self.mark_out = self.pos
        self.lbl_marks.configure(text=tr("Início: {a} · Fim: {b}",
                                         a=fmt_time(self.mark_in) if self.mark_in is not None else "-",
                                         b=fmt_time(self.mark_out) if self.mark_out is not None else "-"))

    def add_segment(self):
        a, b = self.mark_in, self.mark_out
        if a is None or b is None or b <= a:
            messagebox.showinfo(APP_TITLE, tr("Marque o início e um fim maior que o início."),
                                parent=self)
            return
        self.segments = sorted(set(self.segments) | {(a, b)})
        self.mark_in = self.mark_out = None
        self.lbl_marks.configure(text="")
        self._refresh_segments()

    def remove_segment(self):
        for i in reversed(self.lst.curselection()):
            del self.segments[i]
        self._refresh_segments()

    def _refresh_segments(self):
        self.lst.delete(0, "end")
        for i, (a, b) in enumerate(self.segments, 1):
            self.lst.insert("end", f"{i}: {fmt_time(a)} → {fmt_time(b)}  ({b - a:.1f} s)")

    def apply_to_dialog(self):
        if not self.segments:
            messagebox.showinfo(APP_TITLE, tr("Adicione pelo menos um trecho."), parent=self)
            return
        self.dialog.set_cuts("\n".join(f"{fmt_time(a)}-{fmt_time(b)}" for a, b in self.segments))
        messagebox.showinfo(APP_TITLE, tr("{n} trecho(s) enviados para a aba Cortes e extras.",
                                          n=len(self.segments)), parent=self)

    # ---- mini player (dentro da própria janela) ---------------------------------
    PLAY_FPS = 12

    def _fit(self) -> tuple:
        """Tamanho do vídeo dentro da caixa da prévia, sem cortar nem distorcer."""
        box_w, box_h = self.view_w, self.view_w * 9 // 16
        info = self.info
        if not info or not info["width"] or not info["height"]:
            return box_w, box_h
        scale = min(box_w / info["width"], box_h / info["height"])
        return max(2, int(info["width"] * scale)), max(2, int(info["height"] * scale))

    def toggle_play(self):
        if self.playing:
            self._stop_play()
            self.set_pos(self.pos)  # mostra o quadro exato de onde parou
        else:
            self.play(self.pos)

    def play(self, start: float = None, end: float = None):
        """Reproduz de start até end (ou até o fim), sem abrir outra janela."""
        if not self.info or not self.path:
            return
        self._stop_play()
        duration = self.info["duration"]
        start = self.pos if start is None else start
        end = min(end if end is not None else duration, duration)
        if start >= end - 0.2:
            start = 0.0
        self.playing, self.play_start, self.play_end = True, start, end
        self.play_clock, self.latest = None, None
        self.play_dims = self._fit()
        self.btn_play.configure(text=tr("Pausar"))
        self.status.set(tr("Preparando a reprodução..."))
        threading.Thread(target=self._play_worker, args=(self.play_gen, start, end),
                         daemon=True).start()
        self.later(50, self._play_tick)

    def _stop_play(self):
        self.play_gen += 1  # invalida tudo o que a reprodução anterior ainda enviar
        proc, self.play_proc = self.play_proc, None
        if proc is not None and proc.poll() is None:
            kill_tree(proc)
        if self.playing and winsound is not None:
            winsound.PlaySound(None, winsound.SND_PURGE)
        self.playing = False
        self.btn_play.configure(text=tr("Reproduzir"))

    def _play_worker(self, gen: int, start: float, end: float):
        info, ffmpeg, path = self.info, self.tools["ffmpeg_exe"], str(self.path)
        length = end - start
        try:
            wav = None
            if winsound is not None and info["acodec"]:  # áudio: um WAV leve do trecho
                target = self.app.data_dir / "preview_cache" / "_audio.wav"
                target.parent.mkdir(parents=True, exist_ok=True)
                res = run_tool([ffmpeg, "-v", "error", "-y", "-ss", f"{start:.3f}", "-i", path,
                                "-t", f"{min(length, 900):.3f}", "-vn", "-ac", "1", "-ar", "22050",
                                "-c:a", "pcm_s16le", str(target)], timeout=180)
                wav = target if res.returncode == 0 else None
            if gen != self.play_gen:
                return
            if wav:
                winsound.PlaySound(str(wav), winsound.SND_FILENAME | winsound.SND_ASYNC)
            self.inbox.put(("pstart", gen, time.monotonic()))
            if info["has_video"]:
                w, h = self.play_dims
                cmd = [ffmpeg, "-v", "error", "-re", "-ss", f"{start:.3f}", "-i", path,
                       "-t", f"{length:.3f}", "-an", "-sn", "-map", "0:V:0",
                       "-vf", f"fps={self.PLAY_FPS},scale={w}:{h}:flags=fast_bilinear",
                       "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        stdin=subprocess.DEVNULL, **popen_kwargs())
                self.play_proc = proc
                size = w * h * 3
                while gen == self.play_gen:
                    raw = proc.stdout.read(size)
                    if len(raw) < size:
                        break
                    self.inbox.put(("pframe", gen, raw))
                if gen != self.play_gen and proc.poll() is None:
                    kill_tree(proc)
                proc.stdout.close()
                proc.wait()
            else:  # só áudio: apenas espera o tempo passar
                t0 = time.monotonic()
                while gen == self.play_gen and time.monotonic() - t0 < length:
                    time.sleep(0.1)
        except Exception as e:  # qualquer falha vira mensagem, sem travar o editor
            self.inbox.put(("perror", gen, str(e) or e.__class__.__name__))
            return
        if gen == self.play_gen:
            self.inbox.put(("pend", gen))

    def _play_tick(self):
        """Atualiza a imagem e a barra de tempo enquanto toca (a cada 50 ms)."""
        if not self.playing or not self.winfo_exists():
            return
        if self.play_clock is not None:
            started_at, from_pos = self.play_clock
            pos = from_pos + time.monotonic() - started_at
            if pos >= self.play_end:
                self._finish_play()
                return
            self.set_pos(pos, fetch=False)
        raw, self.latest = self.latest, None
        if raw:  # só o quadro mais recente: se a tela atrasar, pula os antigos
            w, h = self.play_dims
            try:
                self.photo = tk.PhotoImage(master=self, data=f"P6 {w} {h} 255\n".encode() + raw)
                self.view.configure(image=self.photo, text="")
            except tk.TclError:
                pass
        self.later(50, self._play_tick)

    def _finish_play(self):
        self._stop_play()
        self.set_pos(self.play_end)
        self.status.set("")

    def play_segment(self):
        sel = self.lst.curselection()
        if sel:
            a, b = self.segments[sel[0]]
            self.play(a, b)
        else:
            self.play(self.pos)

    def close(self):
        self._stop_play()
        try:
            (self.app.data_dir / "preview_cache" / "_audio.wav").unlink()
        except OSError:
            pass
        proc = self.holder.get("proc")
        if proc is not None and proc.poll() is None:
            kill_tree(proc)
        self.dialog.editor = None
        self.destroy()


class App:
    SECRETS = ("password", "twofactor", "video_password")

    def __init__(self, root: tk.Tk):
        self.root = root
        self.base = app_dir()
        self.data_dir = writable_dir(self.base)
        self.cfg_path = self.data_dir / "YouTube_Downloader_config.cfg"
        self.tpl_path = self.data_dir / "YouTube_Downloader_templates.cfg"
        self.cmd_path = self.data_dir / "YouTube_Downloader_comandos.cfg"
        self.cache_path = self.data_dir / "YouTube_Downloader_sessao.cache"
        self.hist_path = self.data_dir / "YouTube_Downloader_historico.cache"
        data = read_json(self.hist_path, [])
        self.history = [e for e in data if isinstance(e, dict)
                        and {"url", "opts"} <= set(e)] if isinstance(data, list) else []
        self.tools = detect_tools(self.base)
        self.q = queue.Queue()
        self.jobs = {}
        self.next_num = 1

        old_tpl = self.tpl_path.with_suffix(".json")
        if self.tpl_path.exists():
            user_tpl = read_cfg(self.tpl_path)
        else:
            user_tpl = read_json(old_tpl, {})
        self.templates = {k: v for k, v in user_tpl.items() if isinstance(v, dict)
                          and k not in BUILTIN_TEMPLATES} if isinstance(user_tpl, dict) else {}
        if self.templates and not self.tpl_path.exists():
            write_cfg(self.tpl_path, self.templates)
        if self.cmd_path.exists():
            self.commands = self._load_commands(self.cmd_path)
        else:
            self.commands = self._load_commands(self.cmd_path.with_suffix(".json"))
            if self.commands:
                self._store_commands()
        self.last_saved = None
        self.ticks = 0
        self.shown_errors = set()

        root.title(APP_TITLE)
        root.report_callback_exception = self.report_error
        self.scale = max(1.0, root.winfo_fpixels("1i") / 96)
        max_w, max_h = root.winfo_screenwidth() - 20, root.winfo_screenheight() - 80
        root.minsize(min(self.px(820), max_w), min(self.px(620), max_h))
        root.geometry(f"{min(self.px(940), max_w)}x{min(self.px(740), max_h)}")
        line = tkfont.nametofont("TkDefaultFont").metrics("linespace")
        ttk.Style(root).configure("TButton", width=0, padding=(self.px(6), self.px(3)))
        ttk.Style(root).configure("Treeview", rowheight=line + self.px(6))
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self._make_vars()
        self.icons = {}
        self.traces = []
        self.media_cache = {}  # link -> vídeo de prévia já carregado no editor
        self.history_win = None
        set_language(self.base, self.v["language"].get())
        self._build_ui()
        self._decorate(root)
        self._set_app_icon()
        self._sync_state()
        self._restore_session()
        self._sweep_temp()
        self._prune_logs()
        self._poll()

    def px(self, value: int) -> int:
        return int(value * self.scale)

    # ---- ícones --------------------------------------------------------
    def icon(self, name: str, max_size: int = 0):
        """Carrega assets/<nome>.png (qualquer tamanho, ex.: 128x128) já reduzido para a tela.

        Com o Pillow instalado a redução é suave; sem ele, o Tk reduz por amostragem
        (funciona, mas as bordas ficam mais serrilhadas)."""
        limit = max_size or self.px(20)
        if (name, limit) not in self.icons:
            image = None
            for folder in asset_dirs(self.base):
                path = folder / f"{name}.png"
                if not path.is_file():
                    continue
                try:
                    image = self._load_icon(path, limit)
                    break
                except (tk.TclError, OSError, ValueError):  # PNG inválido: fica só o texto
                    image = None
            self.icons[(name, limit)] = image
        return self.icons[(name, limit)]

    def _set_app_icon(self):
        """Ícone da janela: assets/icon.ico (ou app.png, se não existir)."""
        for folder in asset_dirs(self.base):
            ico = folder / "icon.ico"
            if not ico.is_file():
                continue
            if IS_WIN:
                try:
                    self.root.iconbitmap(default=str(ico))  # vale também para as outras janelas
                    return
                except tk.TclError:
                    pass
            try:
                from PIL import Image, ImageTk
                with Image.open(ico) as source:
                    picture = source.convert("RGBA")
                picture = picture.resize((64, 64), getattr(Image, "Resampling", Image).LANCZOS)
                self.app_icon = ImageTk.PhotoImage(picture, master=self.root)
                self.root.iconphoto(True, self.app_icon)
                return
            except (ImportError, OSError, tk.TclError, ValueError):
                pass
        window_icon = self.icon("app", max_size=256)
        if window_icon:
            self.app_icon = window_icon
            self.root.iconphoto(True, window_icon)

    def _load_icon(self, path: Path, limit: int):
        try:
            from PIL import Image, ImageTk
        except ImportError:
            image = tk.PhotoImage(master=self.root, file=str(path))
            factor = -(-max(image.width(), image.height()) // limit)
            return image.subsample(factor) if factor > 1 else image
        with Image.open(path) as source:
            picture = source.convert("RGBA")
        # LANCZOS (com suavização) tanto para reduzir quanto para ampliar
        scale = limit / max(picture.size)
        if scale != 1:
            size = tuple(max(1, round(side * scale)) for side in picture.size)
            picture = picture.resize(size, getattr(Image, "Resampling", Image).LANCZOS)
        return ImageTk.PhotoImage(picture, master=self.root)

    def _decorate(self, widget):
        """Aplica ícones e traduz os textos fixos de todos os componentes."""
        def translated(text):
            start, core, end = re.match(r"(?s)^([＋⤒▲▼⤓\s]*)(.*?)(\s*)$", text).groups()
            if core not in STRINGS and core.endswith(":") and core[:-1] in STRINGS:
                return start + tr(core[:-1]) + ":" + end
            return start + tr(core) + end

        for child in widget.winfo_children():
            if isinstance(child, ttk.Notebook):
                for tab in child.tabs():
                    text = child.tab(tab, "text")
                    image = self.icon(TAB_ICONS.get(text, ""))
                    if image:
                        child.tab(tab, image=image, compound="left")
                    child.tab(tab, text=translated(text))
            elif isinstance(child, ttk.Treeview):
                for col in child.cget("columns"):
                    child.heading(col, text=translated(child.heading(col, "text")))
            elif isinstance(child, (ttk.Button, ttk.Label, ttk.Checkbutton, ttk.LabelFrame)):
                text = str(child.cget("text"))
                if text:
                    image = None
                    if isinstance(child, ttk.Button) and text in BUTTON_ICONS:
                        image = self.icon(BUTTON_ICONS[text])
                    new = translated(text)
                    if image:  # o ícone substitui o símbolo desenhado no texto
                        child.configure(image=image, compound="left")
                        new = " " + new.lstrip("＋⤒▲▼⤓ ")
                    child.configure(text=new)
            self._decorate(child)

    # ---- idioma ----------------------------------------------------------
    def _language_bar(self):
        languages = {"": "Português (Brasil)"}
        languages.update({code: name for code, (name, _) in
                          available_languages(self.base).items() if code != "pt_BR"})
        bar = ttk.Frame(self.root)
        bar.grid(row=0, column=0, sticky="e", padx=8, pady=(4, 0))
        ttk.Label(bar, text="Idioma / Language:").pack(side="left", padx=4)
        combo = ttk.Combobox(bar, values=list(languages.values()), state="readonly", width=22)
        combo.set(languages.get(self.v["language"].get(), languages[""]))
        combo.pack(side="left")
        codes = {name: code for code, name in languages.items()}
        current = self.v["language"].get()

        def choose(_event):
            code = codes[combo.get()]
            if code == current:
                return
            windows = [w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)]
            if windows and not messagebox.askyesno(APP_TITLE, tr(
                    "Trocar o idioma fecha as janelas de configuração abertas. Continuar?")):
                combo.set(languages[current])
                return
            self.root.after_idle(self.change_language, code)
        combo.bind("<<ComboboxSelected>>", choose)

    def change_language(self, code: str):
        """Reconstrói a tela no novo idioma sem interromper os downloads."""
        if code == self.v["language"].get():
            return
        links = self.txt_urls.get("1.0", "end-1c")
        tab, order = self.nb.index("current"), list(self.tree.get_children())
        original = {value: key for key, value in STRINGS.items()}
        for var, trace in self.traces:
            var.trace_remove("write", trace)
        self.traces.clear()
        for child in self.root.winfo_children():
            child.destroy()
        self.v["language"].set(code)
        set_language(self.base, code)
        self._build_ui()
        self._decorate(self.root)
        self._sync_state()
        self.txt_urls.insert("1.0", links)
        self.nb.select(tab)
        for key in order:
            job = self.jobs[key]
            job.step = tr(original.get(job.step, job.step))
            job.label, old = tr(original.get(job.label, job.label)), job.label
            job.fmt = job.fmt.replace(old, job.label, 1)
            self.tree.insert("", "end", iid=key)
            self._refresh_row(job)

    # ---- variáveis e configurações ----------------------------------
    def _make_vars(self):
        if self.cfg_path.exists():
            data = read_cfg(self.cfg_path)
            saved, sb = data.get("geral", {}), data.get("sponsorblock", {})
        else:  # configuração da versão anterior
            saved = read_json(self.cfg_path.with_suffix(".json"), {})
            saved = saved if isinstance(saved, dict) else {}
            sb = saved.get("sb_actions") if isinstance(saved.get("sb_actions"), dict) else {}
        defaults = dict(
            BUILTIN_TEMPLATES["Vídeo moderno"], template="Vídeo moderno",
            dest=str(self.data_dir / "Downloads" if self.data_dir == self.base
                     else Path.home() / "Downloads"), name_tpl=NAME_PRESETS[0], full_playlist=False,
            parallel=2, thumbnail=True, embed_chapters=True, subs=False, auto_subs=True,
            embed_subs=True, sub_langs="pt-BR,pt,en", sub_format="srt",
            chapter_mode=CHAPTER_MODES[0], precise_cut=False, sb_api="",
            cookie_mode=COOKIE_MODES[0], browser="firefox", profile="", cookie_file="",
            user="", password="", twofactor="", video_password="", custom="",
            rate="", proxy="", ipv4=False, language="",
            ai_dub=False, dub_lang="Português", chapter_titles=CHAPTER_TITLES[0], **{key: "" for key, *_ in NET_NUMBERS})
        choices = {"mode": MODES, "container": CONTAINERS, "vcodec": VCODECS, "res": RESOLUTIONS,
                   "fps": FPS, "vaudio": VAUDIO, "aformat": AFORMATS, "abitrate": ABITRATES,
                   "chapter_mode": CHAPTER_MODES, "cookie_mode": COOKIE_MODES,
                   "chapter_titles": CHAPTER_TITLES, "dub_lang": DUB_LANGS}
        self.v = {}
        for key, default in defaults.items():
            value = saved.get(key, default)
            if isinstance(value, str) and isinstance(default, bool):
                value = {"True": True, "False": False}.get(value, default)
            elif isinstance(value, str) and isinstance(default, int):
                value = int(value) if value.isdigit() else default
            if type(value) is not type(default) or (key in choices and value not in choices[key]):
                value = default
            cls = {bool: tk.BooleanVar, int: tk.IntVar}.get(type(default), tk.StringVar)
            self.v[key] = cls(value=value)
        for key, empty in self._net_defaults().items():
            if not self.v[key].get().strip():
                self.v[key].set(empty)
        self.v["parallel"].set(max(1, min(5, self.v["parallel"].get())))
        # a seleção de capítulos não é salva, então o modo também não deve ser
        if self.v["chapter_mode"].get() == CHAPTER_MODES[2]:
            self.v["chapter_mode"].set(CHAPTER_MODES[0])
        self.sb_vars = {c: tk.StringVar(value=sb.get(c) if sb.get(c) in SB_ACTIONS else "Ignorar")
                        for c, _, _ in SB_CATEGORIES}

    def _save_settings(self):
        data = {}
        for k, var in self.v.items():
            if k not in self.SECRETS:
                try:
                    data[k] = strip_proxy_password(var.get()) if k == "proxy" else var.get()
                except tk.TclError:
                    pass
        write_cfg(self.cfg_path, {
            "geral": data,
            "sponsorblock": {c: v.get() for c, v in self.sb_vars.items()}})

    # ---- sessão (cache) ------------------------------------------------
    @staticmethod
    def _safe_opts(opts: dict) -> dict:
        """Opções sem senhas (para gravar em disco)."""
        return {k: strip_proxy_password(v) if k == "proxy" else v
                for k, v in opts.items() if k not in App.SECRETS}

    def _opts_defaults(self) -> dict:
        """Valores atuais da tela: completam opções antigas que não têm campos novos."""
        defaults = {k: var.get() for k, var in self.v.items()}
        defaults.update(sections=[], sb={}, chapters=[], password="", twofactor="",
                        video_password="")
        return defaults

    def _session(self) -> dict:
        """Estado da última sessão. Senhas nunca são gravadas."""
        jobs = []
        for key in self.tree.get_children():
            j = self.jobs[key]
            jobs.append({
                "num": j.num, "url": j.url, "label": j.label, "name": j.name, "fmt": j.fmt,
                "pct": round(j.pct, 1), "state": j.state,
                # o passo de quem está baixando muda o tempo todo e não precisa ser salvo
                "step": "" if j.state == RUN else j.step,
                "playlist": j.playlist, "files": j.files, "tmp_id": j.tmp_id,
                "log": str(j.log_path) if j.log_path else "",
                "opts": self._safe_opts(j.opts)})
        return {"links": self.txt_urls.get("1.0", "end-1c"),
                "tab": self.nb.index("current"), "geometry": self.root.geometry(),
                "jobs": jobs,
                "media_cache": {url: {"path": m["path"], "origin": m["origin"]}
                                for url, m in self.media_cache.items()}}

    def _autosave(self):
        """Grava só quando algo mudou; assim uma queda de energia não perde a sessão."""
        try:
            session = self._session()
            state = (fix_text(json.dumps(session, ensure_ascii=False)),
                     [v.get() for k, v in self.v.items() if k not in self.SECRETS],
                     [v.get() for v in self.sb_vars.values()])
        except tk.TclError:
            return
        if state != self.last_saved:
            self._save_settings()
            if write_json(self.cache_path, json.loads(state[0])):
                self.last_saved = state

    def _restore_session(self):
        data = read_json(self.cache_path, {})
        if not isinstance(data, dict):
            return
        self.txt_urls.insert("1.0", str(data.get("links") or ""))
        if isinstance(data.get("tab"), int) and 0 <= data["tab"] < self.nb.index("end"):
            self.nb.select(data["tab"])
        geo = re.fullmatch(r"(\d+)x(\d+)\+(\d+)\+(\d+)", str(data.get("geometry")))
        if geo:  # só restaura se a janela ainda couber na tela atual
            w, h, x, y = map(int, geo.groups())
            if x + w // 2 < self.root.winfo_screenwidth() \
                    and y + h // 2 < self.root.winfo_screenheight():
                self.root.geometry(geo.group(0))
        cache = data.get("media_cache")
        for url, media in (cache.items() if isinstance(cache, dict) else []):
            if isinstance(media, dict) and Path(str(media.get("path"))).is_file():
                self.media_cache[str(url)] = {"path": str(media["path"]), "info": None,
                                              "origin": str(media.get("origin", "link"))}
        defaults = self._opts_defaults()
        saved_jobs = data.get("jobs")
        for item in saved_jobs if isinstance(saved_jobs, list) else []:
            try:
                opts = {**defaults, **item["opts"]}
                job = Job(int(item["num"]), str(item["url"]), opts, str(item["label"]))
                job.name, job.fmt = str(item["name"]), str(item["fmt"])
                job.pct = max(0.0, min(100.0, float(item["pct"])))
                job.state, job.step = item["state"], str(item["step"])
                job.playlist = str(item.get("playlist") or "")
                if TEMP_ID_RE.fullmatch(str(item.get("tmp_id", ""))):
                    job.tmp_id = item["tmp_id"]  # continua usando a mesma pasta de parciais
                job.files = [str(f) for f in item.get("files") or []]
                job.log_path = Path(item["log"]) if item.get("log") else None
                job.restored = True
            except (KeyError, TypeError, ValueError):
                continue
            if job.state in (WAIT, RUN, PAUSED):  # nada começa sozinho ao abrir
                job.state, job.step = PAUSED, tr("Sessão anterior: clique em Retomar")
            elif job.state not in (DONE, ERROR, CANCELED) or str(job.num) in self.jobs:
                continue
            self.jobs[str(job.num)] = job
            self.tree.insert("", "end", iid=str(job.num))
            self._refresh_row(job)
            self.next_num = max(self.next_num, job.num + 1)

    # ---- construção da tela -----------------------------------------
    def _combo(self, parent, row, col, label, key, values, width=26, vars=None, **kw):
        var = (vars or self.v)[key]
        ttk.Label(parent, text=label).grid(row=row, column=col, sticky="w", padx=6, pady=3)
        cb = ttk.Combobox(parent, textvariable=var, values=list(values),
                          width=width, state=kw.pop("state", "readonly"))
        cb.grid(row=row, column=col + 1, sticky="ew", padx=6, pady=3, **kw)
        self._localize(cb, var, values)
        return cb

    def _trace(self, var, callback):
        """trace_add que pode ser desfeito quando a tela é reconstruída."""
        self.traces.append((var, var.trace_add("write", callback)))

    def _localize(self, combo, var, values):
        """Mostra os itens traduzidos, mas guarda na variável o valor interno."""
        if hasattr(combo, "shown"):  # já ligada: só atualiza a lista
            combo.reverse.clear()
            combo.reverse.update({tr(v): v for v in values})
            combo.configure(values=[tr(v) for v in values])
            return
        reverse = combo.reverse = {tr(v): v for v in values}
        shown = tk.StringVar(value=tr(var.get()))
        combo.configure(textvariable=shown, values=[tr(v) for v in values])
        combo.shown = shown  # mantém a variável viva

        def to_screen(*_):
            if shown.get() != tr(var.get()):
                shown.set(tr(var.get()))

        def to_value(*_):
            value = reverse.get(shown.get(), shown.get())
            if var.get() != value:
                var.set(value)
        self._trace(var, to_screen)
        shown.trace_add("write", to_value)

    def _entry(self, parent, row, col, label, key, vars=None, **kw):
        ttk.Label(parent, text=label).grid(row=row, column=col, sticky="w", padx=6, pady=3)
        e = ttk.Entry(parent, textvariable=(vars or self.v)[key], **kw)
        e.grid(row=row, column=col + 1, sticky="ew", padx=6, pady=3)
        return e

    def _check(self, parent, row, text, key, col=0, span=4, vars=None, **kw):
        c = ttk.Checkbutton(parent, text=text, variable=(vars or self.v)[key], **kw)
        c.grid(row=row, column=col, columnspan=span, sticky="w", padx=6, pady=2)
        return c

    def _note(self, parent, row, text, span=4):
        ttk.Label(parent, text=text, foreground="#666666", wraplength=self.px(780), justify="left").grid(
            row=row, column=0, columnspan=span, sticky="w", padx=6, pady=2)

    def _tab(self, title, *stretch):
        frame = ttk.Frame(self.nb, padding=8)
        self.nb.add(frame, text=title)
        for col in stretch:
            frame.columnconfigure(col, weight=1)
        return frame

    def _build_ui(self):
        root = self.root
        root.columnconfigure(0, weight=1)
        root.rowconfigure(2, weight=1)
        self._language_bar()
        self.nb = ttk.Notebook(root)
        self.nb.grid(row=1, column=0, sticky="ew", padx=8, pady=4)
        self._tab_main()
        self._tab_format()
        self._tab_sponsorblock()
        self._tab_subs()
        self._tab_cookies()
        self._tab_network()
        self._tab_commands()
        self._build_queue()

    def _tab_main(self):
        f = self._tab("Download", 1)
        head = ttk.Frame(f)
        head.grid(row=0, column=0, columnspan=3, sticky="ew", padx=6)
        ttk.Label(head, text="Links de qualquer site suportado pelo yt-dlp (um por linha):").pack(
            side="left")
        self.lbl_count = ttk.Label(head, text="", foreground="#1b5e20")
        self.lbl_count.pack(side="right")
        self.txt_urls = tk.Text(f, height=4, wrap="word", undo=True)
        self.txt_urls.bind("<<Modified>>", self._count_links)
        self.txt_urls.grid(row=1, column=0, columnspan=2, sticky="ew", padx=6, pady=3)
        self.txt_urls.bind("<Control-Return>", lambda e: (self.add_jobs(), "break")[1])
        bf = ttk.Frame(f)
        bf.grid(row=1, column=2, sticky="n", padx=4)
        ttk.Button(bf, text="Colar", command=self.paste_urls).pack(fill="x", pady=1)
        ttk.Button(bf, text="Limpar",
                   command=lambda: self.txt_urls.delete("1.0", "end")).pack(fill="x", pady=1)
        self._entry(f, 2, 0, "Pasta:", "dest")
        ttk.Button(f, text="Procurar...", command=self.browse).grid(row=2, column=2, padx=4)
        self._combo(f, 3, 0, "Nome do arquivo:", "name_tpl", NAME_PRESETS, state="normal")
        self.lbl_preview = ttk.Label(f, text="", foreground="#666666")
        self.lbl_preview.grid(row=4, column=1, sticky="w", padx=6)
        self._trace(self.v["name_tpl"], lambda *a: self._preview_name())
        self._preview_name()
        self._check(f, 5, "Baixar a playlist inteira também quando o link de vídeo tiver \"list=\"",
                    "full_playlist", span=3)
        self._note(f, 6, "Dica: coloque pe- antes de um link (ex.: pe-https://...) para abrir uma "
                         "janela só dele, com cortes, capítulos e o editor de corte com prévia.",
                   span=3)
        self._count_links()

    def _count_links(self, event=None):
        """Mostra quantos links foram colados (e quantos têm o prefixo pe-)."""
        if event is not None:
            self.txt_urls.edit_modified(False)  # rearma o evento <<Modified>>
        links = parse_links(fix_text(self.txt_urls.get("1.0", "end")))
        single = sum(1 for _, individual in links if individual)
        if not links:
            text = tr("Nenhum link detectado")
        elif single:
            text = tr("{n} link(s) detectado(s), {i} com pe-", n=len(links), i=single)
        else:
            text = tr("{n} link(s) detectado(s)", n=len(links))
        self.lbl_count.configure(text=text)

    def _tab_format(self):
        f = self._tab("Formato", 1, 3)
        self.cb_template = self._combo(f, 0, 0, "Modelo:", "template", [])
        self.cb_template.bind("<<ComboboxSelected>>", lambda e: self.apply_template())
        bf = ttk.Frame(f)
        bf.grid(row=0, column=2, columnspan=2, sticky="w")
        ttk.Button(bf, text="Salvar como modelo...", command=self.save_template).pack(side="left", padx=4)
        ttk.Button(bf, text="Excluir modelo", command=self.delete_template).pack(side="left")
        self._refresh_templates()
        mode = self._combo(f, 1, 0, "O que baixar:", "mode", MODES)
        mode.bind("<<ComboboxSelected>>", lambda e: self._on_format_edit())
        ttk.Separator(f).grid(row=2, column=0, columnspan=4, sticky="ew", pady=6)
        self.video_widgets = [
            self._combo(f, 3, 0, "Contêiner:", "container", CONTAINERS),
            self._combo(f, 4, 0, "Codec de vídeo:", "vcodec", VCODECS),
            self._combo(f, 5, 0, "Resolução:", "res", RESOLUTIONS),
            self._combo(f, 6, 0, "Quadros/s:", "fps", FPS),
            self._combo(f, 7, 0, "Áudio do vídeo:", "vaudio", VAUDIO)]
        self.audio_widgets = [
            self._combo(f, 3, 2, "Formato de áudio:", "aformat", AFORMATS),
            self._combo(f, 4, 2, "Qualidade:", "abitrate", ABITRATES)]
        for w in self.video_widgets + self.audio_widgets:
            w.bind("<<ComboboxSelected>>", lambda e: self._on_format_edit())
        self._check(f, 8, "Baixar com áudio dublado por IA do YouTube (quando disponível)",
                    "ai_dub")
        self._combo(f, 9, 0, "Idioma da dublagem:", "dub_lang", DUB_LANGS)
        self._note(f, 10, "Se o site não tiver o codec escolhido, o melhor disponível é usado "
                         "no lugar (sem recodificar o vídeo). Sem a faixa dublada, vale o áudio original.")

    def _tab_sponsorblock(self):
        f = self._tab("SponsorBlock")
        ttk.Label(f, text="Preenchimento rápido:").grid(row=0, column=0, sticky="w", padx=6)
        preset = ttk.Combobox(f, values=[tr(n) for n in SB_PRESETS], state="readonly", width=36)
        preset.grid(row=0, column=1, columnspan=3, sticky="w", padx=6, pady=(0, 6))

        def apply(_e):
            chosen = SB_PRESETS[{tr(n): n for n in SB_PRESETS}[preset.get()]]
            for cat, var in self.sb_vars.items():
                var.set("Remover" if cat in chosen else "Ignorar")
        preset.bind("<<ComboboxSelected>>", apply)

        for i, (cat, label, removable) in enumerate(SB_CATEGORIES):
            row, col = 1 + i % 6, (i // 6) * 2
            ttk.Label(f, text=label).grid(row=row, column=col, sticky="w", padx=6, pady=2)
            values = list(SB_ACTIONS) if removable else ["Ignorar", "Marcar capítulo"]
            combo = ttk.Combobox(f, state="readonly", width=17)
            combo.grid(row=row, column=col + 1, sticky="w", padx=(0, 24), pady=2)
            self._localize(combo, self.sb_vars[cat], values)
        self._entry(f, 7, 0, "Servidor da API (opcional):", "sb_api", width=36)

    def _tab_subs(self):
        f = self._tab("Legendas e capa", 1)
        self._check(f, 0, "Incluir thumbnail (capa) dentro do arquivo", "thumbnail")
        self._check(f, 1, "Embutir capítulos no arquivo", "embed_chapters")
        self._check(f, 2, "Incluir legenda", "subs")
        self._check(f, 3, "Aceitar legendas automáticas", "auto_subs")
        self._check(f, 4, "Embutir a legenda no vídeo (se desmarcado, salva em arquivo separado)", "embed_subs")
        self._entry(f, 5, 0, "Idiomas:", "sub_langs")
        self._combo(f, 6, 0, "Formato da legenda:", "sub_format", SUB_FORMATS)
        self._combo(f, 7, 0, "Títulos dos capítulos:", "chapter_titles", CHAPTER_TITLES)
        self._note(f, 8, "Para baixar só a legenda ou só a thumbnail, escolha em "
                         "Formato > O que baixar. Idiomas separados por vírgula (ex.: pt-BR,pt,en).")

    def _tab_cookies(self):
        f = self._tab("Cookies e Login", 1, 3)
        self._combo(f, 0, 0, "Cookies:", "cookie_mode", COOKIE_MODES)
        self._combo(f, 1, 0, "Navegador:", "browser", BROWSERS)
        self._entry(f, 1, 2, "Perfil (opcional):", "profile")
        self._entry(f, 2, 0, "cookies.txt:", "cookie_file")
        ttk.Button(f, text="Escolher...", command=self.pick_cookies).grid(row=2, column=2, sticky="w")
        ttk.Separator(f).grid(row=3, column=0, columnspan=4, sticky="ew", pady=6)
        self._entry(f, 4, 0, "Usuário:", "user")
        self._entry(f, 4, 2, "Senha:", "password", show="•")
        self._entry(f, 5, 0, "Código 2FA:", "twofactor")
        self._entry(f, 5, 2, "Senha do vídeo:", "video_password", show="•")
        self._note(f, 6, "Senhas não são salvas. O YouTube não aceita usuário/senha: use cookies. "
                         "No Windows, o Firefox ou um cookies.txt costumam funcionar melhor que "
                         "Chrome/Edge. O cookies.txt dá acesso à sua conta: não compartilhe.")

    @staticmethod
    def _net_defaults() -> dict:
        return {"rate": "Sem limite", **{key: "Padrão" for key, *_ in NET_NUMBERS}}

    def _tab_network(self):
        f = self._tab("Rede", 0, 1)
        top = ttk.Frame(f)
        top.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        ttk.Label(top, text="Perfil pronto:").pack(side="left", padx=6)
        self.cb_profile = ttk.Combobox(top, values=[tr(n) for n in NET_PROFILES], state="readonly", width=30)
        self.cb_profile.pack(side="left")
        self.cb_profile.bind("<<ComboboxSelected>>",
                             lambda e: self.apply_net_profile(
            {tr(n): n for n in NET_PROFILES}[self.cb_profile.get()]))
        ttk.Button(top, text="Restaurar padrão",
                   command=self.reset_network).pack(side="left", padx=6)

        def box(title, row, col):
            frame = ttk.LabelFrame(f, text=f" {title} ", padding=4)
            frame.grid(row=row, column=col, sticky="nsew", padx=4, pady=2)
            frame.columnconfigure(1, weight=1)
            return frame

        for (title, fields), (row, col) in zip(NET_GROUPS, ((1, 0), (1, 1), (2, 0))):
            frame = box(title, row, col)
            for i, (key, label, values) in enumerate(fields):
                empty = self._net_defaults()[key]
                self._combo(frame, i, 0, label + ":", key, (empty, *values),
                            width=12, state="normal")
        frame = box("Proxy (opcional)", 2, 1)
        self._entry(frame, 0, 0, "Endereço:", "proxy")
        ttk.Label(frame, text="Ex.: socks5://127.0.0.1:9050 · a senha não é salva",
                  foreground="#666666").grid(row=1, column=1, sticky="w", padx=6)
        self._check(frame, 2, "Usar somente IPv4", "ipv4", span=2)

        self.lbl_net = ttk.Label(f, text="", wraplength=self.px(780))
        self.lbl_net.grid(row=3, column=0, columnspan=2, sticky="w", padx=6, pady=(4, 0))
        for key in ("proxy", "ipv4", *self._net_defaults()):
            self._trace(self.v[key], lambda *a: self._net_summary())
        self._net_summary()

    def apply_net_profile(self, name: str):
        chosen = NET_PROFILES.get(name, {})
        for key, empty in self._net_defaults().items():
            self.v[key].set(chosen.get(key, empty))

    def reset_network(self):
        self.apply_net_profile("Padrão (recomendado)")
        self.v["proxy"].set("")
        self.v["ipv4"].set(False)
        self.cb_profile.set(tr("Padrão (recomendado)"))

    def _net_summary(self):
        """Mostra em palavras o que será usado, ou o que está errado."""
        o = {k: self.v[k].get() for k in ("proxy", "ipv4", *self._net_defaults())}
        try:
            check_network(o)
        except ValueError as e:
            self.lbl_net.configure(text=tr("Corrija:") + f" {e}", foreground="#b00020")
            return
        parts = [f"{tr(label).lower()}: {tr(net_value(o, key))}"
                 for _, fields in NET_GROUPS for key, label, _ in fields if net_value(o, key)]
        parts += [tr("com proxy")] if o["proxy"].strip() else []
        parts += [tr("somente IPv4")] if o["ipv4"] else []
        self.lbl_net.configure(
            text=tr("Em uso:") + " " + (" · ".join(parts)
                                        or tr("configuração padrão do yt-dlp")),
            foreground="#1b5e20")

    def _tab_commands(self):
        f = self._tab("Comandos", 0)
        ttk.Label(f, text="Argumentos extras do yt-dlp (ex.: --limit-rate 2M --restrict-filenames):"
                  ).grid(row=0, column=0, columnspan=2, sticky="w", padx=6)
        ttk.Entry(f, textvariable=self.v["custom"]).grid(row=1, column=0, columnspan=2,
                                                        sticky="ew", padx=6, pady=3)
        self.lst_cmds = tk.Listbox(f, height=6, exportselection=False)
        self.lst_cmds.grid(row=2, column=0, sticky="nsew", padx=6, pady=3)
        self.lst_cmds.bind("<<ListboxSelect>>", lambda e: self.use_command())
        bf = ttk.Frame(f)
        bf.grid(row=2, column=1, sticky="n", padx=4)
        for text, fn in (("Salvar comando atual...", self.save_command),
                         ("Excluir selecionado", self.delete_command),
                         ("Abrir .cfg...", self.import_commands),
                         ("Exportar .cfg...", self.export_commands),
                         ("Limpar campo", lambda: self.v["custom"].set("")),
                         ("Pré-visualizar comando", self.preview_command)):
            ttk.Button(bf, text=text, command=fn).pack(fill="x", pady=1)
        self._refresh_commands()

    def _build_queue(self):
        box = ttk.LabelFrame(self.root, text=" Fila de downloads ")
        box.grid(row=2, column=0, sticky="nsew", padx=8, pady=4)
        box.columnconfigure(0, weight=1)
        box.rowconfigure(1, weight=1)

        top = ttk.Frame(box)
        top.grid(row=0, column=0, columnspan=2, sticky="ew", padx=6, pady=4)
        for text, fn in (("＋ Adicionar e baixar", self.add_jobs), ("Pausar", self.pause),
                         ("Retomar", self.resume), ("Cancelar", self.cancel),
                         ("Limpar finalizados", self.clear_finished)):
            ttk.Button(top, text=text, command=fn).pack(side="left", padx=(0, 4))
        ttk.Spinbox(top, from_=1, to=5, width=3, textvariable=self.v["parallel"],
                    state="readonly").pack(side="right")
        ttk.Label(top, text="Simultâneos:").pack(side="right", padx=4)

        order = ttk.Frame(box)
        order.grid(row=2, column=0, columnspan=2, sticky="ew", padx=6, pady=(0, 4))
        ttk.Label(order, text="Ordem:").pack(side="left", padx=(0, 4))
        for text, where in (("⤒ Primeiro", "top"), ("▲ Subir", "up"),
                            ("▼ Descer", "down"), ("⤓ Último", "bottom")):
            ttk.Button(order, text=text,
                       command=lambda w=where: self.move(w)).pack(side="left", padx=(0, 4))
        for text, fn in (("Ver comando", self.preview_command), ("Histórico", self.open_history),
                         ("Abrir log", self.open_log),
                         ("Abrir pasta", self.open_dest)):
            ttk.Button(order, text=text, command=fn).pack(side="right", padx=(4, 0))

        cols = ("name", "fmt", "pct", "step", "state")
        self.tree = ttk.Treeview(box, columns=cols, show="headings", height=5)
        for col, title, width in zip(cols, ("Nome do vídeo", "Formato", "Progresso",
                                            "Passo atual", "Situação"), (230, 160, 130, 230, 90)):
            self.tree.heading(col, text=title)
            self.tree.column(col, width=self.px(width), minwidth=self.px(60))
        self.tree.grid(row=1, column=0, sticky="nsew", padx=(6, 0))
        self.menu = tk.Menu(self.tree, tearoff=0)
        for text, command in (("Pausar", self.pause), ("Retomar", self.resume),
                              ("Cancelar", self.cancel), (None, None),
                              ("Remover da fila", self.remove_selected), (None, None),
                              ("Abrir pasta", self.open_dest), ("Abrir log", self.open_log),
                              ("Copiar link", self.copy_links), ("Ver comando", self.preview_command)):
            if text is None:
                self.menu.add_separator()
            else:
                self.menu.add_command(label=tr(text), command=command)
        for button in ("<Button-3>", "<Button-2>"):  # direito no Windows/Linux; no macOS é o 2
            self.tree.bind(button, self._queue_menu)
        self.tree.bind("<Delete>", lambda e: self.remove_selected())
        self.tree.bind("<Double-1>", lambda e: self.open_dest() if self.tree.identify_row(e.y) else None)
        self.tree.bind("<Alt-Up>", lambda e: (self.move("up"), "break")[1])
        self.tree.bind("<Alt-Down>", lambda e: (self.move("down"), "break")[1])
        sc = ttk.Scrollbar(box, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sc.set)
        sc.grid(row=1, column=1, sticky="ns", padx=(0, 6))
        self.tree.tag_configure(ERROR, foreground="#b00020")
        self.tree.tag_configure(DONE, foreground="#1b7f3b")
        self.tree.tag_configure(PAUSED, foreground="#a15c00")

        self.lbl_status = ttk.Label(box, text="", foreground="#555555")
        self.lbl_status.grid(row=3, column=0, columnspan=2, sticky="w", padx=6, pady=3)

    # ---- ações da aba Download / Formato ----------------------------
    def _preview_name(self):
        def sub(m):
            key = re.split(r"[>&|,.]", m.group(1))[0]
            val = SAMPLE_INFO.get(key, f"<{key}>")
            repl = re.search(r"&([^|]*)", m.group(1))
            return repl.group(1).replace("{}", val) if repl else val
        example = re.sub(r"%\(([^)]*)\)[0-9]*[sdj]", sub, self.v["name_tpl"].get())
        self.lbl_preview.configure(text=tr("Exemplo:") + " " + example)

    def paste_urls(self):
        try:
            txt = self.root.clipboard_get().strip()
        except tk.TclError:
            return
        cur = self.txt_urls.get("1.0", "end").strip()
        self.txt_urls.insert("end", ("\n" if cur else "") + txt)

    def browse(self):
        d = filedialog.askdirectory(initialdir=self.v["dest"].get() or str(self.base))
        if d:
            self.v["dest"].set(os.path.normpath(d))

    def pick_cookies(self):
        p = filedialog.askopenfilename(filetypes=[("Cookies", "*.txt"), (tr("Todos"), "*.*")])
        if p:
            self.v["cookie_file"].set(os.path.normpath(p))
            self.v["cookie_mode"].set(COOKIE_MODES[2])

    def _refresh_templates(self):
        names = list(BUILTIN_TEMPLATES) + list(self.templates)
        self._localize(self.cb_template, self.v["template"],
                       names + ["(personalizado)"])
        self.cb_template.configure(values=[tr(n) if n in BUILTIN_TEMPLATES else n for n in names])

    def apply_template(self):
        name = self.v["template"].get()
        tpl = BUILTIN_TEMPLATES.get(name) or self.templates.get(name)
        if tpl:
            for k in TEMPLATE_KEYS:
                if k in tpl:
                    self.v[k].set(tpl[k])
            self._sync_state()

    def _on_format_edit(self):
        self.v["template"].set("(personalizado)")
        self._sync_state()

    def _sync_state(self):
        mode = MODES.get(self.v["mode"].get(), "video")
        for widgets, wanted in ((self.video_widgets, "video"), (self.audio_widgets, "audio")):
            for w in widgets:
                w.configure(state="readonly" if mode == wanted else "disabled")

    def save_template(self):
        name = (simpledialog.askstring(APP_TITLE, tr("Nome do modelo:"), parent=self.root) or "").strip()
        if not name:
            return
        if name in BUILTIN_TEMPLATES or name == "DEFAULT":
            messagebox.showwarning(APP_TITLE, tr("Os modelos permanentes não podem ser alterados."))
            return
        if name in self.templates and not messagebox.askyesno(APP_TITLE, tr("Substituir \"{name}\"?", name=name)):
            return
        self.templates[name] = {k: self.v[k].get() for k in TEMPLATE_KEYS}
        if not write_cfg(self.tpl_path, self.templates):
            messagebox.showerror(APP_TITLE, tr("Não foi possível gravar o arquivo de modelos."))
        self.v["template"].set(name)
        self._refresh_templates()

    def delete_template(self):
        name = self.v["template"].get()
        if name not in self.templates:
            messagebox.showinfo(APP_TITLE, tr("Selecione um modelo criado por você."))
            return
        if messagebox.askyesno(APP_TITLE, tr("Excluir o modelo \"{name}\"?", name=name)):
            del self.templates[name]
            write_cfg(self.tpl_path, self.templates)
            self.v["template"].set("(personalizado)")
            self._refresh_templates()

    # ---- capítulos ----------------------------------------------------
    # ---- comandos personalizados --------------------------------------
    @staticmethod
    def _parse_commands(data) -> dict:
        """Aceita {"nome": "args"} ou [{"name"/"nome": ..., "args"/"comando": ...}]."""
        if isinstance(data, dict) and isinstance(data.get("comandos"), (list, dict)):
            data = data["comandos"]
        if isinstance(data, dict):
            data = [{"nome": k, "args": v} for k, v in data.items()]
        out = {}
        for item in data if isinstance(data, list) else []:
            if not isinstance(item, dict):
                continue
            name = item.get("nome") or item.get("name")
            args = item.get("args") or item.get("comando")
            if isinstance(args, list):
                args = " ".join(f'"{a}"' if " " in str(a) else str(a) for a in args)
            if isinstance(name, str) and isinstance(args, str):
                out[name] = args
        return out

    def _load_commands(self, path: Path) -> dict:
        """Lê comandos de um .cfg ([nome] / args = ...) ou de um .json antigo."""
        if Path(path).suffix.lower() == ".json":
            return self._parse_commands(read_json(path, None))
        return self._parse_commands([{"nome": n, "args": v.get("args") or v.get("comando")}
                                     for n, v in read_cfg(path).items()])

    def _refresh_commands(self):
        self.lst_cmds.delete(0, "end")
        for name, args in self.commands.items():
            self.lst_cmds.insert("end", f"{name}  →  {args}")

    def _selected_command(self):
        sel = self.lst_cmds.curselection()
        return list(self.commands)[sel[0]] if sel else None

    def _store_commands(self, path=None):
        data = {n: {"args": a} for n, a in self.commands.items()}
        if not write_cfg(path or self.cmd_path, data):
            messagebox.showerror(APP_TITLE, tr("Não foi possível gravar o arquivo .cfg."))

    def use_command(self):
        name = self._selected_command()
        if name:
            self.v["custom"].set(self.commands[name])

    def save_command(self):
        args = self.v["custom"].get().strip()
        if not args:
            messagebox.showinfo(APP_TITLE, tr("Digite os argumentos primeiro."))
            return
        name = (simpledialog.askstring(APP_TITLE, tr("Nome do comando:"), parent=self.root) or "").strip()
        if name and name != "DEFAULT":
            self.commands[name] = args
            self._store_commands()
            self._refresh_commands()

    def delete_command(self):
        name = self._selected_command()
        if name:
            del self.commands[name]
            self._store_commands()
            self._refresh_commands()

    def import_commands(self):
        p = filedialog.askopenfilename(
            filetypes=[(tr("Configuração"), "*.cfg"), (tr("JSON antigo"), "*.json")])
        if not p:
            return
        found = self._load_commands(Path(p))
        if not found:
            messagebox.showerror(APP_TITLE, tr("Nenhum comando válido nesse arquivo."))
            return
        self.commands.update(found)
        self._store_commands()
        self._refresh_commands()

    def export_commands(self):
        p = filedialog.asksaveasfilename(defaultextension=".cfg",
                                         filetypes=[(tr("Configuração"), "*.cfg")])
        if p:
            self._store_commands(Path(p))

    # ---- fila ----------------------------------------------------------
    def _collect_options(self, ask: bool = True) -> dict:
        """Lê a tela e valida. Lança ValueError com a mensagem para o usuário."""
        o = {k: var.get() for k, var in self.v.items()}
        o = {k: fix_text(x) if isinstance(x, str) else x for k, x in o.items()}
        # cortes e capítulos só existem na janela individual de um link (pe-)
        o["sections"], o["chapter_mode"] = [], CHAPTER_MODES[0]
        o["sb"] = {c: SB_ACTIONS[v.get()] for c, v in self.sb_vars.items()}
        o["chapters"] = []
        o["dest"] = os.path.abspath(os.path.expanduser(
            o["dest"].strip().strip('"') or str(self.base / "Downloads")))
        self._validate(o, ask)
        return o

    def _validate(self, o: dict, ask: bool = True):
        """Confere as opções (da tela, do histórico ou de um diálogo). Lança ValueError."""
        try:
            custom = split_args(o["custom"])
        except ValueError as e:
            raise ValueError(tr("Comando personalizado inválido (aspas?):") + f" {e}")
        if not valid_name_template(o["name_tpl"]):
            raise ValueError(tr("Modelo de nome do arquivo inválido. Exemplo: %(title)s [%(id)s].%(ext)s"))
        check_network(o)
        if o["cookie_mode"] == COOKIE_MODES[2] and not os.path.isfile(o["cookie_file"].strip()):
            raise ValueError(tr("O arquivo cookies.txt escolhido não foi encontrado."))
        risky = risky_args(custom) if ask else []
        if risky and not messagebox.askyesno(
                APP_TITLE, tr("O comando personalizado pode EXECUTAR programas no seu computador:")
                + "\n\n" + " ".join(risky) + "\n\n"
                + tr("Só continue se você confia nele. Continuar?"),
                icon="warning", default="no"):
            raise ValueError("")
        media = MODES[o["mode"]] in ("video", "audio")
        if media and (o["sections"] or o["chapter_mode"] != CHAPTER_MODES[0]) \
                and not self.tools["ffmpeg"]:
            raise ValueError(tr("Cortes e capítulos precisam do ffmpeg."))
        if media and o["chapter_mode"] == CHAPTER_MODES[2]:
            if not o["chapters"]:
                raise ValueError(tr("Carregue e selecione os capítulos (aba Cortes e extras)."))
            if o["sections"]:
                raise ValueError(tr("Use cortes manuais OU capítulos selecionados, não os dois."))
        if MODES[o["mode"]] == "video" and o["container"] == "WEBM":
            if VCODECS[o["vcodec"]] in ("h264", "h265") or VAUDIO[o["vaudio"]] == "aac":
                raise ValueError(tr("WEBM não aceita H.264, H.265 nem AAC. Use MP4 ou MKV."))

    def _job_label(self, opts: dict) -> str:
        mode = MODES[opts["mode"]]
        if mode == "video":
            label = f"{opts['container']} {tr(opts['res'])}"
        elif mode == "audio":
            label = tr(opts["aformat"])
        else:
            label = tr(opts["mode"])
        if opts["template"] in BUILTIN_TEMPLATES or opts["template"] in self.templates:
            label = tr(opts["template"])
        return label

    def _add_job(self, url: str, opts: dict) -> Job:
        job = Job(self.next_num, url, dict(opts), self._job_label(opts))
        self.next_num += 1
        self.jobs[str(job.num)] = job
        self.tree.insert("", "end", iid=str(job.num))
        self._refresh_row(job)
        return job

    def add_jobs(self):
        links = parse_links(fix_text(self.txt_urls.get("1.0", "end")))
        if not links:
            messagebox.showwarning(APP_TITLE, tr("Cole pelo menos um link válido."))
            return
        self.tools = detect_tools(self.base)
        if not self.tools["ytdlp"]:
            messagebox.showerror(APP_TITLE, tr("yt-dlp não encontrado. Coloque o yt-dlp.exe em:") + "\n"
                                 + str(self.base))
            return
        try:
            opts = self._collect_options()
            os.makedirs(opts["dest"], exist_ok=True)
        except (ValueError, OSError) as e:
            if str(e):
                messagebox.showerror(APP_TITLE, str(e))
            return
        for url, individual in links:
            if not individual:
                self._add_job(url, opts)
        single = [url for url, individual in links if individual]
        for i, url in enumerate(single, 1):  # uma janela de configuração para cada pe-
            self.open_job_dialog(url, opts, tr("Configuração individual ({i}/{n})", i=i, n=len(single)),
                                 i, editor=True)
        self.txt_urls.delete("1.0", "end")
        self._save_settings()

    def open_job_dialog(self, url: str, opts: dict, title: str, index: int = 1, on_ok=None,
                        editor: bool = False):
        """Abre a janela com as configurações de um único link."""
        JobDialog(self, url, opts, title, index, on_ok or self._add_job, editor)

    def _refresh_row(self, job: Job):
        filled = int(job.pct / 10)
        bar = f"{job.pct:.0f}%  {'█' * filled}{'░' * (10 - filled)}"
        self.tree.item(str(job.num), tags=(job.state,),
                       values=(job.name, job.fmt, bar, job.step, tr(job.state)))

    def _selected(self, all_if_none=False) -> list:
        ids = self.tree.selection() or (self.tree.get_children() if all_if_none else ())
        return [self.jobs[i] for i in ids]

    def _stop(self, job: Job, state: str, step: str):
        job.state, job.step = state, tr(step)
        job.stop.set()
        if job.proc is not None and job.proc.poll() is None:
            kill_tree(job.proc)
        self._refresh_row(job)

    def pause(self):
        for job in self._selected(all_if_none=True):
            if job.state in (WAIT, RUN):
                self._stop(job, PAUSED, "Pausado (clique em Retomar)")

    def resume(self):
        for job in self._selected(all_if_none=True):
            if job.state in (PAUSED, ERROR, CANCELED):
                if job.restored:
                    try:
                        risky = risky_args(split_args(job.opts["custom"]))
                    except ValueError:
                        risky = []
                    if risky and not messagebox.askyesno(
                            APP_TITLE, tr("Este item salvo pode EXECUTAR programas:") + "\n\n"
                            + " ".join(risky) + "\n\n" + tr("Continuar?"),
                            icon="warning", default="no"):
                        continue
                    job.restored = False
                if job.state != PAUSED:  # recomeço do zero: pasta nova, a antiga está sendo apagada
                    job.tmp_id = uuid.uuid4().hex[:8]
                job.state, job.step = WAIT, tr("Aguardando")
                self._refresh_row(job)

    def cancel(self):
        jobs = self._selected()
        if not jobs:
            messagebox.showinfo(APP_TITLE, tr("Selecione os itens que deseja cancelar."))
            return
        for job in jobs:
            if job.state not in (DONE, CANCELED):
                self._stop(job, CANCELED, "Cancelado")
                self._cleanup_job(job)

    def _queue_menu(self, event):
        row = self.tree.identify_row(event.y)
        if not row:
            return
        if row not in self.tree.selection():
            self.tree.selection_set(row)
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    def remove_selected(self):
        """Tira os itens selecionados da fila (os que ainda não terminaram são cancelados)."""
        jobs = self._selected()
        active = [j for j in jobs if j.state in (WAIT, RUN, PAUSED)]
        if not jobs or (active and not messagebox.askyesno(APP_TITLE, tr(
                "Remover da fila {n} item(ns) ainda não concluído(s)? Os arquivos parciais "
                "serão apagados.", n=len(active)))):
            return
        for job in jobs:
            if job in active:
                self._stop(job, CANCELED, "Cancelado")
                self._cleanup_job(job)
            self.tree.delete(str(job.num))
            self.jobs.pop(str(job.num), None)

    def copy_links(self):
        links = [j.url for j in self._selected()]
        if links:
            self.root.clipboard_clear()
            self.root.clipboard_append("\n".join(links))

    def _cleanup_job(self, job: Job):
        """Apaga, em segundo plano, o que ficou pela metade deste item."""
        thread, folder, log = job.thread, job.tmp_dir(), job.log_path

        def work():
            if thread is not None:
                thread.join(timeout=30)  # espera o yt-dlp/ffmpeg soltarem os arquivos
            if folder.exists() and remove_tree(folder) and log is not None:
                try:
                    with open(log, "a", encoding="utf-8") as f:
                        f.write("\nArquivos temporários removidos.\n")
                except OSError:
                    pass
        threading.Thread(target=work, daemon=True).start()

    def _prune_logs(self, days: int = 30):
        """Apaga logs com mais de 30 dias (menos os dos itens que ainda estão na fila)."""
        folder = self.data_dir / "logs"
        keep = {str(j.log_path) for j in self.jobs.values() if j.log_path}

        def work():
            limit = time.time() - days * 86400
            try:
                for f in folder.glob("*.log"):
                    if str(f) not in keep and f.stat().st_mtime < limit:
                        f.unlink()
            except OSError:
                pass
        if folder.is_dir():
            threading.Thread(target=work, daemon=True).start()

    def _sweep_temp(self):
        """Ao abrir: apaga sobras de downloads que não existem mais na fila.

        A lista é montada agora (só o que já existe); a remoção roda em segundo plano."""
        keep = {j.tmp_id for j in self.jobs.values() if j.state not in (DONE, ERROR, CANCELED)}
        dests = {j.opts["dest"] for j in self.jobs.values()} | {self.v["dest"].get()}
        orphans = []
        for dest in dests:
            root = Path(dest) / TEMP_DIR_NAME
            try:
                orphans += [d for d in root.iterdir() if d.is_dir()
                            and TEMP_ID_RE.fullmatch(d.name) and d.name not in keep]
            except OSError:
                continue
        if orphans:
            threading.Thread(target=lambda: [remove_tree(d) for d in orphans], daemon=True).start()

    def move(self, where: str):
        """Reordena os itens selecionados; a fila começa sempre de cima para baixo."""
        items = list(self.tree.get_children())
        chosen = set(self.tree.selection())
        if not chosen:
            self.lbl_status.configure(text=tr("Selecione um item para mover."))
            return
        if where in ("top", "bottom"):
            picked = [i for i in items if i in chosen]
            rest = [i for i in items if i not in chosen]
            items = picked + rest if where == "top" else rest + picked
        else:
            step = -1 if where == "up" else 1
            order = range(len(items)) if step < 0 else range(len(items) - 1, -1, -1)
            for i in order:
                j = i + step
                if items[i] in chosen and 0 <= j < len(items) and items[j] not in chosen:
                    items[i], items[j] = items[j], items[i]
        for index, item in enumerate(items):
            self.tree.move(item, "", index)
        self.tree.see(self.tree.selection()[0])

    def preview_command(self):
        """Mostra o comando do item selecionado ou o que seria gerado agora."""
        sel = self._selected()
        try:
            if sel:
                job, title = sel[0], tr("Item selecionado: {name}", name=sel[0].name)
            else:
                urls = parse_urls(fix_text(self.txt_urls.get("1.0", "end")))
                url = urls[0] if urls else "https://exemplo.com/LINK"
                job = Job(0, url, self._collect_options(ask=False), "")
                title = tr("Configuração atual da tela")
            tools = dict(self.tools, ytdlp=self.tools["ytdlp"] or "yt-dlp")
            text = command_text(*build_command(job, tools, self.base))
        except (ValueError, KeyError) as e:
            messagebox.showerror(APP_TITLE, str(e) or tr("Não foi possível montar o comando."))
            return
        win = tk.Toplevel(self.root)
        win.title(tr("Pré-visualização do comando"))
        win.geometry(f"{self.px(720)}x{self.px(380)}")
        win.transient(self.root)
        ttk.Label(win, text=title, wraplength=self.px(690)).pack(anchor="w", padx=8, pady=6)

        def copy():
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        bar = ttk.Frame(win)
        bar.pack(side="bottom", fill="x", padx=8, pady=6)
        ttk.Button(bar, text="Fechar", command=win.destroy).pack(side="right")
        ttk.Button(bar, text="Copiar", command=copy).pack(side="right", padx=4)
        box = tk.Text(win, wrap="word", height=10)
        box.insert("1.0", text)
        box.configure(state="disabled")
        box.pack(fill="both", expand=True, padx=8)
        self._decorate(win)

    # ---- histórico ------------------------------------------------------------
    def _history_add(self, job: Job):
        self.history.insert(0, {
            "when": datetime.now().isoformat(timespec="seconds"), "url": job.url,
            "name": job.name, "fmt": job.fmt, "state": job.state, "step": job.step,
            "opts": self._safe_opts(job.opts)})
        del self.history[500:]
        write_json(self.hist_path, self.history)
        if self.history_win is not None and self.history_win.winfo_exists():
            self._history_fill()

    def open_history(self):
        if self.history_win is not None and self.history_win.winfo_exists():
            self.history_win.lift()
            return
        win = self.history_win = tk.Toplevel(self.root)
        win.title(tr("Histórico de downloads"))
        win.geometry(f"{min(self.px(900), self.root.winfo_screenwidth() - 40)}x{self.px(460)}")
        win.columnconfigure(0, weight=1)
        win.rowconfigure(1, weight=1)
        bar = ttk.Frame(win)
        bar.grid(row=0, column=0, columnspan=2, sticky="ew", padx=8, pady=6)
        ttk.Label(bar, text="Buscar:").pack(side="left")
        self.hist_search = tk.StringVar()
        ttk.Entry(bar, textvariable=self.hist_search, width=40).pack(side="left", padx=6)
        self.hist_search.trace_add("write", lambda *a: self._history_fill())
        cols = ("when", "name", "fmt", "state", "url")
        self.hist_tree = ttk.Treeview(win, columns=cols, show="headings", selectmode="extended")
        for col, title, width in zip(cols, ("Data", "Nome do vídeo", "Formato", "Situação", "Link"),
                                     (120, 220, 250, 90, 220)):
            self.hist_tree.heading(col, text=tr(title))
            self.hist_tree.column(col, width=self.px(width), minwidth=self.px(60))
        self.hist_tree.grid(row=1, column=0, sticky="nsew", padx=(8, 0))
        sc = ttk.Scrollbar(win, command=self.hist_tree.yview)
        self.hist_tree.configure(yscrollcommand=sc.set)
        sc.grid(row=1, column=1, sticky="ns", padx=(0, 8))
        self.hist_tree.bind("<Double-1>", lambda e: self._history_ask())
        buttons = ttk.Frame(win)
        buttons.grid(row=2, column=0, columnspan=2, sticky="ew", padx=8, pady=8)
        for text, fn in (("Baixar novamente (mesmas configurações)", lambda: self._history_redo(False)),
                         ("Baixar novamente alterando...", lambda: self._history_redo(True)),
                         ("Copiar link", self._history_copy)):
            ttk.Button(buttons, text=text, command=fn).pack(side="left", padx=(0, 4))
        for text, fn in (("Fechar", win.destroy), ("Limpar histórico", self._history_clear),
                         ("Remover", self._history_remove)):
            ttk.Button(buttons, text=text, command=fn).pack(side="right", padx=(4, 0))
        self._history_fill()
        self._decorate(win)

    def _history_fill(self):
        tree, needle = self.hist_tree, self.hist_search.get().strip().lower()
        tree.delete(*tree.get_children())
        for i, e in enumerate(self.history):
            if needle and needle not in f"{e.get('name', '')} {e['url']}".lower():
                continue
            try:
                when = datetime.fromisoformat(e["when"]).strftime("%d/%m/%Y %H:%M")
            except (KeyError, ValueError):
                when = ""
            tree.insert("", "end", iid=str(i), values=(
                when, e.get("name", ""), e.get("fmt", ""), tr(e.get("state", "")), e["url"]))

    def _history_selected(self) -> list:
        return [self.history[int(i)] for i in self.hist_tree.selection()]

    def _history_ask(self):
        """Duplo clique: pergunta se mantém ou altera as configurações."""
        if not self._history_selected():
            return
        answer = messagebox.askyesnocancel(
            APP_TITLE, tr("Manter as configurações anteriores?\n\nSim: baixar já com as mesmas "
                          "configurações\nNão: alterar as configurações antes de baixar"),
            parent=self.history_win)
        if answer is not None:
            self._history_redo(not answer)

    def _history_redo(self, change: bool):
        entries = self._history_selected()
        if not entries:
            messagebox.showinfo(APP_TITLE, tr("Selecione um ou mais itens do histórico."),
                                parent=self.history_win)
            return
        self.tools = detect_tools(self.base)
        if not self.tools["ytdlp"]:
            messagebox.showerror(APP_TITLE, tr("yt-dlp não encontrado. Coloque o yt-dlp.exe em:")
                                 + "\n" + str(self.base), parent=self.history_win)
            return
        for n, entry in enumerate(entries, 1):
            # força o download: o arquivo antigo (se existir) é substituído
            opts = {**self._opts_defaults(), **entry["opts"], "force_overwrite": True}
            try:
                if change:
                    self.open_job_dialog(entry["url"], opts, tr(
                        "Baixar novamente: {name}", name=entry.get("name") or entry["url"]), n)
                else:
                    self._validate(opts, ask=True)
                    os.makedirs(opts["dest"], exist_ok=True)
                    self._add_job(entry["url"], opts)
            except (ValueError, OSError, KeyError) as e:
                if str(e):
                    messagebox.showerror(APP_TITLE, str(e), parent=self.history_win)

    def _history_copy(self):
        links = [e["url"] for e in self._history_selected()]
        if links:
            self.root.clipboard_clear()
            self.root.clipboard_append("\n".join(links))

    def _history_remove(self):
        ids = {int(i) for i in self.hist_tree.selection()}
        self.history = [e for i, e in enumerate(self.history) if i not in ids]
        write_json(self.hist_path, self.history)
        self._history_fill()

    def _history_clear(self):
        if self.history and messagebox.askyesno(
                APP_TITLE, tr("Apagar todo o histórico?"), parent=self.history_win):
            self.history = []
            write_json(self.hist_path, self.history)
            self._history_fill()

    def clear_finished(self):
        for key, job in list(self.jobs.items()):
            if job.state in (DONE, CANCELED, ERROR) and not job.alive():
                self.tree.delete(key)
                del self.jobs[key]

    def open_dest(self):
        sel = self._selected()
        if sel and sel[0].files:
            d = os.path.dirname(sel[0].files[-1])
        else:
            d = sel[0].opts["dest"] if sel else self.v["dest"].get()
        if os.path.isdir(d):
            open_path(d)
        else:
            messagebox.showinfo(APP_TITLE, tr("A pasta ainda não existe."))

    def open_log(self):
        sel = self._selected()
        path = sel[0].log_path if sel else None
        if path and path.exists():
            open_path(str(path))
        else:
            messagebox.showinfo(APP_TITLE, tr("Selecione um item que já tenha começado."))

    # ---- eventos e agendamento -----------------------------------------
    def _on_event(self, job: Job, token, data: dict):
        if str(job.num) not in self.jobs or token is not job.stop or token.is_set():
            return  # execução antiga (pausada ou cancelada)
        if "done" in data:
            partial = bool(data["skipped"] and job.playlist and job.files)
            if data["done"] == 0 or partial:
                job.state, job.pct, job.step = DONE, 100.0, tr("Pronto")
                if partial:
                    job.step = tr("Pronto: {done} baixados, {skipped} indisponível(is)",
                                  done=len(job.files), skipped=data["skipped"])
                elif data["no_subs"]:
                    job.step = tr("Pronto (sem legendas nos idiomas pedidos)")
                if job.playlist:
                    job.name = job.playlist
                self._rename_log(job)
            else:
                job.state = ERROR
                error = data["error"]
                if COOKIE_ERROR.search(error):
                    job.step = tr("Feche o navegador ou use um cookies.txt")
                else:
                    reason = unavailable_reason(error)
                    job.step = tr(reason) if reason else error \
                        or tr("Falhou (código {code})", code=data["done"])
            if job.no_cookies:
                job.step += " " + tr("(sem cookies)")
            self._history_add(job)
            self._cleanup_job(job)  # concluído ou com erro: não deixa parciais para trás
        else:
            job.pct = data.get("pct", job.pct)
            job.step = data.get("step", job.step)
            job.name = data.get("name", job.name)
            job.fmt = data.get("fmt", job.fmt) + data.get("fmt_add", "")
            job.playlist = data.get("playlist") or job.playlist
            if "file" in data and data["file"] not in job.files:
                job.files.append(data["file"])
        self._refresh_row(job)

    def _rename_log(self, job: Job):
        safe = clean_filename(job.name)
        if not safe or job.name == job.url or not job.log_path or " - " in job.log_path.stem:
            return
        new = job.log_path.with_name(f"{job.log_path.stem} - {safe}.log")
        try:
            os.replace(job.log_path, new)
            job.log_path = new
        except OSError:
            pass

    def report_error(self, exc, value, tb):
        """O .exe não tem console: mostra o erro e grava em erros.log."""
        try:
            with open(self.data_dir / "erros.log", "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%d/%m/%Y %H:%M:%S}\n")
                traceback.print_exception(exc, value, tb, file=f)
        except OSError:
            pass
        if str(value) not in self.shown_errors:
            self.shown_errors.add(str(value))
            messagebox.showerror(APP_TITLE, tr("Ocorreu um erro:") + f"\n{value}")

    def _poll(self):
        try:
            self._tick()
        finally:
            self.root.after(150, self._poll)

    def _tick(self):
        self.ticks += 1
        if self.ticks % 14 == 0:  # a cada ~2 segundos
            self._autosave()
        try:
            for _ in range(300):
                self._on_event(*self.q.get_nowait())
        except queue.Empty:
            pass
        # inicia os próximos da fila
        running = sum(j.state == RUN for j in self.jobs.values())
        for key in self.tree.get_children():
            job = self.jobs[key]
            if running >= self.v["parallel"].get():
                break
            busy = any(j.alive() and (j.url, j.opts["dest"]) == (job.url, job.opts["dest"])
                       for j in self.jobs.values())
            if job.state == WAIT and not busy:
                job.state, job.step = RUN, tr("Iniciando")
                job.thread = Runner(job, self.tools, self.base, self.data_dir, self.q)
                job.thread.start()
                self._refresh_row(job)
                running += 1
        states = [j.state for j in self.jobs.values()]
        summary = "   ".join(f"{tr(s)}: {states.count(s)}"
                             for s in (RUN, WAIT, PAUSED, DONE, ERROR) if s in states)
        missing = [n for n, ok in (("yt-dlp", self.tools["ytdlp"]), ("ffmpeg", self.tools["ffmpeg"]),
                                   ("deno", self.tools["deno"])) if not ok]
        if missing:
            summary += "   |   " + tr("Não encontrado:") + " " + ", ".join(missing)
        self.lbl_status.configure(text=summary.strip(" |"))

    def on_close(self):
        active = [j for j in self.jobs.values() if j.state in (RUN, WAIT, PAUSED)]
        if active and not messagebox.askyesno(
                APP_TITLE, tr("Há {count} download(s) não concluído(s).\nEles ficam salvos para você retomar depois. Sair agora?",
                               count=len(active))):
            return
        self._autosave()  # antes de encerrar, para guardar o estado atual
        for job in active:
            self._stop(job, CANCELED, "Cancelado")
        for job in self.jobs.values():
            if job.alive():
                job.thread.join(timeout=3)
        self.root.destroy()


def main():
    if IS_WIN:
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    try:
        style = ttk.Style(root)
        if IS_WIN and "vista" in style.theme_names():
            style.theme_use("vista")
        elif "clam" in style.theme_names():
            style.theme_use("clam")
    except tk.TclError:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
