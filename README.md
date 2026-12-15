# ⚡ ez-pick

[![CI](https://github.com/screenuts666/ez-pick/actions/workflows/ci.yml/badge.svg)](https://github.com/screenuts666/ez-pick/actions/workflows/ci.yml)
[![Latest Release](https://img.shields.io/github/v/release/screenuts666/ez-pick?color=f5c542&label=release)](https://github.com/screenuts666/ez-pick/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-34d399.svg)](LICENSE)

Overlay desktop leggero e istantaneo (**< 1 ms**) per **Magic: The Gathering Arena** — Draft Assistant strategico, Auto-Deckbuilder da 40 carte, Deck Tracker live e **🎓 Il Professore** (coach tattico in partita). Zero dipendenze esterne a runtime.

---

## ✨ Funzionalità principali

### 🎯 Draft Assistant & Strategia sull'intero mazzo
- **Lettura live di `Player.log`** per Quick Draft, Premier Draft, Pick-Two Draft, Traditional Draft e Omniscience Quick Draft.
- **Database locale MTGA** (tutte le carte EN/IT, testi e sottotipi) + **dati live 17Lands** (`GIH WR`, `Win Rate`, `Pick%`, `ALSA`, `Play Rate`).
- **Motore Strategico a 4 fasi** (`Resta Aperto` → `Corsia Aperta` → `Archetipo` → `Chiudi Buchi`) con blocco colori 1-click (`AUTO | W U B R G`).
- **📡 Segnali dal Tavolo**: rileva automaticamente i colori lasciati aperti nei Pick 4–10 del Pack 1 (`📡 OPEN`).
- **🛡️ Counter-Pick / Hate-Draft**: le terre base sono sempre bloccate a `1.0 [F] SKIP`; quando restano solo carte fuori colore evidenzia la minaccia migliore da togliere al tavolo (`🛡️ HATE` / `💎 RARA`).
- **Supporto nativo Mana Ibrido (`{(U/R)}`, `{(U/B)}`, `{(B/R)}`)**.

### 🃏 Auto-Deckbuilder Pro da 40 carte (`MAZZO`)
- Valutazione *Win-Rate-First* (usa `GIH WR` / `GP WR` / `Play Rate` ignorando l'`ALSA` da draft), bilanciamento Creature/Magie, *diminishing returns* su duplicati di trick/mana dork e manabase **17 terre con soglie Karsten** (`10/7` e `9/8`).
- Ordinamento **`Mana → Colore`** (identico a MTGA) o **`Colore → Mana`**, copie raggruppate (`2x`, `3x`) e **click-to-copy** su ogni carta per fare `Ctrl+V` nella barra di ricerca di Arena.

### ⚔️ Deck Tracker & 🎓 Il Professore v2 (`MATCH` / `🎓PROF`)
- **Grimorio rimasto esatto** (`GREMessageType_ConnectResp`) con **probabilità `%` della prossima pescata** (Terra, Creatura, Rimozione, Altro) e pulizia automatica a fine match.
- **6 moduli tattici live (< 1 ms):**
  1. **Ruolo & Clock** (*Who's the Beatdown?*, clock in turni e mana aperto per colore).
  2. **Simulatore Combattimento carta-per-carta** (attacchi ottimali + letale board/spari/pump; blocchi ottimali su `attackState` live).
  3. **Rilevatore Combo Live & Sequenza Turno** (`Gray & Adira`, `Sickbay + Andoria`, `Vash`, `Landfall`, `Beam me up` / cimitero giocabile).
  4. **📡 Radar Instant/Flash Avversario (`TRK`)** sui colori stappati dell'avversario.
  5. **🧮 Outs Nominali & Gara Grimorio**.
  6. **🃏 Mulligan Analyzer (0–100)** con rilevamento color-screw.

### 🖥️ Esperienza Desktop
- **Avvio automatico con Arena (`AUTO-ARENA`)**: parte in standby invisibile con Windows, appare appena apri `MTGA.exe` e si nasconde 6s dopo la chiusura.
- **Hotkey globale Mostra/Nascondi**: **`Ctrl+Shift+X`** oppure **`F9`** (funziona anche mentre MTG Arena è in primo piano).
- **Preferenze persistenti (`config.json`)** multi-monitor, tooltip temporizzati e blocco maximize/fullscreen.

---

## 🚀 Avvio rapido

1. **Su MTG Arena** (una sola volta): `Impostazioni → Account → Log dettagliati (Supporto plugin)`.
2. **Scarica `ez-pick.exe`** dall'[ultima Release](https://github.com/screenuts666/ez-pick/releases/latest) e avvialo (oppure attiva **`AUTO-ARENA`** in alto a destra).

### Da sorgente & Sviluppo
```bash
# Avvia da Python (3.11+)
python ez_pick.py

# Esegui la suite di test automatici
python -m unittest discover -s tests -v

# Compila dist\ez-pick.exe in ambiente virtuale .venv
build_exe.bat
```

Per il workflow Git (branch `main`/`develop`, Conventional Commits e rilascio automatico via GitHub Actions), vedi [CONTRIBUTING.md](CONTRIBUTING.md).
