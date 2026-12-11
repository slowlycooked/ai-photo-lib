# UI V2.1 Accessibility Report

## Automated Evidence

Mocked Playwright + axe suite: **9/9 passed**, including Photo, Search, People, Tags, and Cleanup scans.

The existing axe rule set covers serious and critical issues while explicitly disabling `color-contrast`. That earlier scope limitation remains; this round did not silently convert it into a full contrast pass.

## Current Status

- Keyboard paths exercised by E2E: gallery open/select, Inspector Esc, search detail, People review navigation and confirm, Cleanup boundaries.
- PhotoGrid remains one interactive control per tile with a separate native checkbox in selection mode.
- Dialog now provides modal role, labelled title, described description, Escape close, and initial close-button focus.
- DataTable and FormField use semantic table/label/description relationships.

## Remaining Gate

Restore `color-contrast` in `apps/web/e2e/axe-scan.spec.ts`, then validate Light, Dark, and System themes at desktop widths 1024, 1440, 1920, and 2560. Any deliberate low-contrast divider needs an accessibility exception record; it must not be disabled globally.

Full contrast and three-theme screenshot verification remain **NOT RUN** in this round.
