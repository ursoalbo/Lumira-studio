#!/bin/sh
# Rebuilds the three lock files. Any one system can do it for all of them. Needs uv.
# Triton is left out: PyTorch would use it, and it needs a C compiler on every computer.
set -e
cd "$(dirname "$0")"
lock() { uv pip compile "$1.in" --python-version 3.13 --python-platform "$2" --only-binary :all: --generate-hashes --emit-index-url --no-annotate --no-emit-package triton -q -o "$1.lock" $3; }
cuda="--index pytorch=https://download.pytorch.org/whl/cu130 --index-strategy unsafe-best-match"
rocm="--index pytorch=https://download.pytorch.org/whl/rocm7.2 --index-strategy unsafe-best-match"
xpu="--index pytorch=https://download.pytorch.org/whl/xpu --index-strategy unsafe-best-match"
lock linux-x64 x86_64-manylinux_2_28 "$cuda"
lock linux-x64-rocm x86_64-manylinux_2_28 "$rocm"
lock linux-x64-xpu x86_64-manylinux_2_28 "$xpu"
lock windows-x64 x86_64-pc-windows-msvc "$cuda"
MACOSX_DEPLOYMENT_TARGET=14.0 lock macos-arm64 aarch64-apple-darwin ""
