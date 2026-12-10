# Measured results

`evaluation.json` is a fresh offline aggregate from the synthetic and corrupt fixtures in this distribution. It contains measured success, failure, field quality and timing per cohort. It excludes per-document rows, workstation identity, verification credentials and private workspace records. `workflow-1000.json` is the earlier isolated, synthetic upload-to-results measurement: it does not imply comparable OCR or hosted-provider throughput.

The deployed extractor was separately tested on **two** digest-pinned AT&T public samples. Both documents completed (11 pages), all seven independently labeled values or expected abstentions agreed, and all three masked fields remained unknown. This is a two-document regression check, not a customer accuracy estimate. Use the opt-in instructions in [evaluation](../evaluation/README.md) to reproduce it on the original publisher files without adding them to Git.
