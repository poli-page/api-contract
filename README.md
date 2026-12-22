# Poli Page API contract

`contract.json` describes the Poli Page `/v1` API as it declares itself: every route the SDKs call
and its successful answer, every error each of them declares, the rules an SDK follows (error
codes and messages, retries) and the test cases each SDK and integration library runs against a
local mock server.

This repository is published from the `develop` branch of the Poli Page monorepo, by CI, each
time an API change changes the contract. Do not edit it here: changes are overwritten by the
next publish. Each publish is a commit `contract from develop <sha>`.

## Versions

Tags follow the Poli Page API version, the version prod runs:

- `vX.Y.0`: the contract of prod release `vX.Y.0`, for every minor release (an unchanged contract
  is tagged again). A release that changes the contract is always a minor; patch releases keep
  the contract and get no tag.
- `vX.Y.0-dev.N`: an unreleased contract from `develop`, which the next minor `vX.Y` will ship.

An SDK or integration `X.Y.z` passes contract `X.Y` and is released once prod runs API `X.Y`.

## Usage

The repository is a GitHub Action that copies `contract.json` to `$RUNNER_TEMP` and outputs its
path. Pin it by full commit SHA:

```yaml
- uses: poli-page/api-contract@<sha> # vX.Y.Z
  id: contract
- run: <your test command>
  env:
      POLI_CONTRACT: ${{ steps.contract.outputs.path }}
```

Your tests read the file at `$POLI_CONTRACT`.

To get a pull request for each new release, enable Dependabot for GitHub Actions in
`.github/dependabot.yml` (while you pin a `vX.Y.Z` tag, it skips the `-dev.N` prereleases):

```yaml
version: 2
updates:
    - package-ecosystem: github-actions
      directory: /
      schedule:
          interval: daily
      # Dependabot waits 3 days after a release by default; exempt the contract.
      cooldown:
          default-days: 3
          exclude:
              - 'poli-page/api-contract'
```

Or pin it in a file of your repository, as the Poli Page SDKs and integrations do: a root
`api-contract.pin` holding `<40-hex commit> vX.Y.Z`, and a step that downloads that commit's
`contract.json` (a bot that may not change `.github/` can then move the pin):

```yaml
- id: contract
  shell: bash
  run: |
      sha=$(sed -n '1s/^\([0-9a-f]\{40\}\) v[0-9][0-9A-Za-z.-]*$/\1/p' api-contract.pin)
      [ -n "$sha" ] || { echo "::error file=api-contract.pin::the first line must be '<40-hex commit> vX.Y.Z'"; exit 1; }
      curl -fsSL --retry 3 -o "$RUNNER_TEMP/poli-page-contract.json" "https://raw.githubusercontent.com/poli-page/api-contract/$sha/contract.json"
      echo "path=$RUNNER_TEMP/poli-page-contract.json" >> "$GITHUB_OUTPUT"
```

## `contract.json`

One JSON object, keys sorted, with twelve fields.

### `formatVersion`

`3`, the version of this layout; a harness that does not know a version fails instead of skipping
what it added. Version 2 added `expect.minCallMs`. Version 3 publishes only the routes the SDKs
call, moves `sdkMethods` out of `policy`, drops `policy.retryRules`, `policy.errorCaseMethod` and
the text of the normalizations, and adds `policy.apiCodes`, `implDemo`, `localHelpers`,
`localParams`, `coverage`, `deprecated` and `reservedCodes`.

### `routes`

Every `/v1` route an SDK method calls, sorted by path then method: `method`, `path` (Hono syntax, `:id` for a
parameter) and `responses`, the successful answers (`status` and `body`; `body.kind` is `json`
with a JSON Schema (draft 2020-12) in `body.schema`, `raw` with its `contentType`, or `empty`).

### `errors`

The errors each of those routes declares, those of the API key check included: `method`, `route` (the
route path), `status` and `code`, and `404 NOT_FOUND` with `*` as method and route, the answer to
a path or method no route has. The error body is
`{ error, detail?, issues?, requestId }`.

### `policy`

The rules an SDK follows: `sdkErrors` (SDK-side codes and their messages), `apiCodes` (each API
code of `errors` to its status), `nonRetryableCodes` (the API codes never retried; an SDK-side code
that is never retryable, such as `DOWNLOAD_FAILED`, is not listed), `retryAfterClampMs`,
`normalizations` (the ids of what an SDK test may normalize before comparing), `cancellationSdks`,
and for integration libraries `implErrorBody` and `implStatusForSdkCode`.

A test may apply these to a native result, and nothing else:

| Id               | What the test does                                                                                                                             |
| ---------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
| `N-STATUS-NULL`  | An absent status becomes `null`.                                                                                                               |
| `N-REQID-NULL`   | An absent `requestId` becomes `null`.                                                                                                          |
| `N-BYTES`        | Bytes become `{ sha256, length }`, `sha256` as lowercase hex.                                                                                  |
| `N-DELETE-NULL`  | The result of `documents.delete` becomes `null`.                                                                                               |
| `N-THUMBS-ARRAY` | Thumbnails become the unwrapped array.                                                                                                         |
| `N-PREVIEW`      | A preview becomes `{ html, pageCount }`.                                                                                                       |
| `N-IDENTITY`     | An identity becomes `{ auth, key, org }` with the documented fields only.                                                                      |
| `N-DESCRIPTOR`   | A descriptor keeps its documented fields only. A `null` `storage`, which the API never sends, is left out, and a `null` `deleteAfter` with it. |
| `N-DURATION-MS`  | Durations become integer milliseconds.                                                                                                         |
| `N-PROOF`        | A proof result becomes `{ proof, jws }` with the documented fields only.                                                                       |
| `N-VERIFY`       | A verify result becomes `{ matches }`, each match with the documented fields only.                                                             |

### What an SDK and an integration implement

- `sdkMethods`: each SDK method (`render.pdf`) and the route it calls.
- `implDemo`: for each method, the `method` and `path` of the integration library's demo route;
  `{id}` in a path stands for the document id.
- `localHelpers` and `localParams`: the helpers and params an SDK implements without the API.
- `reservedCodes`: codes, with their status, that an SDK must know although no route answers them
  today.
- `deprecated`: the methods, params and codes a later version removes; empty when there is none.
- `coverage`: for each method and each code of `policy.apiCodes`, the ids of the `sdk` cases that
  call the method or end in the code.

### `cases`

The test cases, generated ones (one per declared error of each route, id `error.…`) first, then
the fixed ones.

## Case format

Each case has a unique `id`, a `title` and a `kind`.

- `sdk`: build a client with `options` (`maxRetries`, `retryDelayMs`, `timeoutMs`) and `apiKey`
  (absent means a fixed test key) pointed at a local server; the server answers `responses` in
  order (a `status` with `headers` and one of `json`, `text` or `base64`, or a `fault`: `drop` or
  `hang`) and records the requests. Call `call.method` with `call.args`, then compare
  `expect.requests` (method, path, auth, idempotency key, body), `expect.events` (`request` and
  `retry` hooks) and `expect.result` (the value, or the normalized error with its predicates).
  Timing bounds are lower bounds in integer milliseconds (round the measured duration; the case
  fails below the bound):
    - `minGapMsBefore` on a request: the time since the server received the previous request, on
      the server's clock. Set only after an answered or dropped request, never after a hung one.
    - `expect.minCallMs`: the duration of the whole call on the test's monotonic clock, started
      immediately before calling `call.method` (server listening, client built) and stopped when the
      call returns or throws (for `render.pdfStream`, once the stream is read to its end or fails).
      Set on the cases a timeout ends: the `timeoutMs` of each hung attempt or download plus each
      retry delay's floor, which a correct client spends on its own timers after the call starts.
      A case with `requires: "cancellation"` runs only in the SDKs of `policy.cancellationSdks`.
      A case with `stopAfterRetryEvents: N` is stopped at its Nth `retry` event (cancel or abandon the
      call): compare the events and requests up to that point, not the result.
- `impl`: for integration libraries. Send `request` to the example app, its SDK pointed at the
  local server answering `responses`, and compare the app's answer with `expect` (`status`,
  `location`, `json`, `contentType`, and the SDK's `requests` when present).

### Placeholders

Strings in a case may contain placeholders, replaced before the case runs:

- `{{mock}}`: the local server's origin, e.g. `http://127.0.0.1:41234`.
- `{{httpDate+N}}`: an HTTP-date (`Wed, 21 Oct 2026 07:28:00 GMT`) N seconds after the
  replacement.

Any other placeholder is an error. A case without `apiKey` uses any non-empty test key; requests
with `auth: "bearer"` carry `Authorization: Bearer <that key>`.

`policy.sdkErrors` messages use `{timeoutMs}`, `{status}` and `{reason}` (the OS or runtime error's
own text); an entry with `networkMessage` uses it instead when the failure has no HTTP status, and
one with `timeoutMessage` when the client's `timeoutMs` elapsed. An entry's `status` says where the
error's status comes from: `none`, `storage` (the presigned-URL download) or `api` (the API's
answer). An entry with `dynamicOnly` is raised only by dynamically typed SDKs, one with
`fileHelperOnly` only by file helpers (render-to-file and `verifyFile`); no case reaches the latter.
`readMessage` is used instead of `message` when a file helper could not read its input.

## License

MIT, see [LICENSE](LICENSE).
