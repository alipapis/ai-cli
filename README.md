# Multi-Provider Free AI CLI

CLI AI terminal ringan berbasis Python stdlib (+ rich opsional) untuk Linux dan Termux (Android).
Fallback otomatis lintas 4 provider gratis: Groq, Gemini, Z.ai, dan OpenRouter.

## Instalasi Otomatis (Termux / Arch / Ubuntu)
```bash
git clone https://github.com/alipapis/ai-cli.git ~/ai-cli && cd ~/ai-cli && bash install.sh
source ~/.bashrc && ai
```

## Update
```bash
cd ~/ai-cli && git pull
```

> API key tidak pernah disimpan di repo ini — semuanya hanya tersimpan lokal di ~/.bashrc.
