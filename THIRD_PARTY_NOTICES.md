# Third-Party Notices

## hls.js 1.5.17

- **Upstream:** https://github.com/video-dev/hls.js
- **Version tag:** https://github.com/video-dev/hls.js/releases/tag/v1.5.17
- **Vendored file:** `hls.min.js`
- **Exact artifact URL:** https://cdn.jsdelivr.net/npm/hls.js@1.5.17/dist/hls.min.js
- **Verified:** 2026-11-30
- **Upstream artifact size:** 413,952 bytes
- **Upstream artifact SHA-256:** `484054E8CD03D3F6D1781FB7F402BDC318D8A4C527F933A95C624E27CC9A9470`
- **Vendored file size:** 413,916 bytes
- **Vendored SHA-256:** `EB7794F2634EDF8002D4DCA419FFD84698166B285AA57A983E0602E921F76C96`
- **Local modifications:** Only the final source-map comment is removed because the map is not distributed. Executable library bytes are unchanged.
- **License:** Apache License 2.0; see `licenses/hls.js.LICENSE` and `licenses/Apache-2.0.txt`.
- **Upstream license evidence:** https://cdn.jsdelivr.net/gh/video-dev/hls.js@v1.5.17/LICENSE

The hls.js notice identifies Dailymotion copyright (2017), and Brightcove copyright (2013–2015) for the listed video.js-derived implementations.

## Build tooling

PyInstaller is a build tool and is not original VIP Stream Resolver code. Its license is included in the installed PyInstaller distribution. The pinned build requirement is recorded in `requirements-build.txt`; the Python runtime and bundled support files retain their upstream licenses.

## External endpoints

`parsers.json` and the application source identify public third-party resolver endpoints. The constants used for the current resolver protocol are protocol configuration, not project-user credentials. Endpoint names are descriptive references; they do not transfer rights to external content, brands, or services.

## Project assets

`app.ico`, `app.png`, `assets/icon-source.jpg` and the application interface are project assets supplied for **zhiye** and maintained by **[@yangyi-student](https://github.com/yangyi-student)**, covered by the root MIT License. `tools/make_icons.py` regenerates the icon files from the source artwork. Screenshots are retained outside the source release until regenerated with the current UI and sanitized example data.
