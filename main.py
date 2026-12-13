"""Ponto de entrada da aplicação Copy Data Android."""

import tkinter as tk

from gui import BackupApp


def main() -> None:
    """Inicializa a janela principal do Tkinter e inicia o loop de eventos."""
    root = tk.Tk()
    BackupApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
