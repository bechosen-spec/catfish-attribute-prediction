# Catfish recognition candidate assessment

Assessment date: 2026-10-18

## Release decision

Do **not** replace or loosen the production validator yet. No candidate was
integrated and no model was trained during this assessment.

The repository has three catfish-named sample images, but it has no source
provenance, independent species labels, other-fish examples, non-fish farm
examples, or capture-group metadata. That is not enough to train a recognizer
or measure false acceptance and false rejection on a representative held-out
set. Promoting a model on this evidence would turn an unverified demo into a
production claim.

The existing InceptionV3 attribute model and its RGB, bilinear 224 × 224,
`/255` preprocessing path remain unchanged. The existing MobileNetV2 validator
also remains unchanged. Preview rendering is now decoded separately and cannot
alter model input.

## Current pipeline and reproduced baseline

The production path is:

1. Decode only JPEG/PNG uploads of at most 10 MB.
2. Reject corrupt, undersized, extremely bright/dark, low-contrast, or blurry
   images.
3. Run an ImageNet MobileNetV2 screen and classify the result as accepted,
   uncertain, or rejected.
4. Run attribute inference only after validation accepts the upload.

MobileNetV2 is a conservative generic-fish screen, not a catfish recognizer.
ImageNet-1K has no `catfish`, `Clarias`, or `Siluriformes` class. A local run on
the current checkout produced:

| Asset | Defensible label | Result | Top ImageNet label | Observed warm/inference time |
|---|---|---|---|---:|
| `adult_sample.png` | filename says adult; species unverified | uncertain | kite | 1,551.3 ms, including first model use |
| `juvenile_sample.png` | filename says juvenile; species unverified | uncertain | ground beetle | 108.7 ms |
| `fingerling_sample.png` | filename says fingerling; species unverified | rejected for excessive brightness | not run | 4.3 ms |

These are diagnostic observations, not accuracy measurements. With no
defensible ground truth, there are no valid TP/FP/TN/FN counts, precision,
recall, F1, or confusion matrix to report.

## Candidate evaluation

| Candidate | Evidence | Deployment fit | Decision |
|---|---|---|---|
| COCO-pretrained Ultralytics YOLO | COCO's 80 detection classes contain no fish class | Cannot establish fish or catfish presence without custom training; AGPL/enterprise licensing also needs a product decision | Reject as an off-the-shelf validator |
| Fishial YOLOv26 fish detector | Official project provides a pretrained fish detector under MIT; detector-specific accuracy was not published in the inspected README | Relevant first stage, but its detector archive is about 120 MB compressed and has not been tested on this app's farm images or hosting target | Evaluate offline after data collection |
| Fishial DINOv2/ViT classifier | Official labels include several *Clarias* taxa; project reports 93.22% aggregate accuracy across 866 classes | Promising taxonomy coverage, but that aggregate is not independent catfish-farm evidence; classifier archive is about 352 MB compressed, excluding runtime | Evaluate offline after data collection |
| Fishial hosted API | Fish-specific service exists | Would send user images to an external service and add credentials, availability, latency, privacy, and retention concerns | Do not silently integrate |
| Existing MobileNetV2 gate | Already local, bounded, and conservative | Poor label match for catfish, but behavior and resource cost are already known | Keep until a validated replacement exists |

The two Fishial archives are roughly 450 MB compressed together, before the
PyTorch/Ultralytics runtime. The current app environment does not include that
runtime. Storage, cold-start time, peak memory, and CPU latency therefore need
measurement on the actual deployment tier before this can be a viable local
replacement.

## Dataset assessment

| Source | Useful evidence | Limitations and licence handling |
|---|---|---|
| Repository samples | Three UI test inputs | No provenance, verified taxon, negatives, grouping, or licence record; QA only |
| Fishial | Species labels include *Clarias*; per-photo licensing is exposed | Export only photos whose individual licences permit the intended use; retain attribution and source records |
| Fish4Knowledge | 27,370 verified fish images, 23 clusters, and trajectory IDs useful for grouped splitting | Tropical underwater domain, no catfish/non-fish coverage; auxiliary fish data only |
| The Nature Conservancy Fishnet Open Images | About 57,000 added images and 150,000 boxes with camera/sequence/frame metadata; CC BY-SA 4.0 | Fishing-vessel monitoring domain, not a catfish-farm test set |
| ICCV 2023 FishNet | 94,532 images, 17,357 species, and manually verified boxes | Dataset reuse rights were not clear enough on the inspected project page; do not ingest until clarified |
| iNaturalist licensed observation images | Can supply exact taxa and retains observation/photo licence metadata | Use official bulk datasets rather than scraping; filter photo licences and preserve attribution; still lacks farm negatives |

The similarly named ICCV FishNet benchmark and The Nature Conservancy Fishnet
Open Images collection are separate datasets and must not be conflated.

## Required collection and provenance

Before training, define the exact production taxa and collect consented or
compatibly licensed images for:

- catfish across fingerling, juvenile, and adult stages, farms, cameras,
  lighting, poses, partial occlusion, hands, nets, tanks, and backgrounds;
- visually confusable local aquaculture fish;
- non-fish farm scenes such as water-only tanks, feed, tools, hands, insects,
  birds, packaging, and ordinary objects;
- hard image-quality cases: blur, glare, darkness, empty scenes, and corrupt
  files.

Every image manifest row must contain an immutable SHA-256 hash, source URL or
owner consent reference, licence, attribution, taxon label, labeler/verifier,
farm or source group, capture session, fish/batch ID when known, date, and split.
Record removals and label changes instead of silently replacing files.

Deduplicate exact hashes and review perceptual near-duplicates before splitting.
Keep every image from the same owner, farm, capture session, video sequence,
and individual fish or batch in one split. Lock a final test set containing
farms, cameras, backgrounds, and lighting not used for training or threshold
selection.

## Evaluation and release gate

The recommended architecture remains independent of attribute inference:

1. Keep the current safe file decoder and image-quality checks.
2. Detect fish and crop the detected region.
3. Classify `target catfish`, `other fish`, and `non-fish`.
4. Choose accept/reject/uncertain thresholds on the validation split only.
5. Compare the frozen candidate and current validator on the identical locked
   test manifest.

Before implementation, the product owner must approve numeric risk targets for
catfish recall, other-fish false acceptance, and non-fish false acceptance.
The final report must include class/support counts, TP/FP/TN/FN, confusion
matrix, precision, recall, F1, threshold curves, quality-gate interactions,
CPU latency distribution, peak memory, package/model size, and cold start on
the deployment tier. Do not use the test set to choose a threshold.

Only after those gates pass should the candidate be added behind a disabled
feature flag, with model version and raw scores recorded. Until then, user
messages must continue to describe the current result as generic fish screening
and must not claim verified catfish recognition.

## Primary sources

- [Ultralytics COCO dataset and class list](https://docs.ultralytics.com/datasets/detect/coco/)
- [Ultralytics licence options](https://docs.ultralytics.com/)
- [Fishial Fish Identification repository](https://github.com/Wye-Foundation/Fishial-Fish-Identification)
- [Fishial model labels](https://github.com/Wye-Foundation/Fishial-Fish-Identification/blob/main/labels.json)
- [Fishial photo copyright guidance](https://docs.fishial.ai/home/photocopyrights)
- [Fishial API reference](https://docs.fishial.ai/api/api_reference)
- [Fish4Knowledge recognition ground truth](https://groups.inf.ed.ac.uk/vision/DATASETS/FISH4KNOWLEDGE/WEBSITE/GROUNDTRUTH/RECOG/)
- [The Nature Conservancy Fishnet Open Images download](https://www.fishnet.ai/download)
- [ICCV 2023 FishNet project](https://fishnet-2023.github.io/)
- [ICCV 2023 FishNet paper](https://openaccess.thecvf.com/content/ICCV2023/papers/Khan_FishNet_A_Large-scale_Dataset_and_Benchmark_for_Fish_Recognition_Detection_ICCV_2023_paper.pdf)
- [iNaturalist developer datasets and licence guidance](https://www.inaturalist.org/pages/developers)
- [iNaturalist licensed image download guidance](https://help.inaturalist.org/en/support/solutions/articles/151000223300-how-i-download-inaturalist-photos-to-use-for-research-)
