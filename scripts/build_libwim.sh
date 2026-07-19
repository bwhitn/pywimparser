#!/usr/bin/env bash
set -euo pipefail

DEFAULT_VERSION="1.14.5"
DEFAULT_SHA256="84221a3abd5b91228f15f8e6065c335a336237b5738197b75bf419eea561a194"

VERSION="${WIMLIB_VERSION:-${DEFAULT_VERSION}}"
PREFIX="${WIMLIB_PREFIX:-$(pwd)/.vendor/wimlib}"
WORK_BASE="${WIMLIB_WORKDIR:-${TMPDIR:-/tmp}}"

case "${VERSION}" in
  *[!0-9A-Za-z._-]*)
    echo "Invalid WIMLIB_VERSION: ${VERSION}" >&2
    exit 2
    ;;
esac

if [[ -n "${WIMLIB_SHA256:-}" ]]; then
  EXPECTED_SHA256="${WIMLIB_SHA256}"
elif [[ "${VERSION}" == "${DEFAULT_VERSION}" ]]; then
  EXPECTED_SHA256="${DEFAULT_SHA256}"
else
  echo "Set WIMLIB_SHA256 when overriding WIMLIB_VERSION." >&2
  exit 2
fi

mkdir -p "${WORK_BASE}"
WORKDIR="$(mktemp -d "${WORK_BASE%/}/pywimparser-wimlib-${VERSION}.XXXXXX")"
TARBALL="${WORKDIR}/wimlib-${VERSION}.tar.gz"
SRC_DIR="${WORKDIR}/wimlib-${VERSION}"

cleanup() {
  rm -rf -- "${WORKDIR}"
}
trap cleanup EXIT

if command -v nproc >/dev/null 2>&1; then
  BUILD_JOBS="$(nproc)"
elif command -v sysctl >/dev/null 2>&1; then
  BUILD_JOBS="$(sysctl -n hw.ncpu)"
else
  BUILD_JOBS=1
fi

echo "Building wimlib ${VERSION} without ntfs-3g"
echo "Install prefix: ${PREFIX}"

curl \
  --fail \
  --location \
  --proto '=https' \
  --retry 3 \
  --show-error \
  --silent \
  --tlsv1.2 \
  "https://wimlib.net/downloads/wimlib-${VERSION}.tar.gz" \
  --output "${TARBALL}"

if command -v sha256sum >/dev/null 2>&1; then
  ACTUAL_SHA256="$(sha256sum "${TARBALL}" | awk '{print $1}')"
elif command -v shasum >/dev/null 2>&1; then
  ACTUAL_SHA256="$(shasum -a 256 "${TARBALL}" | awk '{print $1}')"
else
  echo "A SHA-256 utility (sha256sum or shasum) is required." >&2
  exit 2
fi

if [[ "${ACTUAL_SHA256}" != "${EXPECTED_SHA256}" ]]; then
  echo "SHA-256 mismatch for wimlib-${VERSION}.tar.gz" >&2
  echo "Expected: ${EXPECTED_SHA256}" >&2
  echo "Actual:   ${ACTUAL_SHA256}" >&2
  exit 1
fi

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
echo "Set:"
echo "  export PYWIMPARSER_WIMLIB_PREFIX=${PREFIX}"

for LIBWIM_PATH in \
  "${PREFIX}/lib/libwim.so" \
  "${PREFIX}/lib/libwim.dylib" \
  "${PREFIX}/bin/libwim.dll"; do
  if [[ -e "${LIBWIM_PATH}" ]]; then
    echo "Or use the platform-specific library path:"
    echo "  export PYWIMPARSER_LIBWIM=${LIBWIM_PATH}"
    break
  fi
done
