; What census.py reads in a Go file, by capture name:
; @declared a type; @owner with its @method and @params, @field or @base; @symbol an exported func;
; @code with its @value, an exported string constant. Only an upper-case name is exported.

(type_spec name: (type_identifier) @declared)

((method_declaration
  receiver: (parameter_list (parameter_declaration type: (_) @owner))
  name: (field_identifier) @method parameters: (_) @params)
  (#match? @method "^[A-Z]"))
((type_spec name: (type_identifier) @owner
  type: (interface_type (method_elem name: (field_identifier) @method parameters: (_) @params)))
  (#match? @method "^[A-Z]"))

((type_spec name: (type_identifier) @owner
  type: (struct_type (field_declaration_list (field_declaration
    name: (field_identifier) @field))))
  (#match? @field "^[A-Z]"))

; An embedded type: a field or an interface element with no name.
(type_spec name: (type_identifier) @owner
  type: (struct_type (field_declaration_list (field_declaration !name type: (_) @base))))
(type_spec name: (type_identifier) @owner type: (interface_type (type_elem (_) @base)))

((source_file (function_declaration name: (identifier) @symbol))
  (#match? @symbol "^[A-Z]"))

((source_file (const_declaration (const_spec
  name: (identifier) @code
  value: (expression_list [
    (interpreted_string_literal (interpreted_string_literal_content) @value)
    (raw_string_literal (raw_string_literal_content) @value)
  ]))))
  (#match? @code "^[A-Z]"))
