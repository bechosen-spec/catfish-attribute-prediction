# Client-testing deployment requirements

This repository's client-testing configuration uses local SQLite only. It is not a production deployment plan.

Before release, provision:

1. Python 3.9–3.12, TensorFlow 2.16, and dependencies from `requirements.txt`.
2. No `CATFISH_DATABASE_URL` secret. Remove it from Streamlit Cloud Secrets if previously configured.
3. The complete verified `artifacts/efficientnetb0_multitask` bundle, supplied
   through Git LFS or an authorized persistent store. Set `CATFISH_ARTIFACT_DIR`
   when it is stored outside the repository. The required files are:

   ```text
   model.keras
   class_names.json
   biometric_scalers.json
   preprocessing.json
   manifest.json
   ```
4. Internet egress on first inference so the verified MobileNetV2 and ImageNet
   class-index assets can be acquired from the official Keras/TensorFlow URLs.
   Alternatively, pre-stage their verified copies and set:

   ```bash
   CATFISH_MOBILENET_WEIGHTS_PATH=/secure/models/mobilenet_v2_weights_tf_dim_ordering_tf_kernels_1.0_224.h5
   CATFISH_IMAGENET_CLASS_INDEX_PATH=/secure/models/imagenet_class_index.json
   ```

5. A secret `CATFISH_ADMIN_INITIAL_PASSWORD`, used once with `python scripts/init_admin.py` in the same local data directory as the app.

The default database is `data/catfish.db` and retained images are in `data/private_images`; both are ignored by Git. Streamlit Community Cloud local disk is ephemeral, so accounts, administrator setup, experiments, and retained images can be lost on restart, redeploy, or instance move. Use only disposable test data. The host must allow sufficient memory for TensorFlow and the approximately 40 MB EfficientNetB0 model. Validate every deployed bundle against the SHA-256 values in `manifest.json`.

## Runtime compatibility

The Python 3.12 deployment uses the exact Streamlit/Starlette/Uvicorn/AnyIO/
WebSocket versions in `requirements.txt`. Do not relax those pins without
retesting `/`, the bundled JavaScript assets, and `/favicon.png` with gzip
enabled. Streamlit 1.60.0 with Starlette 1.10.0 produces an invalid ASGI
response sequence while serving the favicon; Starlette 1.4.1 is the tested
compatible release.

`artifacts/catfish_validator/v0.1.0-experimental/model.keras` is preserved as
an experimental training output through Git LFS. It is not used by active
inference. Production validation continues to use the checksum-verified
MobileNetV2 ImageNet gate in `src/image_validator.py`, while attribute
prediction uses `artifacts/efficientnetb0_multitask/model.keras`.
