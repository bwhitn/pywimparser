#!/usr/bin/env bash
set -euo pipefail

VERSION="${WIMLIB_VERSION:-1.14.5}"
PREFIX="${WIMLIB_PREFIX:-$(pwd)/.vendor/wimlib}"
WORKDIR="${WIMLIB_WORKDIR:-/tmp/wimlib-build-${VERSION}}"
TARBALL="/tmp/wimlib-${VERSION}.tar.gz"
SRC_DIR="${WORKDIR}/wimlib-${VERSION}"

if command -v nproc >/dev/null 2>&1; then
  BUILD_JOBS="$(nproc)"
elif command -v sysctl >/dev/null 2>&1; then
  BUILD_JOBS="$(sysctl -n hw.ncpu)"
else
  BUILD_JOBS=1
fi

echo "Building wimlib ${VERSION} without ntfs-3g"
echo "Install prefix: ${PREFIX}"

rm -rf "${WORKDIR}"
mkdir -p "${WORKDIR}"

curl -L "https://wimlib.net/downloads/wimlib-${VERSION}.tar.gz" -o "${TARBALL}"
tar -xzf "${TARBALL}" -C "${WORKDIR}"

pushd "${SRC_DIR}" >/dev/null
./configure \
  --prefix="${PREFIX}" \
  --without-ntfs-3g \
  --without-fuse \
  --enable-shared \
  --disable-static
make -j"${BUILD_JOBS}"
make install
popd >/dev/null

echo "libwim built at ${PREFIX}"
echo "Set one of:"
echo "  export PYWIMPARSER_WIMLIB_PREFIX=${PREFIX}"
echo "  export PYWIMPARSER_LIBWIM=${PREFIX}/lib/libwim.so"
