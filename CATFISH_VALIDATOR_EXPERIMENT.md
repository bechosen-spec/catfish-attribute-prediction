# Three-class catfish validator experiment

Date: 2026-10-18

Version: `0.1.0-experimental`

Release status: **failed — not integrated**

## Outcome

A real MobileNetV2 three-class model was trained and evaluated. It did not meet
the release criteria defined in `config/validator_training_v0.1.0.json`, so the
Streamlit application and its existing ImageNet safety gate remain unchanged.
The experimental artifact is retained for reproducibility and is explicitly
marked not approved.

## Dataset audit

The owner archive was copied into the ignored training-data area and verified:

- Archive SHA-256: `3e18726954aadb28f444c980f41900484ab97b222ee7f4037bf8b2da30da16a9`.
- 357/357 image files decoded successfully.
- Original folders: 106 fingerling, 147 juvenile, 104 adult images.
- 117 owner fish IDs were preserved as capture groups.
- Two exact owner duplicates were removed, leaving 355 catfish images: 106
  fingerling, 146 juvenile, and 103 adult.
- 343/355 retained catfish files have transparency. Eleven more are
  white-background cut-outs; only one is a natural scene. This is a major
  domain limitation and motivated background compositing.
- The collection was supplied by the project owner, but the exact catfish taxon,
  original collection protocol, and broader redistribution terms are not
  documented. The archive is therefore kept out of Git.

Five exact duplicates were removed in total (two catfish and three
Fish4Knowledge frames). A conservative dHash scan at Hamming distance <= 4
identified five candidate pairs from different groups. Four were inside the
training split. One spanned validation and test; visual inspection found
different fish, but the predeclared zero-candidate release check remains failed
instead of treating this subjective review as proof.

### Negative sources

`other_fish` uses five manually labelled Fish4Knowledge species: Abudefduf
vaigiensis, Canthigaster valentini, Pomacentrus moluccensis, Zebrasoma scopas,
and Lutjanus fulvus. The publisher documents 722 images in 135 trajectories for
these packages. At most three frames per trajectory were sampled, then exact
duplicates were removed, producing 273 images. Trajectory IDs are split as
groups. Publisher masks were used to composite fish foregrounds onto backgrounds
from the same split. Fish4Knowledge permits copying, use, modification, and
distribution when its copyright notice and source acknowledgement are retained.

`non_fish` uses 171 Open Images V7 validation images with an explicit
human-verification row for Fish (`/m/0ch_cf`) at confidence 0. Every selected
image metadata row records CC BY 2.0. Source URL, author, title, and licence are
retained in the ignored manifest. Machine-only labels and unidentified fish were
not used as verified negatives.

Sources:

- Fish4Knowledge recognition data and licence:
  https://groups.inf.ed.ac.uk/vision/DATASETS/FISH4KNOWLEDGE/WEBSITE/GROUNDTRUTH/RECOG/
- Open Images V7 download and annotation documentation:
  https://storage.googleapis.com/openimages/web/download_v7.html
- Open Images licence description:
  https://storage.googleapis.com/openimages/web/factsfigures_v7.html

These sources are legally documented, but they do not resemble typical Nigerian
farm-upload conditions well enough for deployment. In particular, this version
does not contain verified tilapia/carp farm photographs, empty ponds, nets,
feeders, buckets, or other representative aquaculture scenes in adequate numbers.

## Grouped split

Seed: `20261018`. No fish ID or Fish4Knowledge trajectory crosses a split.
Non-fish images each have a unique source-image group.

| Split | Catfish | Other fish | Non-fish |
|---|---:|---:|---:|
| Train source images | 249 | 196 | 119 |
| Validation source images | 51 | 40 | 26 |
| Held-out test source images | 55 | 37 | 26 |

To prevent the model learning alpha/background style, both fish classes were
placed on Open Images backgrounds drawn only from their own split. Training fish
received two deterministic composite variants; validation and test received one.
The materialized training counts were 498/392/119. The materialized data and
source manifests remain under git-ignored `data/training/`.

## Model and training

- Backbone: ImageNet-pretrained MobileNetV2, selected over EfficientNetB0 for
  its smaller CPU footprint and compatibility with the already verified local
  Keras checkpoint.
- Head: global average pooling, dropout 0.30, three-unit softmax.
- Input: 224x224 RGB; MobileNetV2 preprocessing is embedded in the model.
- Training augmentation: horizontal flip, small rotation, zoom, and contrast.
- Imbalance handling: inverse-frequency class weights.
- Frozen-head phase: up to 12 epochs, Adam `1e-3`, early stopping/checkpointing.
- Fine-tuning phase: final 20 backbone layers considered trainable while batch
  normalization stays frozen; up to 6 epochs, Adam `1e-5`.
- Selected phase: fine-tuned checkpoint (validation loss 0.4926 versus 0.5165).
- Catfish acceptance threshold: 0.95, selected only on validation data by
  maximizing macro F1 among thresholds meeting the validation false-acceptance
  limits. The test split was loaded only afterward.

## Held-out evaluation

Confusion matrix (rows are actual; columns are predicted; order is catfish,
other_fish, non_fish):

```text
[[26,  7, 22],
 [ 0, 32,  5],
 [ 1,  2, 23]]
```

| Class | Precision | Recall | F1 | Support |
|---|---:|---:|---:|---:|
| catfish | 0.9630 | 0.4727 | 0.6341 | 55 |
| other_fish | 0.7805 | 0.8649 | 0.8205 | 37 |
| non_fish | 0.4600 | 0.8846 | 0.6053 | 26 |

- Accuracy: 0.6864.
- Macro F1: 0.6866.
- Catfish false-rejection rate: 0.5273.
- Other-fish false-acceptance rate: 0.0000.
- Non-fish false-acceptance rate: 0.0385.
- CPU inference (single 224x224 image, 50 samples): median 190.9 ms, p95 196.3 ms.

On the same test material, the existing ImageNet binary validator accepted only
16.36% of catfish and falsely accepted 24.32% of other fish and 11.54% of
non-fish. This confirms the need for a dedicated model but does not make the new
one deployable.

## Release decision

| Predeclared criterion | Required | Observed | Result |
|---|---:|---:|---|
| Macro F1 | >= 0.85 | 0.6866 | Fail |
| Catfish recall | >= 0.90 | 0.4727 | Fail |
| Other-fish false acceptance | <= 0.05 | 0.0000 | Pass |
| Non-fish false acceptance | <= 0.02 | 0.0385 | Fail |
| Median CPU inference | <= 250 ms | 190.9 ms | Pass |
| Held-out images per class | >= 50 | minimum 26 | Fail |
| Independent representative farm set | required | unavailable | Fail |
| Cross-split near-duplicate candidates | 0 | 1 conservative candidate | Fail |

Integration is therefore intentionally absent. No configuration flag points to
this artifact, no production message or prediction flow changed, and no silent
fallback was introduced.

## Artifacts and verification

- Model: `artifacts/catfish_validator/v0.1.0-experimental/model.keras`
- Model SHA-256: `90635b19a285b38a0a7725f7bfcaf8768af3d7a730c152cf0389c239cf595dd9`
- Metrics: `artifacts/catfish_validator/v0.1.0-experimental/evaluation.json`
- Per-image output: `artifacts/catfish_validator/v0.1.0-experimental/test_predictions.csv`
- Training logs: `training_log.csv` and `fine_tune_log.csv` in the same directory.
- Automated suite: 75 passed, one environment warning, zero failures.
- Actual model execution: both the experimental model and existing ImageNet
  validator ran against all 118 held-out materialized test images.
- Application end-to-end attribute inference: not claimed or run with the new
  validator because release failed and integration was not authorized by the gate.

Reproduction order:

```bash
.venv/bin/python scripts/fetch_validator_sources.py --catfish-archive "/path/to/catfish_dataset.zip"
.venv/bin/python scripts/prepare_validator_dataset.py --download-open-images
.venv/bin/python scripts/materialize_validator_dataset.py
.venv/bin/python scripts/train_validator.py
.venv/bin/pytest -q
```

## Required data for a release candidate

Collect consented, licence-documented, group-labelled photographs from the real
upload workflow, with at least 50 untouched test groups per class after training
and validation are separated. Include:

1. Multiple catfish species, sizes, orientations, lighting conditions, devices,
   farms, ponds, tanks, hands/containers, partial occlusion, and low-clutter and
   busy scenes. Record fish/session/farm group IDs and exact taxon where known.
2. Verified tilapia, carp, and other locally plausible non-catfish species in
   the same ponds, tanks, containers, and camera conditions. Expert-confirm the
   species or at minimum confirm that each fish is not a catfish.
3. Empty ponds/tanks, water glare, nets, buckets, feed, aerators, vegetation,
   people, livestock/pets, seafood, and everyday objects captured through the
   same upload path.
4. Written provenance, consent, licence/reuse terms, capture date/session, and
   duplicate/near-duplicate grouping for every acquisition batch.
5. A sealed, never-augmented test set from different fish and capture sessions;
   ideally different farms/devices from training. Do not tune thresholds or
   preprocessing after opening it without creating a new test set/version.
