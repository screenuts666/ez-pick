# ⚡ ez-pick

Overlay leggero e istantaneo (<1 ms) per **Magic: The Gathering Arena** (Draft & Match), costruito in Python senza dipendenze esterne a runtime.

## Funzionalità principali
- **Lettura live di `Player.log`** (Quick Draft, Premier Draft, Pick-Two Draft, Traditional Draft, Omniscience Quick Draft e Match live).
- **Database locale MTGA** (tutte le carte con nomi EN/IT, mana, sottotipi e testi completi) + **dati live 17Lands** (`GIH WR`, `Win Rate`, `Pick%`, `ALSA`, `Play Rate`).
- **Motore Strategico sull'intero mazzo:**
  - Evolve in 4 fasi (`Resta Aperto` → `Corsia Aperta` → `Archetipo` → `Chiudi Buchi`).
  - **Segnali dal Tavolo (`📡 COLORE APERTO`)**: nei pick 4–10 del Pack 1 confronta le carte rimaste col loro `ALSA` su 17Lands per segnalarti quali colori sono aperti.
  - Calcola dinamicamente i buchi di curva (`2-drop`, `3-drop`, `stop 5+`), numero di creature, rimozioni, fixing e splash intelligenti.
  - **Barra `STRATEGIA: AUTO | W U B R G`** per forzare/bloccare con 1 click la combinazione di colori scelta.
- **Deck Tracker live in partita (`MATCH`)**: legge la tua lista da Arena, calcola in tempo reale le carte rimaste nel grimorio e le **probabilità `%` di pescare Terra / Creatura / Rimozione** (più carte viste dell'avversario e pulizia automatica a fine match).
- **Preferenze persistenti (`config.json`)**: salva posizione (anche multi-monitor), dimensioni, opacità, lingua `IT/EN` e `PIN`.
- **Auto-Deckbuilder da 40 carte (`MAZZO`)**: seleziona le 23 magie migliori + 17 terre base proporzionate ai simboli di mana + tagli sideboard.
- **Tooltip temporizzati & Avvio automatico con MTG Arena (`AUTO-ARENA`)**: l'eseguibile `ez-pick.exe --auto` parte in silenzio con Windows, **appare appena apri MTGA** e **si nasconde appena chiudi MTGA**.

## Requisito su MTG Arena
Attiva una volta sola:
`Impostazioni (ingranaggio) → Account → Log dettagliati (Supporto plugin)` *(Detailed Logs — Plugin Support)*.

## Avvio rapido
- **Eseguibile standalone:** avvia `dist\ez-pick.exe` (oppure attiva il pulsante **`AUTO-ARENA`** in alto a destra per farlo aprire automaticamente ogni volta che lanci MTG Arena).
- **Da sorgente Python:**
  ```bash
  py ez_pick.py
  ```
- **Ricompila `ez-pick.exe`:** esegui `build_exe.bat`.
