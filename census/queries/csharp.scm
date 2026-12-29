; What census.py reads in a C# file, by capture name:
; @declared a type; @owner with its @method and @params, @field (with its @member),
; @attribute or @base;
; @symbol a public method; @code with its @value, a public string constant.

(class_declaration name: (identifier) @declared)
(struct_declaration name: (identifier) @declared)
(record_declaration name: (identifier) @declared)
(interface_declaration name: (identifier) @declared)
(enum_declaration name: (identifier) @declared)

((_ name: (identifier) @owner body: (declaration_list (method_declaration
  (modifier) @visibility name: (identifier) @method parameters: (_) @params)))
  (#eq? @visibility "public"))
; An interface's methods are public unless a modifier says otherwise.
(interface_declaration name: (identifier) @owner body: (declaration_list (method_declaration
  name: (identifier) @method parameters: (_) @params)))

((_ name: (identifier) @owner body: (declaration_list (property_declaration
  (modifier) @visibility name: (identifier) @field) @member))
  (#eq? @visibility "public"))
((_ name: (identifier) @owner body: (declaration_list (field_declaration
  (modifier) @visibility
  (variable_declaration (variable_declarator name: (identifier) @field))) @member))
  (#eq? @visibility "public"))
(record_declaration name: (identifier) @owner
  (parameter_list (parameter name: (identifier) @field)))

; A record's base given arguments has a node of its own.
(_ name: (identifier) @owner (base_list [
  [(identifier) (generic_name) (qualified_name)] @base
  (primary_constructor_base_type type: (_) @base)
]))

((method_declaration (modifier) @visibility name: (identifier) @symbol)
  (#eq? @visibility "public"))

((field_declaration (modifier) @visibility (modifier) @kind
  (variable_declaration (variable_declarator name: (identifier) @code [
    (string_literal (string_literal_content) @value)
    (verbatim_string_literal) @value
  ])))
  (#eq? @visibility "public")
  (#match? @kind "^(const|readonly)$"))

; A client member that is no method and no field of an options type.
((_ name: (identifier) @owner body: (declaration_list (event_field_declaration
  (modifier) @visibility
  (variable_declaration (variable_declarator name: (identifier) @attribute)))))
  (#eq? @visibility "public"))
((_ name: (identifier) @owner body: (declaration_list (event_declaration
  (modifier) @visibility name: (identifier) @attribute)))
  (#eq? @visibility "public"))
(interface_declaration name: (identifier) @owner body: (declaration_list (property_declaration
  name: (identifier) @attribute) @member))
(interface_declaration name: (identifier) @owner body: (declaration_list (event_field_declaration
  (variable_declaration (variable_declarator name: (identifier) @attribute))) @member))
