# Changelog

## [0.1.5](https://github.com/m-xim/proxia/compare/proxia-v0.1.4...proxia-v0.1.5) (2026-12-25)


### Bug Fixes

* **gateway:** improve upstream stability and widen proxy pool ([7f77df1](https://github.com/m-xim/proxia/commit/7f77df1dee7fd95e322f3f8b1750944cbe00ddc1f0d3afa909b11fce7dc3addb))
* **gateway:** improve upstream stability and widen proxy pool ([9f8a594](https://github.com/m-xim/proxia/commit/9f8a59441a540e7a0d44fa5c8d6863d55a884c35bc14a128cc77fbe86467eb51))

## [0.1.4](https://github.com/m-xim/proxia/compare/proxia-v0.1.3...proxia-v0.1.4) (2026-12-25)


### Features

* **sources:** add proxy5, proxmint, maximilianfeix, advfp, and proxycheck feeds ([ad755bd](https://github.com/m-xim/proxia/commit/ad755bdcc947d598fd88ce511118731da863e7f6031f90e676f5926dc0d1cac3))
* **sources:** add UA/rate-limit middleware and 429 Retry-After cooldowns ([d24a17f](https://github.com/m-xim/proxia/commit/d24a17fb650526cd60f0042981edac1133363219aa844906a2c80d248e55f575))
* **sources:** expand proxy feeds, add 429 cooldowns, and optimize parsing ([cabaf15](https://github.com/m-xim/proxia/commit/cabaf1561c4273b0b796db586523abc0514ac01411e35eefe3188cc0e248d1f8))


### Performance Improvements

* **sources:** optimize proxy extraction with orjson/adaptix and split feeds module ([ff43782](https://github.com/m-xim/proxia/commit/ff43782c0e98b36b9df8e05e5234b75a2728209874d1f653d2fa1734e0f2098f))

## [0.1.3](https://github.com/m-xim/proxia/compare/proxia-v0.1.2...proxia-v0.1.3) (2026-12-24)


### Bug Fixes

* **gateway:** tests ([8d49ded](https://github.com/m-xim/proxia/commit/8d49ded1c14d2518ef530d2e37ced210b2dc6791baf5d4c7c509a0da3d19e47e))

## [0.1.2](https://github.com/m-xim/proxia/compare/proxia-v0.1.1...proxia-v0.1.2) (2026-12-24)


### Documentation

* document PROXIA_GATEWAY_BIND in README ([ef21651](https://github.com/m-xim/proxia/commit/ef21651da02b38e3a754d1cb2c6bebaa91a94c4a8fc68c648238070348dca15f))

## [0.1.1](https://github.com/m-xim/proxia/compare/proxia-v0.1.0...proxia-v0.1.1) (2026-12-24)


### Features

* **api:** add /v1/clash.yaml subscription endpoint ([22b4979](https://github.com/m-xim/proxia/commit/22b49798517896f239ca58e21c31ae4e0425ca9bbbded64794d32b97537dfa5d))

## [0.1.0](https://github.com/m-xim/proxia/compare/proxia-v0.1.0...proxia-v0.1.0) (2026-12-24)


### Features

* add core models, settings, pool, and utilities ([fed1e6d](https://github.com/m-xim/proxia/commit/fed1e6dd7f498da3c6def05dbaddc697f6edd3d69ae034283e6ad27981069cc5))
* add updater, DI container, and application entrypoint ([02426c6](https://github.com/m-xim/proxia/commit/02426c6200c05f19fa6bd5cd59ffe8f5831d7057873e067cdb3088239381ea56))
* **api:** add FastAPI proxy service, validation, and routes ([e799795](https://github.com/m-xim/proxia/commit/e799795133c2de14f898b4a2776d9c307c56e26816766eaf931b056ee5434134))
* **classification:** add MMDB and heuristic proxy classifier ([f97849c](https://github.com/m-xim/proxia/commit/f97849c6424f298b3e5dfa8bb8e5fed1ea90e0fcfddd3643c2adaf596ac4bcfa))
* **gateway:** add Mihomo gateway config generator and controller ([4cb153a](https://github.com/m-xim/proxia/commit/4cb153a5d03da5fdefafc06de7f3d00d481decc79f39050cfdfbf22384e40f98))
* **sources:** add proxy source adapters and feeds ([07a3b49](https://github.com/m-xim/proxia/commit/07a3b49904fa22749ed05a5757026bcf3be729ccadb9a13a167a48d22abf9e44))
* **storage:** add SQLite proxy history and pool snapshot repository ([1fe6c90](https://github.com/m-xim/proxia/commit/1fe6c90cab75467a814a76bf4f30ae2b885fff7f921f7f4ed19c2d2e5996b3cd))


### Documentation

* generate secrets with openssl in README ([f7b5a6d](https://github.com/m-xim/proxia/commit/f7b5a6d9d9f60c6f5d19813b6fcfb7f2894a385350dbf16abcddfc08387e6c3d))


### Build System

* pin uv image and ignore ca-certificates DL3008 ([80093a7](https://github.com/m-xim/proxia/commit/80093a7adf290bde66d559f04d60692478024c034e5af7c25c9922e9cf4ebc8f))


### Continuous Integration

* integrate just, hadolint, and compose validation ([4d0be8d](https://github.com/m-xim/proxia/commit/4d0be8dcc7efcd740a330029d94cfc57688a3393644107a9b85a7a7b53d4026d))
