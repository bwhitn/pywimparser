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

## Integrity

The tracked fixture SHA-256 values are:

```text
39ac998bc30a4a88e69e739365979c2478f8a0e9e063ad726c4e3e78a6a62512  sample.wim
22fda18b902001977c644959fed8eafa494e52a4be1b152d2a901f280d700a94  sample_xpress.wim
7dc85027ccd0e99f4d5db5052b5902c96c79eb582ed129db596a23e5e7ab306a  sample_lzx.wim
18786ebe570775b86a1f9c717db6bdc25d1b7d7f5025a37e233ab32806d2739e  sample_lzms.wim
```

Regenerate compressed fixtures only from the synthetic payload in `sample.wim`
with the documented `wimcapture` modes. Record the wimlib version and update
these hashes whenever fixture bytes change.
