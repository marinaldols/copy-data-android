"""Testes unitários e de integração para o Copy Data Android."""

import asyncio
import sys
import tempfile
import threading
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import config
from adb_service import (
    ADBService,
    BackupResult,
    FileCounts,
    check_free_space,
    sanitize_serial,
)
from gui import BackupApp


class TestConfig(unittest.TestCase):
    """Valida dicionários de idioma, ícone e localização do ADB."""

    def test_i18n_keys_match_between_pt_and_en(self) -> None:
        self.assertEqual(set(config.TEXTS["pt"].keys()), set(config.TEXTS["en"].keys()))

    def test_locate_app_icon_finds_asset(self) -> None:
        icon = config.locate_app_icon()
        self.assertIsNotNone(icon)
        assert icon is not None
        self.assertTrue(icon.is_file())

    def test_locate_adb_prefers_local_binary_then_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            bin_name = "adb.exe" if sys.platform == "win32" else "adb"
            fake_script = tmp_dir / "config.py"
            fake_adb = tmp_dir / bin_name
            fake_adb.write_text("", encoding="utf-8")

            with patch.object(config, "__file__", str(fake_script)):
                self.assertEqual(config.locate_adb(), fake_adb.resolve())

            fake_adb.unlink()
            with (
                patch.object(config, "__file__", str(fake_script)),
                patch("config.shutil.which", return_value="/usr/bin/adb"),
            ):
                self.assertEqual(config.locate_adb(), Path("/usr/bin/adb"))

            with (
                patch.object(config, "__file__", str(fake_script)),
                patch("config.shutil.which", return_value=None),
            ):
                self.assertIsNone(config.locate_adb())


class TestHelpers(unittest.TestCase):
    """Testa funções auxiliares de sanitização e espaço em disco."""

    def test_sanitize_serial(self) -> None:
        self.assertEqual(sanitize_serial("RQ8M123456"), "RQ8M123456")
        self.assertEqual(sanitize_serial("192.168.1.50:5555"), "192.168.1.50_5555")
        self.assertEqual(sanitize_serial("  :::  "), "device")

    def test_check_free_space_existing_and_nested_new_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            nested = Path(tmp) / "nao_existe_ainda" / "subpasta"
            ok, req_gb, free_gb = check_free_space(nested, 1024)
            self.assertTrue(ok)
            self.assertGreater(free_gb, 0.0)
            self.assertGreater(req_gb, 0.0)

            ok_huge, _, _ = check_free_space(nested, 10**18)
            self.assertFalse(ok_huge)


class TestADBService(unittest.IsolatedAsyncioTestCase):
    """Testa parsing de saída ADB, pré/pós-varredura, fluxo de backup e cancelamento."""

    async def test_list_authorized_devices(self) -> None:
        svc = ADBService(Path("adb"))
        fake_out = (
            "List of devices attached\r\n"
            "SER123\tdevice\r\n"
            "UNAUTH9\tunauthorized\r\n"
            "OFF001\toffline\r\n"
            "192.168.0.5:5555\tdevice\r\n"
        )
        with patch.object(svc, "_run_cmd", AsyncMock(return_value=(0, fake_out, ""))):
            devices = await svc.list_authorized_devices()
        self.assertEqual(devices, ["SER123", "192.168.0.5:5555"])

    async def test_get_used_storage_bytes_standard_and_wrapped(self) -> None:
        svc = ADBService(Path("adb"))

        standard = (
            "Filesystem     1K-blocks    Used Available Use% Mounted on\r\n"
            "/dev/fuse      115000000 4194304 110805696   4% /storage/emulated\r\n"
        )
        with patch.object(svc, "_run_cmd", AsyncMock(return_value=(0, standard, ""))):
            self.assertEqual(await svc.get_used_storage_bytes("SER1"), 4194304 * 1024)

        wrapped = (
            "Filesystem 1K-blocks Used Available Use% Mounted on\r\n"
            "/dev/block/dm-50\r\n"
            "115000000 2097152 112902848 2% /storage/emulated\r\n"
        )
        with patch.object(svc, "_run_cmd", AsyncMock(return_value=(0, wrapped, ""))):
            self.assertEqual(await svc.get_used_storage_bytes("SER1"), 2097152 * 1024)

    async def test_scan_device_files_and_prune_expression(self) -> None:
        svc = ADBService(Path("adb"))
        cmd = svc._build_scan_command()
        for expected_fragment in (
            "/storage/emulated/0/Android/data",
            "/storage/emulated/0/Android/obb",
            "/storage/emulated/0/Android/obj",
            "-name '.thumbnails'",
            "-name '.trashed'",
            "-name '.trashed-*'",
        ):
            self.assertIn(expected_fragment, cmd)

        fake_files = "\r\n".join(
            [
                "/storage/emulated/0/DCIM/IMG_001.JPG",
                "/storage/emulated/0/DCIM/clip.mp4",
                "/storage/emulated/0/Documents/relatorio.pdf",
                "/storage/emulated/0/Music/faixa.mp3",
                "/storage/emulated/0/Download/arquivo.zip",
            ]
        )
        with patch.object(svc, "_run_cmd", AsyncMock(return_value=(0, fake_files, ""))):
            counts = await svc.scan_device_files("SER1")
        self.assertEqual(counts, FileCounts(images=1, videos=1, docs=1, audio=1))

    def test_count_local_files_ignores_caches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "DCIM" / ".thumbnails").mkdir(parents=True)
            (root / "DCIM" / ".trashed").mkdir(parents=True)
            (root / "Documents").mkdir()
            (root / "Music").mkdir()

            (root / "DCIM" / "foto.jpg").write_bytes(b"img")
            (root / "DCIM" / ".thumbnails" / "thumb.jpg").write_bytes(b"ignored")
            (root / "DCIM" / ".trashed" / "old.mp4").write_bytes(b"ignored")
            (root / "DCIM" / ".trashed-1700000-foto.jpg").write_bytes(b"ignored")
            (root / "Documents" / "contrato.pdf").write_bytes(b"doc")
            (root / "Music" / "audio.opus").write_bytes(b"aud")

            counts = ADBService._count_local_files(root)
            self.assertEqual(counts, FileCounts(images=1, videos=0, docs=1, audio=1))

    async def test_pull_item_handles_large_cr_progress_and_stderr_without_deadlock(self) -> None:
        """Garante leitura em blocos sem LimitOverrunError nem deadlock com stderr cheio."""
        # Simula um binário que emite >90KB de progresso separado apenas por '\r' e stderr em paralelo
        fake_prog = (
            "import sys; "
            "sys.stderr.write('warn\\n' * 4000); sys.stderr.flush(); "
            "sys.stdout.write('\\r'.join(f'[{i % 101:3d}%] /storage/emulated/0/DCIM/f_{i}.jpg' for i in range(2500))); "
            "sys.stdout.write('\\r[100%] done'); sys.stdout.flush()"
        )
        svc = ADBService(Path(sys.executable))
        progress_values: list[int] = []

        orig_exec = asyncio.create_subprocess_exec

        async def redirected_exec(*args, **kwargs):
            return await orig_exec(sys.executable, "-c", fake_prog, **{k: v for k, v in kwargs.items()})

        with patch("adb_service.asyncio.create_subprocess_exec", side_effect=redirected_exec):
            ok, err = await svc._pull_item(
                "SER1",
                "/storage/emulated/0/DCIM",
                Path("."),
                on_item_progress=progress_values.append,
            )

        self.assertTrue(ok)
        self.assertIn("warn", err)
        self.assertTrue(progress_values)
        self.assertEqual(progress_values[-1], 100)

    async def test_run_backup_full_flow_with_wireless_serial(self) -> None:
        svc = ADBService(Path("adb"))
        scan_seen: list[FileCounts] = []
        statuses: list[str] = []
        overall: list[int] = []

        async def fake_list_dir(serial: str, remote_path: str) -> list[str]:
            if remote_path == "/storage/emulated/0":
                return ["DCIM", "Documents", "Android"]
            if remote_path == "/storage/emulated/0/Android":
                return ["data", "obb", "obj", "media"]
            return []

        async def fake_pull(serial: str, remote: str, local: Path, on_item_progress=None):
            if remote.endswith("/DCIM"):
                (local / "DCIM").mkdir(exist_ok=True)
                (local / "DCIM" / "a.jpg").write_bytes(b"1")
                return True, ""
            if remote.endswith("/Documents"):
                (local / "Documents").mkdir(exist_ok=True)
                (local / "Documents" / "b.pdf").write_bytes(b"2")
                return True, ""
            if remote.endswith("/Android/media"):
                return False, "permission denied"
            return True, ""

        with tempfile.TemporaryDirectory() as tmp:
            dest_root = Path(tmp)
            with (
                patch.object(
                    svc, "scan_device_files", AsyncMock(return_value=FileCounts(images=1, docs=1))
                ),
                patch.object(svc, "_list_dir", side_effect=fake_list_dir),
                patch.object(svc, "_pull_item", side_effect=fake_pull),
            ):
                res = await svc.run_backup(
                    serial="192.168.1.50:5555",
                    dest_root=dest_root,
                    on_scan_done=scan_seen.append,
                    on_status=statuses.append,
                    on_item_progress=lambda _: None,
                    on_overall_progress=overall.append,
                )

            self.assertFalse(res.canceled)
            self.assertIn("Backup_192.168.1.50_5555_", res.backup_dir.name)
            self.assertEqual(res.copied, FileCounts(images=1, docs=1))
            self.assertEqual(res.ignored_folders, ["Android/data", "Android/obb", "Android/obj"])
            self.assertEqual(res.failed_folders, ["Android/media"])
            self.assertEqual(overall[-1], 100)
            log_text = (res.backup_dir / "backup_log.txt").read_text(encoding="utf-8")
            self.assertIn("Falha ao copiar [Android/media]: permission denied", log_text)

    async def test_cross_thread_cancellation_returns_canceled(self) -> None:
        svc = ADBService(Path("adb"))

        async def slow_list_dir(serial: str, remote_path: str) -> list[str]:
            # Dispara cancelamento a partir de outra thread (como faz o Tkinter)
            t = threading.Thread(target=svc.request_cancel)
            t.start()
            t.join()
            return []

        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.object(svc, "scan_device_files", AsyncMock(return_value=FileCounts())),
                patch.object(svc, "_list_dir", side_effect=slow_list_dir),
            ):
                res = await svc.run_backup(
                    serial="SER1",
                    dest_root=Path(tmp),
                    on_scan_done=lambda _: None,
                    on_status=lambda _: None,
                    on_item_progress=lambda _: None,
                    on_overall_progress=lambda _: None,
                )
            self.assertTrue(res.canceled)

    async def test_empty_root_raises_runtime_error(self) -> None:
        svc = ADBService(Path("adb"))
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.object(svc, "scan_device_files", AsyncMock(return_value=FileCounts())),
                patch.object(svc, "_list_dir", AsyncMock(return_value=[])),
            ):
                with self.assertRaisesRegex(RuntimeError, "EMPTY_ROOT"):
                    await svc.run_backup(
                        serial="SER1",
                        dest_root=Path(tmp),
                        on_scan_done=lambda _: None,
                        on_status=lambda _: None,
                        on_item_progress=lambda _: None,
                        on_overall_progress=lambda _: None,
                    )


class TestGUISmoke(unittest.TestCase):
    """Testa inicialização real da interface Tkinter, troca de idioma e relatório."""

    def test_backup_app_init_language_and_report(self) -> None:
        root = tk.Tk()
        root.withdraw()
        try:
            app = BackupApp(root)
            self.assertIsNotNone(app._icon_img)
            self.assertEqual(app.current_lang, "pt")
            self.assertEqual(app.btn_start.cget("text"), "Copiar")

            app.change_language("en")
            self.assertEqual(app.current_lang, "en")
            self.assertEqual(app.btn_start.cget("text"), "Copy")

            app._set_running_state(True)
            # Idioma não muda enquanto o backup está rodando
            app.change_language("pt")
            self.assertEqual(app.current_lang, "en")
            app._set_running_state(False)

            report = BackupApp.build_report(
                config.TEXTS["pt"],
                BackupResult(
                    backup_dir=Path("."),
                    expected=FileCounts(images=10, videos=2, docs=4, audio=0),
                    copied=FileCounts(images=10, videos=1, docs=4, audio=0),
                    ignored_folders=["Android/data"],
                    failed_folders=[],
                ),
            )
            self.assertIn("Imagens: 10 (100%)", report)
            self.assertIn("Vídeos: 1 (50%)", report)
            self.assertIn("Android/data", report)
            self.assertIn("Todas as pastas do usuário foram copiadas!", report)

            app._on_close()
            # _safe_ui após destruir a janela não pode levantar exceção
            app._safe_ui(lambda: None)
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass


if __name__ == "__main__":
    unittest.main()
