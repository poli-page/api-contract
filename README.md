# Poli Page API contract

`contract.json` describes the Poli Page `/v1` API as it declares itself: every route the SDKs call
and its successful answer, every error each of them declares, the rules an SDK follows (error
codes and messages, retries) and the test cases each SDK and integration library runs against a
local mock server.

This repository is published from the `develop` branch of the Poli Page monorepo, by CI, each
time a change there changes the contract, `check-consumer.py`, `census/` or `demo-kit/`. Do not edit it here: changes are
overwritten by the next publish. Each publish is a commit `contract from develop <sha>`.

## Versions

Tags follow the Poli Page API version, the version prod runs:

- `vX.Y.0`: the contract of prod release `vX.Y.0`, for every minor release (an unchanged contract
  is tagged again). A release that changes the contract is always a minor; patch releases keep
  the contract and get no tag.
- `vX.Y.0-dev.N`: an unreleased contract from `develop`, which the next minor `vX.Y` will ship.

An SDK or integration `X.Y.z` passes contract `X.Y` and is released once prod runs API `X.Y`.

## `contract.json`

One JSON object, keys sorted, with twelve fields.

### `formatVersion`

`6`, the version of this layout; a harness that does not know a version fails instead of skipping
what it added. Version 2 added `expect.minCallMs`. Version 3 publishes only the routes the SDKs
call, moves `sdkMethods` out of `policy`, drops `policy.retryRules`, `policy.errorCaseMethod` and
the text of the normalizations, and adds `policy.apiCodes`, `implDemo`, `localHelpers`,
`localParams`, `coverage`, `deprecated`, `reservedCodes` and the `params` of each `sdkMethods`
entry. Version 4 added `text` and `base64` to the `expect` of an `impl` case. Version 5 added the
`options` of an object param in `sdkMethods`. Version 6 added the `headers` of an expected request,
`policy.defaults`, `sdk` cases without `options` and `diagnostics` in the `N-DESCRIPTOR` value.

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
`defaults` (`baseUrl`, `maxRetries`, `retryDelayMs`, `timeoutMs` of a client given none),
`normalizations` (the ids of what an SDK test may normalize before comparing), `cancellationSdks`,
and for integration libraries `implErrorBody` and `implStatusForSdkCode`.

A test may apply these to a native result, and nothing else:

| Id               | What the test does                                                                                                                                                                                                                                                         |
| ---------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `N-STATUS-NULL`  | An absent status becomes `null`.                                                                                                                                                                                                                                           |
| `N-REQID-NULL`   | An absent `requestId` becomes `null`.                                                                                                                                                                                                                                      |
| `N-BYTES`        | Bytes become `{ sha256, length }`, `sha256` as lowercase hex.                                                                                                                                                                                                              |
| `N-DELETE-NULL`  | The result of `documents.delete` becomes `null`.                                                                                                                                                                                                                           |
| `N-THUMBS-ARRAY` | Thumbnails become the unwrapped array.                                                                                                                                                                                                                                     |
| `N-PREVIEW`      | A preview becomes `{ html, pageCount }`.                                                                                                                                                                                                                                   |
| `N-IDENTITY`     | An identity becomes `{ auth, key, org }` with the documented fields only.                                                                                                                                                                                                  |
| `N-DESCRIPTOR`   | A descriptor keeps its documented fields only. A `null` `storage`, which the API never sends, is left out, and a `null` `deleteAfter` with it. `diagnostics` is kept when the response has it; an absent one, or an absent `elementId` or `path` of an entry, is left out. |
| `N-DURATION-MS`  | Durations become integer milliseconds.                                                                                                                                                                                                                                     |
| `N-PROOF`        | A proof result becomes `{ proof, jws }` with the documented fields only.                                                                                                                                                                                                   |
| `N-VERIFY`       | A verify result becomes `{ matches }`, each match with the documented fields only.                                                                                                                                                                                         |

### What an SDK and an integration implement

- `sdkMethods`: each SDK method (`render.pdf`), the route it calls and its `params`, each with its
  `name`, JSON Schema `type` and `required`: the path params, then the top-level names of the body.
  An object param with named fields (`thumbnails`) lists them as `options`, of the same shape.
- `implDemo`: for each method, the `method` and `path` of the integration library's demo route, and
  the `group` and `fields` its demo page shows; `{id}` in a path stands for the document id.
- `localHelpers` and `localParams`: the helpers and params an SDK implements without the API.
- `reservedCodes`: codes, with their status, that an SDK must know although no route answers them
  today.
- `deprecated`: what a later version removes or changes in a breaking way, keyed by a method
  (`render.pdf`), a `method.param` (`render.pdf.metadata`), an option of `thumbnails`
  (`documents.thumbnails.width`) or an API or SDK code (`NOT_FOUND`), each
  `{ removeIn, use? }`: the contract version `X.Y` from which that may happen and the replacement,
  if any; `{}` when nothing is deprecated.
- `coverage`: for each method, each of its params (`method.param`) and each code of
  `policy.apiCodes`, the ids of the `sdk` cases that call the method, send the param or end in the
  code.

### `cases`

The test cases, generated ones (id `error.<method>.<status>.<code>`) first, then the fixed ones.
There is one generated case per method, status and code of the declared errors of the method's route
(none for `*`). The errors of the API key check and `INTERNAL_ERROR`, which every route has, get a
case on one method of each route only.

## Case format

Each case has a unique `id`, a `title` and a `kind`.

- `sdk`: build a client with `options` (`maxRetries`, `retryDelayMs`, `timeoutMs`; without
  `options`, pass none of them, so the client's defaults apply) and `apiKey`
  (absent means a fixed test key) pointed at a local server; the server answers `responses` in
  order (a `status` with `headers` and one of `json`, `text` or `base64`, or a `fault`: `drop` or
  `hang`) and records the requests. Call `call.method` with `call.args`, then compare
  `expect.requests` (method, path, auth, idempotency key, body and `headers`: each name, in any
  case, must be present with a value matching its regular expression; others are not compared; also
  check that the `<lang>` in `User-Agent` is the SDK's own, since the expression accepts any),
  `expect.events` (`request` and `retry` hooks) and `expect.result` (the value, or the normalized
  error with its predicates).
  Timing bounds are lower bounds in integer milliseconds (round the measured duration; the case
  fails below the bound):
    - `minGapMsBefore` on a request: the time since the server received the previous request, on
      the server's clock. Set only after an answered or dropped request, never after a hung one.
    - `expect.minCallMs`: the duration of the whole call on the test's monotonic clock, started
      immediately before calling `call.method` (server listening, client built) and stopped when the
      call returns or throws (for `render.pdfStream`, once the stream is read to its end or fails).
      Set on the cases a timeout ends: the `timeoutMs` of each hung attempt or download plus each
      retry delay's floor, which a correct client spends on its own timers after the call starts.
      A case with `requires: "cancellation"` runs only in the SDKs of `policy.cancellationSdks`,
      one with `requires: "localProjectCheck"` only in the SDKs that reject an empty `project`
      before any request (node, go, php, python, ruby). A harness fails on a `requires` value it
      does not know.
      A case with `stopAfterRetryEvents: N` is stopped at its Nth `retry` event (cancel or abandon the
      call): compare the events and requests up to that point, not the result.
- `impl`: for integration libraries. Send `request` to the example app, its SDK pointed at the
  local server answering `responses`, and compare the app's answer with `expect` (`status`,
  `location`, `contentType`, the body, and the SDK's `requests` when present: an empty list means
  the app sends none). The body is at most one of `json` (parsed, then compared field for field),
  `text` (compared exactly) or `base64` (compared byte for byte); with none of them, it is not
  compared.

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
answer). An entry with `dynamicOnly` is raised only by the SDKs that check `project` themselves,
one with `fileHelperOnly` only by file helpers (render-to-file and `verifyFile`); no case reaches
the latter.
`readMessage` is used instead of `message` when a file helper could not read its input.

## `check-consumer.py`

The check each SDK and integration repo runs on itself (Python 3.9+, no dependency): download it at
the pinned commit, next to `contract.json`, and run it from the repo root with `POLI_CONTRACT`
naming that `contract.json` (`pins` needs none). When the script changes here, move the pin to get
the new one, even if the contract is the same. It exits 0 when all is well, 1 with one problem per
line, 2 on a usage error.

- `python3 check-consumer.py manifest [--no-file-helper] <manifest.json>...`: each demo manifest's
  `calls` (`call`, `method`, `route`) are exactly the demo routes of `implDemo`,
  `POST /render/file` (`renderToFile`) and `GET /errors/not-found` (`render.pdf`). `call` is
  compared folded, so `render().pdfStream()` and `render.pdf_stream(input)` are the same call.
  `group` and `fields` are the contract's too. `--no-file-helper` is for a runtime without a
  filesystem, which has no `renderToFile`. Every `poli-demo/` directory git tracks in the repo,
  whichever manifest is given, holds the files of `demo-kit/` at the pinned commit (its
  `STAMP.json` is not compared), read with `git`. `manifest` alone also runs from a subdirectory.
- `python3 check-consumer.py docs [--no-file-helper]`: in a repo with an `example-app/` (an
  integration library), `README.md` and the docs site document every demo route `manifest` expects,
  with the same `--no-file-helper`. A line that documents one of those routes and names an SDK
  method (`Render.PdfAsync`, `render.pdf`) must name the route's own call, in any spelling; a line
  that names none is valid, a source or page file name (`render.py`, `render.md`) being no method.
  In an SDK, every method of
  `sdkMethods` has a reference page (`docs/src/content/docs/reference/methods/render-pdf.mdx`), an
  example in `examples/` named after it (neither empty) and a mention in `README.md`, which also
  names each of `localHelpers`, and every code of
  `policy.apiCodes` is on `docs/src/content/docs/reference/errors.mdx`: generate the pages first.
  There, a line of a code that states registered HTTP statuses states the code's own among them
  (with several codes, one of theirs); a line with no status is valid. A quantity equal to one
  (200) is still read as a status, but a part of a longer number (`1,200`, `2.200`) is not.
  No call in `README.md`, `examples/` or `demo/` passes an option of `deprecated`: the names
  set between the parentheses of the call are read (`width: 1`, `width=1`, `.width(1)`, `{ width }`).
  In both, a moved `api-contract.pin` needs a `CHANGELOG.md` item above the released versions
  that names the pin label's major.minor (`0.2`, or the label itself, `v0.2.0-dev.1`), whatever
  changed in the mirror.
  It reads the release tags, so check out the full history (`actions/checkout`: `fetch-depth: 0`).
  It also checks the label of `api-contract.pin` as `pins` does, and fails when `POLI_CONTRACT` is
  not byte for byte the `contract.json` of the pinned commit, so it needs the network.
- `python3 check-consumer.py pins [--sdk <owner/repo>]`: the label in `api-contract.pin`
  (`<commit> <label>`) is a tag of this repository on that very commit. With `--sdk`, in a repo with
  a `sdk.pin` (the 40-hex commit of the SDK it installs between releases), the `api-contract.pin` of
  `<owner/repo>` at that commit names the same contract commit; the labels may differ. A release,
  which installs a published SDK, has no `sdk.pin` and nothing to compare. It reads both
  repositories with `git` under `POLI_GITHUB_URL` (default `https://github.com`); one it cannot read
  after three tries fails the check with git's own error (the failed command if git said nothing),
  after the problems already found.
- `python3 check-consumer.py --self-test`: the script's own tests (needs `git`).

A stable tag never moves, so one cut before a check does not have it. A release pinned to a
stable tag without `check-consumer.py` or `census/` skips the check the tag lacks. That release goes
out without it, unless `main` ran it on the commit the release starts from, whose own pin may
predate the check too. Skip only when the file is missing and the pinned commit carries a stable tag
(`vX.Y.0`): fail the job on a file missing at any other pin, as on a `main` following `develop`, and
on any other download error.

## `demo-kit/`

The demo page the integration libraries' example apps share: copy the directory whole into the app
as `poli-demo/`, beside `demo-manifest.json`, at the commit in `api-contract.pin`. Never edit a
copy: `check-consumer.py manifest` refuses it. `STAMP.json` holds the sha256 of each file.

## `census/`

The check that an SDK's public methods, params and error codes are those of the contract, nothing
missing and nothing extra, each param and thumbnail option required or optional as there; types are
not compared (Python 3.9+). The one exception: Java's `documents` types may have
`downloadPdf`, its descriptor's helper. Every public member of the client types must be accounted
for. Download the whole directory at the pinned commit, next to `contract.json`, then run from the
SDK's repo root, with `POLI_CONTRACT` naming that `contract.json`:

- `pip install -r census/requirements.txt`: the tree-sitter grammars, pinned by hash.
- `python3 census/census.py [surface.map]`: reads the sources the map names. It exits 0 when all is
  well, 1 with one problem per line, 2 on a usage error or a missing grammar.
- `python3 census/census.py --self-test`: the script's own tests, on the SDKs of `census/canary/`.

It reads only the `formatVersion` of the `contract.json` published with it, and fails on any other.
A release pinned to a stable tag without `census/` skips it, on the conditions given for
`check-consumer.py` above.

It reads the eight SDK languages (`"sdk"`: `node`, `python`, `go`, `java`, `csharp`, `php`, `ruby`
or `rust`). Only what a language makes public counts: in Rust `pub` alone, in Ruby what `private`,
`protected`, `private_class_method` and `private_constant` do not hide. A Ruby `alias` or `alias_method` in a mapped
type fails, unless it names a `_` method or is given to `private` or `protected`: the census cannot
tell what it takes. `surface.map` is a JSON file of the SDK repo:

```json
{
	"sdk": "node",
	"files": ["src/types.ts"],
	"types": {
		"render": ["RenderNamespace"],
		"documents": ["DocumentsNamespace"],
		"auth": ["AuthNamespace"]
	},
	"client": ["PoliPage"],
	"clientMembers": { "close": "releases the connections" },
	"codes": ["src/error.ts:ErrorCode"],
	"members": { "documents.verifyFile": "src/node.ts:verifyFile" },
	"params": { "ThumbnailOptions": "thumbnails" },
	"localParams": ["timeout", "signal", "idempotencyKey"]
}
```

- `files`: the sources declaring the public types, their bases and their options types. A base that
  none of them declares fails (but `ABC`, `Generic`, `Protocol`, `TypedDict`, `object`,
  `AutoCloseable`, `Closeable`, `IDisposable` and `IAsyncDisposable`).
- `types`: the types of each namespace. Each is compared on its own, so list the sync and the async
  one. `file:Type` reads the type from that file only (Rust's `Render` and `blocking::Render`).
- `client` (required): the list of the client types (`["PoliPage"]`, with the async one if there is
  one; `file:Type` as in `types`). Each public member of them, inherited or not (method, field,
  property, accessor, event or constant), must be a namespace of the contract that takes no param, a
  local helper that `members` maps to the file declaring it on the client, or listed in
  `clientMembers`. A client type in which no member is found fails. Free functions and the members of
  result types are not read.
- `clientMembers` (optional): the other public members of the client types, each with the reason it
  is there (`{ "close": "releases the connections" }`). A name no client type has fails.
- `codes`: where the error codes are: `file:TypeAlias` in TypeScript, a module of upper-case
  constants in Python, elsewhere a file whose public string constants are all error codes.
- `members` (optional): each local helper that is not a method of those types, as `file:symbol`; the
  symbol, a public function (a public method in Java and C#), must exist.
- `params` (optional): an options type that is one param, or the list of the params it gives
  (`{ "RequestOptions": ["timeout"] }`). Any other options type gives its public fields. A param with
  no type is keyed by its name (Ruby's `**options`).
- `localParams`: those of the contract's `localParams` the SDK takes.

A type mapped to a param that has `options` must have exactly those fields, but for the contract's
`localParams`, each required or optional as the option is; an annotated param that gives such a param
(`thumbnails`) fails unless its type is mapped to it, with a message that names that param (and says
to take it out of a type that holds it as a field). A type mapped to a list may have no public field
outside it, and must have every field it lists; an inline type fails, asking for a named one. Ruby's
`**options` names no type: its fields are not compared, and a list for it is just taken.

A caller may leave out a param that has a default, a splat or variadic, a TypeScript `?`, a C#
`params` array, a Java `@Nullable` or a Rust `Option`. A field is optional with a TypeScript `?`; in
Python when `NotRequired`, given a default or, unless `Required`, in a `total=False` class; in Go
when tagged `omitempty` or `omitzero` (a struct with no required field is itself optional); in Java
when `@Nullable`; in C# unless `required` (a record's positional param: with a default); in PHP with
a default; in Rust when an `Option`. A method of several signatures requires what they all require,
the inherited overloads of Java and C# included.

What `deprecated` lists is still in the contract, so an SDK keeps it until a contract removes it. The
census does not check that the SDK's code marks it as deprecated.

## License

MIT, see [LICENSE](LICENSE).
