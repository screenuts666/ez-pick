# Changelog

Tutte le modifiche rilevanti di **ez-pick** seguono il [Semantic Versioning](https://semver.org/).

## [1.1.0] - 2026-12-12

### Added
- **Preferenze persistenti (`config.json`)**: salva e ripristina automaticamente posizione (supporto multi-monitor con protezione anti-fuori-schermo), dimensioni, opacità, lingua `IT/EN`, `PIN` e tab preferita.
- **Rilevatore Segnali dal Tavolo (`📡 SEGNALI TAVOLO`)**: nei Pick 4–10 del Pack 1 analizza le carte ancora presenti rispetto al loro `ALSA` su 17Lands, evidenzia i colori aperti con banner dedicato, badge `📡 OPEN` e boost strategico in Fase 2.
- **Deck Tracker completo in partita (`MATCH`)**: legge la decklist esatta da `GREMessageType_ConnectResp`, calcola le carte rimaste nel grimorio e le probabilità `%` della prossima pescata (Terra, Creatura, Rimozione, Altro) + probabilità per singola carta.
- **Tooltip temporizzati** (`550ms` time-in, `5.5s` timeout) su ogni pulsante, tab, slider e riga carta, con click-to-inspect in tutte le viste (`DRAFT`, `POOL`, `MAZZO`, `MATCH`).
- **Tasto `🧹` reset manuale** e raggruppamento permanenti identici sul campo di battaglia.

### Fixed
- Pulizia automatica dei log vecchi a fine partita (`MatchCompleted`, uscita `DuelScene`, ritorno `Home`, reset `Player.log`, chiusura `MTGA.exe`).
- Corretto il conteggio carte avversario per evitare duplicati nei cambi di zona (max copie simultanee visibili).
- Fix sfarfallio apri/chiudi: controllo processo kernel `MTGA.exe` (`CreateToolhelp32Snapshot`), debounce 6s in modalità `--auto` e mutex Win32 64-bit tipizzato.
- Disabilitato il pulsante Ingrandisci (`WS_MAXIMIZEBOX`) e il fullscreen (`F11` / zoom OS / `maxsize 540x920`).

## [1.0.0] - 2026-12-12

### Added
- Prima release completa di **ez-pick**: overlay Always-On-Top per MTG Arena, parser incrementale di `Player.log` (Quick, Premier, Pick-Two, Traditional, Omniscience), database locale MTGA (EN/IT), calibrazione 17Lands (`GIH WR` + `WR` + `Pick%` + `ALSA`), motore strategico a 4 fasi sull'intero mazzo, blocco colori 1-click, Auto-Deckbuilder da 40 carte, modalità `--auto` con Windows Startup e build standalone `ez-pick.exe`.
