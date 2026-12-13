"""Configurações globais, localização/download automático do ADB e idiomas (i18n)."""

import io
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import urllib.request
import zipfile
from pathlib import Path

# Oculta janelas de console ao invocar subprocessos no Windows
SUBPROCESS_KWARGS: dict[str, int] = (
    {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
)

AUTHOR = "github.com/marinaldols"

# Limite de transferências simultâneas via asyncio.Semaphore
MAX_CONCURRENT_PULLS = 3

# Pastas de sistema restritas no Android (sem root) e caches ignorados na auditoria
IGNORED_ANDROID_SUBDIRS = {"data", "obb", "obj"}
IGNORED_CACHE_NAMES = {".thumbnails", ".trashed"}

# Extensões usadas apenas para contabilização no relatório (a cópia inclui todos os arquivos)
EXT_IMG = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".heic", ".heif", ".dng"}
EXT_VID = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".3gp", ".webm"}
EXT_DOC = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".csv"}
EXT_AUD = {".mp3", ".m4a", ".opus", ".wav", ".aac", ".ogg"}

# Links oficiais do Android SDK Platform-Tools (Google)
PLATFORM_TOOLS_URLS: dict[str, str] = {
    "win32": "https://dl.google.com/android/repository/platform-tools-latest-windows.zip",
    "linux": "https://dl.google.com/android/repository/platform-tools-latest-linux.zip",
    "darwin": "https://dl.google.com/android/repository/platform-tools-latest-darwin.zip",
}

REQUIRED_ADB_FILES: dict[str, set[str]] = {
    "win32": {"adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll"},
    "linux": {"adb"},
    "darwin": {"adb"},
}


class DownloadCanceledError(Exception):
    """Exceção interna lançada quando o usuário cancela o download do ADB."""


def _get_resource_dir() -> Path:
    """Retorna o diretório de recursos (compatível com execução normal e PyInstaller --onefile)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def locate_app_icon() -> Path | None:
    """Localiza o ícone PNG da aplicação na pasta assets/ ou na raiz do projeto."""
    base = _get_resource_dir()
    candidates = (
        base / "assets" / "copy_data_android.png",
        base / "Copy Data Android.png",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


APP_ICON_PATH = locate_app_icon() or (
    _get_resource_dir() / "assets" / "copy_data_android.png"
)


def locate_adb() -> Path | None:
    """Localiza o binário do ADB empacotado, na pasta do app ou no PATH do sistema."""
    bin_name = "adb.exe" if sys.platform == "win32" else "adb"

    # 1. Binário embutido via PyInstaller (--add-binary)
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        bundled = Path(sys._MEIPASS) / bin_name
        if bundled.is_file():
            return bundled

    # 2. Pasta do script ou do executável
    base_dir = (
        Path(sys.executable).parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent
    )
    local_path = base_dir / bin_name
    if local_path.is_file():
        return local_path

    # 3. Fallback no PATH do sistema
    system_adb = shutil.which("adb")
    return Path(system_adb) if system_adb else None


def download_and_extract_adb(
    target_dir: Path | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Baixa o SDK Platform-Tools oficial do Google em blocos e extrai apenas os arquivos do ADB.

    A extração ocorre primeiro em diretório temporário e só é movida para o destino
    quando todos os arquivos obrigatórios estão completos, evitando instalações parciais.
    """
    platform = sys.platform
    url = PLATFORM_TOOLS_URLS.get(platform)
    if not url:
        raise RuntimeError(f"Sistema operacional não suportado: {platform}")

    dest_dir = target_dir or (
        Path(sys.executable).parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent
    )
    dest_dir.mkdir(parents=True, exist_ok=True)

    needed = REQUIRED_ADB_FILES[platform]
    req = urllib.request.Request(url, headers={"User-Agent": "CopyDataAndroid/2.1"})

    zip_buffer = io.BytesIO()
    with urllib.request.urlopen(req, timeout=60) as resp:
        while True:
            if cancel_event and cancel_event.is_set():
                raise DownloadCanceledError("Download do ADB cancelado pelo usuário.")
            chunk = resp.read(65536)
            if not chunk:
                break
            zip_buffer.write(chunk)

    zip_buffer.seek(0)
    with tempfile.TemporaryDirectory(dir=dest_dir, prefix=".adb_tmp_") as tmp_dir_str:
        staging_dir = Path(tmp_dir_str)
        extracted: set[str] = set()

        with zipfile.ZipFile(zip_buffer) as zf:
            for member in zf.namelist():
                if cancel_event and cancel_event.is_set():
                    raise DownloadCanceledError(
                        "Extração do ADB cancelada pelo usuário."
                    )
                if member.endswith("/"):
                    continue
                filename = Path(member).name
                if filename in needed:
                    staged_path = staging_dir / filename
                    with zf.open(member) as src, open(staged_path, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    if platform != "win32" and filename == "adb":
                        staged_path.chmod(staged_path.stat().st_mode | stat.S_IEXEC)
                    extracted.add(filename)

        missing = needed - extracted
        if missing:
            raise RuntimeError(
                f"Arquivos obrigatórios ausentes no pacote do ADB: {', '.join(sorted(missing))}"
            )

        if cancel_event and cancel_event.is_set():
            raise DownloadCanceledError("Extração do ADB cancelada pelo usuário.")

        for filename in sorted(extracted):
            os.replace(staging_dir / filename, dest_dir / filename)

    bin_name = "adb.exe" if platform == "win32" else "adb"
    adb_path = dest_dir / bin_name
    if not adb_path.is_file():
        raise RuntimeError("Falha ao extrair o executável ADB.")
    return adb_path


TEXTS: dict[str, dict[str, str]] = {
    "pt": {
        "app_name": "Copy Data Android",
        "dev_credit": AUTHOR,
        "dest_label": "Pasta de destino:",
        "btn_dest": "Pasta",
        "btn_copy": "Copiar",
        "btn_cancel": "Cancelar",
        "status_wait": "Aguardando conexão...",
        "status_downloading_adb": "Baixando ADB oficial...",
        "status_canceling": "Cancelando...",
        "status_canceled": "Backup cancelado.",
        "menu_main": "Principal",
        "menu_exec": "Executar Cópia",
        "menu_exit": "Sair",
        "menu_inst": "Instruções",
        "menu_how": "Como usar",
        "menu_ver": "Versão",
        "menu_info": "Informações",
        "menu_lang": "Linguagem",
        "msg_warn_title": "Aviso",
        "msg_warn_dest": "Indique a pasta de destino.",
        "msg_err_crit": "Erro Crítico",
        "msg_err_adb": "ADB não encontrado na pasta do app nem no PATH.",
        "msg_err_adb_download": (
            "Não foi possível baixar o ADB oficial.\n"
            "Verifique sua conexão com a internet ou coloque o ADB na pasta do app.\n\nDetalhe: {}"
        ),
        "msg_err_dest_invalid": (
            "Pasta de destino inválida ou sem permissão de escrita.\n\nDetalhe: {}"
        ),
        "msg_err_comm": "Falha de Comunicação",
        "msg_err_conn": "Nenhum celular autorizado detectado.\nVerifique o cabo e a Depuração USB.",
        "msg_err_multi": "Mais de um dispositivo conectado ({}).\nDeixe apenas um conectado.",
        "msg_err_space": "Espaço insuficiente no destino.\nNecessário: ~{:.2f} GB | Disponível: {:.2f} GB",
        "status_reading": "Lendo estrutura...",
        "pop_title": "Progresso",
        "pop_wait": "Mapeando arquivos...",
        "pop_img_calc": "Imagens: ...",
        "pop_vid_calc": "Vídeos: ...",
        "pop_doc_calc": "Documentos: ...",
        "pop_aud_calc": "Áudios: ...",
        "pop_prog_gen": "{}%",
        "pop_copy_mod": "Copiando arquivos...",
        "pop_img_found": "Imagens: ",
        "pop_vid_found": "Vídeos: ",
        "pop_doc_found": "Documentos: ",
        "pop_aud_found": "Áudios: ",
        "err_empty": "A raiz do celular está vazia ou inacessível.",
        "status_copying": "Copiando: ",
        "status_done": "Backup concluído!",
        "status_done_warn": "Concluído com falhas (ver log).",
        "rep_title": "Resumo do Backup:\n-----------------------------\n",
        "rep_img": "Imagens: {} ({}%)\n",
        "rep_vid": "Vídeos: {} ({}%)\n",
        "rep_doc": "Documentos: {} ({}%)\n",
        "rep_aud": "Áudios: {} ({}%)\n",
        "rep_sep": "-----------------------------\n\n",
        "msg_succ_tot": "Sucesso Total",
        "msg_succ_tot_txt": "Todas as pastas do usuário foram copiadas!",
        "msg_succ_ign": "Pastas de sistema ignoradas:\n",
        "msg_warn_fail": "Concluído com Erros",
        "msg_warn_fail_txt": "Falha ao copiar:\n{}\n\nDetalhes em: backup_log.txt",
        "status_fail_crit": "Falha crítica de leitura.",
        "msg_err_read": "Erro de Leitura",
        "msg_err_read_txt": "Erro ao ler a estrutura do celular.\n\nDetalhe: ",
        "inst_text": (
            "COMO USAR:\n\n"
            "1. No primeiro uso, mantenha o computador conectado à internet para baixar automaticamente o conector ADB.\n"
            "2. Conecte apenas um celular ao computador via cabo USB.\n"
            "3. No celular, ative a 'Depuração USB' nas 'Opções do Desenvolvedor'.\n"
            "4. Escolha a pasta de destino e clique em 'Copiar'.\n"
            "5. Autorize a conexão na tela do celular quando solicitado."
        ),
        "ver_text": (
            f"Copy Data Android\nVersão: 2.1 (Async)\nAno: 2026\n\nAutor: {AUTHOR}"
        ),
        "sel_dest": "Selecione onde salvar o backup",
    },
    "en": {
        "app_name": "Copy Data Android",
        "dev_credit": AUTHOR,
        "dest_label": "Destination folder:",
        "btn_dest": "Browse",
        "btn_copy": "Copy",
        "btn_cancel": "Cancel",
        "status_wait": "Waiting for connection...",
        "status_downloading_adb": "Downloading official ADB...",
        "status_canceling": "Canceling...",
        "status_canceled": "Backup canceled.",
        "menu_main": "Main",
        "menu_exec": "Execute Copy",
        "menu_exit": "Exit",
        "menu_inst": "Instructions",
        "menu_how": "How to use",
        "menu_ver": "Version",
        "menu_info": "Information",
        "menu_lang": "Language",
        "msg_warn_title": "Warning",
        "msg_warn_dest": "Please select a destination folder.",
        "msg_err_crit": "Critical Error",
        "msg_err_adb": "ADB not found in the app folder or system PATH.",
        "msg_err_adb_download": (
            "Failed to download official ADB.\n"
            "Check your internet connection or place ADB in the app folder.\n\nDetail: {}"
        ),
        "msg_err_dest_invalid": (
            "Invalid destination folder or missing write permission.\n\nDetail: {}"
        ),
        "msg_err_comm": "Communication Failure",
        "msg_err_conn": "No authorized phone detected.\nCheck the cable and USB Debugging.",
        "msg_err_multi": "Multiple devices connected ({}).\nKeep only one connected.",
        "msg_err_space": "Insufficient disk space.\nRequired: ~{:.2f} GB | Available: {:.2f} GB",
        "status_reading": "Reading structure...",
        "pop_title": "Progress",
        "pop_wait": "Mapping files...",
        "pop_img_calc": "Images: ...",
        "pop_vid_calc": "Videos: ...",
        "pop_doc_calc": "Documents: ...",
        "pop_aud_calc": "Audio: ...",
        "pop_prog_gen": "{}%",
        "pop_copy_mod": "Copying files...",
        "pop_img_found": "Images: ",
        "pop_vid_found": "Videos: ",
        "pop_doc_found": "Documents: ",
        "pop_aud_found": "Audio: ",
        "err_empty": "Phone storage root is empty or inaccessible.",
        "status_copying": "Copying: ",
        "status_done": "Backup completed!",
        "status_done_warn": "Completed with errors (see log).",
        "rep_title": "Backup Summary:\n-----------------------------\n",
        "rep_img": "Images: {} ({}%)\n",
        "rep_vid": "Videos: {} ({}%)\n",
        "rep_doc": "Documents: {} ({}%)\n",
        "rep_aud": "Audio: {} ({}%)\n",
        "rep_sep": "-----------------------------\n\n",
        "msg_succ_tot": "Total Success",
        "msg_succ_tot_txt": "All user folders were copied!",
        "msg_succ_ign": "System folders skipped:\n",
        "msg_warn_fail": "Completed with Errors",
        "msg_warn_fail_txt": "Failed to copy:\n{}\n\nDetails in: backup_log.txt",
        "status_fail_crit": "Critical reading failure.",
        "msg_err_read": "Reading Error",
        "msg_err_read_txt": "Failed to read phone structure.\n\nDetail: ",
        "inst_text": (
            "HOW TO USE:\n\n"
            "1. On first use, keep the computer connected to the internet to automatically download the ADB connector.\n"
            "2. Connect only one phone to the computer via USB cable.\n"
            "3. On the phone, enable 'USB Debugging' in 'Developer Options'.\n"
            "4. Choose the destination folder and click 'Copy'.\n"
            "5. Allow the connection on your phone screen when prompted."
        ),
        "ver_text": (
            f"Copy Data Android\nVersion: 2.1 (Async)\nYear: 2026\n\nAuthor: {AUTHOR}"
        ),
        "sel_dest": "Select where to save the backup",
    },
}
