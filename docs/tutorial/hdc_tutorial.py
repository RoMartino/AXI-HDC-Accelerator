#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""
Tutorial: come si usa l'acceleratore HDC (v2) dalla Zybo Z7-20.

Si esegue SULLA SCHEDA, come root (serve /dev/mem), con il solo Python 3 di base:

    scp hdc_tutorial.py zybo-lab:/tmp/ && ssh zybo-lab python3 /tmp/hdc_tutorial.py

Cosa fa, un passo alla volta (ogni passo stampa che cosa sta per fare e perche):

    1  Parlare con l'acceleratore: identita', versione, configurazione, STATUS
    2  Il protocollo di un'istruzione (scrivi operandi, scrivi INSTR, aspetta, controlla)
    3  Caricare e leggere ipervettori con il DMA (MEMLD e MEMSTR)
    4  BIND      legare due ipervettori (XOR)
    5  BUNDLE + CLIP   sommare ipervettori e prendere la maggioranza
    6  PERM      ruotare un ipervettore
    7  SIM       distanza di Hamming fra due ipervettori
    8  SEARCH    trovare la classe piu' vicina
    9  Un mini classificatore completo (addestramento + test)
   10  Che cosa succede se si sbaglia: le eccezioni
   11  Quanti cicli costa ogni istruzione

Ogni risultato dell'acceleratore e' confrontato con un calcolo fatto in Python puro
("modello di riferimento"): se i due coincidono, vedi "OK".

Idee chiave dell'HDC (Binary Spatter Codes) che servono per leggere lo script:
  * un IPERVETTORE e' una stringa di D bit (D = migliaia), spesso casuale;
  * BIND  = XOR bit a bit: lega due concetti. E' il proprio inverso: (a^b)^b == a;
  * BUNDLE= somma bit a bit in contatori; CLIP = maggioranza: il bit vale 1 se il contatore
            supera meta' dei vettori sommati. Il risultato e' simile a tutti gli addendi;
  * PERM  = rotazione ciclica: serve a codificare l'ordine/la posizione;
  * SIM   = distanza di Hamming (quanti bit differiscono): piccola = vettori simili;
  * SEARCH= fra tante classi, quella con distanza minima.
"""
import fcntl
import mmap
import os
import random
import struct
import sys
import time

# ----------------------------------------------------------------------------------------------
# Indirizzi fisici (vedi docs/register-map.md e il block design della Zybo)
# ----------------------------------------------------------------------------------------------
ACCEL_BASE = 0x40000000   # registri AXI4-Lite dell'acceleratore
DMA_BASE = 0x40400000     # AXI DMA (Xilinx) che sposta i dati fra la DDR e l'acceleratore
GPIO_BASE = 0x41200000    # AXI GPIO: bit 0 = 1 -> acceleratore e FIFO fuori dal reset
BUF_PHYS = 0x30000000     # buffer in DDR per il DMA: zona RISERVATA dal device tree
                          # (reserved-memory 0x30000000-0x37FFFFFF), il kernel non la tocca
BUF_SIZE = 0x100000       # 1 MiB: meta' per MEMLD, meta' per MEMSTR
LOCK_PATH = "/run/lock/hdc-accelerator.lock"   # lo stesso lock della libreria C++ (sw/)

# Offset dei registri dell'acceleratore (byte)
HVSIZE, RS1, RS2, RD, INSTR = 0x00, 0x08, 0x0C, 0x10, 0x14
HVCLASS, RSIZE, WSIZE = 0x18, 0x20, 0x24
PERF = {"BUNDLE": 0x34, "BIND": 0x38, "SIM": 0x3C, "CLIP": 0x40, "PERM": 0x44, "SEARCH": 0x48}
ID, VERSION, CONFIG, STATUS, CONTROL = 0x4C, 0x50, 0x54, 0x58, 0x5C
EXC_CODE, SEARCH_DIST, SEARCH_IDX, EXC_INFO = 0x60, 0x64, 0x68, 0x6C

# Codici istruzione: un solo bit per istruzione
OP = {"BIND": 0x01, "BUNDLE": 0x02, "CLIP": 0x04, "PERM": 0x08, "SIM": 0x10, "SEARCH": 0x20,
      "MEMLD": 0x40, "MEMSTR": 0x80}

# Bit di STATUS
BUSY, DONE, ERROR, OVERFLOW, REJECTED = 0x01, 0x02, 0x04, 0x08, 0x10
STATUS_W1C = 0x1E          # scrivere 1 su un flag lo cancella (write-one-to-clear)
SOFT_RESET, PERF_CLEAR = 0x1, 0x8

EXC_NAMES = {0x0002: "ILLEGAL_INSTRUCTION", 0x0100: "ILLEGAL_VECTOR_SIZE",
             0x0101: "ILLEGAL_ADDRESS", 0x0102: "SCRATCHPAD_OVERFLOW",
             0x0103: "READ_SAME_SCRATCHPAD", 0x0104: "WRITE_SAME_SCRATCHPAD",
             0x0105: "ILLEGAL_OPERAND"}

# Registri dell'AXI DMA (modalita' "direct register")
MM2S_DMACR, MM2S_DMASR, MM2S_SA, MM2S_LENGTH = 0x00, 0x04, 0x18, 0x28
S2MM_DMACR, S2MM_DMASR, S2MM_DA, S2MM_LENGTH = 0x30, 0x34, 0x48, 0x58
DMACR_RS, DMACR_RESET, DMASR_IDLE, DMASR_ERR = 0x1, 0x4, 0x2, 0x70

M32 = 0xFFFFFFFF


def titolo(n, testo):
    print("\n" + "=" * 78)
    print("PASSO %d: %s" % (n, testo))
    print("=" * 78)


def spiega(testo):
    for riga in testo.strip("\n").split("\n"):
        print("  | " + riga.strip())


def esito(ok, cosa):
    print("  %s  %s" % ("OK   " if ok else "ERRORE", cosa))
    if not ok:
        global ERRORI
        ERRORI += 1


ERRORI = 0


# ----------------------------------------------------------------------------------------------
# Accesso ai registri: /dev/mem mappa gli indirizzi fisici nello spazio del programma
# ----------------------------------------------------------------------------------------------
class Finestra(object):
    """Una finestra su indirizzi fisici. Si legge e si scrive per parole da 32 bit."""

    def __init__(self, fd, fisico, dimensione):
        pagina = fisico & ~0xFFF
        self.scarto = fisico - pagina
        lunghezza = (self.scarto + dimensione + 0xFFF) & ~0xFFF
        self.mm = mmap.mmap(fd, lunghezza, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE,
                            offset=pagina)
        self.w = memoryview(self.mm).cast("I")

    def leggi(self, offset):
        return self.w[(self.scarto + offset) >> 2]

    def scrivi(self, offset, valore):
        self.w[(self.scarto + offset) >> 2] = valore & M32

    def scrivi_byte(self, offset, dati):          # solo per la RAM, mai per i registri
        o = self.scarto + offset
        self.mm[o:o + len(dati)] = dati

    def leggi_byte(self, offset, n):
        o = self.scarto + offset
        return bytes(self.mm[o:o + n])


class Acceleratore(object):
    def __init__(self):
        # Un solo programma alla volta deve usare l'acceleratore: prendiamo lo stesso lock (flock)
        # dei programmi C++ (hdc-selftest, hdc-train...). O_NOFOLLOW: /run/lock e' scrivibile da
        # tutti, un link simbolico messo li' non va seguito.
        self.lock = os.open(LOCK_PATH, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW,
                            0o644)
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(self.lock)
            raise RuntimeError("l'acceleratore e' in uso da un altro processo (lock %s)" % LOCK_PATH)
        fd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC)
        self.acc = Finestra(fd, ACCEL_BASE, 0x1000)
        self.dma = Finestra(fd, DMA_BASE, 0x1000)
        self.gpio = Finestra(fd, GPIO_BASE, 0x1000)
        self.buf = Finestra(fd, BUF_PHYS, BUF_SIZE)
        cfg = self.acc.leggi(CONFIG)
        self.simd = cfg & 0xFF              # parole da 32 bit per riga
        self.n_banchi = (cfg >> 8) & 0xFF   # numero di banchi della scratchpad
        self.cb = (cfg >> 16) & 0xFF        # bit per contatore del BUNDLE
        self.aw = (cfg >> 24) & 0x3F        # un banco = 2**aw byte
        self.riga = 4 * self.simd           # byte per riga

    # -- reset ------------------------------------------------------------------------------
    def _reset_dma(self):
        self.dma.scrivi(MM2S_DMACR, DMACR_RESET)
        self.dma.scrivi(S2MM_DMACR, DMACR_RESET)
        fine = time.monotonic() + 0.2
        while self.dma.leggi(MM2S_DMACR) & DMACR_RESET:
            if time.monotonic() > fine:
                raise RuntimeError("il reset del DMA non finisce")

    def prepara(self):
        """Porta tutto in uno stato noto. L'ordine DMA -> GPIO -> DMA e' quello collaudato:
        il DMA tiene dati nel proprio buffer, che il reset GPIO non raggiunge."""
        self.gpio.scrivi(0, 1)
        time.sleep(0.001)
        self._reset_dma()
        self.gpio.scrivi(0, 0)
        time.sleep(0.0005)
        self.gpio.scrivi(0, 1)
        time.sleep(0.0005)
        self._reset_dma()
        self.acc.scrivi(CONTROL, SOFT_RESET)
        self.acc.scrivi(CONTROL, PERF_CLEAR)
        self.acc.scrivi(CONTROL, 0)
        self.acc.scrivi(STATUS, STATUS_W1C)

    # -- indirizzi della scratchpad ---------------------------------------------------------
    def indirizzo(self, banco, offset=0):
        """Un indirizzo della scratchpad = (banco << AW) | offset. Ogni banco ha una sola
        porta di lettura: le DUE SORGENTI di un'istruzione devono stare in banchi diversi."""
        return (banco << self.aw) | offset

    # -- il protocollo di un'istruzione -----------------------------------------------------
    def aspetta(self, timeout=1.0):
        """Aspetta che STATUS.busy torni 0. Restituisce STATUS."""
        w = self.acc.w
        i = STATUS >> 2
        fine = time.monotonic() + timeout
        while True:
            for _ in range(64):
                st = w[i]
                if not st & BUSY:
                    return st
            if time.monotonic() > fine:
                raise RuntimeError("l'acceleratore e' rimasto occupato")

    def esegui(self, codice, **operandi):
        """Esegue UNA istruzione con il protocollo v2.

        1. aspetta che l'acceleratore sia libero;
        2. cancella i flag di STATUS (scrivendo 1 sui flag che vogliamo guardare);
        3. scrive gli operandi (solo quelli che servono all'istruzione);
        4. scrive il codice in INSTR: l'istruzione parte;
        5. aspetta che busy torni 0: ora done=1 (successo) o error=1 (eccezione);
        6. se c'e' un errore, legge EXC_CODE ed EXC_INFO PRIMA di cancellare error.
        """
        self.aspetta()
        self.acc.scrivi(STATUS, STATUS_W1C)
        for nome, valore in operandi.items():
            self.acc.scrivi({"hvsize": HVSIZE, "rs1": RS1, "rs2": RS2, "rd": RD,
                             "hvclass": HVCLASS, "rsize": RSIZE, "wsize": WSIZE}[nome], valore)
        nome_op = [k for k, v in OP.items() if v == codice]
        perf = PERF.get(nome_op[0]) if nome_op else None
        c0 = self.acc.leggi(perf) if perf else 0
        self.acc.scrivi(INSTR, codice)
        st = self.aspetta()
        r = {"status": st, "done": bool(st & DONE), "error": bool(st & ERROR),
             "overflow": bool(st & OVERFLOW), "rejected": bool(st & REJECTED)}
        r["exc_code"] = self.acc.leggi(EXC_CODE)
        r["exc_info"] = self.acc.leggi(EXC_INFO)
        r["cicli"] = (self.acc.leggi(perf) - c0) & M32 if perf else None
        return r

    # -- dati: MEMLD (DDR -> scratchpad) e MEMSTR (scratchpad -> DDR) -------------------------
    def carica(self, indirizzo, dati):
        """MEMLD: copia 'dati' (bytes) dalla DDR alla scratchpad. L'ordine e': prima si dice
        all'acceleratore di ricevere (MEMLD), poi si avvia il DMA che spedisce i dati."""
        n = len(dati)
        self.buf.scrivi_byte(0, dati)
        self.aspetta()
        self.acc.scrivi(STATUS, STATUS_W1C)
        self.acc.scrivi(WSIZE, n)
        self.acc.scrivi(RS1, indirizzo)
        self.acc.scrivi(INSTR, OP["MEMLD"])
        self.dma.scrivi(MM2S_DMACR, DMACR_RS)
        self.dma.scrivi(MM2S_SA, BUF_PHYS)
        self.dma.scrivi(MM2S_LENGTH, n)
        self._aspetta_dma(MM2S_DMASR)
        st = self.aspetta()
        if st & ERROR:
            raise RuntimeError("MEMLD: errore 0x%x" % self.acc.leggi(EXC_CODE))

    def leggi(self, indirizzo, n):
        """MEMSTR: copia n byte dalla scratchpad alla DDR. Qui l'ordine e' l'opposto: prima si
        arma il DMA che riceve (S2MM), poi si da' l'istruzione MEMSTR."""
        meta = BUF_SIZE // 2
        self.buf.scrivi_byte(meta, b"\xef\xbe\xad\xde" * (n // 4))   # segnale "non scritto"
        self.aspetta()
        self.acc.scrivi(STATUS, STATUS_W1C)
        self.dma.scrivi(S2MM_DMACR, DMACR_RS)
        self.dma.scrivi(S2MM_DA, BUF_PHYS + meta)
        self.dma.scrivi(S2MM_LENGTH, n)
        self.acc.scrivi(RSIZE, n)
        self.acc.scrivi(RS1, indirizzo)
        self.acc.scrivi(INSTR, OP["MEMSTR"])
        self._aspetta_dma(S2MM_DMASR)
        st = self.aspetta()
        if st & ERROR:
            raise RuntimeError("MEMSTR: errore 0x%x" % self.acc.leggi(EXC_CODE))
        return self.buf.leggi_byte(meta, n)

    def parola(self, indirizzo):
        """La prima parola da 32 bit all'indirizzo dato. MEMSTR legge sempre RIGHE intere
        (multipli di 4*SIMD byte): per un solo numero (distanza, indice) si legge una riga
        e si guarda la prima parola."""
        return struct.unpack("<I", self.leggi(indirizzo, self.riga)[:4])[0]

    def _aspetta_dma(self, sr):
        fine = time.monotonic() + 1.0
        while True:
            v = self.dma.leggi(sr)
            if v & (DMASR_IDLE | DMASR_ERR):
                if v & DMASR_ERR:
                    raise RuntimeError("errore del DMA (DMASR=0x%x)" % v)
                return
            if time.monotonic() > fine:
                raise RuntimeError("il DMA non finisce")


# ----------------------------------------------------------------------------------------------
# Modello di riferimento in Python puro: un ipervettore e' un intero di D bit.
# Il bit i dell'intero e' la dimensione i; i byte in memoria sono l'intero in little-endian.
# ----------------------------------------------------------------------------------------------
def a_byte(x, d):
    return x.to_bytes(d // 8, "little")


def da_byte(b):
    return int.from_bytes(b, "little")


def casuale(d, rng):
    return rng.getrandbits(d)


def popcount(x):
    return bin(x).count("1")


def rif_bind(a, b):
    return a ^ b


def rif_contatori(d, cb, ipervettori):
    """Somma bit a bit: contatori[i] = quanti ipervettori hanno il bit i a 1 (modulo 2**cb)."""
    c = [0] * d
    for hv in ipervettori:
        for i in range(d):
            c[i] = (c[i] + ((hv >> i) & 1)) & ((1 << cb) - 1)
    return c


def impacchetta(contatori, cb):
    """I contatori stanno in memoria uno dopo l'altro, cb bit ciascuno (little-endian)."""
    x = 0
    for i, v in enumerate(contatori):
        x |= v << (i * cb)
    return x.to_bytes(len(contatori) * cb // 8, "little")


def spacchetta(dati, cb, d):
    x = int.from_bytes(dati, "little")
    m = (1 << cb) - 1
    return [(x >> (i * cb)) & m for i in range(d)]


def rif_clip(contatori, n):
    """Maggioranza: il bit e' 1 se il contatore supera n // 2."""
    x = 0
    for i, v in enumerate(contatori):
        if v > n // 2:
            x |= 1 << i
    return x


def rif_perm(hv, k, d, bit_per_riga):
    """Rotazione ciclica di k RIGHE (la granularita' e' la riga, 32*SIMD bit)."""
    r = d // bit_per_riga
    s = (k % r) * bit_per_riga
    return ((hv << s) | (hv >> (d - s))) & ((1 << d) - 1)


def rif_search(query, classi):
    dist = [popcount(query ^ c) for c in classi]
    migliore = min(range(len(classi)), key=lambda i: (dist[i], i))   # a pari merito vince il primo
    return migliore, dist[migliore]


def rumore(hv, d, quanti, rng):
    """Rovescia 'quanti' bit a caso: simula un campione "rumoroso" della stessa classe."""
    for i in rng.sample(range(d), quanti):
        hv ^= 1 << i
    return hv


# ----------------------------------------------------------------------------------------------
def main():
    rng = random.Random(2026)
    h = Acceleratore()
    print("Tutorial dell'acceleratore HDC v2 (Zybo Z7-20)")

    # ======================================================================================
    titolo(1, "Parlare con l'acceleratore")
    spiega("""
    L'acceleratore si controlla scrivendo e leggendo REGISTRI a indirizzi fissi (qui da
    0x40000000). Con /dev/mem il programma li vede come una memoria qualsiasi.
    Prima cosa: chiedergli chi e' (ID), che versione e' e come e' stato configurato (CONFIG).
    """)
    h.prepara()
    ident = h.acc.leggi(ID)
    ver = h.acc.leggi(VERSION)
    print("  ID       = 0x%08X  (ASCII: %r)" % (ident, struct.pack(">I", ident).decode()))
    print("  VERSION  = %d.%d.%d" % (ver >> 16, (ver >> 8) & 0xFF, ver & 0xFF))
    print("  CONFIG   = 0x%08X" % h.acc.leggi(CONFIG))
    print("    SIMD (parole per riga)  = %d  -> una riga = %d byte = %d bit" %
          (h.simd, h.riga, 32 * h.simd))
    print("    banchi di scratchpad    = %d, da 2^%d = %d byte ciascuno" %
          (h.n_banchi, h.aw, 1 << h.aw))
    print("    bit per contatore (CB)  = %d" % h.cb)
    print("  STATUS   = 0x%02X  (bit0 busy, bit1 done, bit2 error, bit3 overflow, bit4 rejected)"
          % h.acc.leggi(STATUS))
    esito(ident == 0x48444341, "l'acceleratore risponde 'HDCA'")

    # Grandezze usate dal resto del tutorial
    righe = 8
    d = righe * 32 * h.simd          # dimensione dell'ipervettore in bit: 8 righe
    hv_byte = d // 8                 # HVSIZE: byte di un ipervettore
    print("\n  Useremo ipervettori di D = %d bit = %d byte = %d righe." % (d, hv_byte, righe))

    # Mappa della scratchpad usata nel tutorial (banchi diversi per le due sorgenti!)
    A = h.indirizzo(0, 0)            # banco 0: primo operando
    B = h.indirizzo(1, 0)            # banco 1: secondo operando
    R = h.indirizzo(2, 0)            # banco 2: risultato

    # ======================================================================================
    titolo(2, "Il protocollo di un'istruzione")
    spiega("""
    Ogni istruzione ha lo stesso copione:
      1) aspetta che busy = 0;   2) cancella i flag di STATUS;
      3) scrivi gli operandi (HVSIZE, RS1, RS2, RD...);   4) scrivi il codice in INSTR;
      5) aspetta busy = 0: done = 1 vuol dire "fatto", error = 1 "eccezione";
      6) se error: leggi EXC_CODE ed EXC_INFO PRIMA di cancellare il flag.
    I dati NON stanno nei registri: stanno nella SCRATCHPAD (memoria locale dell'acceleratore,
    divisa in banchi). Gli operandi RS1, RS2, RD sono indirizzi nella scratchpad.
    La funzione esegui() di questo script fa esattamente questi passi.
    """)

    # ======================================================================================
    titolo(3, "Caricare e leggere dati con il DMA")
    spiega("""
    I dati arrivano dalla DDR alla scratchpad con MEMLD, tramite il DMA, e tornano con MEMSTR.
    Scriviamo un ipervettore casuale, lo carichiamo nel banco 0 e lo rileggiamo: deve tornare
    identico.
    """)
    a = casuale(d, rng)
    h.carica(A, a_byte(a, d))
    indietro = da_byte(h.leggi(A, hv_byte))
    print("  a (prime 64 dimensioni, in esadecimale): 0x%016X" % (a & ((1 << 64) - 1)))
    esito(indietro == a, "MEMLD + MEMSTR: l'ipervettore torna identico")

    # ======================================================================================
    titolo(4, "BIND: legare due ipervettori")
    spiega("""
    BIND = XOR bit a bit: RD = RS1 XOR RS2. Serve a "legare" due concetti (per esempio una
    posizione e un valore). Il risultato e' dissimile da entrambi, ma il legame si puo' sciogliere:
    (a XOR b) XOR b = a. Le due sorgenti stanno in banchi diversi (0 e 1), il risultato nel 2.
    """)
    b = casuale(d, rng)
    h.carica(B, a_byte(b, d))
    r = h.esegui(OP["BIND"], hvsize=hv_byte, rs1=A, rs2=B, rd=R)
    print("  STATUS = 0x%02X, cicli = %d" % (r["status"], r["cicli"]))
    ris = da_byte(h.leggi(R, hv_byte))
    esito(r["done"] and ris == rif_bind(a, b), "BIND = a XOR b")
    h.carica(A, a_byte(ris, d))      # ora il banco 0 contiene a^b
    r = h.esegui(OP["BIND"], hvsize=hv_byte, rs1=A, rs2=B, rd=R)
    esito(da_byte(h.leggi(R, hv_byte)) == a, "(a XOR b) XOR b = a: il legame si scioglie")
    h.carica(A, a_byte(a, d))        # rimettiamo a nel banco 0

    # ======================================================================================
    titolo(5, "BUNDLE + CLIP: sommare e prendere la maggioranza")
    spiega("""
    BUNDLE somma un ipervettore (RS2) a un BLOCCO DI CONTATORI (RS1): ogni dimensione ha un
    contatore di %d bit, quindi il blocco occupa HVSIZE x %d = %d byte. RD e' il blocco aggiornato
    (RD = RS1: si accumula "in place"). Il blocco iniziale e' tutto zero e va caricato.
    CLIP trasforma i contatori in un ipervettore: bit = 1 se contatore > N/2, dove N e' il
    numero di ipervettori sommati (e' un SCALARE in RS2). E' il voto di maggioranza: il
    risultato e' simile a ciascuno dei tre addendi.
    """ % (h.cb, h.cb, hv_byte * h.cb))
    blocco = hv_byte * h.cb
    banco_cont = h.indirizzo(0, 0)               # i contatori stanno nel banco 0
    zero = bytes(blocco)
    h.carica(banco_cont, zero)
    tre = [casuale(d, rng) for _ in range(3)]
    for k, hv in enumerate(tre):
        h.carica(B, a_byte(hv, d))               # l'addendo nel banco 1
        r = h.esegui(OP["BUNDLE"], hvsize=hv_byte, rs1=banco_cont, rs2=B, rd=banco_cont)
        print("  BUNDLE %d: done=%s overflow=%s cicli=%d" % (k + 1, r["done"], r["overflow"],
                                                           r["cicli"]))
    cont = spacchetta(h.leggi(banco_cont, blocco), h.cb, d)
    esito(cont == rif_contatori(d, h.cb, tre), "i contatori coincidono con la somma in Python")
    print("  primi 8 contatori: %s   (ognuno e' fra 0 e 3: quanti addendi hanno quel bit a 1)"
          % cont[:8])
    r = h.esegui(OP["CLIP"], hvsize=hv_byte, rs1=banco_cont, rs2=3, rd=R)   # N = 3
    maggioranza = da_byte(h.leggi(R, hv_byte))
    esito(r["done"] and maggioranza == rif_clip(cont, 3), "CLIP = bit di maggioranza (contatore > 1)")
    for k, hv in enumerate(tre):
        print("  distanza dal vettore %d: %d bit su %d  (un vettore casuale starebbe a ~%d)" %
              (k + 1, popcount(maggioranza ^ hv), d, d // 2))
    spiega("""
    Il bundle e' "simile" ai tre addendi (distanza ~ D/4) e "dissimile" da un altro vettore
    casuale (distanza ~ D/2). E' questa la proprieta' che fa funzionare i classificatori HDC.
    """)

    # ======================================================================================
    titolo(6, "PERM: ruotare un ipervettore")
    spiega("""
    PERM ruota ciclicamente l'ipervettore di k RIGHE (qui una riga = %d bit); k e' uno scalare
    in RS2 e viene preso modulo il numero di righe. Si usa per codificare l'ordine: ruotare di
    k posti "marca" la posizione k. La rotazione non cambia le distanze fra vettori.
    PERM non puo' lavorare "in place": RD deve essere diverso da RS1.
    """ % (32 * h.simd))
    h.carica(A, a_byte(a, d))
    for k in (1, 3, righe + 2):
        r = h.esegui(OP["PERM"], hvsize=hv_byte, rs1=A, rs2=k, rd=R)
        ris = da_byte(h.leggi(R, hv_byte))
        esito(r["done"] and ris == rif_perm(a, k, d, 32 * h.simd),
              "PERM k=%d (modulo %d righe = %d)" % (k, righe, k % righe))

    # ======================================================================================
    titolo(7, "SIM: distanza di Hamming")
    spiega("""
    SIM conta i bit diversi fra RS1 e RS2 e scrive il numero nella PRIMA parola di RD
    (per rileggerla bisogna comunque leggere una riga intera: MEMSTR lavora a righe).
    Piccola = simili, ~D/2 = non correlati.
    """)
    h.carica(A, a_byte(a, d))
    h.carica(B, a_byte(rumore(a, d, 100, rng), d))      # a con 100 bit rovesciati
    r = h.esegui(OP["SIM"], hvsize=hv_byte, rs1=A, rs2=B, rd=R)
    dist = h.parola(R)
    print("  a contro a-con-100-bit-rovesciati: distanza = %d" % dist)
    esito(dist == 100, "esattamente 100")
    h.carica(B, a_byte(casuale(d, rng), d))
    r = h.esegui(OP["SIM"], hvsize=hv_byte, rs1=A, rs2=B, rd=R)
    dist = h.parola(R)
    print("  a contro un vettore casuale:        distanza = %d  (attesa ~%d)" % (dist, d // 2))

    # ======================================================================================
    titolo(8, "SEARCH: la classe piu' vicina")
    spiega("""
    SEARCH confronta il vettore RS1 (la "query") con HVCLASS classi, messe una dopo l'altra
    a partire da RS2 (ognuna HVSIZE byte). Scrive in RD l'INDICE della classe a distanza minima;
    la distanza e l'indice si leggono anche dai registri SEARCH_DIST e SEARCH_IDX. A pari
    distanza vince la prima classe.
    """)
    n_classi = 5
    classi = [casuale(d, rng) for _ in range(n_classi)]
    h.carica(B, b"".join(a_byte(c, d) for c in classi))        # le 5 classi nel banco 1
    vero = 3
    query = rumore(classi[vero], d, d // 8, rng)               # classe 3 con il 12% di rumore
    h.carica(A, a_byte(query, d))
    r = h.esegui(OP["SEARCH"], hvsize=hv_byte, hvclass=n_classi, rs1=A, rs2=B, rd=R)
    indice = h.parola(R)
    atteso = rif_search(query, classi)
    print("  query = classe %d con %d bit rumorosi" % (vero, d // 8))
    print("  SEARCH risponde: classe %d (registri: SEARCH_IDX=%d, SEARCH_DIST=%d)" %
          (indice, h.acc.leggi(SEARCH_IDX), h.acc.leggi(SEARCH_DIST)))
    esito((indice, h.acc.leggi(SEARCH_DIST)) == atteso, "coincide con il calcolo in Python %s" %
          (atteso,))

    # ======================================================================================
    titolo(9, "Un mini classificatore completo")
    spiega("""
    Mettiamo insieme tutto. Tre classi; ognuna ha un "centro" casuale. Un campione di una classe
    e' il suo centro con un po' di rumore.
      ADDESTRAMENTO: per ogni classe, BUNDLE di 9 campioni + CLIP  ->  prototipo della classe.
      TEST: per ogni nuovo campione, SEARCH fra i 3 prototipi  ->  classe predetta.
    E' lo stesso schema dei classificatori HDC su biosegnali, in piccolo.
    """)
    n_cl, n_train, n_test, p_rumore = 3, 9, 30, d // 6
    centri = [casuale(d, rng) for _ in range(n_cl)]
    prototipi = []
    for c in range(n_cl):
        h.carica(banco_cont, zero)
        for _ in range(n_train):
            h.carica(B, a_byte(rumore(centri[c], d, p_rumore, rng), d))
            h.esegui(OP["BUNDLE"], hvsize=hv_byte, rs1=banco_cont, rs2=B, rd=banco_cont)
        r = h.esegui(OP["CLIP"], hvsize=hv_byte, rs1=banco_cont, rs2=n_train, rd=R)
        prototipi.append(da_byte(h.leggi(R, hv_byte)))
        print("  prototipo %d addestrato (distanza dal centro vero: %d bit)" %
              (c, popcount(prototipi[c] ^ centri[c])))
    h.carica(B, b"".join(a_byte(p, d) for p in prototipi))     # i prototipi nel banco 1
    giuste = 0
    accordo = True
    for t in range(n_test):
        vera = t % n_cl
        camp = rumore(centri[vera], d, p_rumore, rng)
        h.carica(A, a_byte(camp, d))
        h.esegui(OP["SEARCH"], hvsize=hv_byte, hvclass=n_cl, rs1=A, rs2=B, rd=R)
        pred = h.parola(R)
        accordo = accordo and (pred == rif_search(camp, prototipi)[0])
        giuste += pred == vera
    print("  accuratezza sul test: %d/%d = %.1f %%" % (giuste, n_test, 100.0 * giuste / n_test))
    esito(accordo, "ogni predizione coincide con quella del modello in Python")

    # ======================================================================================
    titolo(10, "Che cosa succede se si sbaglia: le eccezioni")
    spiega("""
    L'acceleratore controlla gli operandi PRIMA di eseguire. Se qualcosa non va, l'istruzione
    non parte: error = 1, EXC_CODE dice quale controllo e' fallito, EXC_INFO quale istruzione
    e quale operando. Poi l'acceleratore e' di nuovo libero (non serve un reset).
    Attenzione: leggi EXC_CODE ed EXC_INFO PRIMA di cancellare error; cancellarlo li azzera.
    """)
    casi = [
        ("istruzione che non esiste (INSTR = 0x03)", 0x03, dict(hvsize=hv_byte, rs1=A, rs2=B, rd=R)),
        ("HVSIZE non multiplo di una riga", OP["BIND"], dict(hvsize=hv_byte + 4, rs1=A, rs2=B, rd=R)),
        ("banco inesistente", OP["BIND"], dict(hvsize=hv_byte, rs1=h.indirizzo(15, 0), rs2=B, rd=R)),
        ("le due sorgenti nello stesso banco", OP["BIND"],
         dict(hvsize=hv_byte, rs1=A, rs2=h.indirizzo(0, hv_byte), rd=R)),
        ("CLIP con N troppo grande", OP["CLIP"],
         dict(hvsize=hv_byte, rs1=banco_cont, rs2=1 << h.cb, rd=R)),
        ("SEARCH con zero classi", OP["SEARCH"], dict(hvsize=hv_byte, hvclass=0, rs1=A, rs2=B, rd=R)),
    ]
    for nome, codice, ops in casi:
        r = h.esegui(codice, **ops)
        nome_exc = EXC_NAMES.get(r["exc_code"], "?")
        print("  %-42s -> error=%d EXC_CODE=0x%04X (%s) EXC_INFO=0x%04X" %
              (nome, r["error"], r["exc_code"], nome_exc, r["exc_info"]))
        esito(r["error"] and not r["done"] and r["exc_code"] != 0, "segnalato come eccezione")
    r = h.esegui(OP["BIND"], hvsize=hv_byte, rs1=A, rs2=B, rd=R)
    esito(r["done"] and not r["error"], "dopo un errore l'acceleratore accetta subito l'istruzione successiva")

    # ======================================================================================
    titolo(11, "Quanti cicli costa ogni istruzione")
    spiega("""
    I registri PERF_* contano i cicli di clock in cui l'acceleratore e' stato occupato. Con R righe
    per vettore e C classi le formule sono: BIND R+5, BUNDLE/CLIP R*CB+5, PERM R+4,
    SIM R+7, SEARCH R*C+8. Le confrontiamo con quello che la scheda misura.
    """)
    h.carica(A, a_byte(a, d))
    h.carica(B, a_byte(b, d))
    h.carica(banco_cont, zero)
    prove = [
        ("BIND", OP["BIND"], dict(hvsize=hv_byte, rs1=A, rs2=B, rd=R), righe + 5),
        ("BUNDLE", OP["BUNDLE"], dict(hvsize=hv_byte, rs1=banco_cont, rs2=B, rd=banco_cont),
         righe * h.cb + 5),
        ("CLIP", OP["CLIP"], dict(hvsize=hv_byte, rs1=banco_cont, rs2=1, rd=R), righe * h.cb + 5),
        ("PERM", OP["PERM"], dict(hvsize=hv_byte, rs1=A, rs2=1, rd=R), righe + 4),
        ("SIM", OP["SIM"], dict(hvsize=hv_byte, rs1=A, rs2=B, rd=R), righe + 7),
    ]
    for nome, codice, ops, formula in prove:
        r = h.esegui(codice, **ops)
        print("  %-7s misurati %4d cicli, formula %4d" % (nome, r["cicli"], formula))
        esito(r["cicli"] == formula, "%s: cicli = formula" % nome)
    h.carica(B, b"".join(a_byte(c, d) for c in classi[:4]))
    r = h.esegui(OP["SEARCH"], hvsize=hv_byte, hvclass=4, rs1=A, rs2=B, rd=R)
    print("  SEARCH  misurati %4d cicli, formula %4d (4 classi)" % (r["cicli"], righe * 4 + 8))
    esito(r["cicli"] == righe * 4 + 8, "SEARCH: cicli = formula")
    spiega("""
    A 100 MHz un ciclo dura 10 ns: un BIND di questo tipo dura %d cicli = %d ns.
    Provare con ipervettori piu' grandi (piu' righe) mostra che il tempo cresce linearmente.
    """ % (righe + 5, (righe + 5) * 10))

    print("\n" + "=" * 78)
    if ERRORI:
        print("FINITO con %d errori. Qualcosa non torna: rileggi i messaggi 'ERRORE'." % ERRORI)
        return 1
    print("FINITO: tutti i controlli sono OK. Ora puoi modificare lo script e provare.")
    print("Idee: cambia D (righe), il numero di classi, il rumore; prova BUNDLE con piu' addendi")
    print("e guarda STATUS.overflow quando i contatori superano 2^CB - 1.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
