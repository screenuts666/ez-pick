# Changelog

Tutte le modifiche rilevanti di **ez-pick** seguono il [Semantic Versioning](https://semver.org/).

## [1.4.0] - 2026-12-15

### Added
- **🎓 Il Professore v2 — Dashboard tattica iper-dettagliata in <1ms (`🎓PROF` tab + box compatto in `MATCH`):**
  1. **Ruolo & Clock ("Who's the Beatdown?")**: rileva se sei Aggressore, Difesa, Sopravvivenza o Controllo, calcola clock in turni e mana aperto per colore di entrambi i giocatori (`UURR` vs `RR`).
  2. **Simulatore Combattimento carta-per-carta**:
     - *Sul tuo turno:* valuta ogni creatura pronta (`🟢 Attacca gratis/Imbloccabile`, `🟡 Scambio/Deathtouch/Doppio blocco`, `🔴 Tieni in difesa`) + **Letale esatto** (board + spari + pump in mano).
     - *Sul turno avversario:* legge `attackState` live e propone **ogni singolo blocco ottimale** (`🟢 Mangia gratis`, `🟡 Scambio top`, `🛡️ Chump obbligato`, `🟣 Incassa tranquillo`) con vite residue esatte.
  3. **Piano del Turno & Rilevatore Combo Live**: individua sinergie attive tra board/mano/cimitero (`Gray & Adira + non-creatura`, `Sickbay + Andoria/creatura`, `Vash + cimitero`, `Landfall`, `Beam me up` / carte giocabili dal cimitero) e ordine Main 1 → Combat → Main 2.
  4. **📡 Radar Interazioni Avversario (`TRK`)**: incrocia carte in mano + colori di mana STAPPATI dell'avversario per elencare tutti gli Instant/Flash pericolosi di Star Trek (`Captain's Tutelage`, `Perils of the Past`, `Eject the Warp Core`, `Consider the Prime Directive`, `Set Phasers to...`, `Plasma Cascade`, `Wesley Crusher`...).
  5. **🧮 Outs Nominali dal Grimorio**: mostra per nome e `%` spari letali, rimozioni e bombe rimaste nel mazzo + gara di grimorio.
  6. **🃏 Mulligan Analyzer avanzato (0–100)**: controlla numero di terre, **copertura colori effettiva** (avvisa su color-screw!) e giocate ai turni 1–2–3.

## [1.3.0] - 2026-12-14

### Added
- **🎓 Modalità Professore (`PROF` — Coach tattico live in partita <2ms)**:
  - **Mulligan Coach** (Turno 1): valuta subito la mano iniziale (terre + giocate turno 1–2) suggerendo KEEP o Mulligan.
  - **Rilevatore Letale (`🏆 HAI LETALE!`)**: calcola danni garantiti sul board (inclusi Volanti vs Volare/Reach) + spari diretti in mano (`Transporter Malfunction`, `Plasma Cascade`) rispetto alle vite avversarie.
  - **Allarme Contrattacco (`⚠️ OCCHIO AL CONTRATTACCO!`)**: ti avvisa prima di attaccare con tutti se l'avversario ha danni letali di ritorno sul board.
  - **Lettura mano avversario & Stallo**: segnala quando l'avversario ha 0 carte in mano (combat sicuro 100%), quando tenere le terre extra per bluffare, quando hai Reach contro Volare, stallo da Deathtouch/doppio blocco e gara di grimorio (mill).
- **Hotkey globale Mostra/Nascondi (`Ctrl+Shift+X` e `F9`)**: funziona da qualsiasi finestra (anche mentre giochi su MTG Arena!) senza interferire col classico `Ctrl+X` (Taglia) di Windows.

## [1.2.4] - 2026-12-14

### Fixed
- **Manabase 17 terre (regola Karsten completa):** nei mazzi bicolore garantisce ora almeno **7 fonti** al colore secondario se ha 5+ carte o 3+ drop a costo 1–2 (es. `10× Forest / 7× Swamp` invece di `11/6` con 8 carte Nere!), e almeno **8 fonti** (`9/8`) se ha doppi simboli a costo ≤ 4.

## [1.2.3] - 2026-12-14

### Added & Improved
- **Ordinamento `Mana → Colore` e `Colore → Mana`** nelle tab `MAZZO`, `POOL` e `MATCH` (salvato in `config.json`):
  - **`Mana → Colore`** (default): costo di mana sempre fisso (`1→6`) e carte raggruppate per colore (`W→U→B→R→G→Gold→Incolore`) dentro ogni costo — identico a MTG Arena!
  - **`Colore → Mana`**: raggruppa tutto per colore e poi per costo di mana (`1→6`).
- **Raggruppamento copie (`2x`, `3x`) nella tab `MAZZO`** (sia Maindeck che Sideboard) per un deckbuilding ancora più rapido.

## [1.2.2] - 2026-12-14

### Added
- **Click-to-Copy nome carta**: cliccando qualsiasi carta nelle tab `DRAFT`, `POOL`, `MAZZO` o `MATCH` il nome viene subito copiato negli appunti (`📋 Copiato negli appunti: ...`, pronto per `Ctrl+V` nella barra di ricerca di MTG Arena) oltre a mostrare il testo completo in basso.

## [1.2.1] - 2026-12-14

### Fixed & Added
- **Terre base sempre a voto `F` (1.0, badge `SKIP`)**: `ez-pick` non suggerirà mai più una Montagna/Palude/Foresta/Isola/Pianura base sopra una qualsiasi magia (le terre base sono gratis dopo il draft!).
- **Logica Counter-Pick / Hate-Draft (`🛡️ HATE` / `💎 RARA`)**: quando nella bustina restano solo carte fuori colore, ordina correttamente per minaccia/valore assoluto (bombe, rare/mitiche e rimozioni prima del filler) e segnala esplicitamente il counter-pick migliore.

## [1.2.0] - 2026-12-14

### Improved
- **Supporto nativo Mana Ibrido (`{(U/R)}`, `{(U/B)}`, ecc.)** sia in Draft sia nell'Auto-Deckbuilder (`MAZZO`): carte come `Gray and Adira, Forever Joined` o `Lore` ora vengono riconosciute come 100% giocabili in Nero-Rosso senza terre Blu e conteggiate sui simboli corretti.
- **Auto-Deckbuilder Pro da 40 carte (`build_40_card_deck`)**:
  - Valutazione *Win-Rate-First* (usa `GIH WR` + `GP WR` + `Play Rate` ignorando l'`ALSA` da draft, così non taglia più i drop a 5 fortissimi come `Cha'DIch Investigator`).
  - Bilanciamento automatico Creature/Magie (~14 creature), curva fluida, bonus rimozioni dinamico (priorità alle rimozioni efficienti CMC ≤ 3) e *diminishing returns* su duplicati di combat trick / mana dork fragili (basta 3× di trick inutili!).
  - Riconoscimento preciso delle rimozioni creatura (distinte dallo spacca-artefatti puro) e dei motori ripetibili di segnalini `+1/+1` (es. `Sickbay`).
  - Calcolo manabase 17 terre con peso extra per i drop a 1–2 e soglia minima per i doppi simboli colorati (regola Karsten, es. 9/8 invece di 10/7 con `{2}{R}{R}`).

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
