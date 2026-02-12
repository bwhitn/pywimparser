# Fixture Notes

- `sample.wim`
  - Baseline uncompressed fixture used for metadata/list/extract tests.

- `sample_xpress.wim`
  - Captured from extracted `sample.wim` payload with `wimcapture --compress=XPRESS`.
  - Uses real XPRESS-compressed resources.
  - Used by extraction tests when native `libwim` backend is available.

- `sample_lzx.wim`
  - Captured from extracted `sample.wim` payload with `wimcapture --compress=LZX`.
  - Uses real LZX-compressed resources.
  - Used by extraction tests when native `libwim` backend is available.

- `sample_lzms.wim`
  - Captured from extracted `sample.wim` payload with `wimcapture --compress=LZMS`.
  - Uses real LZMS-compressed resources.
  - Used to validate native extraction path handling for LZMS archives.
