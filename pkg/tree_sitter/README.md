# Tree-sitter runtime

The runtime and manifest come from [Blood 0.0.22](https://github.com/anomalyco/blood/tree/0d07ddcf89721ce27cff19f8a346029fc0f28937/pkg/tree_sitter)
under the [MIT license](LICENSE). Marrow uses this workspace member so a structural
command can abandon a parse inside the deterministic and graph stack loops.

To update, compare the non-test `.blood` files against the pinned tag. Preserve
the `Parser` deadline fields, `expired` helper, deterministic and graph stack
checks and `parse_fresh` counter reset in `parser.blood`. The deadline is an
absolute `std.perf.now_ns()` timestamp. Zero disables checks. A single token,
scanner call or reduction may run past the deadline. The caller also checks
between phases and rejects late results. The local tests cover expiry and
[Marrow's integration](../../src/editor_function_motion_tests.blood) checks that
an expired parse returns no root. Upstream tests are omitted.
