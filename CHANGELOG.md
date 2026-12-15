# Changelog

## [0.8.0](https://github.com/jmcvetta/projected-releases-action/compare/v0.7.1...v0.8.0) (2026-12-15)


### Features

* **infra:** configure shared release App 4861873 ([#102](https://github.com/jmcvetta/projected-releases-action/issues/102)) ([ad750b5](https://github.com/jmcvetta/projected-releases-action/commit/ad750b5aa45e5e9cc2d8be51fa72702e1b0ee6f4))
* prune merged branches during wt sync ([#133](https://github.com/jmcvetta/projected-releases-action/issues/133)) ([75b766d](https://github.com/jmcvetta/projected-releases-action/commit/75b766d0bc5ce62d5d84d18a8704b73b077841e8))


### Bug Fixes

* **git-sync:** match Daily Driver wt sync ([#157](https://github.com/jmcvetta/projected-releases-action/issues/157)) ([a2c7454](https://github.com/jmcvetta/projected-releases-action/commit/a2c7454bc463b3ddf15c465130e4bd4b4acad66c))

## [0.7.1](https://github.com/jmcvetta/release-please-projected-releases-action/compare/v0.7.0...v0.7.1) (2026-09-09)


### Bug Fixes

* retry a GraphQL page GitHub could not finish ([#77](https://github.com/jmcvetta/release-please-projected-releases-action/issues/77)) ([c7224bd](https://github.com/jmcvetta/release-please-projected-releases-action/commit/c7224bdcae7fa45fa2f82591c8f68b1c15b88ffd))

## [0.7.0](https://github.com/jmcvetta/release-please-projected-releases-action/compare/v0.6.1...v0.7.0) (2026-09-07)


### Features

* stop reading the config and manifest from a stale checkout ([#72](https://github.com/jmcvetta/release-please-projected-releases-action/issues/72)) ([c720e39](https://github.com/jmcvetta/release-please-projected-releases-action/commit/c720e39990690521ce060351e88d193faa10d24b))

## [0.6.1](https://github.com/jmcvetta/release-please-projected-releases-action/compare/v0.6.0...v0.6.1) (2026-09-07)


### Performance Improvements

* read the releases and tags once per projection ([#70](https://github.com/jmcvetta/release-please-projected-releases-action/issues/70)) ([b5e20ff](https://github.com/jmcvetta/release-please-projected-releases-action/commit/b5e20fffcf5c6533e271409f068ae6577eaf694b))
* serve every question about the history from one walk ([#69](https://github.com/jmcvetta/release-please-projected-releases-action/issues/69)) ([ce89f4e](https://github.com/jmcvetta/release-please-projected-releases-action/commit/ce89f4eb90c22c7ee5f5077b34a38d00e72de4d8))
* start the independent API reads together ([#68](https://github.com/jmcvetta/release-please-projected-releases-action/issues/68)) ([0535156](https://github.com/jmcvetta/release-please-projected-releases-action/commit/0535156d14d1b4d0318f3b576fe98b39193b86e5))

## [0.6.0](https://github.com/jmcvetta/release-please-projected-releases-action/compare/v0.5.0...v0.6.0) (2026-09-06)


### Features

* project merge-commit and rebase repositories, not only squash ([#62](https://github.com/jmcvetta/release-please-projected-releases-action/issues/62)) ([e73e3af](https://github.com/jmcvetta/release-please-projected-releases-action/commit/e73e3af0225bf27167a5e85df8f2b87730bdf6cd))

## [0.5.0](https://github.com/jmcvetta/release-please-projected-releases-action/compare/v0.4.0...v0.5.0) (2026-09-06)


### Features

* check the plain-mode inputs against the release workflow ([#61](https://github.com/jmcvetta/release-please-projected-releases-action/issues/61)) ([3aae640](https://github.com/jmcvetta/release-please-projected-releases-action/commit/3aae640e5fa6358b1b0ec1de2da8406759634715))

## [0.4.0](https://github.com/jmcvetta/release-please-projected-releases-action/compare/v0.3.1...v0.4.0) (2026-09-05)


### Features

* complete the plain-mode inputs and warn on a mode mismatch ([#59](https://github.com/jmcvetta/release-please-projected-releases-action/issues/59)) ([e38774d](https://github.com/jmcvetta/release-please-projected-releases-action/commit/e38774d765f57aa1e1d52c875d0bd3a975af108c))

## [0.3.1](https://github.com/jmcvetta/release-please-projected-releases-action/compare/v0.3.0...v0.3.1) (2026-09-04)


### Performance Improvements

* read the history once and take commit file lists from git ([#57](https://github.com/jmcvetta/release-please-projected-releases-action/issues/57)) ([a6f571f](https://github.com/jmcvetta/release-please-projected-releases-action/commit/a6f571fb86f657b34e58667cf7df007b162cfa06))

## [0.3.0](https://github.com/jmcvetta/release-please-projected-releases-action/compare/v0.2.3...v0.3.0) (2026-09-04)


### Features

* warn when a component has no release boundary ([#55](https://github.com/jmcvetta/release-please-projected-releases-action/issues/55)) ([3a794e2](https://github.com/jmcvetta/release-please-projected-releases-action/commit/3a794e29a4fedf437dd95af798e60205244b3433))

## [0.2.3](https://github.com/jmcvetta/release-please-projected-releases-action/compare/v0.2.2...v0.2.3) (2026-09-04)


### Bug Fixes

* drop the table, and the release-please tutorial, when nothing releases ([#41](https://github.com/jmcvetta/release-please-projected-releases-action/issues/41)) ([8628620](https://github.com/jmcvetta/release-please-projected-releases-action/commit/862862060fad87e5718a1113b1e90f89d9c1d19a))
* shorten action description below the Marketplace limit ([#45](https://github.com/jmcvetta/release-please-projected-releases-action/issues/45)) ([11477b2](https://github.com/jmcvetta/release-please-projected-releases-action/commit/11477b23af8fb4466e770e6db4a97cc3d01878a7))

## [0.2.2](https://github.com/jmcvetta/release-please-projected-releases-action/compare/v0.2.1...v0.2.2) (2026-09-04)


### Bug Fixes

* table only the packages a pull request affects ([#35](https://github.com/jmcvetta/release-please-projected-releases-action/issues/35)) ([ff24d76](https://github.com/jmcvetta/release-please-projected-releases-action/commit/ff24d7682e1cdc3d02157c9f73f9225aaebe122a))

## [0.2.1](https://github.com/jmcvetta/release-please-projected-releases-action/compare/v0.2.0...v0.2.1) (2026-09-04)


### Bug Fixes

* drop undesired references  ([#32](https://github.com/jmcvetta/release-please-projected-releases-action/issues/32)) ([e925fe8](https://github.com/jmcvetta/release-please-projected-releases-action/commit/e925fe8040c58222bb27c5222f5ed600ece8c2cb))

## [0.2.0](https://github.com/jmcvetta/release-please-projected-releases-action/compare/v0.1.0...v0.2.0) (2026-09-03)


### Features

* show the projected versions and tags in one uncollapsed table ([#15](https://github.com/jmcvetta/release-please-projected-releases-action/issues/15)) ([d5d9e1e](https://github.com/jmcvetta/release-please-projected-releases-action/commit/d5d9e1efdf7ab9a05fdbfcb0425e0781dcca6492))


### Bug Fixes

* say what release-please says, and show only what a row cannot ([#17](https://github.com/jmcvetta/release-please-projected-releases-action/issues/17)) ([ddd5533](https://github.com/jmcvetta/release-please-projected-releases-action/commit/ddd5533f3a506b0e432ff697816740de2c579b25))

## 0.1.0 (2026-09-03)


### Features

* comment on a pull request with the version each package will release when it merges ([#1](https://github.com/jmcvetta/release-please-projected-releases-action/issues/1)) ([cd3ef99](https://github.com/jmcvetta/release-please-projected-releases-action/commit/cd3ef9963c899e458f9fdad6a19518e1356c7aac))


### Continuous Integration

* manage this repository's GitHub settings as OpenTofu ([#12](https://github.com/jmcvetta/release-please-projected-releases-action/issues/12)) ([e7776a8](https://github.com/jmcvetta/release-please-projected-releases-action/commit/e7776a8420b9d3f665bb7d067afb85a14b0a9362))
