# Datasets

Example datasets for the classification applications and tests of the software library.
`prepare.py` downloads the official archives from the UCI Machine Learning Repository, verifies
them, splits them with the standard protocol, normalises them and writes the CSV files read by
`hdc::Dataset`. Only the tiny Iris output is committed (`datasets/iris/`); ISOLET and UCI HAR are
generated on demand into `datasets/isolet/` and `datasets/ucihar/` (ignored by git).

```sh
python3 datasets/prepare.py              # all three datasets
python3 datasets/prepare.py iris         # one dataset
python3 datasets/prepare.py --out /tmp/data --cache /tmp/cache
```

Requirements: Python 3.8 or newer and numpy (nothing else). Downloads are cached in
`~/.cache/axi-hdc-datasets/` (override with `--cache` or `AXI_HDC_DATASET_CACHE`), outside the
repository; roughly 72 MB for the three archives. Every archive is checked against the SHA-256
recorded in [`checksums.sha256`](checksums.sha256); a mismatch aborts the run and removes the file.

## Output format

For each dataset `<name>`, `prepare.py` writes `<name>/train.csv`, `<name>/test.csv` and
`<name>/normalization.json`.

```
# features=4 classes=3
0,0.142857143,0.409090909,0.0877192982,0
2,0.6,0.363636364,0.789473684,0.708333333
```

* The first line is `# features=<n> classes=<k>`.
* Each following line is `label,f0,f1,...`: a 0-based integer label (`0 .. k-1`) and `n` decimal
  features, already scaled to `[0, 1]`. Lines end with LF.
* `normalization.json` holds the per-feature `min` and `max` used for the scaling, the list of
  constant features, the number of clipped test values, the split description and the SHA-256 of
  the source archive.

Normalisation is min-max, **estimated on the training split only** and applied to both splits.
Test values outside the training range are clipped to `[0, 1]` (their number is recorded as
`clipped_test_values`); a feature that is constant in the training split maps to 0.

The script rejects malformed input instead of guessing: wrong field counts, non-numeric, NaN or
infinite values, unknown or out-of-range labels and blank lines inside the data are errors that cite
the file and line. CRLF line endings and trailing blank lines are accepted.

## Datasets and splits

| Name | Source archive (UCI) | Features | Classes | Train rows | Test rows | Split |
|---|---|---:|---:|---:|---:|---|
| `iris` | [Iris](https://archive.ics.uci.edu/dataset/53/iris) | 4 | 3 | 120 | 30 | fixed stratified 80/20 split of `iris.data`, `numpy.random.RandomState(42)`, rows shuffled with the same generator |
| `isolet` | [ISOLET](https://archive.ics.uci.edu/dataset/54/isolet) | 617 | 26 | 6238 | 1559 | official: `isolet1+2+3+4` for training, `isolet5` for test (speaker-disjoint); labels 1..26 become 0..25 |
| `ucihar` | [Human Activity Recognition Using Smartphones](https://archive.ics.uci.edu/dataset/240/human+activity+recognition+using+smartphones) | 561 | 6 | 7352 | 2947 | official `train` / `test` (subject-disjoint); labels 1..6 become 0..5 |

The ISOLET files are in Unix `compress` (`.Z`) format; `prepare.py` decodes them with its own
small decoder, so no external tool is needed. Iris class names are mapped to 0 (setosa),
1 (versicolor), 2 (virginica). The UCI copy of `iris.data` is used as distributed (its
`iris.names` file notes two samples that differ from Fisher's original paper).

The `datasets/iris/` files were produced by `prepare.py`. A test checks their structure always and,
when the official archive is in the cache, regenerates them and compares the bytes.

## Licences and citations

The three datasets are distributed by the UCI Machine Learning Repository under the
[Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/)
licence (CC BY 4.0). The files in `datasets/iris/` are a derived work (split, rescaled, relabelled)
of the Iris data set; please attribute the original sources below when you reuse them.

* **Iris.** R. A. Fisher. *Iris* [Dataset]. UCI Machine Learning Repository.
  https://doi.org/10.24432/C56C76. Original paper: R. A. Fisher, "The use of multiple measurements in
  taxonomic problems", *Annals of Eugenics* 7(2), 179-188, 1936.
* **ISOLET.** R. Cole and M. Fanty. *ISOLET* [Dataset]. UCI Machine Learning Repository.
  https://doi.org/10.24432/C51G69. Introductory paper: R. Cole and M. Fanty, "Spoken letter
  recognition", *Advances in Neural Information Processing Systems 3*, 1991.
* **UCI HAR.** J. Reyes-Ortiz, D. Anguita, A. Ghio, L. Oneto and X. Parra. *Human Activity
  Recognition Using Smartphones* [Dataset]. UCI Machine Learning Repository.
  https://doi.org/10.24432/C54S4K. Introductory paper: D. Anguita, A. Ghio, L. Oneto, X. Parra and
  J. L. Reyes-Ortiz, "A Public Domain Dataset for Human Activity Recognition Using Smartphones",
  *21st European Symposium on Artificial Neural Networks (ESANN)*, 2013.

The archive's own README requires that publications using the HAR data acknowledge it with the
reference above.

## Tests

```sh
python3 -m pytest datasets/tests
```

The tests run offline in well under a minute: they build fake archives (including a small
`compress` encoder for the ISOLET format) and serve them through `file://` URLs.
