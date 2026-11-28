# Catfish validator v0.1.0-experimental

**Release status: NOT APPROVED. Do not configure the application to load this model.**

This directory contains the reproducible output of the first dedicated
three-class experiment (`catfish`, `other_fish`, `non_fish`). The model was
trained and executed, but it failed the predeclared release criteria. The
production application therefore continues to use its existing ImageNet
fish-presence safety gate.

- `model.keras`: experimental MobileNetV2 transfer-learning artifact.
- `evaluation.json`: validation-selected threshold, held-out metrics, latency,
  release criteria, pass/fail checks, and model SHA-256.
- `test_predictions.csv`: per-image held-out probabilities and decisions.
- `training_log.csv`: frozen-backbone training history.
- `fine_tune_log.csv`: final-block fine-tuning history.

The data domains are not representative of actual farm uploads: nearly all
catfish positives are segmented cut-outs, other-fish examples are tropical
underwater crops, and non-fish examples are general photographs. A new version
must be trained and independently evaluated after collecting representative
farm-scene data.
