"""Camada assíncrona de comunicação com o ADB, transferência de arquivos e auditoria."""

import asyncio
import logging
import re
import shutil
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath

from config import (
    EXT_AUD,
    EXT_DOC,
    EXT_IMG,
    EXT_VID,
    IGNORED_ANDROID_SUBDIRS,
    IGNORED_CACHE_NAMES,
    MAX_CONCURRENT_PULLS,
    SUBPROCESS_KWARGS,
)

STORAGE_ROOT = "/storage/emulated/0"
BACKUP_LOG_FILENAME = "backup_log.txt"
_PROGRESS_RE = re.compile(r"\[\s*(\d+)%\]")


@dataclass
class FileCounts:
    """Armazena a contagem de arquivos por categoria para o relatório."""

    images: int = 0
    videos: int = 0
    docs: int = 0
    audio: int = 0


@dataclass
class BackupResult:
    """Consolida o resultado final de uma execução de backup."""

    backup_dir: Path
    expected: FileCounts
    copied: FileCounts
    ignored_folders: list[str] = field(default_factory=list)
    failed_folders: list[str] = field(default_factory=list)
    canceled: bool = False


def sanitize_serial(serial: str) -> str:
    """Remove caracteres inválidos em nomes de pastas (ex.: IP:PORT no ADB via Wi-Fi)."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", serial.strip()).strip("_")
    return cleaned or "device"


def _is_ignored_cache_part(name: str) -> bool:
    """Indica se um nome de arquivo ou pasta pertence a caches/lixeira ignorados."""
    lower = name.lower()
    if lower in IGNORED_CACHE_NAMES:
        return True
    return lower.startswith(".trashed-")


def _create_backup_logger(
    log_path: Path, name: str
) -> tuple[logging.Logger, logging.FileHandler]:
    """Cria um logger dedicado para registrar eventos e erros em backup_log.txt."""
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    handler = logging.FileHandler(log_path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(handler)
    return logger, handler


def check_free_space(dest_root: Path, required_bytes: int) -> tuple[bool, float, float]:
    """Verifica se o disco de destino possui espaço livre suficiente.

    Caso ``dest_root`` ainda não exista, consulta o diretório pai existente mais próximo.
    """
    probe = dest_root.resolve()
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    free_bytes = shutil.disk_usage(probe).free
    req_gb = required_bytes / (1024**3)
    free_gb = free_bytes / (1024**3)
    return (free_bytes >= required_bytes), req_gb, free_gb


class ADBService:
    """Gerencia comandos ADB assíncronos, cancelamento seguro e concorrência controlada."""

    def __init__(
        self, adb_path: Path, cancel_event: threading.Event | None = None
    ):
        self.adb_path = adb_path
        self._cancel_event = cancel_event if cancel_event is not None else threading.Event()
        self._active_procs: set[asyncio.subprocess.Process] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    @property
    def is_canceled(self) -> bool:
        """Retorna True se o cancelamento foi solicitado."""
        return self._cancel_event.is_set()

    def _terminate_active_procs(self) -> None:
        """Encerra todos os subprocessos ADB atualmente em execução."""
        for proc in list(self._active_procs):
            if proc.returncode is None:
                try:
                    proc.terminate()
                except (ProcessLookupError, OSError):
                    pass

    def request_cancel(self) -> None:
        """Sinaliza cancelamento (thread-safe) e encerra subprocessos ADB ativos."""
        self._cancel_event.set()
        loop = self._loop
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(self._terminate_active_procs)
                return
            except RuntimeError:
                pass
        self._terminate_active_procs()

    async def _run_cmd(self, *args: str) -> tuple[int, str, str]:
        """Executa um comando ADB sem invocar shell local e retorna (rc, stdout, stderr)."""
        self._loop = asyncio.get_running_loop()
        if self._cancel_event.is_set():
            return 1, "", "Canceled"

        proc = await asyncio.create_subprocess_exec(
            str(self.adb_path),
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **SUBPROCESS_KWARGS,
        )
        self._active_procs.add(proc)
        try:
            if self._cancel_event.is_set():
                self._terminate_active_procs()
            stdout_b, stderr_b = await proc.communicate()
            return (
                proc.returncode if proc.returncode is not None else 1,
                stdout_b.decode("utf-8", errors="ignore"),
                stderr_b.decode("utf-8", errors="ignore"),
            )
        finally:
            self._active_procs.discard(proc)

    async def list_authorized_devices(self) -> list[str]:
        """Lista os seriais dos dispositivos Android autorizados conectados via ADB."""
        rc, out, _ = await self._run_cmd("devices")
        if rc != 0:
            return []
        devices: list[str] = []
        for line in out.splitlines()[1:]:
            parts = line.strip().split()
            if len(parts) >= 2 and parts[1] == "device":
                devices.append(parts[0])
        return devices

    async def get_used_storage_bytes(self, serial: str) -> int:
        """Obtém uma estimativa do espaço ocupado na memória interna (em bytes) via df."""
        rc, out, _ = await self._run_cmd(
            "-s", serial, "shell", "df", "-k", STORAGE_ROOT
        )
        if rc != 0:
            return 0
        lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
        if len(lines) < 2:
            return 0
        parts = lines[-1].split()
        # Formato padrão (6+ colunas): Filesystem 1K-blocks Used Available Use% Mounted
        if len(parts) >= 6 and parts[2].isdigit():
            return int(parts[2]) * 1024
        # Linha quebrada (5 colunas): 1K-blocks Used Available Use% Mounted
        if len(parts) == 5 and parts[1].isdigit():
            return int(parts[1]) * 1024
        if len(parts) >= 3 and parts[2].isdigit():
            return int(parts[2]) * 1024
        return 0

    @staticmethod
    def _build_scan_command() -> str:
        """Constrói o comando 'find' para pré-varredura ignorando pastas restritas e caches."""
        prune_clauses: list[str] = [
            f"-path '{STORAGE_ROOT}/Android/{sub}'"
            for sub in sorted(IGNORED_ANDROID_SUBDIRS)
        ]
        for cache_name in sorted(IGNORED_CACHE_NAMES):
            prune_clauses.append(f"-name '{cache_name}'")
        prune_clauses.append("-name '.trashed-*'")
        prune_expr = " -o ".join(prune_clauses)
        return f"find {STORAGE_ROOT} \\( {prune_expr} \\) -prune -o -type f -print"

    async def scan_device_files(self, serial: str) -> FileCounts:
        """Realiza pré-varredura no dispositivo ignorando pastas restritas e caches."""
        counts = FileCounts()
        find_expr = self._build_scan_command()
        rc, out, _ = await self._run_cmd("-s", serial, "shell", find_expr)
        if rc != 0 and not out:
            return counts

        for line in out.splitlines():
            clean_line = line.strip()
            if not clean_line:
                continue
            ext = PurePosixPath(clean_line).suffix.lower()
            if ext in EXT_IMG:
                counts.images += 1
            elif ext in EXT_VID:
                counts.videos += 1
            elif ext in EXT_DOC:
                counts.docs += 1
            elif ext in EXT_AUD:
                counts.audio += 1
        return counts

    async def _list_dir(self, serial: str, remote_path: str) -> list[str]:
        """Lista os itens de primeiro nível em um diretório remoto do Android."""
        rc, out, _ = await self._run_cmd(
            "-s", serial, "shell", "ls", "-A1", remote_path
        )
        if rc != 0:
            return []
        return [
            item.strip()
            for item in out.splitlines()
            if item.strip() and item.strip() not in {".", ".."}
        ]

    async def _pull_item(
        self,
        serial: str,
        remote_path: str,
        local_dest: Path,
        on_item_progress: Callable[[int], None] | None = None,
    ) -> tuple[bool, str]:
        """Transfere um arquivo ou pasta via 'adb pull -a' preservando timestamps.

        Lê stdout em blocos (evitando LimitOverrunError em linhas delimitadas por '\\r')
        e drena stderr em paralelo para prevenir deadlocks de pipe.
        """
        self._loop = asyncio.get_running_loop()
        if self._cancel_event.is_set():
            return False, "Canceled"

        proc = await asyncio.create_subprocess_exec(
            str(self.adb_path),
            "-s",
            serial,
            "pull",
            "-a",
            remote_path,
            str(local_dest),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **SUBPROCESS_KWARGS,
        )
        self._active_procs.add(proc)
        try:
            assert proc.stdout is not None and proc.stderr is not None
            stderr_task = asyncio.create_task(proc.stderr.read())
            carry = ""
            try:
                while True:
                    if self._cancel_event.is_set():
                        self._terminate_active_procs()
                        break
                    chunk = await proc.stdout.read(4096)
                    if not chunk:
                        break
                    text = carry + chunk.decode("utf-8", errors="replace")
                    matches = _PROGRESS_RE.findall(text)
                    if matches and on_item_progress:
                        on_item_progress(int(matches[-1]))
                    carry = text[-16:]
            finally:
                stderr_b = await stderr_task
                await proc.wait()

            return (
                proc.returncode == 0,
                stderr_b.decode("utf-8", errors="replace").strip(),
            )
        finally:
            self._active_procs.discard(proc)

    @staticmethod
    def _count_local_files(backup_dir: Path) -> FileCounts:
        """Percorre o diretório de backup local e contabiliza os arquivos copiados."""
        counts = FileCounts()
        for path in backup_dir.rglob("*"):
            if not path.is_file():
                continue
            rel_parts = path.relative_to(backup_dir).parts
            if rel_parts == (BACKUP_LOG_FILENAME,):
                continue
            if any(_is_ignored_cache_part(part) for part in rel_parts):
                continue
            ext = path.suffix.lower()
            if ext in EXT_IMG:
                counts.images += 1
            elif ext in EXT_VID:
                counts.videos += 1
            elif ext in EXT_DOC:
                counts.docs += 1
            elif ext in EXT_AUD:
                counts.audio += 1
        return counts

    async def run_backup(
        self,
        serial: str,
        dest_root: Path,
        on_scan_done: Callable[[FileCounts], None],
        on_status: Callable[[str], None],
        on_item_progress: Callable[[int], None],
        on_overall_progress: Callable[[int], None],
    ) -> BackupResult:
        """Executa o fluxo completo: pré-varredura, cópia paralela, log e pós-varredura."""
        self._loop = asyncio.get_running_loop()

        if self._cancel_event.is_set():
            return BackupResult(dest_root, FileCounts(), FileCounts(), canceled=True)

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_serial = sanitize_serial(serial)
        backup_dir = dest_root / f"Backup_{safe_serial}_{stamp}"
        backup_dir.mkdir(parents=True, exist_ok=True)

        logger, file_handler = _create_backup_logger(
            backup_dir / BACKUP_LOG_FILENAME, f"backup.{safe_serial}.{stamp}"
        )
        try:
            logger.info(
                "Iniciando backup | Dispositivo: %s | Destino: %s", serial, backup_dir
            )

            expected = await self.scan_device_files(serial)
            on_scan_done(expected)
            logger.info(
                "Pré-varredura: img=%d, vid=%d, doc=%d, aud=%d",
                expected.images,
                expected.videos,
                expected.docs,
                expected.audio,
            )

            if self._cancel_event.is_set():
                logger.warning("Backup cancelado durante a pré-varredura.")
                return BackupResult(backup_dir, expected, FileCounts(), canceled=True)

            root_items = await self._list_dir(serial, STORAGE_ROOT)
            if self._cancel_event.is_set():
                logger.warning("Backup cancelado durante a listagem de pastas.")
                return BackupResult(backup_dir, expected, FileCounts(), canceled=True)

            if not root_items:
                logger.error("Raiz do armazenamento vazia ou inacessível.")
                raise RuntimeError("EMPTY_ROOT")

            tasks_spec: list[tuple[str, str, Path]] = []
            ignored_folders: list[str] = []

            for item in root_items:
                if item.lower() == "android":
                    android_dest = backup_dir / "Android"
                    android_dest.mkdir(parents=True, exist_ok=True)
                    sub_items = await self._list_dir(serial, f"{STORAGE_ROOT}/Android")
                    for sub in sub_items:
                        if sub.lower() in IGNORED_ANDROID_SUBDIRS:
                            ignored_folders.append(f"Android/{sub}")
                            logger.info("Pasta de sistema ignorada: Android/%s", sub)
                        else:
                            tasks_spec.append(
                                (
                                    f"Android/{sub}",
                                    f"{STORAGE_ROOT}/Android/{sub}",
                                    android_dest,
                                )
                            )
                else:
                    tasks_spec.append((item, f"{STORAGE_ROOT}/{item}", backup_dir))

            semaphore = asyncio.Semaphore(MAX_CONCURRENT_PULLS)
            failed_folders: list[str] = []
            completed = 0
            total = max(len(tasks_spec), 1)
            lock = asyncio.Lock()

            async def worker(label: str, remote: str, local: Path) -> None:
                nonlocal completed
                async with semaphore:
                    if self._cancel_event.is_set():
                        return
                    on_status(label)
                    ok, err_msg = await self._pull_item(
                        serial, remote, local, on_item_progress
                    )
                    async with lock:
                        if not ok and not self._cancel_event.is_set():
                            failed_folders.append(label)
                            logger.error(
                                "Falha ao copiar [%s]: %s",
                                label,
                                err_msg or "Erro desconhecido",
                            )
                        elif ok:
                            logger.info("Concluído: %s", label)
                        completed += 1
                        on_overall_progress(int((completed / total) * 100))

            async with asyncio.TaskGroup() as tg:
                for lbl, rem, loc in tasks_spec:
                    tg.create_task(worker(lbl, rem, loc))

            copied = await asyncio.to_thread(self._count_local_files, backup_dir)
            logger.info(
                "Finalizado | Copiados: img=%d, vid=%d, doc=%d, aud=%d | Falhas: %d | Cancelado: %s",
                copied.images,
                copied.videos,
                copied.docs,
                copied.audio,
                len(failed_folders),
                self._cancel_event.is_set(),
            )

            return BackupResult(
                backup_dir=backup_dir,
                expected=expected,
                copied=copied,
                ignored_folders=ignored_folders,
                failed_folders=failed_folders,
                canceled=self._cancel_event.is_set(),
            )
        finally:
            logger.removeHandler(file_handler)
            file_handler.close()
