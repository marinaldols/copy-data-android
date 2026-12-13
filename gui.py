"""Interface gráfica minimalista em Tkinter para o Copy Data Android."""

import asyncio
import threading
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from adb_service import ADBService, BackupResult, FileCounts, check_free_space
from config import (
    APP_ICON_PATH,
    TEXTS,
    DownloadCanceledError,
    download_and_extract_adb,
    locate_adb,
)


class BackupApp:
    """Controlador principal da interface gráfica e ponte com o pipeline assíncrono."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.resizable(False, False)

        self.current_lang = "pt"
        self.is_running = False
        self.adb_service: ADBService | None = None
        self._cancel_event = threading.Event()
        self.menu_bar: tk.Menu | None = None
        self.menu_principal: tk.Menu | None = None
        self._icon_img: tk.PhotoImage | None = None

        self._apply_window_icon()
        self._build_ui()
        self.change_language("pt")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    @property
    def t(self) -> dict[str, str]:
        """Retorna o dicionário de textos do idioma ativo."""
        return TEXTS[self.current_lang]

    def _apply_window_icon(self) -> None:
        """Substitui o ícone padrão (pena) pelo PNG do projeto, se disponível."""
        if not APP_ICON_PATH.is_file():
            return
        try:
            self._icon_img = tk.PhotoImage(file=str(APP_ICON_PATH))
            self.root.iconphoto(True, self._icon_img)
        except tk.TclError:
            self._icon_img = None

    def _build_ui(self) -> None:
        """Monta o layout compacto com dimensionamento automático sem cortes."""
        container = tk.Frame(self.root, padx=14, pady=10)
        container.pack(fill=tk.BOTH, expand=True)

        self.lbl_dest = tk.Label(container, font=("Segoe UI", 9))
        self.lbl_dest.pack(anchor="w")

        frame_path = tk.Frame(container)
        frame_path.pack(fill=tk.X, pady=(2, 8))

        self.entry_dest = tk.Entry(frame_path, width=36)
        self.entry_dest.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))

        self.btn_dest = tk.Button(frame_path, command=self._select_dest, width=8)
        self.btn_dest.pack(side=tk.LEFT)

        self.progress_bar = ttk.Progressbar(
            container, orient=tk.HORIZONTAL, mode="determinate"
        )
        self.progress_bar.pack(fill=tk.X, pady=(0, 8))

        self.btn_start = tk.Button(
            container,
            command=self.start_backup,
            bg="#0052cc",
            fg="white",
            font=("Segoe UI", 9, "bold"),
            width=18,
            relief=tk.FLAT,
            cursor="hand2",
        )
        self.btn_start.pack(pady=(0, 6))

        footer = tk.Frame(container)
        footer.pack(fill=tk.X)

        self.lbl_status = tk.Label(footer, font=("Segoe UI", 8), fg="gray", anchor="w")
        self.lbl_status.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.lbl_dev = tk.Label(footer, font=("Segoe UI", 8), fg="#888888", anchor="e")
        self.lbl_dev.pack(side=tk.RIGHT, padx=(8, 0))

    def _build_menus(self) -> None:
        """Reconstrói a barra de menus no idioma selecionado."""
        if self.menu_bar is None:
            self.menu_bar = tk.Menu(self.root)
            self.root.config(menu=self.menu_bar)
        else:
            self.menu_bar.delete(0, tk.END)

        self.menu_principal = tk.Menu(self.menu_bar, tearoff=0)
        state = tk.DISABLED if self.is_running else tk.NORMAL
        self.menu_principal.add_command(
            label=self.t["menu_exec"], command=self.start_backup, state=state
        )
        self.menu_principal.add_separator()
        self.menu_principal.add_command(
            label=self.t["menu_exit"], command=self._on_close
        )
        self.menu_bar.add_cascade(label=self.t["menu_main"], menu=self.menu_principal)

        menu_inst = tk.Menu(self.menu_bar, tearoff=0)
        menu_inst.add_command(
            label=self.t["menu_how"],
            command=lambda: messagebox.showinfo(
                self.t["menu_how"], self.t["inst_text"]
            ),
        )
        self.menu_bar.add_cascade(label=self.t["menu_inst"], menu=menu_inst)

        menu_ver = tk.Menu(self.menu_bar, tearoff=0)
        menu_ver.add_command(
            label=self.t["menu_info"],
            command=lambda: messagebox.showinfo(
                self.t["menu_info"], self.t["ver_text"]
            ),
        )
        self.menu_bar.add_cascade(label=self.t["menu_ver"], menu=menu_ver)

        menu_lang = tk.Menu(self.menu_bar, tearoff=0)
        menu_lang.add_command(
            label="Português-BR", command=lambda: self.change_language("pt")
        )
        menu_lang.add_command(
            label="English-USA", command=lambda: self.change_language("en")
        )
        self.menu_bar.add_cascade(label=self.t["menu_lang"], menu=menu_lang)

    def change_language(self, lang: str) -> None:
        """Alterna o idioma da interface (bloqueado durante execução do backup)."""
        if self.is_running or lang not in TEXTS:
            return
        self.current_lang = lang
        self.root.title(self.t["app_name"])
        self.lbl_dev.config(text=self.t["dev_credit"])
        self.lbl_dest.config(text=self.t["dest_label"])
        self.btn_dest.config(text=self.t["btn_dest"])
        self.btn_start.config(text=self.t["btn_copy"])
        self.lbl_status.config(text=self.t["status_wait"], fg="gray")
        self._build_menus()
        self.root.update_idletasks()

    def _select_dest(self) -> None:
        folder = filedialog.askdirectory(title=self.t["sel_dest"])
        if folder:
            self.entry_dest.delete(0, tk.END)
            self.entry_dest.insert(0, folder)

    def _set_running_state(self, running: bool) -> None:
        """Habilita ou bloqueia controles para impedir execuções simultâneas."""
        self.is_running = running
        state = tk.DISABLED if running else tk.NORMAL
        self.btn_start.config(state=state)
        self.btn_dest.config(state=state)
        if self.menu_principal:
            self.menu_principal.entryconfig(0, state=state)

    def _safe_ui(self, fn: Callable[[], None]) -> None:
        """Agenda uma atualização de interface na thread principal do Tkinter."""
        try:
            self.root.after(0, fn)
        except (tk.TclError, RuntimeError):
            pass

    def start_backup(self) -> None:
        """Valida o destino e inicia o pipeline assíncrono em thread dedicada."""
        if self.is_running:
            return

        dest = self.entry_dest.get().strip()
        if not dest:
            messagebox.showwarning(self.t["msg_warn_title"], self.t["msg_warn_dest"])
            return

        dest_path = Path(dest)
        try:
            if dest_path.exists() and not dest_path.is_dir():
                raise NotADirectoryError(str(dest_path))
            dest_path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror(
                self.t["msg_err_crit"],
                self.t["msg_err_dest_invalid"].format(exc),
            )
            return

        self.adb_service = None
        self._cancel_event.clear()
        self._set_running_state(True)
        self.lbl_status.config(text=self.t["status_reading"], fg="blue")
        self.progress_bar["value"] = 0

        popup, widgets = self._create_progress_popup()

        threading.Thread(
            target=self._run_async_pipeline,
            args=(dest_path, popup, widgets),
            daemon=True,
        ).start()

    def _create_progress_popup(self) -> tuple[tk.Toplevel, dict[str, tk.Label]]:
        """Cria a janela compacta de progresso detalhado com botão de cancelamento."""
        popup = tk.Toplevel(self.root)
        popup.title(self.t["pop_title"])
        popup.resizable(False, False)
        popup.attributes("-topmost", True)
        popup.protocol("WM_DELETE_WINDOW", self._cancel_backup)

        box = tk.Frame(popup, padx=16, pady=12)
        box.pack(fill=tk.BOTH, expand=True)

        lbl_info = tk.Label(
            box, text=self.t["pop_wait"], font=("Segoe UI", 9, "bold"), fg="blue"
        )
        lbl_info.pack(pady=(0, 6))

        frame_counts = tk.Frame(box)
        frame_counts.pack(fill=tk.X, pady=(0, 6))

        lbl_img = tk.Label(
            frame_counts, text=self.t["pop_img_calc"], font=("Segoe UI", 8)
        )
        lbl_img.pack(anchor="w")
        lbl_vid = tk.Label(
            frame_counts, text=self.t["pop_vid_calc"], font=("Segoe UI", 8)
        )
        lbl_vid.pack(anchor="w")
        lbl_doc = tk.Label(
            frame_counts, text=self.t["pop_doc_calc"], font=("Segoe UI", 8)
        )
        lbl_doc.pack(anchor="w")
        lbl_aud = tk.Label(
            frame_counts, text=self.t["pop_aud_calc"], font=("Segoe UI", 8)
        )
        lbl_aud.pack(anchor="w")

        lbl_perc = tk.Label(
            box,
            text=self.t["pop_prog_gen"].format(0),
            font=("Segoe UI", 13, "bold"),
            fg="green",
        )
        lbl_perc.pack(pady=(2, 8))

        btn_cancel = tk.Button(
            box, text=self.t["btn_cancel"], command=self._cancel_backup, width=12
        )
        btn_cancel.pack()

        popup.update_idletasks()
        widgets = {
            "info": lbl_info,
            "img": lbl_img,
            "vid": lbl_vid,
            "doc": lbl_doc,
            "aud": lbl_aud,
            "perc": lbl_perc,
        }
        return popup, widgets

    def _cancel_backup(self) -> None:
        """Sinaliza cancelamento tanto durante o download do ADB quanto na cópia."""
        self._cancel_event.set()
        self.lbl_status.config(text=self.t["status_canceling"], fg="orange")
        if self.adb_service:
            self.adb_service.request_cancel()

    def _run_async_pipeline(
        self, dest_path: Path, popup: tk.Toplevel, widgets: dict[str, tk.Label]
    ) -> None:
        asyncio.run(self._async_backup_flow(dest_path, popup, widgets))

    async def _async_backup_flow(
        self, dest_path: Path, popup: tk.Toplevel, widgets: dict[str, tk.Label]
    ) -> None:
        """Orquestra download do ADB (se faltar), validação de dispositivo, espaço e backup."""
        t = self.t

        try:
            adb_path = locate_adb()
            if adb_path is None:
                def _show_downloading() -> None:
                    self.lbl_status.config(text=t["status_downloading_adb"], fg="blue")
                    if popup.winfo_exists():
                        widgets["info"].config(text=t["status_downloading_adb"], fg="blue")

                self._safe_ui(_show_downloading)
                try:
                    adb_path = await asyncio.to_thread(
                        download_and_extract_adb, None, self._cancel_event
                    )
                except DownloadCanceledError:
                    self._safe_ui(lambda: self._finish_canceled(popup))
                    return
                except Exception as dl_exc:
                    if self._cancel_event.is_set():
                        self._safe_ui(lambda: self._finish_canceled(popup))
                        return
                    dl_msg = t["msg_err_adb_download"].format(dl_exc)
                    self._safe_ui(
                        lambda m=dl_msg: self._finish_error(popup, t["msg_err_crit"], m)
                    )
                    return

                def _show_mapping() -> None:
                    self.lbl_status.config(text=t["status_reading"], fg="blue")
                    if popup.winfo_exists():
                        widgets["info"].config(text=t["pop_wait"], fg="blue")

                self._safe_ui(_show_mapping)

            if self._cancel_event.is_set():
                self._safe_ui(lambda: self._finish_canceled(popup))
                return

            self.adb_service = ADBService(adb_path, cancel_event=self._cancel_event)

            devices = await self.adb_service.list_authorized_devices()
            if self._cancel_event.is_set():
                self._safe_ui(lambda: self._finish_canceled(popup))
                return
            if not devices:
                self._safe_ui(
                    lambda: self._finish_error(
                        popup, t["msg_err_comm"], t["msg_err_conn"]
                    )
                )
                return
            if len(devices) > 1:
                msg = t["msg_err_multi"].format(", ".join(devices))
                self._safe_ui(lambda m=msg: self._finish_error(popup, t["msg_err_comm"], m))
                return

            serial = devices[0]

            used_bytes = await self.adb_service.get_used_storage_bytes(serial)
            if self._cancel_event.is_set():
                self._safe_ui(lambda: self._finish_canceled(popup))
                return
            if used_bytes > 0:
                ok_space, req_gb, free_gb = check_free_space(dest_path, used_bytes)
                if not ok_space:
                    msg = t["msg_err_space"].format(req_gb, free_gb)
                    self._safe_ui(
                        lambda m=msg: self._finish_error(popup, t["msg_err_crit"], m)
                    )
                    return

            def on_scan_done(counts: FileCounts) -> None:
                def _update() -> None:
                    if not popup.winfo_exists():
                        return
                    widgets["info"].config(text=t["pop_copy_mod"], fg="black")
                    widgets["img"].config(text=f"{t['pop_img_found']}{counts.images}")
                    widgets["vid"].config(text=f"{t['pop_vid_found']}{counts.videos}")
                    widgets["doc"].config(text=f"{t['pop_doc_found']}{counts.docs}")
                    widgets["aud"].config(text=f"{t['pop_aud_found']}{counts.audio}")

                self._safe_ui(_update)

            def on_status(label: str) -> None:
                self._safe_ui(
                    lambda lbl=label: self.lbl_status.config(
                        text=f"{t['status_copying']}{lbl}", fg="blue"
                    )
                )

            def on_overall_progress(val: int) -> None:
                def _update(v: int = val) -> None:
                    self.progress_bar.configure(value=v)
                    if popup.winfo_exists():
                        widgets["perc"].config(text=t["pop_prog_gen"].format(v))

                self._safe_ui(_update)

            result = await self.adb_service.run_backup(
                serial=serial,
                dest_root=dest_path,
                on_scan_done=on_scan_done,
                on_status=on_status,
                on_item_progress=lambda _: None,
                on_overall_progress=on_overall_progress,
            )

            self._safe_ui(lambda r=result: self._finish_result(popup, r))

        except DownloadCanceledError:
            self._safe_ui(lambda: self._finish_canceled(popup))

        except Exception as exc:
            if self._cancel_event.is_set():
                self._safe_ui(lambda: self._finish_canceled(popup))
                return
            detail = t["err_empty"] if str(exc) == "EMPTY_ROOT" else str(exc)
            self._safe_ui(
                lambda d=detail: self._finish_error(
                    popup, t["msg_err_read"], f"{t['msg_err_read_txt']}{d}"
                )
            )

    def _finish_canceled(self, popup: tk.Toplevel) -> None:
        if popup.winfo_exists():
            popup.destroy()
        self._set_running_state(False)
        self.lbl_status.config(text=self.t["status_canceled"], fg="orange")

    @staticmethod
    def build_report(t: dict[str, str], res: BackupResult) -> str:
        """Gera o texto do relatório final de backup com percentuais por categoria."""

        def pct(copied: int, expected: int) -> int:
            return min(int((copied / expected) * 100), 100) if expected > 0 else 100

        report = (
            t["rep_title"]
            + t["rep_img"].format(
                res.copied.images, pct(res.copied.images, res.expected.images)
            )
            + t["rep_vid"].format(
                res.copied.videos, pct(res.copied.videos, res.expected.videos)
            )
            + t["rep_doc"].format(
                res.copied.docs, pct(res.copied.docs, res.expected.docs)
            )
            + t["rep_aud"].format(
                res.copied.audio, pct(res.copied.audio, res.expected.audio)
            )
            + t["rep_sep"]
        )

        if res.ignored_folders:
            report += t["msg_succ_ign"] + ", ".join(res.ignored_folders) + "\n\n"

        if res.failed_folders:
            report += t["msg_warn_fail_txt"].format(", ".join(res.failed_folders))
        else:
            report += t["msg_succ_tot_txt"]

        return report

    def _finish_result(self, popup: tk.Toplevel, res: BackupResult) -> None:
        """Exibe o relatório final diferenciando sucesso total, pastas ignoradas e falhas reais."""
        t = self.t
        if popup.winfo_exists():
            popup.destroy()
        self._set_running_state(False)

        if res.canceled:
            self.lbl_status.config(text=t["status_canceled"], fg="orange")
            return

        self.progress_bar["value"] = 100
        report = self.build_report(t, res)

        if res.failed_folders:
            self.lbl_status.config(text=t["status_done_warn"], fg="red")
            messagebox.showwarning(t["msg_warn_fail"], report)
        else:
            self.lbl_status.config(text=t["status_done"], fg="green")
            messagebox.showinfo(t["msg_succ_tot"], report)

    def _finish_error(self, popup: tk.Toplevel, title: str, message: str) -> None:
        if popup.winfo_exists():
            popup.destroy()
        self._set_running_state(False)
        self.lbl_status.config(text=self.t["status_fail_crit"], fg="red")
        messagebox.showerror(title, message)

    def _on_close(self) -> None:
        """Encerra download ou subprocessos ativos antes de destruir a janela principal."""
        self._cancel_event.set()
        if self.adb_service:
            self.adb_service.request_cancel()
        self.root.destroy()
