#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Testes básicos do YouTube Downloader. Não usam a internet.

Deixe este arquivo na mesma pasta do programa e rode:
    py -m unittest -v test_YouTube_Downloader_GUI
"""
import json
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import tkinter as tk

import YouTube_Downloader_GUI as app

TOOLS = {"ytdlp": "yt-dlp", "ffmpeg": True, "ffmpeg_local": False, "deno": None}


def options(**changes) -> dict:
    """Opções completas, como a interface as entrega."""
    o = dict(app.BUILTIN_TEMPLATES["Vídeo moderno"])
    o.update(dest="downloads", name_tpl=app.NAME_PRESETS[0], full_playlist=False,
             thumbnail=True, embed_chapters=True, subs=False, auto_subs=True, embed_subs=True,
             sub_langs="pt", sub_format="srt", chapter_mode=app.CHAPTER_MODES[0], chapters=[],
             sections=[], precise_cut=False, sb={}, sb_api="", cookie_mode=app.COOKIE_MODES[0],
             browser="firefox", profile="", cookie_file="", user="", password="",
             twofactor="", video_password="", custom="", rate="", proxy="", ipv4=False,
             ai_dub=False, dub_lang="Português", chapter_titles=app.CHAPTER_TITLES[0],
             **{key: "" for key, *_ in app.NET_NUMBERS})
    o.update(changes)
    return o


def build(url="https://youtu.be/abc", **changes):
    return app.build_command(app.Job(1, url, options(**changes), "x"), TOOLS, Path("."))


def value_of(cmd, flag):
    return cmd[cmd.index(flag) + 1]


class TextTests(unittest.TestCase):
    def test_links(self):
        self.assertEqual(app.parse_urls("veja vimeo.com/1, https://youtu.be/a."),
                         ["https://vimeo.com/1", "https://youtu.be/a"])

    def test_playlist(self):
        self.assertTrue(app.is_playlist_url("https://youtube.com/playlist?list=PL1"))
        self.assertFalse(app.is_playlist_url("https://youtube.com/watch?v=a&list=PL1"))
        self.assertTrue(app.is_playlist_url("https://youtube.com/watch?v=a&list=PL1", True))

    def test_sections(self):
        self.assertEqual(app.parse_sections("1:00-2:00\n90-"), ["*1:00-2:00", "*90-inf"])
        for bad in ("abc", "2:00-1:00", "10"):
            with self.assertRaises(ValueError):
                app.parse_sections(bad)

    def test_windows_arguments(self):
        self.assertEqual(app.split_args(r'--paths "C:\Meus Vídeos"'),
                         ["--paths", r"C:\Meus Vídeos"])

    def test_risky_arguments(self):
        self.assertTrue(app.risky_args(["--exe", "calc"]))
        self.assertFalse(app.risky_args(["--limit-rate", "1M"]))


class CommandTests(unittest.TestCase):
    def test_url_is_last(self):
        cmd, secret = build()
        self.assertEqual(cmd[-2:], ["--", "https://youtu.be/abc"])
        self.assertEqual(secret, "")

    def test_audio_template_extracts_audio(self):
        cmd, _ = build(**app.BUILTIN_TEMPLATES["Áudio moderno"])
        self.assertEqual(value_of(cmd, "--audio-format"), "opus")

    def test_sections_do_not_overwrite_each_other(self):
        cmd, _ = build(sections=["*0-10", "*20-30"])
        self.assertIn("section_start", value_of(cmd, "-o"))

    def test_network(self):
        cmd, _ = build(rate="2M", retries="5", ipv4=True, proxy="socks5://127.0.0.1:9050")
        self.assertEqual(value_of(cmd, "--limit-rate"), "2M")
        self.assertEqual(value_of(cmd, "--retries"), "5")
        self.assertIn("--force-ipv4", cmd)
        self.assertIn("--proxy", cmd)

    def test_invalid_network(self):
        for bad in ({"rate": "rápido"}, {"fragments": "0"}, {"timeout": "-1"}):
            with self.assertRaises(ValueError):
                app.check_network(options(**bad))

    def test_passwords_stay_out_of_the_command(self):
        cmd, secret = build(user="ana", password="segredo1", proxy="http://u:segredo2@h:80")
        self.assertNotIn("segredo", " ".join(cmd))
        self.assertIn("segredo1", secret)
        self.assertIn("segredo2", secret)
        self.assertNotIn("segredo", app.command_text(cmd, secret))
        self.assertEqual(app.strip_proxy_password("http://u:p@h:80"), "http://h:80")

    def test_preview_masks_custom_passwords(self):
        cmd, secret = build(custom="--password abc123 --video-password=xyz789")
        text = app.command_text(cmd, secret)
        self.assertNotIn("abc123", text)
        self.assertNotIn("xyz789", text)

    @unittest.skipUnless(shutil.which("yt-dlp"), "yt-dlp não encontrado")
    def test_real_ytdlp_accepts_the_command(self):
        with tempfile.TemporaryDirectory() as folder:
            info = Path(folder) / "info.json"
            info.write_text(json.dumps({
                "id": "a", "title": "t", "ext": "mp4", "url": "http://127.0.0.1/a.mp4",
                "extractor": "generic", "extractor_key": "Generic",
                "webpage_url": "http://127.0.0.1/a"}), encoding="utf-8")
            cmd, _ = build(dest=folder, rate="1M", retries="3", fragment_retries="3",
                           fragments="2", timeout="20", sleep="1", sleep_subs="1", ipv4=True)
            cmd[0] = shutil.which("yt-dlp")
            result = subprocess.run(cmd[:-2] + ["--simulate", "--load-info-json", str(info)],
                                    capture_output=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)


class NetworkScreenTests(unittest.TestCase):
    def test_default_labels_send_nothing(self):
        o = options(rate="Sem limite", **{key: "Padrão" for key, *_ in app.NET_NUMBERS})
        app.check_network(o)
        self.assertEqual(app.net_args(o), [])

    def test_profiles_are_valid(self):
        for profile in app.NET_PROFILES.values():
            app.check_network(options(**profile))


class LanguageTests(unittest.TestCase):
    def test_lang_files_are_complete(self):
        folder = Path(app.__file__).parent / "lang"
        files = list(folder.glob("*.lang"))
        if not files:
            self.skipTest("pasta lang não encontrada")
        keys = set().union(*(app.read_lang(f) for f in files))
        for f in files:  # " = " dentro do texto cortaria a chave no lugar errado
            for line in f.read_text(encoding="utf-8-sig").splitlines():
                if not line.startswith("#"):
                    self.assertLessEqual(line.count(" = "), 1, f"{f.name}: {line}")
        for f in files:
            strings = app.read_lang(f)
            self.assertEqual(keys - set(strings), set(), f.name)
            for key, value in strings.items():
                if not key.startswith("@"):
                    self.assertEqual(sorted(re.findall(r"\{\w+\}", key)),
                                     sorted(re.findall(r"\{\w+\}", value)), f"{f.name}: {key}")


class NewFeatureTests(unittest.TestCase):
    def test_pe_prefix(self):
        links = dict(app.parse_links("pe-https://a.com/1 https://b.com/2 (pe-vimeo.com/3)"))
        self.assertEqual(links, {"https://a.com/1": True, "https://b.com/2": False,
                                 "https://vimeo.com/3": True})
        self.assertEqual(app.parse_urls("pe-https://a.com/1"), ["https://a.com/1"])

    def test_ai_dub_selector_has_fallback(self):
        fmt = app.format_args(options(ai_dub=True, dub_lang="English"))[1]
        self.assertTrue(fmt.startswith("bv*+ba[language^=en][format_note*=dubbed]"))
        self.assertTrue(fmt.endswith("bv*+ba/b"))
        self.assertNotIn("language", app.format_args(options())[1])

    def test_dub_check_is_printed_after_the_info_line(self):
        cmd, _ = build(ai_dub=True)
        prints = [x for x in cmd if x.startswith("before_dl:")]
        self.assertTrue(prints[0].startswith("before_dl:@@META@@"))
        self.assertTrue(prints[-1].startswith("before_dl:@@LANG@@"))

    def test_preview_command_can_skip_cookies(self):
        raw = options(cookie_mode=app.COOKIE_MODES[1], browser="brave", rate="1M")
        with_cookies = app.preview_command(TOOLS, Path("."), raw, Path("c"), "k", "https://a.com/v")
        without = app.preview_command(TOOLS, Path("."), raw, Path("c"), "k", "https://a.com/v", False)
        self.assertIn("--cookies-from-browser", with_cookies)
        self.assertNotIn("--cookies-from-browser", without)
        self.assertEqual(without[-2:], ["--", "https://a.com/v"])
        self.assertIn("wv*[height>=360]+wa", value_of(without, "-f"))  # sem arquivo único

    def test_redownload_overwrites(self):
        self.assertIn("--force-overwrites", build(force_overwrite=True)[0])
        self.assertNotIn("--force-overwrites", build()[0])

    def test_chapter_titles(self):
        meta = ";FFMETADATA1\n[CHAPTER]\nSTART=0\nEND=5\ntitle=Intro\n[CHAPTER]\nSTART=5\nEND=9\n"
        blank = app.rewrite_chapter_titles(meta, "blank")
        self.assertNotIn("title=", blank)
        self.assertEqual(blank.count("[CHAPTER]"), 2)  # a estrutura continua
        numbered = app.rewrite_chapter_titles(meta, "number", "Cap")
        self.assertIn("title=Cap 1", numbered)
        self.assertIn("title=Cap 2", numbered)

    def test_chapters_are_not_embedded_when_the_option_is_off(self):
        off, on = build(embed_chapters=False)[0], build(embed_chapters=True)[0]
        self.assertIn("--no-embed-chapters", off)   # --embed-metadata embute capítulos sozinho
        self.assertNotIn("--embed-chapters", off)
        self.assertIn("--embed-chapters", on)
        self.assertNotIn("--no-embed-chapters", on)

    @unittest.skipUnless(shutil.which("yt-dlp") and shutil.which("ffmpeg") and shutil.which("ffprobe"),
                         "sem yt-dlp/ffmpeg")
    def test_real_download_respects_the_chapters_option(self):
        import functools
        import http.server
        import threading
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-f", "lavfi", "-i",
                            "testsrc=s=160x90:d=3", "-pix_fmt", "yuv420p", str(root / "v.mp4")],
                           check=True)
            class Quiet(http.server.SimpleHTTPRequestHandler):
                def log_message(self, *args):  # sem ruído no terminal dos testes
                    pass
            handler = functools.partial(Quiet, directory=folder)
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            info = root / "info.json"
            info.write_text(json.dumps({
                "id": "c1", "title": "t", "ext": "mp4", "extractor": "generic",
                "extractor_key": "Generic", "webpage_url": "http://127.0.0.1/x", "duration": 3,
                "url": f"http://127.0.0.1:{server.server_port}/v.mp4",
                "chapters": [{"start_time": 0, "end_time": 1.5, "title": "Um"},
                             {"start_time": 1.5, "end_time": 3, "title": "Dois"}]}),
                encoding="utf-8")
            for embed, expected in ((False, 0), (True, 2)):
                out = root / f"out{embed}"
                cmd, _ = build(dest=str(out), container="MP4", embed_chapters=embed, thumbnail=False)
                cmd = [shutil.which("yt-dlp")] + cmd[1:-2] + ["--load-info-json", str(info)]
                done = subprocess.run(cmd, capture_output=True, timeout=120)
                self.assertEqual(done.returncode, 0, done.stderr)
                video = next(out.glob("*.mp4"))
                chapters = subprocess.run(
                    [shutil.which("ffprobe"), "-v", "error", "-show_chapters", "-of", "csv=p=0",
                     str(video)], capture_output=True, text=True).stdout.split()
                self.assertEqual(len(chapters), expected, f"embed_chapters={embed}")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "sem ffmpeg")
    def test_clean_chapter_titles_with_real_ffmpeg(self):
        with tempfile.TemporaryDirectory() as folder:
            src, meta = Path(folder) / "a.mkv", Path(folder) / "m.txt"
            meta.write_text(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=1000\n"
                            "title=Um\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=1000\nEND=2000\n"
                            "title=Dois\n", encoding="utf-8")
            subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-f", "lavfi", "-i",
                            "testsrc=s=160x90:d=2", "-i", str(meta), "-map", "0", "-map_chapters",
                            "1", "-c:v", "mpeg4", str(src)], check=True)
            self.assertEqual(app.clean_chapter_titles(shutil.which("ffmpeg"), src, "number", "C"), "")
            info = json.loads(subprocess.run(
                [shutil.which("ffprobe"), "-v", "error", "-show_chapters", "-of", "json", str(src)],
                capture_output=True, text=True).stdout)
            self.assertEqual([c["tags"]["title"] for c in info["chapters"]], ["C 1", "C 2"])


class FileTests(unittest.TestCase):
    def test_cfg_roundtrip(self):
        data = {"Meu ção [1]": {"args": '-o "%(title)s" --proxy x'}}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "a.cfg"
            self.assertTrue(app.write_cfg(path, data))
            self.assertEqual(app.read_cfg(path), data)

    def test_broken_cfg_keeps_a_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "a.cfg"
            path.write_text("sem seção", encoding="utf-8")
            self.assertEqual(app.read_cfg(path), {})
            self.assertTrue(Path(f"{path}.corrompido").exists())


class QueueTests(unittest.TestCase):
    """Precisam de uma tela (são pulados em servidores sem interface gráfica)."""

    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("sem interface gráfica")
        self.root.withdraw()
        self.folder = tempfile.TemporaryDirectory()
        patches = [mock.patch.object(app, "app_dir", lambda: Path(self.folder.name)),
                   mock.patch.object(app, "detect_tools", lambda base: dict(TOOLS)),
                   # não inicia downloads de verdade
                   mock.patch.object(app.App, "_poll", lambda self: None)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.gui = app.App(self.root)

    def tearDown(self):
        self.root.destroy()
        self.folder.cleanup()

    def add(self, count=3):
        self.gui.txt_urls.insert("end", " ".join(f"https://a.com/{i}" for i in range(count)))
        self.gui.add_jobs()

    def order(self):
        return list(self.gui.tree.get_children())

    def test_network_profile_and_reset(self):
        self.gui.apply_net_profile("Internet instável")
        self.assertEqual(self.gui.v["retries"].get(), "30")
        self.gui.reset_network()
        self.assertEqual(self.gui.v["retries"].get(), "Padrão")

    def test_missing_icons_are_ignored(self):
        self.assertIsNone(self.gui.icon("nao_existe"))

    def test_translated_choice_keeps_internal_value(self):
        app.STRINGS["Áudio com compatibilidade"] = "Compatible audio"
        self.addCleanup(app.STRINGS.clear)
        self.gui._refresh_templates()
        self.gui.cb_template.shown.set("Compatible audio")
        self.assertEqual(self.gui.v["template"].get(), "Áudio com compatibilidade")

    def test_history_and_pe_dialogs(self):
        with mock.patch.object(app.messagebox, "showerror"), \
                mock.patch.object(app.messagebox, "askyesno", return_value=True):
            self.gui.txt_urls.insert("end", "https://a.com/1 pe-https://b.com/2 pe-https://c.com/3")
            self.gui.add_jobs()
            dialogs = [w for w in self.root.winfo_children() if isinstance(w, app.JobDialog)]
            self.assertEqual((len(self.gui.jobs), len(dialogs)), (1, 2))  # 1 normal + 2 janelas
            self.assertTrue(all(d.editor_enabled for d in dialogs))  # editor só nos links com pe-
            dialogs[0].vars["res"].set("Até 720p")
            dialogs[0].accept()
            job = list(self.gui.jobs.values())[-1]
            self.assertEqual((job.url, job.opts["res"]), ("https://b.com/2", "Até 720p"))
            dialogs[1].destroy()
            job.state = app.DONE
            self.gui._history_add(job)
            self.gui.open_history()
            self.gui.hist_tree.selection_set(self.gui.hist_tree.get_children()[0])
            before = len(self.gui.jobs)
            self.gui._history_redo(False)  # mesmas configurações
            again = list(self.gui.jobs.values())[-1]
            self.assertEqual(len(self.gui.jobs), before + 1)
            self.assertEqual((again.opts["res"], again.opts["force_overwrite"]), ("Até 720p", True))
            self.gui._history_redo(True)   # alterando: abre a janela
            self.assertTrue(any(isinstance(w, app.JobDialog) for w in self.root.winfo_children()))
        saved = json.loads(self.gui.hist_path.read_text(encoding="utf-8"))
        self.assertNotIn("password", saved[0]["opts"])

    def test_cut_editor_only_for_pe_links(self):
        with mock.patch.object(app.JobDialog, "start_preview"), \
                mock.patch.object(app.JobDialog, "_poll_preview"):
            self.gui.open_job_dialog("https://a.com/1", self.gui._opts_defaults(), "t", 1,
                                     editor=False)
            self.gui.open_job_dialog("https://a.com/2", self.gui._opts_defaults(), "t", 2,
                                     editor=True)
        plain, pe = [w for w in self.root.winfo_children() if isinstance(w, app.JobDialog)]
        self.assertFalse(plain.editor_enabled)
        self.assertTrue(pe.editor_enabled)
        self.assertFalse(hasattr(self.gui, "open_editor"))

    def test_icons_are_resampled_with_pillow(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("sem Pillow")
        assets = Path(self.folder.name) / "assets"
        assets.mkdir()
        Image.new("RGBA", (256, 256), (200, 30, 30, 255)).save(assets / "pausar.png")
        self.gui.icons.clear()  # o cache guarda "sem arquivo" desde a abertura
        image = self.gui.icon("pausar", max_size=20)
        self.assertEqual((image.width(), image.height()), (20, 20))

    def test_link_counter(self):
        self.gui.txt_urls.insert("end", "https://a.com/1 pe-https://b.com/2")
        self.root.update()
        self.assertIn("2", self.gui.lbl_count.cget("text"))
        self.assertIn("pe-", self.gui.lbl_count.cget("text"))
        self.gui.txt_urls.delete("1.0", "end")
        self.root.update()
        self.assertEqual(self.gui.lbl_count.cget("text"), app.tr("Nenhum link detectado"))

    def test_cuts_tab_moved_to_the_link_window(self):
        tabs = [self.gui.nb.tab(t, "text") for t in self.gui.nb.tabs()]
        self.assertNotIn("Cortes e capítulos", tabs)
        self.assertFalse(hasattr(self.gui, "txt_cuts"))
        opts = self.gui._collect_options(ask=False)
        self.assertEqual((opts["sections"], opts["chapters"]), ([], []))
        with mock.patch.object(app.JobDialog, "start_preview"), \
                mock.patch.object(app.JobDialog, "_poll_preview"):
            base = dict(self.gui._opts_defaults(), chapters=["Intro", "Final"],
                        chapter_mode=app.CHAPTER_MODES[2], sections=["*0:10-0:20"])
            self.gui.open_job_dialog("https://a.com/1", base, "t", 1, editor=True)
        dialog = [w for w in self.root.winfo_children() if isinstance(w, app.JobDialog)][0]
        self.assertEqual(dialog.cuts.get("1.0", "end-1c"), "0:10-0:20")
        self.assertEqual(dialog.lst_chapters.size(), 2)
        dialog.lst_chapters.selection_clear(0, "end")
        dialog.lst_chapters.selection_set(1)
        with mock.patch.object(app.messagebox, "showerror") as error:
            dialog.accept()  # cortes manuais + capítulos escolhidos juntos: recusado
            self.assertTrue(error.called)
        dialog.set_cuts("")
        dialog.accept()
        job = list(self.gui.jobs.values())[-1]
        self.assertEqual((job.opts["chapters"], job.opts["sections"]), (["Final"], []))

    @unittest.skipUnless(shutil.which("ffmpeg"), "sem ffmpeg")
    def test_mini_player_plays_inside_the_editor(self):
        video = Path(self.folder.name) / "v.mp4"
        subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-f", "lavfi", "-i",
                        "testsrc=s=320x180:d=4", "-pix_fmt", "yuv420p", str(video)], check=True)
        url = "https://a.com/video"
        real_tools = dict(TOOLS, ffmpeg_exe=shutil.which("ffmpeg"), ffprobe=shutil.which("ffprobe"))
        with mock.patch.object(app.JobDialog, "start_preview"), \
                mock.patch.object(app.JobDialog, "_poll_preview"), \
                mock.patch.object(app, "detect_tools", lambda base: dict(real_tools)):
            self.gui.tools = dict(real_tools)
            self.gui.media_cache[url] = {"path": str(video), "origin": "link", "info": None}
            self.gui.open_job_dialog(url, self.gui._opts_defaults(), "t", 1, editor=True)
            dialog = [w for w in self.root.winfo_children() if isinstance(w, app.JobDialog)][0]
            dialog.open_editor()
        editor = dialog.editor
        for removed in ("check", "test_video", "normalize", "export", "pick_file", "clear_cache"):
            self.assertFalse(hasattr(editor, removed), removed)

        def pump(seconds, until):
            end = time.time() + seconds
            while time.time() < end and not until():
                self.root.update()
                time.sleep(0.03)
            return until()
        self.assertTrue(pump(15, lambda: editor.info is not None and not editor.busy))
        editor.play(0.0, 3.0)
        self.assertTrue(pump(10, lambda: editor.play_clock is not None and editor.pos > 0.5))
        self.assertTrue(editor.playing)
        self.assertEqual(editor.btn_play.cget("text"), app.tr("Pausar"))
        self.assertEqual((editor.photo.width(), editor.photo.height()), editor.play_dims)
        editor.toggle_play()  # pausa
        self.assertFalse(editor.playing)
        stopped_at = editor.pos
        pump(0.5, lambda: False)
        self.assertAlmostEqual(editor.pos, stopped_at, places=1)  # parado de verdade
        self.assertEqual(editor.btn_play.cget("text"), app.tr("Reproduzir"))
        editor.play(2.0, 2.6)  # termina sozinho no fim do trecho
        self.assertTrue(pump(10, lambda: not editor.playing))
        self.assertAlmostEqual(editor.pos, 2.6, places=1)
        editor.close()

    def test_reorder(self):
        self.add()
        self.gui.tree.selection_set("3")
        self.gui.move("top")
        self.assertEqual(self.order(), ["3", "1", "2"])
        self.gui.move("down")
        self.assertEqual(self.order(), ["1", "3", "2"])
        self.gui.tree.selection_set(("1", "3"))
        self.gui.move("up")  # já estão no topo
        self.assertEqual(self.order(), ["1", "3", "2"])
        self.gui.move("bottom")
        self.assertEqual(self.order(), ["2", "1", "3"])

    def test_session_keeps_order_and_hides_passwords(self):
        self.gui.v["password"].set("segredo1")
        self.gui.v["proxy"].set("http://u:segredo2@h:80")
        self.add()
        self.gui.tree.selection_set("3")
        self.gui.move("top")
        self.gui._autosave()
        for name in Path(self.folder.name).iterdir():
            if name.is_file():
                self.assertNotIn("segredo", name.read_text(encoding="utf-8"), name.name)
        saved = app.read_json(self.gui.cache_path, {})
        self.assertEqual([j["num"] for j in saved["jobs"]], [3, 1, 2])


if __name__ == "__main__":
    unittest.main()
