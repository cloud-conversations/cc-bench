#!/usr/bin/env bash
set -euo pipefail

REPO_URL="https://github.com/ruipeterpan/marconi.git"
COMMIT="08016617b1524e6bf6ac29b680641cc945bda7f0"
CONDA_DIR="$HOME/miniforge3"
MINIFORGE="Miniforge3-26.9.4-2-Linux-x86_64.sh"
MINIFORGE_URL="https://github.com/conda-forge/miniforge/releases/download/26.9.4-2/$MINIFORGE"
MINIFORGE_SHA256="bbaf16b3897da24c4be50315934ba74848f617b4495982841d6a0a60e0edbbdf"
TRACES_URL="https://zenodo.org/records/14970139/files/traces.tar.gz"
TRACES_MD5="9727e0dc0392fc31875111654f95ba5a"

# Download a URL to a path, or ask cc-bench to copy it there.
fetch() {
  if [ -f "$2" ]; then
    return
  fi
  if curl -fsSL --retry 3 --retry-connrefused -o "$2.part" "$1"; then
    mv "$2.part" "$2"
    return
  fi
  rm -f "$2.part"
  echo "$1 $2" > "$HOME/cc-bench-fetch"
  exit 101
}

if ! command -v git >/dev/null || ! command -v curl >/dev/null; then
  sudo apt-get -o DPkg::Lock::Timeout=600 update -q
  sudo DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 install -y -q git curl ca-certificates
fi

if [ ! -x "$CONDA_DIR/bin/conda" ]; then
  fetch "$MINIFORGE_URL" "/tmp/$MINIFORGE"
  echo "$MINIFORGE_SHA256  /tmp/$MINIFORGE" | sha256sum -c -
  bash "/tmp/$MINIFORGE" -b -p "$CONDA_DIR"
  rm "/tmp/$MINIFORGE"
  "$CONDA_DIR/bin/conda" init bash
fi
if ! grep -qF "$CONDA_DIR/condabin" "$HOME/.profile" 2>/dev/null; then
  echo "export PATH=\"$CONDA_DIR/condabin:\$PATH\"" >> "$HOME/.profile"
fi
conda="$CONDA_DIR/bin/conda"

if [ ! -d "$REPO_DIR/.git" ]; then
  git clone "$REPO_URL" "$REPO_DIR"
fi
if [ "$(git -C "$REPO_DIR" rev-parse HEAD)" != "$COMMIT" ]; then
  git -C "$REPO_DIR" -c advice.detachedHead=false checkout "$COMMIT"
fi

if ! "$conda" run -n marconi python -c 'import torch, ray, transformers' >/dev/null 2>&1; then
  if [ -d "$CONDA_DIR/envs/marconi" ]; then
    "$conda" env remove -y -n marconi
  fi
  env_file="$(mktemp --suffix=.yml)"
  grep -v -e 'pyairports==' -e '^prefix:' "$REPO_DIR/environment.yml" > "$env_file"
  "$conda" env create -q -n marconi -f "$env_file"
  rm "$env_file"
fi

if [ "$(find "$REPO_DIR/traces" -maxdepth 1 -name '*.jsonl' 2>/dev/null | wc -l)" -ne 30 ]; then
  fetch "$TRACES_URL" "$REPO_DIR/traces.tar.gz"
  echo "$TRACES_MD5  $REPO_DIR/traces.tar.gz" | md5sum -c -
  tar -xzf "$REPO_DIR/traces.tar.gz" -C "$REPO_DIR"
  rm "$REPO_DIR/traces.tar.gz"
fi

mkdir -p "$REPO_DIR/logs" "$REPO_DIR/results" "$REPO_DIR/figures/eval"

exit 0
