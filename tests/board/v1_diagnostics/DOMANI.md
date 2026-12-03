<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright (c) 2025-2026 Rocco Martino -->
# Domani, 26/11/2026: prima sessione sulla Zybo Z7-20

Guida passo passo: prima la parte fisica (tua), poi i comandi che lancio io.
I dettagli tecnici sono in `docs/board-lab.md`; le diagnostiche in `README.md`.

## Cosa ho visto oggi (25/11)

- **La scheda collegata oggi non è la Zybo.** Il JTAG mostra un cavo
  «Digilent Basys3 210183BEA1F2A» con un solo dispositivo, una Artix-7
  `xc7a35t` (idcode `0362d093`): è una **Basys3**. La seriale (FTDI
  210183BEA1F2, interfaccia 1 = `/dev/ttyUSB1`) è rimasta muta per 9 secondi,
  anche dopo l'unico «a capo» inviato: normale, la Basys3 non ha un
  processore. Non ho programmato, resettato né scritto nulla.
- Dopo l'uso di `hw_server`, `/dev/ttyUSB0` (canale JTAG dell'FTDI) sparisce:
  è il comportamento normale dei driver Xilinx; la seriale (`ttyUSB1`, oppure
  `/dev/serial/by-id/…-if01-port0`) non ne risente.

## Cosa serve

Zybo Z7-20, microSD da almeno 4 GB con lettore, cavo micro-USB, cavo
Ethernet, possibilmente l'alimentatore 5 V della Zybo (con Linux e la logica
programmabile attiva la sola USB può non bastare).

## Parte tua, in ordine

1. **Basys3**: scollegala dal PC. Se preferisci lasciarla, dopo il passo 9
   leggi il seriale della Zybo con `scripts/board/board_jtag_program --list` e
   scrivilo in `scripts/board/board.env.local` come
   `BOARD_UART_SERIAL="<seriale FTDI>"`.

2. **microSD (sul PC, distruttivo per la scheda scelta).** Inserisci la microSD
   nel lettore e individua il dispositivo (la riga che compare dopo
   l'inserimento, di solito `/dev/sdb` o `/dev/mmcblk0`, con `RM=1` o `TRAN=usb`):
   ```sh
   lsblk -o NAME,SIZE,MODEL,TRAN,RM,MOUNTPOINT
   udisksctl unmount -b /dev/sdX1    # solo se Ubuntu ha montato da sé le partizioni della scheda (una per ciascuna)
   sudo scripts/board/sd_card_prepare.sh --device /dev/sdX          # prova a secco: non scrive nulla
   sudo scripts/board/sd_card_prepare.sh --device /dev/sdX --yes    # CANCELLA /dev/sdX: chiede di riscriverne il nome
   ```
   Lo script rifiuta i dischi di sistema (anche dietro LVM/LUKS o swap), gli
   NVMe, i dischi non rimovibili, quelli oltre 128 GB e le schede con una
   partizione montata (non smonta nulla da sé: se lo segnala, smontala tu). Crea la partizione FAT32 (`BOOT.BIN`, `boot.scr`,
   `image.ub`) e la ext4 con il rootfs, e verifica le copie.

3. **Jumper della Zybo** (scheda spenta): `JP5` (modalità di avvio) su **SD**;
   `JP6` (alimentazione) su **WALL** se usi l'alimentatore, su **USB** altrimenti.

4. **Cavi**: microSD nello slot sotto la scheda; micro-USB **PROG/UART** al PC;
   Ethernet dalla Zybo:
   - opzione A (consigliata): direttamente alla porta `enp44s0` del PC;
   - opzione B: al router di casa (stessa rete del Wi-Fi, 192.168.1.0/24).

5. **Solo opzione A, una volta sola (modifica la rete del PC).** La porta è
   già scritta in `scripts/board/board.env.local` (file locale, fuori da git):
   `BOARD_NET_IF="enp44s0"`.
   ```sh
   scripts/board/host_net_shared.sh            # mostra i comandi, non cambia nulla
   scripts/board/host_net_shared.sh --apply    # crea e attiva la connessione "zybo-lab"
   ```
   Il PC diventa 10.42.0.1 e dà l'indirizzo alla scheda via DHCP. La priorità
   100 serve a battere il profilo Ethernet «Briar» già presente, che altrimenti
   potrebbe attivarsi sulla stessa porta. Se `nmcli` risponde «Not authorized»,
   ripeti con `sudo`.

6. **Console e accensione:** apri `scripts/board/board_console` (registra tutto
   in `scripts/board/logs/`), poi accendi la Zybo con l'interruttore POWER.
   In circa 20 secondi devono comparire i messaggi del kernel e
   `ZYNQ_HDC_HW_ACCL_V2 login:`. Il LED DONE acceso indica la logica programmata.

7. **Primo login:** utente `petalinux`. Il sistema chiede subito una password
   nuova (due volte): sceglila e annotala in un posto sicuro.

8. **Sudo senza password** (serve a me per lanciare le diagnostiche come root;
   accettabile su una scheda di laboratorio), sempre nella console:
   ```sh
   echo 'petalinux ALL=(ALL) NOPASSWD: ALL' | sudo tee /etc/sudoers.d/90-lab-nopasswd
   sudo chmod 0440 /etc/sudoers.d/90-lab-nopasswd
   sudo -n true && echo sudo-ok
   ip -4 addr show eth0        # opzione A: 10.42.0.x
   ```
   Esci dalla console con `Ctrl-]` (la sessione sulla scheda resta aperta, va bene).

9. **Chiave ssh** (sul PC):
   ```sh
   scripts/board/board_ssh_setup --generate          # crea ~/.ssh/zybo_lab_ed25519
   scripts/board/board_discover --scan --write       # trova l'IP e lo salva in board.env.local
   scripts/board/board_ssh_setup --install-ssh       # chiede la password di petalinux una volta
   scripts/board/board_ssh_setup --check             # login con chiave e sudo -n: entrambi ok
   ```
   Opzione B: `board_discover --scan --iface wlp0s20f3 --write`, oppure
   `board_discover --uart --write` (chiede l'IP alla scheda dalla console).
   Senza rete, la chiave si installa anche dalla seriale:
   `scripts/board/board_ssh_setup --install-uart`.

10. Dimmi «via»: da qui in poi lavoro io.

## Cosa lancio io, dopo il tuo via

1. `scripts/board/board_jtag_program --list` — sola lettura: conferma che sul
   cavo c'è una `xc7z020` (catena `arm_dap` + `xc7z020`) e ne legge il seriale.
2. `scripts/board/board_ssh_setup --check` e
   `scripts/board/board_run --raw 'cat /sys/class/fpga_manager/fpga0/state; uname -a; readlink /sys/bus/platform/devices/40400000.dma/driver'`
   — sola lettura: stato della logica programmabile e del driver DMA del kernel.
3. `tests/board/v1_diagnostics/collect.sh` — compila con la toolchain Vitis,
   copia sulla scheda, esegue le otto diagnostiche come root e riporta i
   risultati in `tests/board/v1_diagnostics/results/<data UTC>/`
   (`results.jsonl`, `summary.txt`, log). Tocca solo i registri
   dell'acceleratore, il DMA, il GPIO di reset, i buffer DDR riservati e legge i
   registri di clock dell'SLCR. Dura circa un minuto. Ogni diagnostica lascia
   l'acceleratore fuori reset e a riposo.
4. Analisi: per ogni ipotesi (a…h) verdetto, numeri osservati e confronto con
   le previsioni ricavate dall'RTL; poi decidiamo cosa portare nel ramo `v2`.

Nessuna programmazione della FPGA è prevista: il bitstream V9 è già nel
`BOOT.BIN`. `board_fpga_load` e `board_jtag_program --yes` servono più avanti
(v2, o recupero) e li userò solo se me lo chiedi.

## Se qualcosa va storto

| sintomo | causa probabile | cosa fare |
|---|---|---|
| console muta | porta sbagliata, scheda spenta, c'è ancora la Basys3 | `python3 scripts/board/board_uart.py ports`; controlla interruttore e JP6 (`board_uart.py state` ascolta soltanto; `--newline` invia un «a capo», che interrompe il conto alla rovescia di U-Boot) |
| compare `Zynq>` | U-Boot non trova il boot su SD | JP5 su SD? microSD inserita bene? rifai il passo 2 |
| si ferma dopo il kernel o riavvia | alimentazione USB insufficiente | alimentatore 5 V e JP6 su WALL |
| nessun IP su eth0 | cavo, connessione `zybo-lab` non attiva | `scripts/board/host_net_shared.sh --status`; `nmcli connection up zybo-lab` |
| ssh: «REMOTE HOST IDENTIFICATION HAS CHANGED» | microSD riscritta: nuova chiave della scheda | `rm scripts/board/.state/known_hosts` |
| `sudo: a password is required` | manca il passo 8 | rifai il passo 8 |
| scheda bloccata durante una diagnostica (console ferma) | accesso AXI appeso | spegni e riaccendi: è l'unico rimedio |
