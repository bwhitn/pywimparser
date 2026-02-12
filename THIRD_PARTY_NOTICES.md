# Third-Party Notices

`pywimparser` itself is licensed under MIT.

This project can use `libwim` at runtime through `ctypes` (dynamic linking).

## libwim

- Project: https://wimlib.net/
- Upstream source: https://github.com/ebiggers/wimlib

Upstream licensing summary (from wimlib project documentation):
- wimlib project as a whole: GPLv3+
- `libwim` library component: dual license, GPLv3+ **or** LGPLv2.1+ when allowed
- If built with `libntfs-3g` linkage, GPL requirements apply
- If built without `ntfs-3g` (for example `./configure --without-ntfs-3g`), LGPL option for `libwim` remains available

`scripts/build_libwim.sh` in this repository intentionally builds with `--without-ntfs-3g`.

## Distribution Notes

- `pywimparser` does not bundle `libwim` by default.
- If you redistribute binaries that include or depend on `libwim`, you must satisfy `libwim`'s license obligations for your chosen build/distribution model.

This file is a technical summary, not legal advice.
