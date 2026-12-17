# Changelog

## 0.1.0 — 2026-12-13

First release candidate.

### Added

- Perceptual wallpaper colour extraction with light/dark palettes, readable ANSI
  terminal colours, selectable subtle/balanced/vibrant character, and accent choices.
- Native GNOME wallpaper, GTK theme, terminal, lock-screen, widget, spotlight, and
  optional video-wallpaper integration.
- Wayland capability detection: native wallpaper, themes, and terminal colours stay
  available while X11-only widgets and video playback are disabled clearly.
- `trpstrata doctor --json` diagnostics with redacted personal values and apply recovery.
- Staged installer updates, crash recovery, isolated install/update/uninstall smoke tests,
  and GitHub Actions coverage.

### Fixed

- Terminal foreground/cursor contrast on dark and light wallpapers.
- Palette validation and rollback after failed or interrupted applies.
- GTK dependency probes no longer hang on unreachable display variables.
- Bundled uninstall stops safely when restoration fails and preserves shared themes.
