# Nook widget fonts

Pixelify Sans provides short display headings and numbers; JetBrains Mono handles body
copy and status text. Both unmodified variable fonts are bundled under the SIL Open
Font License 1.1 (`Pixelify-OFL.txt`, `JetBrains-OFL.txt`).

- Pixelify Sans: https://github.com/google/fonts/tree/main/ofl/pixelifysans
- JetBrains Mono: https://github.com/google/fonts/tree/main/ofl/jetbrainsmono

The optional Nothing OS-inspired, Google Material and Apple widget styles also use
Doto for dotted numerals and IBM Plex Sans/Mono as open system-font fallbacks. Their
license texts are bundled here (`OFL.txt` and `IBM-Plex-OFL.txt`).

The desktop helper registers the files with Fontconfig in its own process. No system
font installation or runtime download is required. CSS falls back to local sans and
monospace families if registration is unavailable.
