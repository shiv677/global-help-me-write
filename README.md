# Global Help Me Write

System-wide Windows writing assistant styled after Chrome's **Help me write** popup. Works in any application (Chrome/Grok, Notepad, VS Code, Word, Slack, WhatsApp, etc.) using **LiteLLM** + a fast offline local model (**Ollama `qwen2.5-coder:14b`**, switchable to `gemma3:4b` or any model in `.env`) that unloads GPU VRAM immediately after generating (`KEEP_ALIVE=0`).

---

## First-Time Setup

```powershell
cd global-help-me-write
copy .env.example .env
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
ollama pull qwen2.5-coder:14b
```

---

## Quick Start

- **Run silently in system tray:** double-click `start_silent.vbs`
- **Run with console (for logs/debugging):** double-click `start.bat`
- **Auto-start on Windows boot (1-click toggle):** double-click `toggle_startup.bat`

---

## Usage & Shortcuts

1. Highlight text in **any** Windows app (or place your cursor anywhere).
2. Press **`Ctrl + Alt + Space`** to open **Help me write** near your cursor.
3. Choose a tone:
   - **Polish** — fixes grammar, clarity, and natural flow while preserving meaning and formatting
   - **Elaborate** — expands with helpful detail while keeping your structure
   - **Formalize** — rewrites in a clear, professional tone while keeping your structure
4. Press **`Enter`** (or click **`Create`**) to generate. Use **`Shift + Enter`** to add a new line inside the box.
5. Review the result (click any tone pill to refine, or click **Retry** / **Undo**), then press **`Enter`** (or click **`Replace`** / **`Insert`**) to paste it straight back into your app.
   - Opening directly from the system tray icon copies the result (**`Copy`**) to your clipboard.
   - Press **`Esc`** or click **`×`** anytime to cancel without changing your app.
   - Your previous plain-text clipboard is preserved automatically.

---

## Configuration (`.env`)

```env
MODEL=ollama_chat/qwen2.5-coder:14b
OLLAMA_API_BASE=http://127.0.0.1:11434
KEEP_ALIVE=0
HOTKEY=ctrl+alt+space
```

- **Switch to `gemma3:4b` (or any Ollama model) anytime:** Update Ollama, run `ollama pull gemma3:4b`, and change `MODEL=ollama_chat/gemma3:4b` in `.env`.

- **Zero idle VRAM (`KEEP_ALIVE=0`):** Ollama unloads the model from VRAM the instant generation finishes. Set `KEEP_ALIVE=30s` if you want instant back-to-back tone tweaks before unloading.
- **Switch to any LiteLLM cloud model:** Just update `MODEL` and add your provider key in `.env`:
  ```env
  MODEL=gemini/gemini-2.5-flash
  GEMINI_API_KEY=your-key-here
  ```
- **Change global hotkey:** Set `HOTKEY=ctrl+alt+w` (or similar) and restart.

---

## Troubleshooting

- **`Alt+Space` conflict:** If PowerToys Run or another launcher already claims `Alt+Space`, change `HOTKEY` in `.env` and restart.
- **Admin apps:** Windows UIPI blocks pasting into apps running as Administrator unless Global Help Me Write is also run as Administrator.
- **Model errors:** Make sure `ollama` is on your `PATH` and `gemma3:4b` is pulled. Run `start.bat` to see full error logs in the console.
