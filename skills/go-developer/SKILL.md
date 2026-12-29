---
name: go-developer
description: Applies modern Go semantics, type safety, and secure secret handling when writing or refactoring Go. Use this skill when writing or changing Go code.
---
# Go Developer (Modern Go)

Target the latest stable Go release unless the project's `go.mod` pins an older one.
Confirm the toolchain with `go version` and check the release notes before relying on a recent language or standard-library feature.

## Prefer Generics Over `interface{}`

- Use type parameters instead of `interface{}` or `any` when the same logic applies to multiple concrete types.
- Reserve `any` for truly heterogeneous data (e.g. JSON unmarshaling, plugin payloads), never to avoid defining a type or constraint.
- Use **constraints** for bounded generics: `comparable` (==, !=), `cmp.Ordered` (ordering), or custom interfaces.
  Use `~T` for underlying-type constraints (e.g. `~int64` for type-safe IDs).
- Prefer generic containers (e.g. `Stack[T]`, `Set[T]`) over `[]interface{}` or reflection.

### Preferred Generic Form

```go
func First[T any](s []T) (T, bool) {
    if len(s) == 0 {
        var zero T
        return zero, false
    }
    return s[0], true
}
```

### Avoided Interface Form

```go
func First(s []interface{}) (interface{}, bool) { ... }
```

## Type Parameters and Constraints

- Define small, purpose-built constraints; use `any` only when no constraint applies.
- Prefer stdlib `slices`, `maps`, `cmp`, and (where helpful) `iter` over hand-rolled loops and third-party collections.
- Use a **generic type alias** (declared with `=`) to name an existing generic type without creating a new identity:

```go
type Set[T comparable] = map[T]struct{}  // generic alias
type StringSet = Set[string]             // instantiated alias
```

- Use a **defined type** when you want a distinct identity, such as a type-safe identifier:

```go
type UserID string  // distinct from string; use ~string in a constraint to accept it
```

## Interfaces

- **Define interfaces at the consumer**, not at the implementer.
  Keep them small (one to three methods).
- **Accept interfaces, return structs**: callers depend on behavior; concrete returns aid clarity and evolution.
- Add an interface only where the `senior-developer` skill allows a seam.

## Contracts

- HTTP APIs other than RPC services: write the OpenAPI 3 document first, and generate server and client types with `oapi-codegen` or `ogen`; never hand-write a type the contract defines.
- RPC and messages: write Protobuf first, lint it and check breaking changes with `buf`, and generate code with `buf generate`, using `connect-go` for RPC.
- Data and configuration files: define a JSON Schema for JSON or YAML input, or a schema suited to the format, and validate input against it on load.
- Functions: write each exported function's preconditions, postconditions, and invariants as Gobra annotations (`//@ requires`, `//@ ensures`, `//@ invariant`), which the Go compiler ignores, and verify them in CI with Gobra through `viperproject/gobra-action`.
  Return errors for invalid caller input, and keep contracts for conditions only a bug can break.
  Verify the packages where a defect costs most first, and cover code Gobra does not yet verify with property tests and native fuzzing (`go test -fuzz`).
- On Go 1.24 or later, record the generators as `tool` directives in `go.mod`; on older toolchains, use a `tools.go` file with a build tag.
  Keep them current, put a `//go:generate` line in a hand-written Go file of each package that holds generated code, commit the generated code, and fail CI when regenerating changes it.

## Values and Pointers

- Use **values** by default.
  Use pointers when the value is large and copied often, the type must be mutable and shared, or the type has a `nil` meaning.
- Prefer **value receivers** unless the method must mutate the receiver or the struct is large.
  Consistency within a type matters more than a single large copy.
- Do not take a pointer to pass a slice, map, or string to avoid copying; they are reference-like.
  Pass by value unless the callee must reassign the slice or map itself.

## Errors

- **Wrap** with `fmt.Errorf("context: %w", err)` so callers can use `errors.Is` / `errors.As`.
- Prefer **typed errors**: define error types (structs implementing `error`, with `Unwrap() error` when wrapping) so callers can use `errors.As` to extract and handle specific cases with context.
  Use sentinel errors only when a single global identity check with no extra data is sufficient.
- Return errors; do not log and return a new error unless the log is a side effect the caller cannot perform.
  The caller decides logging.

## Slices and Maps

- Check "no elements" with `len(s) == 0`, and treat nil and empty as equivalent in APIs.
- **Preallocate** when the final size is known: `make([]T, 0, n)`.
- Prefer `slices.Clone`, `slices.Concat`, and `maps.Clone` over manual copying when they match the intent.
- Use range-over-func iterators and `iter` helpers such as `slices.All` only where they simplify code; a simple `for` is fine otherwise.

## Secret Handling With `secret.Do`

- `runtime/secret` is not generally available.
  Verify its status in the release notes for the toolchain in use before relying on it: it has shipped behind the `goexperiment.runtimesecret` build tag and only on some operating systems and architectures.
  Check with `go doc runtime/secret` and treat a build-constraint error as "unsupported on this build".
- Where the toolchain and platform do support it, code that handles credentials, tokens, keys, decrypted plaintext, or other secret-bearing data **must** run the complete secret-bearing call tree inside `secret.Do`.
- Import `runtime/secret` as `secret`; the Go API is `secret.Do` (not `secrets.Do`).
- Put the experiment check in one shared, build-tag-gated wrapper package in the module (for example `internal/secretutil`) instead of scattering experiment checks or direct `runtime/secret` imports throughout the codebase.
- Call the wrapper unconditionally from secret-bearing code so supported builds use `secret.Do` automatically and unsupported builds retain the same control flow.
- Keep secret creation, transformation, comparison, serialization, and consumption inside the callback.
  Do not return secret-bearing buffers or closures from it, because that defeats the protected lifetime.
- The unsupported-build fallback may invoke the callback directly, but it does **not** replace best-effort secure erasure.
  Prefer mutable byte buffers over strings for secrets, and zero them before releasing them.
- Never log secrets, include them in errors, or retain unnecessary copies, with or without `secret.Do`.
- Test that the wrapper invokes its callback in every build mode; when CI can enable the experiment, test the `runtime/secret` build-tag path too.

### Supported Build Wrapper

```go
//go:build goexperiment.runtimesecret

package secretutil

import "runtime/secret"

func RunWithSecret(f func()) {
    secret.Do(f)
}
```

### Fallback Build Wrapper

```go
//go:build !goexperiment.runtimesecret

package secretutil

// RunWithSecret preserves the call shape when runtime/secret is unavailable.
// Callers must still zero secret-bearing mutable buffers.
func RunWithSecret(f func()) {
    f()
}
```

### Recommended Wrapper Usage

Use the project wrapper around the full secret-bearing operation:

```go
secretutil.RunWithSecret(func() {
    plaintext := decrypt(ciphertext)
    defer clear(plaintext)
    consume(plaintext)
})
```

## Context and Concurrency

- Pass `context.Context` as the **first parameter**; do not store it in structs.
  Use it for cancellation and timeouts.
- Prefer **structured concurrency**: start goroutines with a clear lifecycle and ensure they exit when context is cancelled or a done channel closes.
  Avoid unbounded goroutine spawning.
- Prefer channels or sync primitives for communication; avoid shared mutable state.
  When sharing data, document who owns it and when it is safe to read or write.

## Standard Library and Modules

- Use **module-aware** builds only; set the `go` directive in `go.mod` to the oldest release that provides every language and standard-library feature the module uses, and verify that claim against the release notes rather than from memory.
- Do not use deprecated stdlib APIs; check release notes when upgrading.

## Other Anti-Patterns

- **Reflection** for polymorphism that generics or interfaces can express.
- **`init()`** that mutates global state or registers handlers; use explicit setup in `main` or tests.
- **Over-genericizing**: add type parameters at two or more concrete types or a clear constraint, not "for flexibility".
- **`*T` for an optional value** unless nil is meaningful; use `T` plus `bool`, or a small `Result[T]`.
