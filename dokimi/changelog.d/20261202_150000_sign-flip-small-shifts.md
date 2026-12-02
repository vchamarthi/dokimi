<!--
Copyright (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

### Fixed

- Sign-flip intervals in repo and arms comparisons now preserve small shifts of large deltas when floating-point arithmetic would lose enough precision to change which sign patterns count.
