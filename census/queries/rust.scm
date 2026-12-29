; What census.py reads in a Rust file, by capture name:
; @declared a type; @owner with its @method and @params or @field; @symbol a function of a module;
; @code with its @value, a string constant. Only what is `pub`, not `pub(crate)`.

(struct_item name: (type_identifier) @declared)
(enum_item name: (type_identifier) @declared)
(trait_item name: (type_identifier) @declared)

; `!trait`: the methods of a trait's impl are the trait's, not the SDK's.
((impl_item !trait type: (_) @owner body: (declaration_list (function_item
  (visibility_modifier) @visibility name: (identifier) @method parameters: (_) @params)))
  (#eq? @visibility "pub"))

((struct_item name: (type_identifier) @owner body: (field_declaration_list (field_declaration
  (visibility_modifier) @visibility name: (field_identifier) @field)))
  (#eq? @visibility "pub"))

((source_file (function_item (visibility_modifier) @visibility name: (identifier) @symbol))
  (#eq? @visibility "pub"))

((const_item (visibility_modifier) @visibility name: (identifier) @code value: [
  (string_literal (string_content) @value)
  (raw_string_literal (string_content) @value)
])
  (#eq? @visibility "pub"))

; A client member that is no method and no field of an options type.
((impl_item !trait type: (_) @owner body: (declaration_list (const_item
  (visibility_modifier) @visibility name: (identifier) @attribute)))
  (#eq? @visibility "pub"))
