# Homebrew formula template

`Formula/blinder.rb` is a template, not a published tap.

1. Download `SHA256SUMS.txt` from the GitHub Release you intend to ship.
2. Replace the placeholder `sha256` values with the digest of each
   `blinder-<version>-<platform>.tar.gz`.
3. Leave the linux-arm64 stanza in place. If that tarball is not on the
   release, `brew fetch` fails with a missing artifact instead of silently
   installing another platform.

Do not invent checksums. The all-zero placeholders are markers, not real
package hashes.

The shell installer (`scripts/install_blinder.sh`) is the path that can
run before a tap exists. It reads `BLINDER_RELEASE_BASE` (default GitHub
Releases download URL) and refuses to continue when the tarball or its
`.sha256` file is missing.
