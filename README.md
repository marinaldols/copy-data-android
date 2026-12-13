<p align="center">
  <img src="assets/copy_data_android.png" alt="Copy Data Android" width="180" />
</p>

<h1 align="center">Copy Data Android</h1>

<p align="center">
  Utilitário desktop minimalista em <strong>Python + Tkinter + asyncio</strong> para backup rápido, seguro e auditável de arquivos de dispositivos Android via <strong>ADB (Android Debug Bridge)</strong>.
</p>

---

## Visão Geral

O **Copy Data Android (v2.1 Async)** automatiza a cópia dos dados do armazenamento interno (`/storage/emulated/0`) de dispositivos Android conectados via USB (ou ADB via Wi-Fi), preservando timestamps originais (`adb pull -a`), validando espaço livre em disco antes da transferência e gerando um relatório consolidado por categoria de mídia ao final.

### Principais Recursos

- **Download Automático e Atômico do ADB Oficial:** se o `adb` não for encontrado (nem empacotado via PyInstaller, nem na pasta do app, nem no `PATH`), baixa automaticamente o **Android SDK Platform-Tools** oficial do Google em blocos, extrai apenas os binários necessários de forma atômica (sem deixar arquivos corrompidos em caso de cancelamento ou queda de rede) e permite cancelar a qualquer momento.
- **Transferência Assíncrona Controlada:** utiliza `asyncio.TaskGroup` e `asyncio.Semaphore` (`MAX_CONCURRENT_PULLS = 3`) para copiar múltiplas pastas em paralelo sem sobrecarregar a interface ou o barramento USB.
- **Cancelamento Seguro (Thread-Safe):** o botão **Cancelar** (ou o fechamento da janela) interrompe imediatamente os subprocessos ADB ativos sem travar a interface Tkinter.
- **Pré-varredura e Auditoria Pós-cópia:** contabiliza imagens, vídeos, documentos e áudios antes e depois da transferência, ignorando pastas restritas do sistema (`Android/data`, `Android/obb`, `Android/obj`), caches/lixeiras (`.thumbnails`, `.trashed`, `.trashed-*`) e o próprio `backup_log.txt`.
- **Verificação Preventiva de Espaço em Disco:** consulta o uso aproximado no dispositivo (`df -k`) e valida se o destino possui espaço suficiente antes de iniciar a cópia.
- **Suporte a ADB via USB e Wi-Fi:** sanitiza automaticamente o serial do dispositivo (ex.: `192.168.1.50:5555` → `Backup_192.168.1.50_5555_...`) para evitar falhas de nome de diretório no Windows.
- **Leitura Robusta de Progresso:** processa saída do `adb pull` em blocos com drenagem paralela de `stderr`, evitando erros de limite de buffer (`LimitOverrunError`) ou deadlocks em pastas extensas.
- **Interface Bilíngue (i18n):** alternância instantânea entre **Português-BR** e **English-USA**.
- **Log Dedicado por Execução:** registra início, pastas ignoradas, falhas e resumo final em `backup_log.txt` dentro da pasta do backup.
- **Zero Dependências Externas:** construído 100% com a biblioteca padrão do Python 3.11+.

---

## Arquitetura do Projeto

```text
copy-data-android/
├── assets/
│   └── copy_data_android.png       # Logotipo e ícone da janela
├── tests/
│   ├── __init__.py
│   └── test_copy_data_android.py   # Testes unitários, assíncronos e smoke test da GUI
├── adb_service.py                  # Camada assíncrona ADB, concorrência, logs e auditoria
├── config.py                       # Constantes, localização de recursos/ADB e i18n (PT/EN)
├── gui.py                          # Interface gráfica Tkinter e ponte com o pipeline asyncio
├── main.py                         # Ponto de entrada da aplicação
├── requirements.txt                # Nota sobre uso exclusivo da biblioteca padrão (Python 3.11+)
├── .gitignore
└── README.md
```

### Resumo dos Módulos

| Módulo | Responsabilidade |
| --- | --- |
| `main.py` | Inicializa `tk.Tk()`, instancia `BackupApp` e executa o loop principal. |
| `config.py` | Centraliza extensões monitoradas, pastas ignoradas, `locate_app_icon()`, `locate_adb()`, `download_and_extract_adb()` (download/extração atômica com cancelamento) e o dicionário bilíngue `TEXTS`. |
| `adb_service.py` | Implementa `ADBService`, `FileCounts`, `BackupResult`, `sanitize_serial()` e `check_free_space()`. |
| `gui.py` | Controla a janela principal (`BackupApp`), janela de progresso, bloqueio de reentrância, troca de idioma e relatório final (`build_report()`). |

---

## Pré-requisitos

1. **Python 3.11 ou superior** (com suporte a `tkinter`, já incluído nos instaladores oficiais de Windows/macOS; no Linux instale `python3-tk` se necessário).
2. **Conexão com a internet no primeiro uso** (para o download automático do [SDK Platform-Tools oficial do Google](https://developer.android.com/tools/releases/platform-tools)) **ou** `adb` já instalado no `PATH` / na raiz da pasta do projeto (`adb.exe` + `AdbWinApi.dll` + `AdbWinUsbApi.dll` no Windows; `adb` no Linux/macOS).
3. **Depuração USB ativada** no aparelho Android (*Configurações → Sobre o telefone → Opções do desenvolvedor → Depuração USB*).

---

## Download Direto (Windows)

Não quer instalar Python? Baixe o executável portátil pronto para uso (**ícone e ADB já embutidos**, funciona 100% offline):

👉 **[Baixar Copy Data Android.exe (Release v2.1.0)](https://github.com/marinaldols/copy-data-android/releases/latest)**

---

## Como Executar pelo Código-Fonte

```bash
# 1. Clone o repositório
git clone https://github.com/marinaldols/copy-data-android.git
cd copy-data-android

# 2. Execute a aplicação (nenhum pacote pip externo é necessário)
python main.py
```

### Passo a passo de uso

1. Conecte **apenas um** celular Android via cabo USB (ou conecte via ADB Wi-Fi).
2. Autorize a chave de Depuração USB na tela do aparelho.
3. No **Copy Data Android**, clique em **Pasta** para escolher o diretório de destino.
4. Clique em **Copiar** e acompanhe o mapeamento e o progresso em tempo real.
5. Ao final, verifique o resumo por categoria e, se houver alertas, consulte o arquivo `backup_log.txt` dentro da pasta `Backup_<serial>_<AAAAMMDD_HHMMSS>`.

---

## Download Direto (Windows)

Não quer instalar Python? Baixe o executável portátil pronto para uso (**ícone e ADB já embutidos**, funciona 100% offline):

👉 **[Baixar Copy Data Android.exe (Release v2.1.0)](https://github.com/marinaldols/copy-data-android/releases/latest)**

---

## Como Executar pelo Código-Fonte os Testes

A suíte automatizada (`18` testes) cobre localização e download/extração atômica do ADB (incluindo cancelamento e limpeza em pacotes incompletos), ícone, paridade de traduções PT/EN, parsing de `adb devices` e `df -k`, exclusão de caches e `backup_log.txt`, leitura em blocos de progresso com `\r`, fluxo completo de backup, cancelamento entre threads e testes funcionais da interface Tkinter:

```bash
python -m unittest discover -s tests -v
```

---

## Empacotamento Opcional (Executável Windows)

Caso deseje gerar um executável portátil com `PyInstaller` (com ícone e ADB embutidos):

```bash
pip install pyinstaller
pyinstaller --onefile --windowed --name "Copy Data Android" --icon "copy_data_android.ico" --add-data "assets/copy_data_android.png;assets" --add-binary "adb.exe;." --add-binary "AdbWinApi.dll;." --add-binary "AdbWinUsbApi.dll;." main.py
```

---

## Autor

Desenvolvido por **Marinaldo Laranjeira de Souza** — [github.com/marinaldols](https://github.com/marinaldols)
