// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2025-2026 Rocco Martino
//
// Esempio minimo della libreria hdc con l'acceleratore v2 (commenti in italiano).
//
//   hdc-example-quickstart --sim [cartella-iris]   acceleratore simulato (sul PC)
//   hdc-example-quickstart --hw  [cartella-iris]   acceleratore vero (sulla Zybo, da root)
//
// La cartella di Iris (default datasets/iris) contiene train.csv e test.csv nel formato di
// datasets/prepare.py. Il programma fa due cose:
//   1. un'istruzione a mano: carica due ipervettori nella scratchpad, li lega con BIND, rilegge
//      il risultato e lo confronta con il modello software hdc::ref;
//   2. un classificatore completo: addestra su Iris sull'acceleratore (AccelBackend) e misura
//      l'accuratezza; con il seme 20261203 deve dare 90,0 % come hdcref.
#include <iostream>
#include <memory>
#include <random>
#include <string>

#include "hdc/hdc.hpp"
#include "hdc/sim/sim_system.hpp"

int main(int argc, char** argv) {
  const bool hw = argc > 1 && std::string(argv[1]) == "--hw";
  const std::string iris = argc > 2 ? argv[2] : "datasets/iris";
  try {
    // --- Aprire l'acceleratore ------------------------------------------------------------------
    // Sulla scheda Accelerator::open() mappa i registri con /dev/mem, controlla ID, VERSION e
    // CONFIG (solo letture), poi rimette in ordine il percorso dei dati: reset del DMA, bit 0
    // della GPIO a 0 e poi a 1 (Linux lo lascia a 0, cioè con il core in reset), di nuovo reset
    // del DMA e soft reset del core. Con --sim lo stesso driver parla con un acceleratore
    // simulato (hdc::sim), che risponde come l'hardware.
    std::unique_ptr<hdc::Accelerator> acc;
    if (hw) {
      acc = std::make_unique<hdc::Accelerator>(hdc::Accelerator::open());
    } else {
      auto board = hdc::sim::SimSystem::create();  // SIMD 16, 4 banchi da 64 KiB, CB 16
      acc = std::make_unique<hdc::Accelerator>(hdc::Accelerator::attach(board->platform()));
    }
    std::cout << acc->info().to_string() << "\n";

    // --- 1. Un BIND a mano ----------------------------------------------------------------------
    // Gli operandi sono indirizzi nella scratchpad: banco << ADDR_WIDTH | offset. Le due sorgenti
    // devono stare in banchi diversi (ogni banco ha una sola porta di lettura).
    const std::uint32_t dim = 1024;  // D bit = 128 byte = 2 righe a SIMD 16
    acc->set_dimension(dim);
    const std::uint32_t aw = acc->info().addr_width;
    const hdc::SpmAddr a = hdc::SpmAddr::at(0, 0, aw), b = hdc::SpmAddr::at(1, 0, aw),
                       r = hdc::SpmAddr::at(2, 0, aw);
    std::mt19937 rng(2026);
    std::vector<std::uint32_t> wa(dim / 32), wb(dim / 32);
    for (auto& w : wa) w = static_cast<std::uint32_t>(rng());
    for (auto& w : wb) w = static_cast<std::uint32_t>(rng());
    acc->load(a, wa);  // MEMLD: dalla RAM alla scratchpad, tramite il DMA
    acc->load(b, wb);
    acc->bind(r, a, b);  // BIND: r = a XOR b (il driver aspetta STATUS e controlla gli errori)
    std::vector<std::uint32_t> wr(dim / 32);
    acc->store(r, wr);  // MEMSTR: dalla scratchpad alla RAM
    const hdc::Hypervector expected = hdc::ref::bind(hdc::Hypervector::from_words(dim, wa),
                                                     hdc::Hypervector::from_words(dim, wb));
    const bool same = hdc::Hypervector::from_words(dim, wr) == expected;
    std::cout << "BIND sull'acceleratore " << (same ? "= " : "!= ") << "hdc::ref::bind\n";

    // --- 2. Un classificatore su Iris -----------------------------------------------------------
    // Encoder: quantizzatore uniforme su [0, 1] a 10 livelli, vettori base e di livello generati
    // da Xoshiro128** con il seme (come hdcref). AccelBackend pianifica la scratchpad e manda
    // all'acceleratore BIND, BUNDLE e CLIP per codificare, BUNDLE nei contatori di classe per
    // addestrare, CLIP per i prototipi e SEARCH per predire.
    const hdc::Dataset train = hdc::Dataset::load(iris + "/train.csv");
    const hdc::Dataset test = hdc::Dataset::load(iris + "/test.csv");
    const hdc::Encoder enc = hdc::Encoder::generate(
        hdc::EncoderConfig{dim, acc->info().counter_bits, train.features(), 10, 20261203},
        hdc::Quantizer::unit(10, train.features()));
    hdc::AccelBackend backend(*acc);
    hdc::Classifier clf(enc, train.classes(), backend);
    clf.train(train);  // una sola passata, poi CLIP dei contatori di classe
    const hdc::Evaluation ev = clf.evaluate(test);
    std::cout << "Iris: accuratezza " << 100.0 * ev.accuracy() << " % (" << ev.correct << "/"
              << ev.samples << ")\n";
    return same ? 0 : 3;
  } catch (const hdc::Error& e) {
    // Ogni errore della libreria è un hdc::Error con una categoria (Errc) e un messaggio che
    // nomina i valori in gioco, per esempio il codice d'eccezione dell'hardware.
    std::cerr << "errore (" << hdc::to_string(e.code()) << "): " << e.what() << "\n";
    return 1;
  }
}
