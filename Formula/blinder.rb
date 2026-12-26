# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Homebrew formula *template* for the relocatable Blinder packages.
# Fill in the sha256 values from the matching GitHub Release SHA256SUMS.txt
# before publishing a tap. Placeholder checksums are intentional: this file
# must not pretend an unpublished linux-arm64 artifact already exists.
#
#   brew install --formula ./Formula/blinder.rb
#
# Until checksums are filled, `brew fetch` fails instead of installing a
# guessed tarball. linux-arm64 stays listed so the formula matches the
# first-class packaging slug; brew fails clearly if that URL 404s.

class Blinder < Formula
  desc "Headless 3D production engine for AI agents"
  homepage "https://github.com/Entropitron/blinder"
  version "2.1.0"
  license "GPL-3.0-or-later"

  on_macos do
    on_arm do
      url "https://github.com/Entropitron/blinder/releases/download/v#{version}/blinder-#{version}-macos-arm64.tar.gz"
      sha256 "0000000000000000000000000000000000000000000000000000000000000001"
    end
    on_intel do
      odie "Blinder does not ship a macos-x64 relocatable package"
    end
  end

  on_linux do
    on_intel do
      url "https://github.com/Entropitron/blinder/releases/download/v#{version}/blinder-#{version}-linux-x64.tar.gz"
      sha256 "0000000000000000000000000000000000000000000000000000000000000002"
    end
    on_arm do
      url "https://github.com/Entropitron/blinder/releases/download/v#{version}/blinder-#{version}-linux-arm64.tar.gz"
      sha256 "0000000000000000000000000000000000000000000000000000000000000003"
    end
  end

  def install
    prefix.install Dir["*"]
    bin.install_symlink prefix/"blinder" if (prefix/"blinder").exist?
  end

  def caveats
    <<~EOS
      This formula installs the relocatable tarball as-is.
      Verify a download with SHA256SUMS.txt from the same GitHub Release.
      linux-arm64 packages are available only after that artifact is published.
      The one-line installer is scripts/install_blinder.sh and honors BLINDER_RELEASE_BASE.
    EOS
  end

  test do
    assert_match "Blinder", shell_output("#{bin}/blinder --version")
  end
end
