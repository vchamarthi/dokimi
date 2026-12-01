<!--
Copyright (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

### Fixed

- **A tiny non-zero mean score in the repo report no longer reads as zero** — `summarize` rounded
  a mean score such as `1e-12` to `0.0`, and the report printed it as if nothing had scored. It
  now keeps the value non-zero and fits it in the result column.
