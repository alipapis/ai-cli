#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=== Installer Multi-Provider Free AI CLI ==="

if [ -n "${TERMUX_VERSION:-}" ] || [ -d "/data/data/com.termux" ]; then
    echo "[Deteksi] Termux (Android)"
    pkg update -y
    pkg install -y python git termux-api
    pip install --upgrade rich
    echo "[Info] Untuk /file di HP, jalankan: termux-setup-storage"
    echo "[Info] Untuk /copy di HP, pastikan apk Termux:API dari F-Droid sudah terpasang."
elif command -v pacman >/dev/null 2>&1; then
    echo "[Deteksi] Arch Linux"
    sudo pacman -S --needed --noconfirm python python-rich wl-clipboard
elif command -v apt-get >/dev/null 2>&1; then
    echo "[Deteksi] Debian / Ubuntu"
    sudo apt-get update -y
    sudo apt-get install -y python3 python3-pip xclip
    pip3 install --user rich || true
else
    echo "[Deteksi] Sistem lain — pastikan python3 (dan opsional: rich) sudah terpasang."
fi

ln -sf "$REPO_DIR/ai_cli.py" "$HOME/ai_cli.py"
touch "$HOME/.bashrc"

if ! grep -q "alias ai='python3 ~/ai_cli.py'" "$HOME/.bashrc"; then
    echo "alias ai='python3 ~/ai_cli.py'" >> "$HOME/.bashrc"
fi

echo
echo "=== Pengaturan API Key (opsional, Enter untuk lewati) ==="
for VAR in GROQ_API_KEY GEMINI_API_KEY ZAI_API_KEY OPENROUTER_API_KEY; do
    if grep -q "^export ${VAR}=" "$HOME/.bashrc"; then
        echo "  $VAR sudah ada di ~/.bashrc (dilewati)."
        continue
    fi
    read -rsp "  Tempel $VAR (tidak tampil, Enter = skip): " VAL
    echo
    if [ -n "$VAL" ]; then
        printf 'export %s="%s"\n' "$VAR" "$VAL" >> "$HOME/.bashrc"
        echo "  -> $VAR tersimpan."
    fi
done

chmod 600 "$HOME/.bashrc"
echo
echo "Selesai! Jalankan: source ~/.bashrc && ai"
