<!--
Copyright (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

### Added

- Repository scans report compatible vendor guidance formats and source-linked suggestions.
  `dokimi rules refresh` proposes updates to the bundled vendor evidence for human review.

### Fixed

- Keep vendor guidance recognition, harness attribution and all-instructions scans consistent, including
  Junie rule files and Devin/Windsurf global rules. Keep standard skill checks unless a vendor explicitly overrides them.
